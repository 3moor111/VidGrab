/* The VidGrab button on the video itself, the way IDM does it.

   Two rules shape everything here:

   1. This file never talks to the app. It reads the page, draws a small button over the video,
      and when the person clicks that button it asks the service worker, which owns the
      conversation with VidGrab and its ten-minute answer cache. Nothing is asked before a click:
      the button appearing costs no network at all.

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
  let LANG = "ar";
  const T = (text, fields) => S.t(LANG, text, fields);

  const MAX_VIDEOS = 8;
  const MIN_W = 140;
  const MIN_H = 80;
  const PILL = 28;
  const HIDE_DELAY = 260;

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
      width: ${PILL}px; height: ${PILL}px;
      display: none; align-items: center; justify-content: center;
      border: 0; border-radius: 50%;
      background: #101214; box-shadow: 0 2px 8px rgba(0,0,0,.45);
      cursor: pointer; padding: 0; pointer-events: auto;
      opacity: .92; transition: opacity .15s, transform .15s;
    }
    .pill[data-on="1"] { display: flex; }
    .pill:hover { opacity: 1; }
    .pill svg { width: 17px; height: 17px; display: block; }
    .pill:focus-visible { outline: 2px solid #F5C400; outline-offset: 2px; }
    .panel {
      position: fixed; top: 0; left: 0;
      display: none; box-sizing: border-box;
      background: #fff; border: 1px solid #DCDDD9; border-radius: 12px;
      box-shadow: 0 10px 30px rgba(0,0,0,.35);
      padding: 12px; pointer-events: auto;
      overflow-y: auto; overscroll-behavior: contain;
    }
    .panel[data-open="1"] { display: block; }
    .t { font-weight: 600; margin: 0 0 2px; word-break: break-word; }
    .m { color: #5C6166; font-size: 12px; }
    .tabs { display: flex; gap: 6px; margin: 10px 0 8px; }
    .tab {
      flex: 1; border: 1px solid #DCDDD9; background: #F3F3F1; color: #5C6166;
      border-radius: 8px; padding: 6px 0; font: inherit; cursor: pointer;
    }
    .tab[aria-pressed="true"] { background: #101214; border-color: #101214; color: #fff; font-weight: 600; }
    select {
      width: 100%; box-sizing: border-box; border: 1px solid #DCDDD9; background: #F3F3F1;
      color: #101214; border-radius: 8px; padding: 7px 8px; font: inherit;
    }
    .go {
      width: 100%; margin-top: 9px; border: 0; border-radius: 8px; background: #F5C400;
      color: #101214; font: inherit; font-weight: 700; padding: 9px 0; cursor: pointer;
    }
    .go:hover { background: #FFD633; }
    .go:disabled { opacity: .55; cursor: default; }
    .hint { color: #5C6166; font-size: 12px; margin: 8px 0 0; }
    .err { color: #B3261E; font-size: 12px; margin: 8px 0 0; }
    .ok { color: #2E7D52; font-weight: 600; margin: 2px 0; }
    .off {
      display: block; margin-top: 10px; padding: 0; border: 0; background: none;
      color: #5C6166; font: inherit; font-size: 11px; text-decoration: underline;
      cursor: pointer; text-align: right; width: 100%;
    }
    .spin {
      width: 16px; height: 16px; margin: 4px 0 6px;
      border: 2px solid #DCDDD9; border-top-color: #101214; border-radius: 50%;
      animation: s .8s linear infinite;
    }
    @keyframes s { to { transform: rotate(360deg); } }
  `;

  const ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="#F5C400" stroke-width="2.4" ' +
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<path d="M12 3v11"/><path d="M7.5 10.5 12 15l4.5-4.5"/><path d="M4.5 19.5h15"/></svg>';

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

  function makeEntry(video) {
    const entry = { video, pill: null, panel: null, corner: null };
    const pill = document.createElement("button");
    pill.className = "pill";
    pill.type = "button";
    pill.title = "VidGrab";
    pill.setAttribute("aria-label", T("تنزيل الفيديو بـ VidGrab"));
    pill.innerHTML = ICON;                 // our own markup, never a website's
    pill.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      openPanel(entry);
    });
    pill.addEventListener("pointerenter", () => cancelHide(entry));
    pill.addEventListener("pointerleave", () => scheduleHide(entry));
    layer.appendChild(pill);
    entry.pill = pill;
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

  /** The corner of the video that is least covered by the player's own controls.

      One probe point was not enough: players put a play button, a caption badge and a timestamp
      on the same video, and a single probe can land between them. Each corner is sampled on a
      small grid and scored by how many of those points are free of a control; the freest corner
      wins, and the order tl, tr, bl, br breaks ties. */
  function pickCorner(r) {
    const spots = [
      ["tl", r.left + 12, r.top + 12],
      ["tr", r.right - PILL - 12, r.top + 12],
      ["bl", r.left + 12, r.bottom - PILL - 12],
      ["br", r.right - PILL - 12, r.bottom - PILL - 12],
    ];
    const area = Math.max(1, (r.right - r.left) * (r.bottom - r.top));
    // A player that wraps the whole video in a link (a click layer, "play" over the poster) is
    // not a button the pill would hide: only controls of its own size count as occupied.
    const isClickLayer = (el) => {
      const b = el.getBoundingClientRect ? el.getBoundingClientRect() : null;
      return !!b && (b.width * b.height) >= area * 0.9;
    };
    const free = (el) => !el || !isControl(el) || isClickLayer(el);
    const steps = [5, PILL / 2, PILL - 5];
    let best = null;
    let bestScore = -1;
    for (const [name, x, y] of spots) {
      if (x < 2 || y < 2 || x > window.innerWidth - PILL - 2 || y > window.innerHeight - PILL - 2) continue;
      let score = 0;
      for (const dx of steps) {
        for (const dy of steps) {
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
    if (!entry.corner) entry.corner = pickCorner(r);
    let x = r.left + 10;
    let y = r.top + 10;
    if (entry.corner === "tr") { x = r.right - PILL - 10; }
    if (entry.corner === "bl") { y = r.bottom - PILL - 10; }
    if (entry.corner === "br") { x = r.right - PILL - 10; y = r.bottom - PILL - 10; }
    x = Math.max(2, Math.min(x, window.innerWidth - PILL - 2));
    y = Math.max(2, Math.min(y, window.innerHeight - PILL - 2));
    entry.pill.style.transform = `translate(${Math.round(x)}px, ${Math.round(y)}px)`;
    if (entry.panel && entry.panel.dataset.open === "1") placePanel(entry, x, y, r);
  }

  function placePanel(entry, x, y, r) {
    const width = Math.max(220, Math.min(320, r.width - 16, window.innerWidth - 16));
    const maxHeight = Math.max(160, Math.min(360, r.height - 24, window.innerHeight - 24));
    let left = x;
    if (left + width > window.innerWidth - 8) left = window.innerWidth - width - 8;
    left = Math.max(8, left);
    let top = y + PILL + 6;
    if (top + Math.min(maxHeight, 200) > window.innerHeight - 8) top = Math.max(8, y - 6 - Math.min(maxHeight, 200));
    entry.panel.style.width = `${Math.round(width)}px`;
    entry.panel.style.maxHeight = `${Math.round(maxHeight)}px`;
    entry.panel.style.transform = `translate(${Math.round(left)}px, ${Math.round(top)}px)`;
  }

  function show(entry) {
    if (!enabled) return;
    cancelHide(entry);
    place(entry);
    if (entry.pill.dataset.on !== "1") {
      entry.corner = null;                 // the page may have moved its own controls since
      place(entry);
      entry.pill.dataset.on = "1";
    }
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

  function fmtSize(bytes) {
    if (!bytes || bytes < 1) return "";
    const mb = bytes / (1024 * 1024);
    return mb >= 1024 ? `${(mb / 1024).toFixed(1)} ${T("جيجا")}` : `${Math.round(mb)} ${T("ميجا")}`;
  }

  function fmtTime(sec) {
    const s = Math.round(sec || 0);
    if (!s) return "";
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
    const two = (n) => String(n).padStart(2, "0");
    return h ? `${h}:${two(m)}:${two(r)}` : `${m}:${two(r)}`;
  }

  function message(panel, title, body, retry) {
    clear(panel);
    panel.append(el("div", "t", title));
    if (body) panel.append(el("p", "hint", body));
    if (retry) {
      const again = el("button", "go", T("جرّب تاني"));
      again.type = "button";
      again.addEventListener("click", retry);
      panel.append(again);
    }
    hideLink(panel);
  }

  function hideLink(panel) {
    const off = el("button", "off", T("إخفاء الزرار على الفيديوهات"));
    off.type = "button";
    off.addEventListener("click", async () => {
      await chrome.storage.sync.set({ overlay: false });
      message(panel, T("اتقفل"), T("الزرار مش هيظهر تاني. ترجعه من أيقونة VidGrab في المتصفح."));
    });
    panel.append(off);
  }

  function renderResult(entry, panel, data, url) {
    clear(panel);
    panel.append(el("div", "t", data.title || T("بدون عنوان")));
    const bits = [];
    if (data.uploader) bits.push(data.uploader);
    if (data.duration) bits.push(fmtTime(data.duration));
    if (data.is_playlist && data.count) bits.push(T("بلاي ليست فيها {n}", { n: data.count }));
    if (bits.length) panel.append(el("div", "m", bits.join(" · ")));

    let mode = "video";
    const tabs = el("div", "tabs");
    const vTab = el("button", "tab", T("فيديو"));
    const aTab = el("button", "tab", T("صوت"));
    vTab.type = "button";
    aTab.type = "button";
    tabs.append(vTab, aTab);
    panel.append(tabs);

    const select = el("select");
    panel.append(select);
    const avail = el("p", "hint", "");          // what is actually on offer, in one line
    panel.append(avail);

    const options = () => {
      if (mode === "video") {
        const list = [{ value: "best", label: T("أفضل جودة") }];
        for (const o of data.video_options || []) {
          const size = fmtSize(o.size);
          list.push({ value: String(o.res), label: (o.label || `${o.res}p`) + (size ? ` · ${size}` : "") });
        }
        return list;
      }
      const list = (data.audio_options || []).map((o) => {
        const size = fmtSize(o.size);
        return { value: String(o.kbps), label: `${o.kbps} kbps` + (size ? ` · ${size}` : "") };
      });
      if (!list.length) list.push({ value: "320", label: "320 kbps" });
      return list;
    };

    const fill = () => {
      clear(select);
      for (const o of options()) {
        const op = el("option", null, o.label);
        op.value = o.value;
        select.append(op);
      }
      if (mode === "audio") {
        const vals = Array.from(select.options).map((o) => Number(o.value)).sort((a, b) => b - a);
        if (vals.length) select.value = String(vals[0]);
      }
      const real = Array.from(select.options)
        .filter((o) => o.value !== "best")
        .map((o) => o.label.split(" · ")[0]);
      avail.textContent = real.length ? T("المتاح: {list}", { list: real.join(" · ") }) : "";
      avail.style.display = real.length ? "" : "none";
    };
    const sync = () => {
      vTab.setAttribute("aria-pressed", String(mode === "video"));
      aTab.setAttribute("aria-pressed", String(mode === "audio"));
      fill();
    };
    vTab.addEventListener("click", () => { mode = "video"; sync(); });
    aTab.addEventListener("click", () => { mode = "audio"; sync(); });
    sync();

    const go = el("button", "go", T("تنزيل"));
    go.type = "button";
    panel.append(go);
    const note = el("p", "hint", T("هينزل في VidGrab على جهازك."));
    panel.append(note);

    go.addEventListener("click", async () => {
      go.disabled = true;
      go.textContent = T("بيضيف…");
      const r = await ask({ type: "vg-download", spec: { url, mode, quality: select.value } });
      go.disabled = false;
      go.textContent = T("تنزيل");
      if (r && r.ok) {
        chrome.runtime.sendMessage({ type: "badge" });
        clear(panel);
        panel.append(el("div", "ok", T("اتضاف للتحميل ✓")));
        panel.append(el("p", "hint", T("هتلاقيه في VidGrab على طول.")));
        setTimeout(() => closePanel(entry), 1800);
        return;
      }
      note.className = "err";
      note.textContent = r && r.error === "app_closed"
        ? T("VidGrab مش بيرد. اتأكد إنه مفتوح.")
        : r && r.error === "not_paired"
          ? T("اربط المتصفح بـ VidGrab من أيقونة الإضافة الأول.")
          : T("مش قادر أضيف التحميل.");
    });
    hideLink(panel);
  }

  /** Which address to ask the app about: the video's own file, else the page it plays on. */
  async function targets(video) {
    const src = video.currentSrc || video.src || "";
    const list = [];
    if (/^https?:/i.test(src)) list.push(src);
    const page = await topUrl();
    if (page) list.push(page);
    return [...new Set(list)];
  }

  async function openPanel(entry) {
    const panel = panelFor(entry);
    if (active && active !== entry) closePanel(active);
    active = entry;
    entry.corner = entry.corner || pickCorner(rectOf(entry.video) || { left: 0, top: 0, right: 0, bottom: 0 });
    panel.dataset.open = "1";
    entry.pill.dataset.on = "1";
    place(entry);

    clear(panel);
    panel.append(el("div", "spin"));
    panel.append(el("p", "hint", T("بيسأل VidGrab…")));

    const urls = await targets(entry.video);
    let last = null;
    for (const url of urls) {
      const r = await ask({ type: "vg-probe", url });
      if (r && r.ok && r.data) return renderResult(entry, panel, r.data, url);
      last = r || { error: "probe_failed" };
      if (last.error === "app_closed" || last.error === "not_paired") break;
    }
    if (!entry.pill.isConnected) return;

    const src = entry.video.currentSrc || entry.video.src || "";
    const blob = /^(blob|data|filesystem):/i.test(src);
    if (last && last.error === "app_closed") {
      message(panel, T("VidGrab مقفول"), T("افتح VidGrab على الجهاز وسيبه مفتوح، وبعدين جرّب تاني."),
        () => openPanel(entry));
    } else if (last && last.error === "not_paired") {
      message(panel, T("مش مربوط"), T("افتح أيقونة VidGrab في المتصفح واكتب كود الربط من إعدادات البرنامج."));
    } else if (blob) {
      message(panel, T("مش قادر أنزّل الفيديو ده"),
        T("الفيديو ده جاي من داخل الصفحة نفسها (blob) مش من لينك أنزّله منه. جرّب تنزّل من صفحة الموقع في VidGrab نفسه."));
    } else {
      message(panel, T("مش قادر أقرا الفيديو ده"),
        T("VidGrab مش عارف يستخرج الفيديو من الصفحة دي. جرّب لينك الصفحة في البرنامج نفسه."),
        () => openPanel(entry));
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

  function track(video, relaxed) {
    if (entries.has(video) || entries.size >= MAX_VIDEOS) return;
    if (!worth(video, relaxed)) return;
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
      if (!video.isConnected) {
        entry.ro && entry.ro.disconnect();
        entry.pill.remove();
        entry.panel && entry.panel.remove();
        entries.delete(video);
      }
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
    document.removeEventListener("fullscreenchange", onFullscreen, true);
    document.removeEventListener("loadedmetadata", scanSoon, true);
    document.removeEventListener("play", scanSoon, true);
    document.removeEventListener("loadstart", scanSoon, true);
    window.removeEventListener("scroll", repositionAll, true);
    window.removeEventListener("resize", repositionAll);
    for (const entry of entries.values()) {
      entry.ro && entry.ro.disconnect();
      entry.pill.remove();
      entry.panel && entry.panel.remove();
    }
    entries.clear();
    active = null;
    if (host) { host.remove(); host = null; shadow = null; layer = null; }
  }

  function setLang(lang) {
    if (!lang || lang === LANG) return;
    LANG = lang;
    if (layer) layer.dir = LANG === "ar" ? "rtl" : "ltr";
    if (host) host.setAttribute("lang", LANG);
    if (active) openPanel(active);          // an open panel says the same thing in the new language
  }

  chrome.runtime.sendMessage({ type: "vg-lang" }, (r) => setLang(r && r.lang));
  chrome.storage.onChanged.addListener((changes, area) => {
    if (area === "sync" && changes.language) {
      chrome.runtime.sendMessage({ type: "vg-lang" }, (r) => setLang(r && r.lang));
    }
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
