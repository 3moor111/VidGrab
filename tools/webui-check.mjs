/* Drives VidGrab's web window in Chromium against the real Python Api (tools/webui-bridge.py).
 *
 *   python tools/webui-bridge.py --port 8765 &          # English, first run
 *   PW_BASE=/path/with/playwright node tools/webui-check.mjs --port 8765 --out shots/en
 *   python tools/webui-bridge.py --port 8766 --lang ar --welcomed &
 *   PW_BASE=... node tools/webui-check.mjs --port 8766 --lang ar --out shots/ar
 *
 * Prints PASS/FAIL lines and exits non-zero on any FAIL. Besides the flows it checks the two
 * things the rebuild is for: every transition that runs moves only transform/opacity/colour
 * (nothing that makes the page lay itself out again), and frames keep coming while views move.
 * CHROME=/path/to/chrome uses that browser instead of Playwright's own.
 */
import fs from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";

const args = Object.fromEntries(process.argv.slice(2).reduce((acc, a, i, arr) => {
  if (a.startsWith("--")) acc.push([a.slice(2), arr[i + 1] && !arr[i + 1].startsWith("--") ? arr[i + 1] : "1"]);
  return acc;
}, []));
const PORT = args.port || "8765";
const LANG = args.lang || "en";
const OUT = path.resolve(args.out || "/tmp/webui-shots");
const BASE = `http://127.0.0.1:${PORT}`;
const load = createRequire(path.join(process.env.PW_BASE || process.cwd(), "noop.js"));
const { chromium } = load("playwright");
fs.mkdirSync(OUT, { recursive: true });

let failures = 0;
const ok = (what, cond, extra) => {
  console.log(`${cond ? "PASS" : "FAIL"}  ${what}${extra ? "  (" + extra + ")" : ""}`);
  if (!cond) failures += 1;
};
const info = (what) => console.log(`INFO  ${what}`);
const sleep = ms => new Promise(r => setTimeout(r, ms));

const launch = { args: ["--no-sandbox"] };
if (process.env.CHROME) launch.executablePath = process.env.CHROME;
if (process.env.CHROME_ARGS) launch.args.push(...process.env.CHROME_ARGS.split(" ").filter(Boolean));
const browser = await chromium.launch(launch);
const ctx = await browser.newContext({ bypassCSP: true, viewport: { width: 1080, height: 700 }, deviceScaleFactor: 1 });

// the page calls window.pywebview.api.<name>(...) and gets VG.recv(batch) calls: the same
// contract pywebview gives it, carried over HTTP to the bridge
await ctx.addInitScript(() => {
  const call = (name, a) => fetch("/api/" + name, { method: "POST", body: JSON.stringify(a) })
    .then(r => r.json()).then(x => ("error" in x ? Promise.reject(new Error(x.error)) : x.result));
  window.pywebview = { api: new Proxy({}, { get: (_, name) => (typeof name === "string" ? (...a) => call(name, a) : undefined) }) };
  (async () => {
    for (;;) {
      try {
        const batch = await fetch("/events").then(r => r.json());
        if (batch.length && window.VG) window.VG.recv(batch);
      } catch (e) { await new Promise(r => setTimeout(r, 250)); }
    }
  })();
  // every frame's time, for the smoothness numbers
  window.__frames = [];
  const tick = t => { window.__frames.push(t); requestAnimationFrame(tick); };
  requestAnimationFrame(tick);
});

const page = await ctx.newPage();
const errors = [];
page.on("console", m => { if (m.type() === "error") errors.push("console: " + m.text()); });
page.on("pageerror", e => errors.push("page: " + (e.stack || e.message)));

const shot = name => page.screenshot({ path: path.join(OUT, name + ".png") });
const cls = (sel, c) => page.$eval(sel, (e, c) => e.classList.contains(c), c).catch(() => false);
async function until(fn, ms = 8000, step = 50) {
  const end = Date.now() + ms;
  for (;;) {
    let v; try { v = await fn(); } catch (e) { v = false; }
    if (v) return v;
    if (Date.now() > end) return false;
    await sleep(step);
  }
}

// What moves while a view changes: each running animation's properties, and the frame gaps.
async function motion(action, settle = 700) {
  await page.evaluate(() => { window.__frames.length = 0; window.__props = new Set(); window.__watch = true;
    (function look() {
      if (!window.__watch) return;
      for (const a of document.getAnimations()) {
        if (a.transitionProperty) window.__props.add(a.transitionProperty);
        else if (a.effect && a.effect.getKeyframes) for (const k of a.effect.getKeyframes())
          for (const p of Object.keys(k)) if (!["offset", "easing", "composite", "computedOffset"].includes(p)) window.__props.add(p);
      }
      requestAnimationFrame(look);
    })();
  });
  await action();
  await sleep(settle);
  return page.evaluate(() => {
    window.__watch = false;
    const f = window.__frames, gaps = [];
    for (let i = 1; i < f.length; i++) gaps.push(f[i] - f[i - 1]);
    return { props: [...window.__props], frames: f.length, worst: Math.max(0, ...gaps), long: gaps.filter(g => g > 34).length };
  });
}
const LAYOUT = /^(width|height|top|left|right|bottom|margin|padding|inset|grid|flex|font-size|line-height|max-|min-)/;
function checkMotion(label, m) {
  const bad = m.props.filter(p => LAYOUT.test(p.replace(/[A-Z]/g, c => "-" + c.toLowerCase())));
  ok(`${label}: only transform/opacity/colour move`, bad.length === 0, bad.length ? "also " + bad.join(", ") : m.props.join(", ") || "nothing ran");
  info(`${label}: ${m.frames} frames, worst gap ${m.worst.toFixed(1)} ms, ${m.long} gaps over 34 ms`);
  ok(`${label}: no frame stuck for 250 ms`, m.worst < 250, m.worst.toFixed(0) + " ms");
}

try {
  await page.goto(`${BASE}/vidgrab/webui/index.html`);
  ok("the window boots", await until(() => cls("body", "ready"), 10000));
  const dir = await page.evaluate(() => document.documentElement.dir);
  ok(`the page reads ${LANG === "ar" ? "right to left" : "left to right"}`, dir === (LANG === "ar" ? "rtl" : "ltr"), dir);
  const tab = await page.textContent('.tab[data-view="download"]');
  ok("tabs are in the window's language", LANG === "ar" ? !/Download/.test(tab) : tab.trim() === "Download", tab);

  // first run: folder, three tips; then the extension guide
  if (await until(() => cls("#welcome", "on"), 2500)) {
    await sleep(400); await shot("01-welcome");
    ok("the welcome asks for a folder", /folder|مجلد/i.test(await page.textContent("#welcome")));
    for (let i = 0; i < 4; i++) {
      await page.click("#welcome .btn.primary"); await sleep(250);
      if (!(await cls("#welcome", "on"))) break;
      if (i === 1) await shot("02-welcome-tip");
    }
    ok("the welcome closes after its last tip", !(await cls("#welcome", "on")));
  } else info("no welcome (already welcomed)");
  // after an update (a welcomed run): the What's new cards come first, then the guide
  if (await until(() => cls("#whatsnew", "on"), 1500)) {
    await sleep(700); await shot("02b-whats-new");
    const cards = await page.$$eval("#whatsnew .wn-card", cs => cs.map(c => {
      const r = c.getBoundingClientRect(); return [getComputedStyle(c).opacity, r.height, c.querySelector("svg") ? 1 : 0];
    }));
    ok("What's new shows its cards, each with a picture", cards.length >= 6 && cards.every(([o, h, s]) => s && h > 120), JSON.stringify(cards.slice(0, 2)));
    await page.click("#whatsnew .sh-foot .btn.primary"); await sleep(400);
    ok("What's new closes", !(await cls("#whatsnew", "on")));
    ok("What's new isn't shown again", await page.evaluate(() => fetch("/api/boot", { method: "POST", body: "[]" }).then(r => r.json()).then(x => !!x.result.settings.whats_new_seen)));
  } else info("no What's new (fresh install)");
  if (await until(() => cls("#guide", "on"), 2000)) {
    await sleep(400); await shot("03-guide");
    ok("the extension guide shows steps", (await page.$$("#guide .gstep")).length >= 3);
    await page.click("#guide .sh-foot .btn.primary"); await sleep(400);
    ok("the guide closes", !(await cls("#guide", "on")));
  }
  await sleep(300);
  await shot("04-download-empty");

  // the tab underline sits under the active tab
  const under = await page.evaluate(() => {
    const t = document.querySelector(".tab.on").getBoundingClientRect(), l = document.querySelector("#tabline").getBoundingClientRect();
    return Math.abs((t.left + t.right) / 2 - (l.left + l.right) / 2);
  });
  ok("the tab line is centred under the open tab", under < 3, under.toFixed(1) + " px off");

  // a link: preview, name, real qualities
  await page.fill("#link", "https://example.com/watch?v=1");
  await page.locator("#link").blur();
  ok("pasting a link shows its preview", await until(async () => /Sample video/.test(await page.textContent("#stubtitle")), 8000));
  await sleep(500); await shot("05-preview");
  const name = await page.$eval("#fname", e => [e.value, e.selectionStart]);
  ok("the name box is filled with the title", /Sample video/.test(name[0]), name[0]);
  ok("the name box's cursor is at the start", name[1] === 0, String(name[1]));
  ok("Quality shows the link's real sizes", /1080p/.test(await page.textContent("#quality .val")), await page.textContent("#quality .val"));
  await page.click("#quality"); await sleep(250);
  ok("the quality menu opens with every size", (await page.$$("#menu.on button")).length === 3);
  await shot("06-quality-menu");
  await page.keyboard.press("Escape"); await sleep(200);
  ok("Escape closes the menu", !(await cls("#menu", "on")));
  const fm = await motion(() => page.click('#format button[data-v="audio"]'), 400);
  ok("MP3 switches Quality to bitrates", /kbps/.test(await page.textContent("#quality .val")));
  checkMotion("format switch", fm);
  await page.click('#format button[data-v="video"]'); await sleep(300);

  // download: a row on the board
  const dm = await motion(() => page.click("#download"), 900);
  ok("Download puts a row on the board", await until(() => page.$("#rows .row"), 4000));
  checkMotion("new row", dm);
  await shot("07-board-row");
  ok("the preview stays after Download", await cls("#stubwrap", "on"));
  const finalWord = await until(async () => {
    const s = (await page.textContent("#rows .row .st")).trim();
    return /READY|FAILED|جاهز|تعذّر/.test(s) ? s : false;
  }, 45000, 250);
  ok("the row reaches a final state", !!finalWord, finalWord || await page.textContent("#rows .row .st"));
  await sleep(400); await shot("08-board-final");
  const acts = await page.$$eval("#rows .row .acts button", b => b.map(x => x.textContent));
  ok("the finished row offers its actions", acts.length >= 1, acts.join(" / "));

  // library slides over the download page and back
  const lm = await motion(() => page.click("#openlib"), 600);
  ok("the library opens", await cls("#v-download", "libopen"));
  checkMotion("library open", lm);
  await shot("09-library");
  const lm2 = await motion(() => page.keyboard.press("Escape"), 600);
  ok("Escape closes the library", !(await cls("#v-download", "libopen")));
  checkMotion("library close", lm2);

  // tabs
  for (const v of ["lab", "settings", "download"]) {
    const m = await motion(() => page.click(`.tab[data-view="${v}"]`), 600);
    ok(`the ${v} tab opens`, await page.$eval(`#v-${v}`, e => e.classList.contains("on")));
    checkMotion(`switch to ${v}`, m);
    if (v !== "download") await shot(`10-${v}`);
  }

  // No flash between tabs: halfway through the change the view going out is still fully drawn
  // under the one coming in, so the window's background never shows through.
  {
    await page.click('.tab[data-view="lab"]'); await sleep(90);
    const mid = await page.$$eval(".view", vs => vs.map(v => [v.dataset.view, v.classList.contains("on"), +getComputedStyle(v).opacity, getComputedStyle(v).visibility]));
    const out = mid.find(([n]) => n === "download");
    ok("tab change: the view going out stays fully drawn underneath", out && out[2] === 1 && out[3] === "visible", JSON.stringify(mid));
    await sleep(500);
    const after = await page.$$eval(".view", vs => vs.map(v => [v.dataset.view, getComputedStyle(v).visibility]));
    ok("tab change: only the new view is left showing", after.filter(([, vis]) => vis === "visible").map(([n]) => n).join() === "lab", JSON.stringify(after));
    await page.click('.tab[data-view="download"]'); await sleep(500);
  }

  // Audio Lab tools
  await page.click('.tab[data-view="lab"]'); await sleep(400);
  for (const t of ["Compress", "Convert", "Split"]) {
    await page.click(`.tooltile[data-mode="${t}"]`); await sleep(300);
    ok(`Audio Lab: ${t} shows its options`, await page.$eval(`.toolbody[data-mode="${t}"]`, e => e.classList.contains("on")));
    if (t !== "Split") await shot(`11-lab-${t.toLowerCase()}`);
  }

  // settings: appearance and motion
  await page.click('.tab[data-view="settings"]'); await sleep(400);
  const pick = async (rowText, option) => {
    const row = page.locator(".srow", { hasText: rowText }).first();
    await row.locator("button.select").click(); await sleep(200);
    await page.locator("#menu.on button", { hasText: option }).first().click(); await sleep(300);
  };
  const L = LANG === "ar" ? { app: "المظهر", dark: "داكن", light: "فاتح", anim: "الحركة", off: "إيقاف", auto: "تلقائي" }
    : { app: "Appearance", dark: "Dark", light: "Light", anim: "Animations", off: "Off", auto: "Automatic" };
  await pick(L.app, L.dark);
  ok("Appearance Dark darkens the window", await page.evaluate(() => document.documentElement.classList.contains("dark")));
  await shot("12-settings-dark");
  await page.click('.tab[data-view="download"]'); await sleep(500); await shot("13-download-dark");
  await page.click('.tab[data-view="settings"]'); await sleep(400);
  await pick(L.anim, L.off);
  ok("Animations Off stills the window", await page.evaluate(() => document.documentElement.classList.contains("still")));
  const still = await motion(() => page.click('.tab[data-view="lab"]'), 300);
  ok("with animations off nothing moves", still.props.length === 0, still.props.join(", "));
  await page.click('.tab[data-view="settings"]'); await sleep(300);
  await pick(L.anim, L.auto);
  await pick(L.app, L.light);
  ok("Appearance Light brings it back", !(await page.evaluate(() => document.documentElement.classList.contains("dark"))));

  // pairing dialog
  await page.locator(".srow button", { hasText: LANG === "ar" ? /إقران|ربط/ : "Pair…" }).first().click().catch(() => {});
  if (await until(() => cls("#dialog", "on"), 1500)) {
    await sleep(300); await shot("14-pair");
    ok("the pair dialog shows a code", !!(await page.$("#dialog .code")));
    await page.keyboard.press("Escape"); await sleep(300);
    ok("Escape closes the dialog", !(await cls("#dialog", "on")));
  } else ok("the pair dialog opens", false);

  // the update card, from the event Python sends
  const um = await motion(() => page.evaluate(() => VG.recv([["update", { state: "found", version: "9.9.9", notes: ["A faster window"], show: true }]])), 600);
  ok("an update shows its card", await cls("#updatecard", "on"));
  checkMotion("update card", um);
  await shot("15-update");
  await page.locator("#updatecard .btn", { hasText: LANG === "ar" ? /لاحق/ : "Later" }).click();
  await sleep(400);
  ok("Later hides the card", !(await cls("#updatecard", "on")));

  // smallest window: nothing spills sideways
  await page.setViewportSize({ width: 900, height: 600 });
  await page.click('.tab[data-view="download"]'); await sleep(500);
  const spill = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  ok("at the smallest window nothing spills sideways", spill <= 0, spill + " px");
  await shot("16-small");

  const fromPage = await fetch(`${BASE}/errors`).then(r => r.json());
  ok("no script errors", errors.length + fromPage.length === 0, [...errors, ...fromPage].join(" | ").slice(0, 800));
} catch (e) {
  ok("the check ran to the end", false, e.stack || String(e));
  await shot("zz-crash").catch(() => {});
} finally {
  await browser.close();
}
console.log(failures ? `${failures} FAILED` : "ALL PASSED");
process.exit(failures ? 1 : 0);
