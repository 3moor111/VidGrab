/* The VidGrab button on the video itself, the way IDM does it.

   Two rules shape everything here:

   1. This file never talks to the app. It reads the page, draws a small button over the video,
      and when the person reaches for that button (rests the pointer on it, or clicks it) it asks
      the service worker, which owns the conversation with VidGrab and its ten-minute answer
      cache. Hovering the video itself asks nothing: the button appearing costs no network at
      all. Resting on the button is the person's own move toward it, and asking then means the
      panel opens already filled instead of on a spinner.

   2. Nothing is added to the page's own elements. The button lives in a closed shadow root with
      `pointer-events: none` on the host, so the video's own clicks, hover and controls behave
      exactly as they did. The corner is chosen by hit-testing the player's own controls, so the
      button does not land on top of a button. */
(() => {
  "use strict";
  if (window.__vidgrabOverlay) return;
  window.__vidgrabOverlay = true;

  // Every word comes from strings.js, in the language the app (or the override, or the browser)
  // chose. The page's own language is not consulted: a video on an English page opened by an
  // Arabic app still speaks Arabic.
  const S = globalThis.VidGrabStrings;
  const P = globalThis.VidGrabPanel;          // panel.js: the answer, drawn as in the popup
  let LANG = "ar";
  const T = (text, fields) => S.t(LANG, text, fields);

  const MAX_VIDEOS = 8;
  const MIN_W = 140;
  const MIN_H = 80;
  const PILL = 30;                   // the button's height; its width follows its words
  const HIDE_DELAY = 260;
  const DWELL = 350;                 // resting on the button this long asks the app ahead

  const CSS = `
    :host { all: initial; }
    .pill, .panel, .toast {
      font: 13px/1.5 "Segoe UI", Tahoma, system-ui, sans-serif;
      direction: inherit;
      color: #101214;
      -webkit-font-smoothing: antialiased;
    }
    .pill {
      position: fixed; top: 0; left: 0;
      height: ${PILL}px; min-width: ${PILL}px; box-sizing: border-box;
      display: none; align-items: center; justify-content: center; gap: 6px;
      border: 1px solid rgba(255,255,255,.14); border-radius: ${PILL / 2}px;
      background: rgba(16,18,20,.9); box-shadow: 0 2px 10px rgba(0,0,0,.45);
      color: #fff; font-weight: 600; font-size: 12px; white-space: nowrap;
      cursor: pointer; padding: 0 11px 0 9px; pointer-events: auto;
      opacity: .94; transition: opacity .15s, background .15s;
    }
    .pill[data-on="1"] { display: flex; }
    .pill:hover { opacity: 1; background: #101214; }
    .pill svg { width: 16px; height: 16px; display: block; flex: none; color: #F5C400; }
    .pill .q { color: #F5C400; direction: ltr; unicode-bidi: isolate; }
    .pill .q:empty { display: none; }
    .pill:focus-visible { outline: 2px solid #F5C400; outline-offset: 2px; }
    .panel {
      position: fixed; top: 0; left: 0;
      display: none; box-sizing: border-box;
      background: #fff; border: 1px solid #DCDDD9; border-radius: 14px;
      box-shadow: 0 14px 40px rgba(0,0,0,.38);
      padding: 12px; pointer-events: auto;
      overflow-y: auto; overscroll-behavior: contain;
    }
    .panel[data-open="1"] { display: block; }
    .t { font-weight: 600; margin: 0 0 2px; word-break: break-word; }
    .m { color: #5C6166; font-size: 12px; }
    .go {
      width: 100%; margin-top: 9px; border: 0; border-radius: 8px; background: #F5C400;
      color: #101214; font: inherit; font-weight: 700; padding: 9px 0; cursor: pointer;
    }
    .go:hover { background: #FFD633; }
    .go:disabled { opacity: .55; cursor: default; }
    .hint { color: #5C6166; font-size: 12px; margin: 8px 0 0; }
    .err { color: #B3261E; font-size: 12px; margin: 8px 0 0; }
    .off {
      display: block; margin-top: 10px; padding: 0; border: 0; background: none;
      color: #5C6166; font: inherit; font-size: 11px; text-decoration: underline;
      cursor: pointer; text-align: end; width: 100%;
    }
    .spin {
      width: 16px; height: 16px; margin: 4px 0 6px;
      border: 2px solid #DCDDD9; border-top-color: #101214; border-radius: 50%;
      animation: s .8s linear infinite;
    }
    @keyframes s { to { transform: rotate(360deg); } }
    .wait { display: flex; align-items: center; gap: 10px; color: #5C6166; font-size: 12px; }
    .wait .spin { margin: 0; flex: none; }
  ` + P.CSS;

  let enabled = true;
  let started = false;
  let host = null;
  let shadow = null;
  let layer = null;
  let observer = null;
  let pageUrl = null;
  let active = null;                 // the entry whose panel is open
  const entries = new Map();         // video -> entry
  const timers = new WeakMap();      // video -> hide timer
  let raf = 0;

  /* --- the app, through the service worker ------------------------------------------------ */

  /** One question to the service worker. Never throws: after the extension is updated or
      reloaded, a page that kept the old script gets "context invalidated" on every call. */
  function ask(message) {
    return new Promise((resolve) => {
      try {
        chrome.runtime.sendMessage(message, (reply) => {
          if (chrome.runtime.lastError) { resolve({ ok: false, error: "no_worker" }); return; }
          resolve(reply || { ok: false, error: "no_reply" });
        });
      } catch (e) {
        resolve({ ok: false, error: "no_worker" });
      }
    });
  }

  async function topUrl() {
    if (pageUrl) return pageUrl;
    if (window.top === window) { pageUrl = location.href; return pageUrl; }
    const r = await ask({ type: "vg-page-url" });     // a cross-origin frame cannot read it itself
    pageUrl = (r && r.url) || document.referrer || location.href;
    return pageUrl;
  }

  /** Which addresses to ask the app about, most telling first.

      The page comes before the video's own file: a page link gives the title, the thumbnail and
      every quality the site has, a bare .mp4 gives one file with no name. Inside an embedded
      player (an iframe from another site) the frame's own address is that player's page, and
      it is the one the app knows how to read; the top page is a blog that happens to embed it. */
  async function targets(video) {
    const list = [];
    const inFrame = window.top !== window;
    if (inFrame && /^https?:/i.test(location.href)) list.push(location.href);
    const page = await topUrl();
    if (page) list.push(page);
    const src = video.currentSrc || video.src || "";
    if (/^https?:/i.test(src)) list.push(src);
    return [...new Set(list)];
  }

  /** The app's answer for this video: the first address it can read. Shared by the hover that
      asks ahead and by the click, so the two never ask twice (the worker also shares the
      question in flight and remembers the answer). */
  function info(entry, fresh) {
    if (entry.info && !fresh) return entry.info;
    entry.info = (async () => {
      const urls = await targets(entry.video);
      let last = null;
      let feed = null;                         // a page that lists many videos: kept as a fallback
      for (const url of urls) {
        const r = await ask({ type: "vg-probe", url, fresh: !!fresh });
        if (r && r.ok && r.data) {
          if (!r.data.is_playlist) return { ok: true, data: r.data, url };
          feed = feed || { ok: true, data: r.data, url };
          continue;                            // the video's own file may still be readable
        }
        last = r || { ok: false, error: "probe_failed" };
        if (["app_closed", "not_paired", "busy", "no_worker"].includes(last.error)) break;
      }
      return feed || last || { ok: false, error: "probe_failed" };
    })();
    entry.info.then((r) => {
      if (!r.ok) entry.info = null;            // a failure is never kept on the button itself
      label(entry, r.ok ? r.data : null);
    });
    return entry.info;
  }

  /* --- drawing --------------------------------------------------------------------------- */

  function ensureHost() {
    if (host && host.isConnected) return;
    host = document.createElement("div");
    host.id = "vidgrab-overlay-host";
    host.style.cssText = "all:initial;position:fixed;inset:0;pointer-events:none;z-index:2147483000;";
    shadow = host.attachShadow({ mode: "open" });   // open so a test can see it; the host is ours either way
    const style = document.createElement("style");
    style.textContent = CSS;
    layer = document.createElement("div");
    layer.dir = LANG === "ar" ? "rtl" : "ltr";
    shadow.append(style, layer);
    document.documentElement.appendChild(host);
  }

  /** The words on the button: "Download", then the best quality once the app has said it. */
  function label(entry, data) {
    if (!entry.pill) return;
    entry.word.textContent = T("تنزيل");
    entry.q.textContent = data ? P.best(data) : "";
    entry.pill.setAttribute("aria-label", T("تنزيل الفيديو بـ VidGrab"));
    if (entry.pill.dataset.on === "1") place(entry);   // its width changed: keep it in its corner
  }

  function makeEntry(video) {
    const entry = { video, pill: null, panel: null, corner: null, info: null, dwell: 0 };
    const pill = document.createElement("button");
    pill.className = "pill";
    pill.type = "button";
    pill.title = "VidGrab";
    pill.append(P.arrow());                // built node by node: no markup string at all
    entry.word = document.createElement("span");
    entry.q = document.createElement("span");
    entry.q.className = "q";
    pill.append(entry.word, entry.q);
    pill.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      openPanel(entry);
    });
    pill.addEventListener("pointerenter", () => {
      cancelHide(entry);
      clearTimeout(entry.dwell);
      entry.dwell = setTimeout(() => info(entry), DWELL);
    });
    pill.addEventListener("pointerleave", () => {
      clearTimeout(entry.dwell);
      scheduleHide(entry);
    });
    layer.appendChild(pill);
    entry.pill = pill;
    label(entry, null);
    return entry;
  }

  function rectOf(video) {
    const r = video.getBoundingClientRect();
    return r && r.width > 0 && r.height > 0 ? r : null;
  }

  function isControl(el) {
    let n = el;
    let depth = 0;
    while (n && n !== document.documentElement && depth < 4) {
      const tag = (n.tagName || "").toUpperCase();
      if (tag === "BUTTON" || tag === "A" || tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") return true;
      const role = n.getAttribute && n.getAttribute("role");
      if (role === "button" || role === "slider" || role === "menuitem") return true;
      n = n.parentElement;
      depth += 1;
    }
    return false;
  }

  /** The button's own width: its words decide it, so it is read, not assumed. */
  function pillWidth(entry) {
    const w = entry.pill && entry.pill.offsetWidth;
    return w > 0 ? w : 96;
  }

  /** The corner of the video that is least covered by the player's own controls.

      One probe point was not enough: players put a play button, a caption badge and a timestamp
      on the same video, and a single probe can land between them. Each corner is sampled on a
      small grid and scored by how many of those points are free of a control; the freest corner
      wins, and the order tl, tr, bl, br breaks ties. */
  function pickCorner(r, w) {
    const W = w || 96;
    const spots = [
      ["tl", r.left + 12, r.top + 12],
      ["tr", r.right - W - 12, r.top + 12],
      ["bl", r.left + 12, r.bottom - PILL - 12],
      ["br", r.right - W - 12, r.bottom - PILL - 12],
    ];
    const area = Math.max(1, (r.right - r.left) * (r.bottom - r.top));
    // A player that wraps the whole video in a link (a click layer, "play" over the poster) is
    // not a button the pill would hide: only controls of its own size count as occupied.
    const isClickLayer = (el) => {
      const b = el.getBoundingClientRect ? el.getBoundingClientRect() : null;
      return !!b && (b.width * b.height) >= area * 0.9;
    };
    const free = (el) => !el || !isControl(el) || isClickLayer(el);
    const xs = [5, W / 2, W - 5];
    const ys = [5, PILL / 2, PILL - 5];
    let best = null;
    let bestScore = -1;
    for (const [name, x, y] of spots) {
      if (x < 2 || y < 2 || x > window.innerWidth - W - 2 || y > window.innerHeight - PILL - 2) continue;
      let score = 0;
      for (const dx of xs) {
        for (const dy of ys) {
          let el = null;
          try { el = document.elementFromPoint(x + dx, y + dy); } catch (e) { el = null; }
          if (free(el)) score += 1;
        }
      }
      if (score > bestScore) { bestScore = score; best = name; }
    }
    return best || "tl";
  }

  function place(entry) {
    const r = rectOf(entry.video);
    if (!r || r.width < MIN_W || r.height < MIN_H) { hide(entry); return; }
    const W = pillWidth(entry);
    if (!entry.corner) entry.corner = pickCorner(r, W);
    let x = r.left + 10;
    let y = r.top + 10;
    if (entry.corner === "tr") { x = r.right - W - 10; }
    if (entry.corner === "bl") { y = r.bottom - PILL - 10; }
    if (entry.corner === "br") { x = r.right - W - 10; y = r.bottom - PILL - 10; }
    x = Math.max(2, Math.min(x, window.innerWidth - W - 2));
    y = Math.max(2, Math.min(y, window.innerHeight - PILL - 2));
    entry.pill.style.transform = `translate(${Math.round(x)}px, ${Math.round(y)}px)`;
    if (entry.panel && entry.panel.dataset.open === "1") placePanel(entry, x, y, r, W);
  }

  /** The panel next to the button, inside the window. It may be wider than a small video:
      a 240-px player still gets a panel people can read, kept on screen. */
  function placePanel(entry, x, y, r, W) {
    const width = Math.max(260, Math.min(340, window.innerWidth - 16));
    const room = window.innerHeight - 16;
    const maxHeight = Math.max(200, Math.min(460, room));
    let left = entry.corner === "tr" || entry.corner === "br" ? x + W - width : x;
    if (left + width > window.innerWidth - 8) left = window.innerWidth - width - 8;
    left = Math.max(8, left);
    const tall = Math.min(maxHeight, entry.panel.scrollHeight || 260);
    let top = y + PILL + 6;
    if (top + tall > window.innerHeight - 8) {
      const above = y - 6 - tall;
      top = above >= 8 ? above : Math.max(8, window.innerHeight - 8 - tall);
    }
    entry.panel.style.width = `${Math.round(width)}px`;
    entry.panel.style.maxHeight = `${Math.round(maxHeight)}px`;
    entry.panel.style.transform = `translate(${Math.round(left)}px, ${Math.round(top)}px)`;
  }

  function show(entry) {
    if (!enabled) return;
    cancelHide(entry);
    if (entry.pill.dataset.on !== "1") {
      entry.corner = null;                 // the page may have moved its own controls since
      entry.pill.dataset.on = "1";         // shown first, so its real width is known to place()
    }
    place(entry);
  }

  function hide(entry) {
    entry.pill.dataset.on = "0";
    closePanel(entry);
  }

  function scheduleHide(entry) {
    cancelHide(entry);
    const t = setTimeout(() => {
      if (entry.panel && entry.panel.dataset.open === "1") return;
      entry.pill.dataset.on = "0";
    }, HIDE_DELAY);
    timers.set(entry.video, t);
  }

  function cancelHide(entry) {
    const t = timers.get(entry.video);
    if (t) { clearTimeout(t); timers.delete(entry.video); }
  }

  /* --- the panel ------------------------------------------------------------------------- */

  function panelFor(entry) {
    if (entry.panel && entry.panel.isConnected) return entry.panel;
    const panel = document.createElement("div");
    panel.className = "panel";
    panel.addEventListener("pointerenter", () => cancelHide(entry));
    panel.addEventListener("pointerleave", () => scheduleHide(entry));
    layer.appendChild(panel);
    entry.panel = panel;
    return panel;
  }

  function closePanel(entry) {
    if (!entry || !entry.panel) return;
    entry.panel.dataset.open = "0";
    entry.ticket = (entry.ticket || 0) + 1;      // an answer still on its way is for nobody now
    if (active === entry) active = null;
  }

  function clear(panel) {
    while (panel.firstChild) panel.removeChild(panel.firstChild);
  }

  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;          // titles come from websites
    return n;
  }

  function message(entry, title, body, retry) {
    const panel = entry.panel;
    clear(panel);
    panel.append(el("div", "t", title));
    if (body) panel.append(el("p", "hint", body));
    if (retry) {
      const again = el("button", "go", T("جرّب تاني"));
      again.type = "button";
      again.addEventListener("click", retry);
      panel.append(again);
    }
    hideLink(entry, panel);
    reposition(entry);
  }

  function hideLink(entry, panel) {
    const off = el("button", "off", T("إخفاء الزرار على الفيديوهات"));
    off.type = "button";
    off.addEventListener("click", async () => {
      try {
        await chrome.storage.sync.set({ overlay: false });
      } catch (e) {
        // the extension was updated under this page: the switch is in the icon's popup too
      }
      message(entry, T("اتقفل"), T("الزرار مش هيظهر تاني. ترجعه من أيقونة VidGrab في المتصفح."));
    });
    panel.append(off);
  }

  function reposition(entry) {
    if (entry.panel && entry.panel.dataset.open === "1") place(entry);
  }

  function renderResult(entry, data, url) {
    const panel = entry.panel;
    P.render(panel, data, {
      T,
      download: (spec) => ask({ type: "vg-download", spec: { url, mode: spec.mode, quality: spec.quality } }),
      done: () => {
        ask({ type: "badge" });
        reposition(entry);
        const ticket = entry.ticket;
        setTimeout(() => { if (entry.ticket === ticket) closePanel(entry); }, 1800);
      },
      foot: (box) => hideLink(entry, box),
    });
    reposition(entry);
  }

  async function openPanel(entry, fresh) {
    const panel = panelFor(entry);
    if (active && active !== entry) closePanel(active);
    active = entry;
    entry.ticket = (entry.ticket || 0) + 1;
    const ticket = entry.ticket;
    entry.corner = entry.corner || pickCorner(rectOf(entry.video) || { left: 0, top: 0, right: 0, bottom: 0 },
      pillWidth(entry));
    panel.dataset.open = "1";
    entry.pill.dataset.on = "1";

    clear(panel);
    const wait = el("div", "wait");
    wait.append(el("div", "spin"), el("span", null, T("بيسأل VidGrab…")));
    panel.append(wait);
    place(entry);

    const r = await info(entry, fresh);
    if (ticket !== entry.ticket || !entry.pill.isConnected) return;   // closed or reopened since
    if (r && r.ok && r.data) { renderResult(entry, r.data, r.url); return; }

    const src = entry.video.currentSrc || entry.video.src || "";
    const blob = /^(blob|data|filesystem):/i.test(src);
    const again = () => openPanel(entry, true);
    const why = r && r.error;
    if (why === "app_closed" || why === "no_worker") {
      message(entry, T("VidGrab مقفول"), T("افتح VidGrab على الجهاز وسيبه مفتوح، وبعدين جرّب تاني."), again);
    } else if (why === "not_paired") {
      message(entry, T("مش مربوط"), T("افتح أيقونة VidGrab في المتصفح واكتب كود الربط من إعدادات البرنامج."));
    } else if (why === "busy") {
      message(entry, T("VidGrab مشغول"), T("VidGrab مشغول بفيديو تاني. استنى لحظة وجرّب."), again);
    } else if (blob) {
      message(entry, T("مش قادر أنزّل الفيديو ده"),
        T("الفيديو ده جاي من داخل الصفحة نفسها (blob) مش من لينك أنزّله منه. جرّب تنزّل من صفحة الموقع في VidGrab نفسه."));
    } else {
      message(entry, T("مش قادر أقرا الفيديو ده"),
        T("VidGrab مش عارف يستخرج الفيديو من الصفحة دي. جرّب لينك الصفحة في البرنامج نفسه."), again);
    }
  }

  /* --- finding videos -------------------------------------------------------------------- */

  function worth(video, relaxed) {
    const r = rectOf(video);
    if (!r || r.width < MIN_W || r.height < MIN_H) return false;
    const style = getComputedStyle(video);
    if (style.visibility === "hidden" || style.display === "none" || Number(style.opacity) === 0) return false;
    // `relaxed` is the person pointing at a video: plenty of sites keep `preload="none"` and set
    // no src until the video plays, and the button still belongs on it. Drawing it asks nothing.
    if (relaxed) return true;
    return video.readyState >= 1 || video.duration > 0.5 || !video.paused;
  }

  function drop(video, entry) {
    entry.ro && entry.ro.disconnect();
    clearTimeout(entry.dwell);
    cancelHide(entry);
    entry.pill.remove();
    entry.panel && entry.panel.remove();
    if (active === entry) active = null;
    entries.delete(video);
  }

  function onScreen(video) {
    const r = rectOf(video);
    return !!r && r.bottom > 0 && r.right > 0 && r.top < window.innerHeight && r.left < window.innerWidth;
  }

  /** Room for one more button. A feed (Facebook, Instagram, Shorts) keeps every video it showed
      in the page as you scroll: with a fixed limit of eight, the ninth video and every one after
      it never got a button. The buttons of videos scrolled away are let go first, oldest first;
      the video the person is pointing at always gets one. */
  function room(relaxed) {
    if (entries.size < MAX_VIDEOS) return true;
    for (const [video, entry] of entries) {
      if (entry !== active && !onScreen(video)) { drop(video, entry); return true; }
    }
    if (!relaxed) return false;
    for (const [video, entry] of entries) {
      if (entry !== active) { drop(video, entry); return true; }
    }
    return false;
  }

  function track(video, relaxed) {
    if (entries.has(video)) return;
    if (!worth(video, relaxed)) return;
    if (!room(relaxed)) return;
    ensureHost();
    const entry = makeEntry(video);
    entries.set(video, entry);
    if (typeof ResizeObserver === "function") {
      const ro = new ResizeObserver(() => place(entry));
      ro.observe(video);
      entry.ro = ro;
    }
    place(entry);
  }

  function sweep() {
    for (const [video, entry] of entries) {
      if (!video.isConnected) drop(video, entry);
    }
    if (!entries.size && host) {
      host.remove();
      host = null;
      shadow = null;
      layer = null;
    }
  }

  function scan() {
    if (!enabled) return;
    const videos = document.querySelectorAll("video");
    for (const v of videos) track(v);
    sweep();
  }

  let scanTimer = 0;
  function scanSoon() {
    if (scanTimer) return;
    scanTimer = setTimeout(() => { scanTimer = 0; scan(); }, 250);
  }

  function repositionAll() {
    if (raf) return;
    raf = requestAnimationFrame(() => {
      raf = 0;
      for (const entry of entries.values()) place(entry);
    });
  }

  /* --- events ---------------------------------------------------------------------------- */

  /** The video the pointer is actually over, for players that cover it with their own layer. */
  function videoUnder(x, y) {
    const inside = (v) => {
      const r = rectOf(v);
      return !!r && x >= r.left && x <= r.right && y >= r.top && y <= r.bottom;
    };
    let stack = [];
    try { stack = document.elementsFromPoint(x, y) || []; } catch (err) { stack = []; }
    for (const el of stack) if (el.tagName === "VIDEO") return el;
    for (const [video] of entries) if (inside(video)) return video;
    for (const el of stack) {
      if (!el.querySelectorAll) continue;
      for (const v of el.querySelectorAll("video")) if (inside(v)) return v;
    }
    return null;
  }

  function onPointerOver(e) {
    const t = e.target;
    if (!(t instanceof Element)) return;
    // a player that puts a play button, a shield or a caption layer over its own video: the
    // pointer is on that layer, and the video underneath is what the button belongs on
    const video = (t.tagName === "VIDEO" ? t : t.closest ? t.closest("video") : null)
      || videoUnder(e.clientX, e.clientY);
    if (!video) return;
    const entry = entries.get(video);
    if (entry) { show(entry); return; }
    track(video, true);                     // lazy players only: no src until the video plays
    const fresh = entries.get(video);
    if (fresh) show(fresh);
  }

  function onPointerOut(e) {
    const t = e.target;
    if (!(t instanceof Element) || t.tagName !== "VIDEO") return;
    const entry = entries.get(t);
    if (!entry) return;
    const to = e.relatedTarget;
    if (to instanceof Node && host && (host === to || host.contains(to))) return;   // moving onto us
    scheduleHide(entry);
  }

  function onKey(e) {
    if (e.key === "Escape" && active) closePanel(active);
  }

  /** A press anywhere else closes the open panel, as a menu would. The press itself still
      reaches the page: nothing is stopped or prevented. */
  function onPointerDown(e) {
    if (!active || !host) return;
    const path = typeof e.composedPath === "function" ? e.composedPath() : [];
    if (path.includes(host)) return;
    closePanel(active);
  }

  function onFullscreen() {
    const full = document.fullscreenElement;
    if (host) {
      (full || document.documentElement).appendChild(host);
      for (const entry of entries.values()) { entry.corner = null; place(entry); }
    }
    repositionAll();
  }

  function start() {
    if (started) return;
    started = true;
    enabled = true;
    scan();
    observer = new MutationObserver(scanSoon);
    observer.observe(document.documentElement, { childList: true, subtree: true });
    document.addEventListener("pointerover", onPointerOver, true);
    document.addEventListener("pointerout", onPointerOut, true);
    document.addEventListener("keydown", onKey, true);
    document.addEventListener("pointerdown", onPointerDown, true);
    document.addEventListener("fullscreenchange", onFullscreen, true);
    document.addEventListener("loadedmetadata", scanSoon, true);
    document.addEventListener("play", scanSoon, true);
    document.addEventListener("loadstart", scanSoon, true);
    window.addEventListener("scroll", repositionAll, { capture: true, passive: true });
    window.addEventListener("resize", repositionAll, { passive: true });
  }

  function stop() {
    if (!started) return;
    started = false;
    enabled = false;
    if (observer) { observer.disconnect(); observer = null; }
    document.removeEventListener("pointerover", onPointerOver, true);
    document.removeEventListener("pointerout", onPointerOut, true);
    document.removeEventListener("keydown", onKey, true);
    document.removeEventListener("pointerdown", onPointerDown, true);
    document.removeEventListener("fullscreenchange", onFullscreen, true);
    document.removeEventListener("loadedmetadata", scanSoon, true);
    document.removeEventListener("play", scanSoon, true);
    document.removeEventListener("loadstart", scanSoon, true);
    window.removeEventListener("scroll", repositionAll, true);
    window.removeEventListener("resize", repositionAll);
    for (const [video, entry] of [...entries]) drop(video, entry);
    active = null;
    if (host) { host.remove(); host = null; shadow = null; layer = null; }
  }

  function setLang(lang) {
    if (!lang || lang === LANG) return;
    LANG = lang;
    if (layer) layer.dir = LANG === "ar" ? "rtl" : "ltr";
    if (host) host.setAttribute("lang", LANG);
    for (const entry of entries.values()) label(entry, null);
    for (const entry of entries.values()) {
      if (entry.info) entry.info.then((r) => label(entry, r && r.ok ? r.data : null));
    }
    if (active) openPanel(active);          // an open panel says the same thing in the new language
  }

  const askLang = () => ask({ type: "vg-lang" }).then((r) => setLang(r && r.lang));
  askLang();
  chrome.storage.onChanged.addListener((changes, area) => {
    if (area === "sync" && changes.language) askLang();
  });

  chrome.storage.sync.get({ overlay: true }).then((got) => {
    if (got.overlay === false) { enabled = false; return; }
    start();
  }).catch(() => start());

  chrome.storage.onChanged.addListener((changes, area) => {
    if (area !== "sync" || !("overlay" in changes)) return;
    const on = changes.overlay.newValue !== false;
    if (on) start(); else stop();
  });
})();
