/* Drives the real extension in a real Chromium, against a running bridge.

   Why Playwright's Chromium and not the system Chrome: Google Chrome 157 refuses
   `--load-extension` outright ("not allowed in Google Chrome") and its CDP
   `Extensions.loadUnpacked` answers with an id without installing anything, so the popup can
   never be opened there. Playwright's own Chromium build honours the switch, which is what
   makes this a real check: the popup runs as an extension page, with the real chrome.* APIs.

   Setup once:
     npm i playwright && npx playwright install chromium
   Then:
     PW_BASE=/path/to/that/folder node tools/extension-check.mjs --ext extension \
        --url https://example.com/watch?v=1 --code 123456 --out /tmp/shots --mode pair
   Needs a display; on a headless machine wrap it:  xvfb-run -a node tools/extension-check.mjs …

   --mode pair   : pair with the code, read the qualities, download the best offer, screenshot each step
   --mode wrong  : type a wrong code and check it says so
   --mode closed : no app running; check the popup says so
   --mode overlay: the button on the video itself: appears on hover, no probe until the button is
                   pointed at or clicked, the qualities and sizes in the panel, one
                   probe per answer (PROBES is the stub's probe log), corner choice, iframe, a
                   swapped video, the inline-video message, and the remembered off switch
   --mode page   : a web page on another origin tries to queue a download; it must be refused
   Exits non-zero if any step did not do what the popup promises. */
import fs from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";

const args = Object.fromEntries(
  process.argv.slice(2).reduce((acc, a, i, arr) => {
    if (a.startsWith("--")) acc.push([a.slice(2), arr[i + 1]]);
    return acc;
  }, [])
);
const EXT = path.resolve(args.ext || "extension");
const OUT = path.resolve(args.out || "/tmp/shots");
const MODE = args.mode || "pair";
const URL_UNDER_TEST = args.url || "https://example.com/watch?v=1";
const CODE = args.code || "";
const PROBES = process.env.PROBES || "/tmp/bridge-probes.txt";
const TITLE = args.title || "فيديو تجريبي";
const LANG = args.lang || "ar";                  // the browser's own interface language     // what the app should report for --url

// playwright lives wherever it was installed: point PW_BASE at that folder
const load = createRequire(path.join(process.env.PW_BASE || process.cwd(), "noop.js"));
const { chromium } = load("playwright");

fs.mkdirSync(OUT, { recursive: true });

let failures = 0;
const ok = (what, cond, extra) => {
  console.log(`${cond ? "PASS" : "FAIL"}  ${what}${extra ? "  (" + extra + ")" : ""}`);
  if (!cond) failures += 1;
};

const ctx = await chromium.launchPersistentContext("", {
  headless: false,          // extensions need a real browser; run under Xvfb when headless
  viewport: { width: 360, height: 620 },
  // The popup speaks the browser's language until it knows the app's: run the browser in
  // Arabic (VidGrab's own language) unless --lang says otherwise. On Linux Chromium reads its
  // interface language from LANGUAGE, elsewhere from --lang.
  locale: LANG === "ar" ? "ar-EG" : LANG,
  env: { ...process.env, LANGUAGE: LANG, LANG: LANG === "ar" ? "ar_EG.UTF-8" : "en_US.UTF-8" },
  args: [`--disable-extensions-except=${EXT}`, `--load-extension=${EXT}`, "--no-sandbox", `--lang=${LANG}`],
});

try {
  let sw = ctx.serviceWorkers()[0];
  if (!sw) sw = await ctx.waitForEvent("serviceworker", { timeout: 20000 }).catch(() => null);
  if (!sw) { ok("the extension loads in Chromium", false, "no service worker"); throw new Error("extension did not load"); }
  const id = new URL(sw.url()).host;
  ok("the extension loads in Chromium", true, id);

  const page = await ctx.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  await page.setViewportSize({ width: 360, height: 620 });
  const shot = async (name) => {
    await page.waitForTimeout(400);                 // let a CSS transition settle
    const file = path.join(OUT, name);
    await page.screenshot({ path: file });
    console.log("shot:", file);
  };
  const text = () => page.evaluate(() => document.body.innerText);
  const pairNow = async () => {
    if (!CODE) return "no code";
    const popup = await ctx.newPage();
    await popup.goto(`chrome-extension://${id}/popup.html`);
    const paired = await popup.evaluate(async (code) => {
      const B = globalThis.VidGrabBridge;
      const found = await B.discover();
      if (!found) return "app_closed";
      const r = await B.request(found.port, "/v1/pair", { method: "POST", body: { code, label: "harness" } });
      if (r && r.status === 200 && r.data && r.data.token) {
        await B.remember({ port: found.port, token: r.data.token });
        return "paired";
      }
      return (r && r.data && r.data.error) || "failed";
    }, CODE);
    await popup.close();
    return paired;
  };
    const pills = () => page.locator("#vidgrab-overlay-host .pill");
    const panel = () => page.locator('#vidgrab-overlay-host .panel[data-open="1"]').first();
    const visiblePill = async () => {
      const n = await pills().count();
      for (let i = 0; i < n; i += 1) if (await pills().nth(i).isVisible()) return i;
      return -1;
    };
    const clickPillOver = async (sel) => {
      for (let i = 0; i < 4; i += 1) {
        await page.hover(sel);
        await page.waitForTimeout(500);
        const idx = await visiblePill();
        if (idx >= 0) { await pills().nth(idx).click(); return idx; }
        await page.mouse.move(3, 3);
        await page.waitForTimeout(300);
      }
      return -1;
    };

  await page.goto(`chrome-extension://${id}/popup.html#url=${encodeURIComponent(URL_UNDER_TEST)}`);
  await page.waitForTimeout(1200);

  if (MODE === "overlay") {
    // A page that looks like a site: a real mp4 player with its own controls (a button at the
    // video's top-left, three along the bottom), an inline data: video, and an iframe with a
    // video of its own. Served here so the run is the same every time.
    const http = await import("node:http");
    const server = http.createServer((rq, rs) => {
      const name = rq.url === "/frame.html" ? "tools/overlay-frame.html"
        : rq.url === "/inline.html" ? "tools/overlay-inline.html"
        : rq.url === "/unreadable.html" ? "tools/overlay-unreadable.html"
        : "tools/overlay-page.html";
      try {
        const body = fs.readFileSync(path.resolve(name));
        rs.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
        rs.end(body);
      } catch (e) {
        rs.writeHead(500); rs.end("fixture missing");
      }
    });
    await new Promise((r) => server.listen(8099, "127.0.0.1", r));
    const probeLog = () => (fs.existsSync(PROBES) ? fs.readFileSync(PROBES, "utf8").split("\n").filter(Boolean) : []);
    const QUEUE = process.env.QUEUE || "/tmp/bridge-queued.jsonl";
    const queued = () => (fs.existsSync(QUEUE) ? fs.readFileSync(QUEUE, "utf8").split("\n").filter(Boolean) : []);
    const ready = () => page.waitForFunction(() => {
      const v = document.getElementById("real");
      return v && v.readyState >= 1;
    }, null, { timeout: 40000 });

    try {
      // Pair first, through the shipped client (the popup's own screen would probe a tab).
      ok("the harness paired the browser", (await pairNow()) === "paired", "pairing");
      fs.writeFileSync(PROBES, "");          // only the overlay's own probes count from here
      await page.goto("http://127.0.0.1:8099/", { waitUntil: "load" });
      await ready();
      await page.waitForTimeout(800);

      ok("no button until the pointer is over a video", (await visiblePill()) === -1);
      ok("nothing is probed before a click", probeLog().length === 0, `${probeLog().length} probes`);

      await page.hover("#real");
      await page.waitForTimeout(600);
      ok("the button appears over the video", (await visiblePill()) >= 0);
      await shot("overlay-pill.png");

      const box = await pills().nth(await visiblePill()).boundingBox();
      const vbox = await page.locator("#real").boundingBox();
      ok("it does not sit on the player's own button",
         !!box && !!vbox && box.x > vbox.x + 60,
         `pill x=${box ? Math.round(box.x) : "none"} video left=${vbox ? Math.round(vbox.x) : "?"}`);
      const underTL = await page.evaluate(() => {
        const v = document.getElementById("real").getBoundingClientRect();
        const el = document.elementFromPoint(v.left + 12, v.top + 12);
        return el ? `${el.tagName}${el.id ? "#" + el.id : ""}` : "nothing";
      });
      ok("the corner it skipped is the site's own button", /BUTTON/.test(underTL), underTL);

      await clickPillOver("#real");
      await page.waitForTimeout(400);
      ok("the panel opens", await panel().isVisible());
      await page.waitForFunction(() => {
        const host = document.getElementById("vidgrab-overlay-host");
        const p = host && host.shadowRoot && host.shadowRoot.querySelector('.panel[data-open="1"]');
        return p && !p.querySelector(".spin");
      }, null, { timeout: 60000 });
      const text1 = await panel().innerText();
      ok("the app's answer is shown", /فيديو تجريبي/.test(text1), text1.split("\n").slice(0, 2).join(" / "));
      ok("the qualities are there without the popup", /1080p/.test(text1) && /720p/.test(text1) && /480p/.test(text1),
         text1.split("\n").slice(-6).join(" | "));
      ok("each quality shows its size", (text1.match(/\d+(\.\d+)?\s*(MB|ميجا)/g) || []).length >= 3, (text1.match(/\d+(\.\d+)?\s*(MB|ميجا)/g) || []).join(" "));
      ok("the facts line shows the best quality and the codec", /لحد 1080p|Full HD/.test(text1), text1.split("\n").slice(0, 4).join(" / "));
      const pillQ = await pills().nth(Math.max(0, await visiblePill())).locator(".q").textContent().catch(() => "");
      ok("the button itself now says the best quality", /1080p/.test(pillQ || ""), pillQ || "empty");
      ok("exactly one probe answered it", probeLog().length === 1, probeLog().join(" "));
      await shot("overlay-panel.png");

      // the audio side lists the bitrates with sizes, then back to video and pick 720p
      await panel().locator(".vgp-seg button").nth(1).click();
      const audioRows = await panel().locator(".vgp-row").allInnerTexts();
      ok("the audio side lists the bitrates", audioRows.some((t) => t.includes("320")), audioRows.join(" | "));
      await panel().locator(".vgp-seg button").nth(0).click();
      await panel().locator('.vgp-row[data-value="720"]').click();
      const goText = await panel().locator("button.vgp-go").innerText();
      ok("the download button repeats the choice and its size", /720p/.test(goText) && /MB|ميجا/.test(goText), goText.replace(/\n/g, " "));
      await shot("overlay-choice.png");
      await panel().locator("button.vgp-go").first().click();
      await page.waitForFunction(() => {
        const host = document.getElementById("vidgrab-overlay-host");
        const p = host && host.shadowRoot && host.shadowRoot.querySelector('.panel[data-open="1"]');
        return p && p.innerText.includes("اتضاف للتحميل");
      }, null, { timeout: 20000 });
      const last = queued().slice(-1)[0] || "";
      ok("the download was queued in the app with the chosen quality", /"quality":\s*"720"/.test(last) && /"mode":\s*"video"/.test(last), last);

      // a second look at the same video must not probe again
      const before = probeLog().length;
      await clickPillOver("#real");
      await page.waitForTimeout(2500);
      ok("a second click reuses the remembered answer", probeLog().length === before, `${probeLog().length} vs ${before}`);

      // ---- the same panel in English, chosen from the popup ----
      const panelAr = await panel().boundingBox();
      const popup2 = await ctx.newPage();
      await popup2.goto(`chrome-extension://${id}/popup.html`);
      await popup2.waitForTimeout(600);
      const popupAr = await popup2.evaluate(() => ({
        dir: document.documentElement.dir,
        label: (document.getElementById("lang-label") || {}).textContent || "",
        chosen: (document.getElementById("lang") || {}).value,
      }));
      await popup2.evaluate(() => chrome.storage.sync.set({ language: "en" }));
      await popup2.reload();
      await popup2.waitForTimeout(800);
      const popupEn = await popup2.evaluate(() => ({
        dir: document.documentElement.dir,
        label: (document.getElementById("lang-label") || {}).textContent || "",
        chosen: (document.getElementById("lang") || {}).value,
        body: Math.round(document.body.getBoundingClientRect().width),
      }));
      await popup2.close();
      await page.waitForTimeout(1000);
      const textEn = await panel().innerText();
      const panelEn = await panel().boundingBox();
      const dirEn = await panel().evaluate((el) => getComputedStyle(el).direction);
      ok("the popup offers automatic, and automatic means the app's Arabic",
         popupAr.chosen === "auto" && popupAr.dir === "rtl", JSON.stringify(popupAr));
      ok("choosing English turns the popup round and remembers it",
         popupEn.dir === "ltr" && popupEn.chosen === "en" && !/[\u0600-\u06FF]/.test(popupEn.label),
         JSON.stringify(popupEn));
      ok("the panel on the page follows the popup, not the page",
         /Download/.test(textEn) && !/تنزيل/.test(textEn), textEn.split("\n").slice(-3).join(" | "));
      ok("and it turns left-to-right", dirEn === "ltr", String(dirEn));
      ok("the panel keeps its width in English",
         !!panelAr && !!panelEn && Math.abs(panelAr.width - panelEn.width) <= 2,
         `${panelAr && Math.round(panelAr.width)} -> ${panelEn && Math.round(panelEn.width)} wide, ` +
         `${panelAr && Math.round(panelAr.height)} -> ${panelEn && Math.round(panelEn.height)} tall`);
      await shot("overlay-english.png");

      // and back to automatic: the panel returns to the app's language without a reload
      const popup3 = await ctx.newPage();
      await popup3.goto(`chrome-extension://${id}/popup.html`);
      await popup3.evaluate(() => chrome.storage.sync.set({ language: "auto" }));
      await popup3.close();
      await page.waitForTimeout(1000);
      const textBack = await panel().innerText();
      const dirBack = await panel().evaluate((el) => getComputedStyle(el).direction);
      ok("automatic puts the panel back in the app's language, and back to right-to-left",
         /تنزيل/.test(textBack) && !/Download/.test(textBack) && dirBack === "rtl",
         `${dirBack} ${textBack.split("\n").slice(-3).join(" | ")}`);

      // a second video on the page gets its own button
      await page.hover("#inline");
      await page.waitForTimeout(700);
      ok("a second video gets its own button", (await visiblePill()) >= 0);

      // fullscreen: the button has to survive it
      await page.click("#fs");
      await page.waitForTimeout(900);
      const fsState = await page.evaluate(() => {
        const full = document.fullscreenElement;
        const host = document.getElementById("vidgrab-overlay-host");
        const inFull = !!(full && host && full.contains(host));
        const v = document.getElementById("real").getBoundingClientRect();
        const pill = host && host.shadowRoot && host.shadowRoot.querySelector('.pill[data-on="1"]');
        const r = pill && pill.getBoundingClientRect();
        return {
          fullscreen: !!full,
          inFull,
          inside: !!(r && r.left >= 0 && r.top >= 0 && r.right <= window.innerWidth + 1 && r.bottom <= window.innerHeight + 1),
          video: v ? Math.round(v.width) : 0,
        };
      });
      ok("it keeps working in fullscreen",
         fsState.fullscreen && fsState.inFull && fsState.inside, JSON.stringify(fsState));
      await page.evaluate(() => document.fullscreenElement && document.exitFullscreen());
      await page.waitForTimeout(600);

      // an iframe gets the button too
      const frame = page.frameLocator("#frame");
      await frame.locator("#inner").hover();
      await page.waitForTimeout(900);
      ok("the button also appears on a video inside an iframe",
         await frame.locator("#vidgrab-overlay-host .pill").first().isVisible());

      // the page replaces its video without reloading
      await page.click("#swap");
      await ready();
      await page.waitForTimeout(900);
      await page.hover("#real");
      await page.waitForTimeout(700);
      const followed = await visiblePill();
      ok("it follows a video the page replaced", followed >= 0, `pill index ${followed}`);

      // the site's own clicks still arrive (a fresh page: no panel of ours over the video)
      await page.reload({ waitUntil: "load" });
      await ready();
      await page.waitForTimeout(600);
      const clicksBefore = Number(await page.textContent("#clicks"));
      await page.click("#real", { position: { x: 150, y: 30 } });
      await page.waitForTimeout(300);
      const clicksAfter = Number(await page.textContent("#clicks"));
      ok("the site still receives its own clicks", clicksAfter > clicksBefore, `${clicksBefore} -> ${clicksAfter}`);

      // a video the app cannot read at all: it has to say so, in Arabic, on the video
      const failedBefore = probeLog().length;
      await page.goto("http://127.0.0.1:8099/inline.html", { waitUntil: "load" });
      await page.waitForTimeout(1200);
      await clickPillOver("#real");
      await page.waitForFunction(() => {
        const host = document.getElementById("vidgrab-overlay-host");
        const p = host && host.shadowRoot && host.shadowRoot.querySelector('.panel[data-open="1"]');
        return p && !p.querySelector(".spin");
      }, null, { timeout: 60000 });
      const text2 = await panel().innerText();
      ok("a video that lives inside the page is reported as not downloadable",
         text2.includes("مش قادر أنزّل الفيديو ده"), text2.split("\n")[0]);
      await shot("overlay-inline.png");

      await page.goto("http://127.0.0.1:8099/unreadable.html", { waitUntil: "load" });
      await page.waitForTimeout(1200);
      const unreadBefore = probeLog().length;
      await clickPillOver("#real");
      await page.waitForFunction(() => {
        const host = document.getElementById("vidgrab-overlay-host");
        const p = host && host.shadowRoot && host.shadowRoot.querySelector('.panel[data-open="1"]');
        return p && !p.querySelector(".spin");
      }, null, { timeout: 60000 });
      const text3 = await panel().innerText();
      ok("a video the app cannot read says so on the video",
         text3.includes("مش قادر أقرا الفيديو ده"), text3.split("\n")[0]);
      ok("and it asked once, not in a loop", probeLog().length === unreadBefore + 1,
         `${probeLog().length - unreadBefore} probe(s)`);
      await shot("overlay-cannot.png");

      // the off switch, and that it is remembered
      await page.goto("http://127.0.0.1:8099/", { waitUntil: "load" });
      await ready();
      await page.waitForTimeout(800);
      await clickPillOver("#real");
      await page.waitForTimeout(600);
      await panel().locator("button.off").first().click();
      await page.waitForTimeout(800);
      ok("turning it off removes the button",
         (await page.locator("#vidgrab-overlay-host").count()) === 0 ||
         !(await pills().first().isVisible().catch(() => false)));
      await page.reload({ waitUntil: "load" });
      await ready();
      await page.hover("#real");
      await page.waitForTimeout(700);
      const stillOff = await page.locator("#vidgrab-overlay-host").count();
      ok("and it stays off after a reload", stillOff === 0, `${stillOff} host(s)`);

      const popup = await ctx.newPage();
      await popup.goto(`chrome-extension://${id}/popup.html`);
      await popup.evaluate(() => chrome.storage.sync.set({ overlay: true, language: "auto" }));
      await popup.close();
      await page.reload({ waitUntil: "load" });
      await ready();
      await page.mouse.move(3, 3);                 // the pointer has to arrive, as a hand's does
      await page.waitForTimeout(300);
      await page.hover("#real");
      await page.waitForTimeout(900);
      ok("turning it back on from the icon brings it back", (await visiblePill()) >= 0);
    } finally {
      server.close();
    }
  } else if (MODE === "live") {
    // A real site and the real app: the button on a video somebody is actually watching.
    ok("the harness paired the browser", (await pairNow()) === "paired", "pairing");
    await page.setViewportSize({ width: 1100, height: 820 });
    await page.goto(URL_UNDER_TEST, { waitUntil: "domcontentloaded" });
    await page.waitForTimeout(5000);
    const big = await page.evaluate(() => {
      const vs = [...document.querySelectorAll("video")];
      let best = -1, area = 0;
      vs.forEach((v, i) => {
        const r = v.getBoundingClientRect();
        if (r.width * r.height > area) { area = r.width * r.height; best = i; }
      });
      return { best, count: vs.length, area: Math.round(area) };
    });
    ok("the page has a video", big.best >= 0, JSON.stringify(big));
    if (big.best >= 0) {
      const vh = page.locator("video").nth(big.best);
      await vh.scrollIntoViewIfNeeded();
      await page.waitForTimeout(1200);
      const bb = await vh.boundingBox();
      await page.mouse.move(bb.x + bb.width / 2, bb.y + bb.height / 2);
      await page.waitForTimeout(1200);
      const idx = await visiblePill();
      ok("the button appears on the site's own video", idx >= 0, `pill index ${idx}`);
      await shot("live-pill.png");
      if (idx >= 0) {
        await pills().nth(idx).click();
        await page.waitForFunction(() => {
          const host = document.getElementById("vidgrab-overlay-host");
          const p = host && host.shadowRoot && host.shadowRoot.querySelector('.panel[data-open="1"]');
          return p && !p.querySelector(".spin");
        }, null, { timeout: 120000 });
        const t = await panel().innerText();
        console.log("PANEL: " + t.replace(/\n+/g, " | "));
        ok("the app's own answer is in the panel", /\d{3,4}p|MP3|أفضل جودة|Best quality/.test(t), t.split("\n").slice(0, 3).join(" / "));
        await shot("live-panel.png");
      }
    }
  } else if (MODE === "page") {
    // A page on a real http origin (not the extension) tries to reach the bridge: with a token
    // header (needs a preflight we refuse) and as a plain form post (no preflight at all).
    const http = await import("node:http");
    const server = http.createServer((rq, rs) => {
      rs.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
      rs.end("<!doctype html><meta charset=utf-8><title>page</title><body>a page on another origin</body>");
    });
    await new Promise((r) => server.listen(8099, "127.0.0.1", r));
    try {
      await page.goto("http://127.0.0.1:8099/", { waitUntil: "domcontentloaded" });
      const withHeader = await page.evaluate(async () => {
        try {
          const res = await fetch("http://127.0.0.1:8731/v1/download", {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-VidGrab-Token": "guessed" },
            body: JSON.stringify({ url: "https://example.com/x", mode: "video", quality: "best" }),
          });
          return { reached: true, status: res.status };
        } catch (e) { return { reached: false, error: String(e).slice(0, 120) }; }
      });
      ok("a page cannot read the bridge even with a header", !withHeader.reached || withHeader.status >= 400,
         JSON.stringify(withHeader));
      await Promise.all([
        page.waitForNavigation({ waitUntil: "domcontentloaded", timeout: 10000 }).catch(() => null),
        page.evaluate(() => {
          const f = document.createElement("form");
          f.method = "POST";
          f.action = "http://127.0.0.1:8731/v1/download";
          f.enctype = "text/plain";
          document.body.appendChild(f);
          f.submit();                     // a simple request: no preflight, but the origin is refused
        }),
      ]);
      await page.waitForTimeout(600);
      const refused = await text();
      ok("a plain form post is refused by the app", refused.includes("forbidden_origin"), refused.slice(0, 90));
    } finally {
      server.close();
    }
  } else if (MODE === "closed") {
    await page.waitForFunction(() => document.body.innerText.includes("VidGrab مقفول"), null, { timeout: 20000 });
    ok("the popup says VidGrab is closed", (await text()).includes("VidGrab مقفول"));
    await shot("popup-closed.png");
  } else if (MODE === "wrong") {
    await page.waitForSelector("input", { timeout: 20000 });
    await page.fill("input", CODE === "000000" ? "111111" : "000000");
    await page.click("button.primary");
    await page.waitForFunction(() => /غلط|محاولات/.test(document.body.innerText), null, { timeout: 20000 });
    ok("a wrong code is refused in Arabic", /غلط|محاولات/.test(await text()));
    await shot("popup-wrong-code.png");
  } else {
    await page.waitForSelector("input", { timeout: 20000 });
    ok("the pairing screen asks for the code", (await text()).includes("اربط المتصفح"));
    await shot("popup-pair.png");

    await page.fill("input", CODE);
    await page.click("button.primary");
    await page.waitForFunction(() => /تنزيل|مش لاقي|مفيش/.test(document.body.innerText), null, { timeout: 30000 });
    const body = await text();
    ok("the code paired the browser", body.includes("تنزيل"), body.split("\n").slice(0, 3).join(" / "));
    ok("the title the app reported is shown", body.includes(TITLE), TITLE);
    const choices = await page.evaluate(() => Array.from(document.querySelectorAll(".vgp-row")).map((o) => ({ v: o.dataset.value, t: o.innerText.replace(/\n/g, " ") })));
    ok("the qualities the app reported are offered", choices.length >= 2, choices.map((c) => c.t).join(" | "));
    await shot("popup-result.png");

    const pick = choices.find((c) => c.v === "720") || choices[choices.length - 1];
    await page.locator(`.vgp-row[data-value="${pick.v}"]`).click();
    console.log("chosen quality:", pick.t);
    await page.locator("button.vgp-go").first().click();
    await page.waitForFunction(() => document.body.innerText.includes("اتضاف للتحميل"), null, { timeout: 20000 });
    ok("the popup confirms the download was queued", (await text()).includes("اتضاف للتحميل"));
    await shot("popup-done.png");

    // a fresh popup: the pairing is kept, and the audio tab offers the bitrates
    await page.reload();
    await page.waitForFunction(() => document.body.innerText.includes("تنزيل"), null, { timeout: 30000 });
    ok("the pairing survives a reload", true);
    await page.locator(".vgp-seg button").nth(1).click();
    const audio = await page.evaluate(() => {
      const rows = Array.from(document.querySelectorAll(".vgp-row"));
      const on = rows.find((r) => r.getAttribute("aria-checked") === "true");
      return { value: on ? on.dataset.value : "", labels: rows.map((o) => o.innerText.replace(/\n/g, " ")) };
    });
    ok("the audio tab lists the bitrates", audio.labels.some((l) => l.includes("320 kbps")), audio.labels.join(" | "));
    ok("the highest bitrate is chosen by default", audio.value === "320", audio.value);
    await shot("popup-audio.png");
  }

  // The popup probes ten ports on purpose, so a closed port is normal: only a real script error
  // (or a console error that is not that probing) counts as a failure.
  const noise = /Failed to load resource|ERR_CONNECTION_REFUSED|status of 401|blocked by CORS policy|Failed to fetch/;
  const real = errors.filter((e) => !noise.test(e));
  ok("no JavaScript errors in the popup", real.length === 0, real.slice(0, 2).join(" | "));
} finally {
  await ctx.close();
}

console.log(failures ? `${failures} check(s) failed` : "all checks passed");
process.exit(failures ? 1 : 0);
