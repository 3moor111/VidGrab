/* VidGrab's window. Plain JavaScript, no framework, no build step.
 *
 * Python (vidgrab/webapp.py) does all the work; this file only draws. Calls go to
 * window.pywebview.api.<name>(...) and return promises; news comes back through VG.recv(),
 * a batch at a time. Motion is CSS: JavaScript only flips classes and writes transforms,
 * so the browser's compositor runs every animation on the GPU at the display's rate.
 */
"use strict";

const VG = (() => {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const URL_RE = /https?:\/\/\S+?(?=https?:\/\/|\s|$)/g;

  let api = null;
  let B = null;                 // what boot() returned
  let S = {};                   // settings
  let STR = {};                 // translations (empty in English)
  const state = {
    view: "download", mode: "video", qual: null, quals: { video: [], audio: [], real: false },
    token: 0, previewUrl: null, autoName: "", nameTouched: false, playable: false, poster: "",
    rows: new Map(), libOpen: false, libFilter: { text: "", kind: "all", state: "all", sort: "newest" }, libLimit: 40,
    player: { open: false, where: null, state: "idle", dur: 0, pos: 0, labels: [], index: 0, subs: [], audio: [], fit: "-1", speed: 1, theater: false, file: false, engine: "mpv" },
    update: null, lab: null, still: false,
  };

  // ------------------------------------------------------------------ words
  function t(key, vars) {
    let s = (STR && STR[key]) || key;
    if (vars) s = s.replace(/\{(\w+)\}/g, (m, k) => (k in vars ? String(vars[k]) : m));
    return s;
  }
  function translateDom(root = document) {
    $$("[data-t]", root).forEach(e => { e.textContent = t(e.dataset.t); });
    $$("[data-ph]", root).forEach(e => { e.placeholder = t(e.dataset.ph); });
  }

  // ------------------------------------------------------------------ calls to Python
  function call(name, ...args) {
    const fn = api && api[name];
    if (!fn) return Promise.reject(new Error("no api." + name));
    return fn(...args).catch(err => { report(name + ": " + (err && (err.stack || err.message) || err)); throw err; });
  }
  function report(text) { try { api && api.log_error(String(text)); } catch (e) { /* the page is closing */ } console.error(text); }
  window.addEventListener("error", e => report((e.error && e.error.stack) || e.message));
  window.addEventListener("unhandledrejection", e => report("unhandled: " + ((e.reason && (e.reason.stack || e.reason.message)) || e.reason)));

  // ------------------------------------------------------------------ helpers
  const rtl = () => document.documentElement.dir === "rtl";
  function fmtTime(s) {
    s = Math.max(0, Math.floor(s || 0));
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
    return h ? `${h}:${String(m).padStart(2, "0")}:${String(x).padStart(2, "0")}` : `${m}:${String(x).padStart(2, "0")}`;
  }
  function urls(text) { return (String(text || "").match(URL_RE) || []); }
  // A link copied without its "https://" (from a chat, or a browser that hides it): a word with
  // a dot in its name and a path after it. Only for pasted text, where a link is meant.
  const BARE_RE = /(?:^|(?<=\s))(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}\/\S*/gi;
  function linksIn(text) {
    const s = String(text || "").trim(), full = urls(s);
    return full.length ? full : (s.match(BARE_RE) || []).map(m => "https://" + m);
  }
  let toastTimer = 0;
  function toast(text, ms = 2200) {
    const e = $("#toast"); e.textContent = text; e.classList.add("on");
    clearTimeout(toastTimer); toastTimer = setTimeout(() => e.classList.remove("on"), ms);
  }
  function copyText(text) {
    const done = () => toast(t("Copied"));
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done, () => { legacyCopy(text); done(); });
    } else { legacyCopy(text); done(); }
  }
  function legacyCopy(text) {
    const ta = el("textarea"); ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
    document.body.appendChild(ta); ta.select(); document.execCommand("copy"); ta.remove();
  }
  function setLabel(btn, text) {            // the Download button's word swaps with a small slide
    const l = btn.querySelector(".lbl"); if (!l || l.textContent === text) return;
    l.classList.add("swap");
    setTimeout(() => { l.textContent = text; l.classList.remove("swap"); }, state.still ? 0 : 150);
  }

  // ------------------------------------------------------------------ appearance and motion
  const darkQuery = window.matchMedia("(prefers-color-scheme: dark)");
  const motionQuery = window.matchMedia("(prefers-reduced-motion: reduce)");
  function applyAppearance() {
    const a = S.appearance || "System";
    const dark = a === "Dark" || (a !== "Light" && (darkQuery.matches || (B && B.system_dark && !darkQuery.media)));
    document.documentElement.classList.toggle("dark", !!dark);
    call("titlebar", !!dark).catch(() => {});
  }
  function applyMotion() {
    const pref = S.animations || "auto";
    state.still = pref === "off" || (pref === "auto" && motionQuery.matches);
    document.documentElement.classList.toggle("still", state.still);
  }
  darkQuery.addEventListener("change", applyAppearance);
  motionQuery.addEventListener("change", applyMotion);

  // ------------------------------------------------------------------ tabs and views
  function moveTabLine() {
    const on = $(`.tab[data-view="${state.view}"]`), line = $("#tabline"), nav = $("#tabs");
    if (!on) return;
    const r = on.getBoundingClientRect(), n = nav.getBoundingClientRect();
    const w = r.width - 24, x = r.left - n.left + 12;
    line.style.width = "10px";
    line.style.transform = `translateX(${x}px) scaleX(${w / 10})`;
  }
  function show(view) {
    if (view === state.view && $(`#v-${view}`).classList.contains("on")) return;
    if (state.player.open && !state.player.theater && view !== "download") playerPause();
    state.view = view;
    $$(".view").forEach(v => v.classList.toggle("on", v.dataset.view === view));
    $$(".tab").forEach(b => { b.classList.toggle("on", b.dataset.view === view); b.setAttribute("aria-selected", b.dataset.view === view); });
    moveTabLine();
    stage.sync(true);
    if (view === "lab") lab.onShow();
  }

  // ------------------------------------------------------------------ menus (Select, player chips)
  const menu = (() => {
    const m = $("#menu"); let owner = null, onPick = null, items = [], kb = -1;
    function close() { if (!owner) return; m.classList.remove("on"); owner.setAttribute("aria-expanded", "false"); owner = null; onPick = null; stage.sync(); }
    function open(btn, list, current, pick, opts = {}) {
      if (owner === btn) { close(); return; }
      close();
      owner = btn; onPick = pick; items = []; kb = -1;
      m.textContent = ""; m.classList.toggle("dark-menu", !!opts.dark);
      for (const it of list) {
        if (it.head) { m.appendChild(el("div", "mh", it.head)); continue; }
        const b = el("button"); b.type = "button";
        b.innerHTML = '<svg class="tick"><use href="#i-check"/></svg>';
        b.appendChild(el("span", null, it.label));
        if (it.disabled) b.disabled = true;
        if (String(it.value) === String(current) && (it.group || null) === (opts.group || it.group || null)) b.classList.add("on");
        if (it.on) b.classList.add("on");
        b.addEventListener("click", ev => { ev.stopPropagation(); const f = onPick; close(); f && f(it.value, it); });
        m.appendChild(b); items.push(b);
      }
      const r = btn.getBoundingClientRect();
      m.style.minWidth = Math.max(160, r.width) + "px";
      m.classList.add("on"); m.classList.remove("up");
      const h = m.offsetHeight, w = m.offsetWidth;
      let top = r.bottom + 6, up = false;
      if (top + h > innerHeight - 8 || opts.up) { top = r.top - h - 6; up = true; }
      let left = rtl() ? r.right - w : r.left;
      left = Math.max(8, Math.min(left, innerWidth - w - 8));
      m.style.top = Math.max(8, top) + "px"; m.style.left = left + "px";
      m.classList.toggle("up", up);
      btn.setAttribute("aria-expanded", "true");
      const on = items.find(b => b.classList.contains("on")); if (on) on.scrollIntoView({ block: "nearest" });
      stage.sync();
    }
    document.addEventListener("pointerdown", e => { if (owner && !m.contains(e.target) && !owner.contains(e.target)) close(); }, true);
    document.addEventListener("keydown", e => {
      if (!owner) return;
      if (e.key === "Escape") { close(); e.stopPropagation(); e.preventDefault(); }
      else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        kb = (kb + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
        items.forEach((b, i) => b.classList.toggle("kb", i === kb)); items[kb].scrollIntoView({ block: "nearest" });
        e.preventDefault(); e.stopPropagation();
      } else if (e.key === "Enter" && kb >= 0) { items[kb].click(); e.preventDefault(); e.stopPropagation(); }
    }, true);
    window.addEventListener("resize", close);
    return { open, close, get el() { return m; }, get isOpen() { return !!owner; } };
  })();

  function selectBox(btn, getList, getValue, onChange) {
    const draw = () => { const v = getValue(); const it = getList().find(x => String(x.value) === String(v)); btn.querySelector(".val").textContent = it ? it.label : (getList()[0] || {}).label || ""; };
    btn.addEventListener("click", () => menu.open(btn, getList(), getValue(), v => { onChange(v); draw(); }));
    draw();
    return draw;
  }

  function toggle(host, value, onChange) {
    const thumb = host.querySelector(".thumb"), btns = $$("button", host);
    const place = (v, instant) => {
      btns.forEach(b => b.classList.toggle("on", b.dataset.v === v));
      const on = btns.find(b => b.dataset.v === v); if (!on) return;
      if (instant) thumb.style.transition = "none";
      thumb.style.width = on.offsetWidth + "px";
      thumb.style.transform = `translateX(${on.offsetLeft}px)`;
      if (instant) { thumb.offsetWidth; thumb.style.transition = ""; }
    };
    btns.forEach(b => b.addEventListener("click", () => { if (b.classList.contains("on")) return; place(b.dataset.v); onChange(b.dataset.v); }));
    requestAnimationFrame(() => place(value, true));
    return place;
  }

  // ------------------------------------------------------------------ sheets (dialog, welcome, guide)
  const sheets = [];
  function openSheet(e) { if (!sheets.includes(e)) sheets.push(e); e.classList.add("on"); $("#scrim").classList.add("on"); stage.sync(); }
  function closeSheet(e) {
    e.classList.remove("on"); const i = sheets.indexOf(e); if (i >= 0) sheets.splice(i, 1);
    if (!sheets.length) $("#scrim").classList.remove("on");
    stage.sync();
  }
  function confirmBox(title, body, ok, cancel, opts = {}) {
    return new Promise(resolve => {
      const d = $("#dialog"); d.textContent = "";
      const b = el("div", "sh-body"); b.appendChild(el("h2", null, title));
      if (opts.code) b.appendChild(el("div", "code", opts.code));
      for (const p of [].concat(body || [])) if (p) b.appendChild(el("p", null, p));
      const f = el("div", "sh-foot");
      const done = v => { closeSheet(d); document.removeEventListener("keydown", key, true); resolve(v); };
      if (opts.extra) { const x = el("button", "textbtn lead", opts.extra.label); x.onclick = () => opts.extra.run(); f.appendChild(x); }
      if (cancel) { const c = el("button", "btn", cancel); c.onclick = () => done(false); f.appendChild(c); }
      const o = el("button", "btn primary", ok); o.onclick = () => done(true); f.appendChild(o);
      d.append(b, f);
      const key = e => { if (e.key === "Escape") { done(null); e.stopPropagation(); } };   // null: dismissed
      document.addEventListener("keydown", key, true);
      openSheet(d); setTimeout(() => o.focus(), 30);
    });
  }

  // ================================================================== DOWNLOAD PAGE
  const linkEl = $("#link"), nameEl = $("#fname");

  function qualityList() {
    const raw = state.mode === "video" ? state.quals.video : state.quals.audio;
    return raw.map(([label, value]) => ({ label, value }));
  }
  function pickQuality() {               // the saved choice is a ceiling: best real quality at or under it
    const items = qualityList(); if (!items.length) return;
    const pref = String(state.mode === "video" ? S.video_quality : S.audio_bitrate) || "";
    const m = pref.match(/\d+/); const cap = m ? parseInt(m[0], 10) : 0;
    let it = items[0];
    if (cap) { const fits = items.filter(x => x.value && x.value <= cap); it = fits[0] || items[items.length - 1]; }
    state.qual = it.value;
    drawQuality();
  }
  let drawQuality = () => {};
  function qualityValue() {
    const items = qualityList();
    const v = state.qual;
    if (state.mode === "video") return (!v || (items[0] && v === items[0].value)) ? "best" : String(v);
    return String(v || 320);
  }
  function setQualities(q) { state.quals = q; pickQuality(); }

  function syncLinkUi() {
    const list = urls(linkEl.value);
    $("#linkclear").hidden = !linkEl.value;
    $("#namebox").classList.toggle("on", list.length === 1);
    return list;
  }
  function onLinkChanged() {
    const list = syncLinkUi();
    if (!list.length) { if (state.previewUrl) forgetPreview(); return; }
    if (list.length > 1) { if (state.previewUrl) forgetPreview(); return; }
    if (state.previewUrl && list[0] !== state.previewUrl) forgetPreview(false);
  }
  function maybePreview() {
    const list = syncLinkUi();
    if (list.length !== 1 || list[0] === state.previewUrl) return;
    preview(list[0]);
  }
  function preview(url) {
    state.previewUrl = url; state.autoName = ""; state.playable = false;
    if (!state.nameTouched) nameEl.value = "";
    playerClose();
    const stub = $("#stub");
    stub.className = "stub loading";
    clearPoster();
    $("#stubtitle").textContent = t("Checking the link…"); $("#stubmeta").textContent = ""; $("#stubdetails").textContent = "";
    $("#stubwrap").classList.add("on");
    state.token = -1;
    call("probe", url, $("#playlist").checked).then(tok => {
      if (state.previewUrl !== url) return;
      state.token = tok;
      const early = early_.get(tok); early_.clear();     // an answer can beat the call's own return
      if (early) early.forEach(([fn, d]) => fn(d));
    });
  }
  // Nothing of the previous link may stay on the card while the next one is read: its
  // picture, its last video frame, or a picture of it still on its way in.
  function clearPoster() {
    const img = $("#posterimg");
    img.onload = null; img.classList.remove("on"); img.removeAttribute("src");
    state.poster = "";
    $("#still").classList.remove("on"); $("#still").removeAttribute("src");
  }
  function forgetPreview(clearName = true) {
    state.previewUrl = null; state.token = -2; state.playable = false; state.autoName = "";
    playerClose(); clearPoster();
    $("#stubwrap").classList.remove("on");
    if (clearName) { nameEl.value = ""; state.nameTouched = false; }
    call("forget_preview").then(setQualities);
  }
  const early_ = new Map();
  function stash(fn, d) {
    if (state.token !== -1) return false;
    if (!early_.has(d.token)) early_.set(d.token, []);
    early_.get(d.token).push([fn, d]);
    return true;
  }
  function onPreview(d) {
    if (d.token !== state.token) { stash(onPreview, d); return; }
    const stub = $("#stub");
    stub.classList.remove("loading");
    stub.classList.toggle("error", !d.ok);
    $("#stubtitle").textContent = d.title || "";
    $("#stubmeta").textContent = d.meta || ""; $("#stubdetails").textContent = d.details || "";
    if (!d.ok) { call("qualities").then(setQualities); return; }
    state.playable = !!d.playable;
    stub.classList.toggle("playable", state.playable);
    setQualities(d.qualities);
    if (d.name && (!state.nameTouched || !nameEl.value)) {
      state.autoName = d.name; nameEl.value = d.name; state.nameTouched = false;
      nameEl.setSelectionRange(0, 0); nameEl.scrollLeft = 0;   // the start of the name shows
    }
  }
  // the servers' real file sizes arrive a moment after the preview: same menus, truer sizes
  function onPreviewSizes(d) {
    if (d.token !== state.token) { stash(onPreviewSizes, d); return; }
    state.quals = d.qualities; drawQuality();
    if (d.details) $("#stubdetails").textContent = d.details;
  }
  function onPreviewThumb(d) {
    if (d.token !== state.token) { stash(onPreviewThumb, d); return; }
    const img = $("#posterimg"), token = d.token; state.poster = d.src;
    img.onload = () => { if (token === state.token) img.classList.add("on"); }; img.src = d.src;
  }

  let noteTimer = 0;
  function flashLink() { const f = $("#linkfield"); f.classList.add("flash"); setTimeout(() => f.classList.remove("flash"), 900); linkEl.focus(); }
  function startDownload() {
    const text = linkEl.value;
    if (!urls(text).length) { flashLink(); return; }
    let name = nameEl.value.trim();
    if (name === state.autoName) name = "";
    call("download", text, state.mode, qualityValue(), $("#playlist").checked, name).then(r => {
      if (!r.ok) {
        flashLink();
        if (r.bad) {
          state.previewUrl = null;
          const stub = $("#stub"); stub.className = "stub error";
          $("#stubtitle").textContent = t("That doesn't look like a video link"); $("#stubmeta").textContent = r.bad; $("#stubdetails").textContent = "";
          $("#stubwrap").classList.add("on");
        }
        return;
      }
      if (r.clear) { linkEl.value = ""; nameEl.value = ""; state.nameTouched = false; onLinkChanged(); return; }
      if (r.note) {
        const btn = $("#download"); setLabel(btn, r.note);
        clearTimeout(noteTimer); noteTimer = setTimeout(() => setLabel(btn, t("Download")), 1600);
      }
    });
  }

  // Pasted links replace what is selected (all of it after Ctrl+V outside the box, or the Paste
  // button) and stand apart from any link already there, so two never run together.
  let pasted = false;
  function insertLinks(list) {
    const v = linkEl.value, a = linkEl.selectionStart ?? v.length, b = linkEl.selectionEnd ?? v.length;
    let before = v.slice(0, a), after = v.slice(b), add = list.join(" ");
    if (before && !/\s$/.test(before)) add = " " + add;
    if (after && !/^\s/.test(after)) add += " ";
    linkEl.value = before + add + after;
    const at = (before + add).length;
    linkEl.focus(); linkEl.setSelectionRange(at, at);
    onLinkChanged(); maybePreview();
  }
  function pasteFromClipboard() {
    call("clipboard").then(text => {
      const list = linksIn(text);
      if (!list.length) { flashLink(); return; }
      if (document.activeElement !== linkEl) linkEl.select();
      insertLinks(list);
    });
  }

  function initDownload() {
    linkEl.addEventListener("input", onLinkChanged);
    linkEl.addEventListener("blur", maybePreview);
    linkEl.addEventListener("paste", e => {
      pasted = true;
      const text = e.clipboardData ? (e.clipboardData.getData("text/plain") || e.clipboardData.getData("text")) : "";
      if (!text) {                       // the page got nothing: read the clipboard ourselves
        e.preventDefault(); pasteFromClipboard(); return;
      }
      const list = linksIn(text);
      if (!list.length) { setTimeout(maybePreview, 0); return; }   // not a link: paste it as it is
      e.preventDefault();
      insertLinks(list);
    });
    linkEl.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); maybePreview(); startDownload(); } });
    nameEl.addEventListener("input", () => { state.nameTouched = true; });
    nameEl.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); startDownload(); } });
    $("#linkclear").addEventListener("click", () => { linkEl.value = ""; onLinkChanged(); linkEl.focus(); });
    $("#paste").addEventListener("click", () => { linkEl.select(); pasteFromClipboard(); });
    $("#download").addEventListener("click", startDownload);
    $("#playlist").checked = !!S.playlist;
    $("#playlist").addEventListener("change", () => {
      call("set_setting", "playlist", $("#playlist").checked);
      if (state.previewUrl) { const u = state.previewUrl; state.previewUrl = null; preview(u); }
    });
    state.mode = S.mode === "Audio (MP3)" ? "audio" : "video";
    toggle($("#format"), state.mode, v => {
      state.mode = v; call("set_setting", "mode", v === "video" ? "Video (MP4)" : "Audio (MP3)"); pickQuality();
    });
    drawQuality = selectBox($("#quality"), qualityList, () => state.qual, v => {
      state.qual = v; const items = qualityList();
      if (state.mode === "video") call("set_setting", "video_quality", (!v || (items[0] && v === items[0].value)) ? "Best" : `${v}p`);
      else call("set_setting", "audio_bitrate", `${v} kbps`);
    });
    call("qualities").then(setQualities);
    $("#changedir").addEventListener("click", () => call("choose_dir").then(d => { if (d) setDir(d); }));
    $("#opendir").addEventListener("click", () => call("open_dir"));
    $("#clearfin").addEventListener("click", () => call("clear_board"));
    $("#openlib").addEventListener("click", openLibrary);
    // #watch's click is set once in initPlayer (it hides the preview too): a second handler here
    // made one click open the player twice at the same moment, and Hide preview reopen it
    $("#watch2").addEventListener("click", watchPreview);
    setDir(S.download_dir);
  }
  function setDir(d) {
    S.download_dir = d;
    $("#dirlbl").textContent = d; $("#dirlbl").title = d;
    const sd = $("#setdir"); if (sd) { sd.textContent = d; sd.title = d; }
  }

  // ------------------------------------------------------------------ the board
  function statusOf(r) {
    const s = r.status;
    if (s === "queued") return [t("WAITING"), "wait"];
    if (s === "running") {
      if (r.percent >= 99.95) return [t("FINISHING"), "active"];
      return [r.percent > 0 ? `${Math.round(r.percent)}%` : t("BOARDING"), "active"];
    }
    if (s === "processing") return [t("FINISHING"), "active"];
    if (s === "done") return [t("READY"), "done"];
    if (s === "error") return [t("FAILED"), "error"];
    if (s === "paused") return [t("PAUSED"), "paused"];
    return [t("CANCELLED"), "cancel"];
  }
  const FLAP = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789";
  function flap(e, text) {               // the split-flap: letters settle left to right
    if (e.dataset.text === text) return;
    const before = e.dataset.text; e.dataset.text = text;
    clearInterval(e._flap);
    if (state.still || !before || !/[A-Za-z؀-ۿ]/.test(text) || /%$/.test(text) || /[؀-ۿ]/.test(text)) { e.textContent = text; return; }
    let frame = 0; const frames = 7;
    e._flap = setInterval(() => {
      frame++;
      const settled = Math.floor(text.length * frame / frames);
      let s = text.slice(0, settled);
      for (let i = settled; i < text.length; i++) s += text[i] === " " ? " " : FLAP[(Math.random() * FLAP.length) | 0];
      e.textContent = s;
      if (frame >= frames) { clearInterval(e._flap); e.textContent = text; }
    }, 32);
  }
  function rowActions(r, cat) {
    const out = [];
    if (cat === "active" || cat === "wait") out.push(["Cancel", () => call("cancel", r.id)]);
    else if (cat === "paused") out.push(["Resume", () => call("resume", r.id)]);
    else if (cat === "done") {
      if (r.path && r.exists) out.push(["Play", () => call("play_path", r.path)], ["Show in folder", () => call("reveal_row", r.id)]);
      else if (r.path) out.push(["Download again", () => call("retry", r.id)]);
      else out.push(["Show in folder", () => call("reveal_row", r.id)]);
    } else if (r.status === "cancelled" && r.percent > 0) {
      // a stopped download keeps what it had: it carries on from there, so say Resume
      out.push(["Resume", () => call("resume", r.id)]);
    } else out.push(["Retry", () => call("retry", r.id)]);
    return out;
  }
  function removeRow(id) { call("remove", id); }
  function drawRow(r, fresh) {
    let rec = state.rows.get(r.id);
    if (!rec) {
      const e = el("div", "row"); e.dataset.id = r.id;
      e.innerHTML = '<span class="no"><b></b></span><div class="ti"><div class="t1"><span class="tt"></span><span class="item"></span></div><div class="t2"></div><div class="bar"><i></i></div></div><span class="st"></span><span class="sz"></span><div class="acts"></div><span class="rmcell"><button class="rm"><svg><use href="#i-x"/></svg></button></span>';
      const rm = e.querySelector(".rm"); rm.title = t("Remove from the list"); rm.setAttribute("aria-label", rm.title);
      rm.onclick = () => removeRow(r.id);
      e.addEventListener("pointerenter", () => e.classList.remove("lit"));
      rec = { e, cat: null, seq: r.seq, data: null };
      state.rows.set(r.id, rec);
      const host = $("#rows"); const after = Array.from(host.children).find(x => state.rows.get(x.dataset.id) && state.rows.get(x.dataset.id).seq > r.seq && !x.classList.contains("out"));
      host.insertBefore(e, after || null);
      if (fresh) { e.classList.add("lit"); setTimeout(() => e.classList.remove("lit"), 900); }
      else e.style.animation = "none";
    }
    const e = rec.e; rec.data = r; rec.seq = r.seq;
    e.querySelector(".no b").textContent = String(r.seq).padStart(2, "0");
    const title = r.title || r.url;
    e.querySelector(".tt").textContent = title;
    e.querySelector(".item").textContent = r.item && !["done", "error", "cancelled"].includes(r.status) ? "   " + r.item : "";
    e.querySelector(".t1").title = title;
    e.querySelector(".t2").textContent = r.detail ? `${r.badge}  ·  ${r.detail}` : r.badge;
    e.querySelector(".t2").title = r.detail || "";
    const [word, cat] = statusOf(r);
    const st = e.querySelector(".st"); st.className = "st s-" + cat; flap(st, word);
    e.querySelector(".sz").textContent = r.size || "—";
    e.classList.toggle("err", cat === "error");
    e.classList.toggle("active", cat === "active");
    e.classList.toggle("busy", cat === "active" || cat === "wait");   // no x while it downloads: Cancel first
    if (cat === "active") e.querySelector(".bar i").style.transform = `scaleX(${Math.min(1, r.percent / 100)})`;
    const actKey = cat + (r.exists ? "1" : "0") + (r.path ? "p" : "");
    if (actKey !== rec.cat) {
      if (rec.cat && (cat === "done" || cat === "error") && rec.cat[0] !== cat[0]) e.classList.add("lit");
      rec.cat = actKey;
      const acts = e.querySelector(".acts"); acts.textContent = "";
      for (const [label, fn] of rowActions(r, cat)) { const b = el("button", "textbtn", t(label)); b.onclick = fn; acts.appendChild(b); }
    }
  }
  function updateCounts() {
    const cats = { active: 0, wait: 0, paused: 0, done: 0, error: 0 };
    for (const { data } of state.rows.values()) { const c = statusOf(data)[1]; if (c in cats) cats[c]++; }
    const parts = [];
    for (const [cat, word] of [["active", "in progress"], ["wait", "waiting"], ["paused", "paused"], ["done", "ready"], ["error", "failed"]])
      if (cats[cat]) parts.push(t("{n} " + word, { n: cats[cat] }));
    $("#counts").textContent = parts.join("  ·  ");
    $("#board").classList.toggle("has", state.rows.size > 0);
    mini.later();
  }
  function onJobs(list) { for (const r of list) drawRow(r, !state.rows.has(r.id)); updateCounts(); if (state.libOpen) libRefreshSoon(); }
  function onRowRemoved(id) {
    const rec = state.rows.get(id); if (!rec) return;
    state.rows.delete(id);
    // Rows that came back from the last run carry animation:none (no entrance); clear it, or the
    // leaving animation never runs, animationend never comes and the row stays on screen.
    // The timer is the backstop for any other reason the animation doesn't run.
    const gone = () => { clearTimeout(rec.e._out); rec.e.remove(); };
    if (state.still) gone();
    else { rec.e.style.animation = ""; rec.e.classList.add("out"); rec.e.addEventListener("animationend", gone, { once: true }); rec.e._out = setTimeout(gone, 600); }
    updateCounts();
    if (state.libOpen) libRefreshSoon();
  }

  // ================================================================== LIBRARY
  let libTimer = 0, libAsked = new Set();   // pictures already asked for, so a refresh doesn't fetch them again
  // At most one refresh every 300 ms while downloads run. (It used to restart a 250 ms wait on
  // every progress event, so with several downloads it either never ran or rebuilt the list
  // a few times a second.)
  function libRefreshSoon() { if (libTimer) return; libTimer = setTimeout(() => { libTimer = 0; libRefresh(); }, 300); }
  function setText(node, v) { if (node.textContent !== v) node.textContent = v; }
  function openLibrary() {
    if (state.player.open && !state.player.theater) playerPause();
    state.libOpen = true; state.libLimit = 40; libAsked = new Set();
    $("#v-download").classList.add("libopen"); $("#library").setAttribute("aria-hidden", "false");
    stage.sync(true);
    // library_scan forgets which files were seen on disk: draw again once it has, so a file
    // deleted or moved outside VidGrab shows as gone instead of "On disk"
    libRefresh(); call("library_scan").then(() => { if (state.libOpen) libRefresh(); });
    setTimeout(() => $("#libsearch").focus({ preventScroll: true }), 300);
  }
  function closeLibrary() {
    state.libOpen = false;
    $("#v-download").classList.remove("libopen"); $("#library").setAttribute("aria-hidden", "true");
    stage.sync(true);
  }
  function libStateWord(it) {
    if (it.status === "present") return [t("On disk"), ""];
    if (it.status === "missing") return [t("File is gone"), "missing"];
    if (it.status === "running") return [`${Math.round(it.percent)}%`, ""];
    if (it.status === "paused") return [t("Paused"), ""];
    return [t("Failed"), "missing"];
  }
  function libActions(it) {
    const out = [];
    if (it.status === "present") out.push(["Play", e => playFile(it.path, e.currentTarget.closest(".libitem").querySelector(".libthumb"))], ["Show in folder", () => call("library_reveal", it.id)], ["Delete", () => libDelete(it)]);
    else if (it.status === "missing") out.push(["Download again", () => call("library_redownload", it.id).then(ok => ok && closeLibrary())], ["Find file", () => libFindFile(it)], ["Remove row", () => libDelete(it)]);
    else if (it.status === "running" || it.status === "paused") out.push(["Show in folder", () => call("library_reveal", it.id)]);
    else out.push(["Download again", () => call("library_redownload", it.id).then(ok => ok && closeLibrary())], ["Remove row", () => libDelete(it)]);
    return out;
  }
  // Find files: the videos were moved to another folder. Pick it, and every row that says
  // "File is gone" whose file is in there points at it again.
  let libFinding = false;
  async function libFindFiles() {
    if (libFinding) return; libFinding = true;
    let r = null;
    try { r = await call("library_find_files"); } finally { libFinding = false; }
    state.libFound = r;                       // the check run reads what came back
    if (!r) return;
    await libRefresh();
    let title, body;
    if (!r.missing) { title = t("Nothing was missing"); body = t("Videos in this folder will show in your library too."); }
    else if (!r.found) { title = t("No files found there"); body = t("None of the {n} missing files are in this folder or the folders inside it. Try the folder you moved them to.", { n: r.missing }); }
    else if (!r.left) { title = t("All files found"); body = t(r.found === 1 ? "The missing file is back in your library." : "All {n} missing files are back in your library.", { n: r.found }); }
    else { title = t("Found {found} of {missing}", { found: r.found, missing: r.missing }); body = t(r.left === 1 ? "1 file is still missing. If it was renamed, use Find file on its row." : "{n} files are still missing. If they were renamed, use Find file on their rows.", { n: r.left }); }
    await confirmBox(title, [body, t("Folder: {path}", { path: r.folder })], t("OK"));
  }
  async function libFindFile(it) {
    const r = await call("library_find_file", it.id);
    state.libFound = r;
    if (!r) return;
    await libRefresh();
    toast(r.also ? t("File found, and {n} more in the same folder", { n: r.also }) : t("File found"), 3000);
  }
  async function libDelete(it) {
    const q = await call("library_delete_text", it.id); if (!q) return;
    if (!await confirmBox(q.title, q.body, q.ok, t("Cancel"))) return;
    const r = await call("library_delete", it.id);
    if (!r.ok) { await confirmBox(t("Couldn't delete"), r.why, t("OK")); }
    libRefresh();
  }
  let libSeq = 0;
  async function libRefresh() {
    const my = ++libSeq, f = state.libFilter, t0 = performance.now();
    const have = $$(".libthumb[data-shown]", $("#liblist")).map(th => th.dataset.shown);
    const res = await call("library_list", f.text, f.kind, f.state, f.sort, state.libLimit, have);
    if (my !== libSeq) return;
    const c = res.counts, parts = [t(res.all === 1 ? "{n} item" : "{n} items", { n: res.all })];
    if (c.missing) parts.push(t("{n} gone", { n: c.missing }));
    if (c.running) parts.push(t("{n} downloading", { n: c.running }));
    if (c.paused) parts.push(t("{n} paused", { n: c.paused }));
    setText($("#libcounts"), parts.join("  ·  "));
    $("#libfind").classList.toggle("attn", !!c.missing);   // stands out while files are gone
    const host = $("#liblist"), keep = new Map($$(".libitem", host).map(e => [e.dataset.id, e]));
    const order = [], want = [];
    for (const it of res.items) {
      let e = keep.get(it.id);
      if (!e) {
        e = el("div", "libitem"); e.dataset.id = it.id;
        e.innerHTML = '<div class="libthumb"><svg><use href="#i-play"/></svg></div><div class="libtext"><div class="t1"></div><div class="t2"></div></div><span class="libstate"></span><div class="libacts"></div>';
      } else { keep.delete(it.id); }
      const t1 = e.querySelector(".t1"); setText(t1, it.title); if (t1.title !== it.title) t1.title = it.title;
      setText(e.querySelector(".t2"), [it.site, it.badge, it.size, it.when].filter(Boolean).join("  ·  "));
      const [w, cls] = libStateWord(it); const st = e.querySelector(".libstate"); setText(st, w);
      if (st.className !== "libstate " + cls) st.className = "libstate " + cls;
      const th = e.querySelector(".libthumb");
      if (th.dataset.shown !== it.thumb || !it.thumb) {
        if (it.thumb_src) { th.textContent = ""; const i = el("img"); i.src = it.thumb_src; th.appendChild(i); th.dataset.shown = it.thumb; delete th.dataset.url; }
        else if (it.thumb) { th.dataset.url = it.thumb; if (!libAsked.has(it.thumb)) { libAsked.add(it.thumb); want.push(it.thumb); } }
      }
      const key = it.status + (it.path ? 1 : 0);
      if (e.dataset.acts !== key) {
        e.dataset.acts = key; const a = e.querySelector(".libacts"); a.textContent = "";
        for (const [label, fn] of libActions(it)) { const b = el("button", "textbtn", t(label)); b.onclick = fn; a.appendChild(b); }
      }
      order.push(e);
    }
    // Put the rows in order without emptying the list first: emptying it made the list jump
    // back to the top and re-draw every picture each time a download moved on.
    for (const x of $$(".libempty, .libmore", host)) x.remove();
    for (const e of keep.values()) e.remove();
    let at = host.firstElementChild;
    for (const e of order) {
      if (e === at) { at = at.nextElementSibling; continue; }
      if (e.parentNode !== host) e.style.animation = "";   // only new rows slide in
      else e.style.animation = "none";
      host.insertBefore(e, at);
    }
    if (!res.items.length) host.appendChild(el("div", "libempty", res.all ? t("Nothing matches. Try other words or another filter.") : t("Nothing here yet. Download something and it will show up here.")));
    if (res.total > res.shown) { const m = el("button", "btn libmore", t("Show more")); m.onclick = () => { state.libLimit += 40; libRefresh(); }; host.appendChild(m); }
    if (want.length) call("library_thumbs", want);
    libStats.n++; libStats.worst = Math.max(libStats.worst, Math.round(performance.now() - t0));
  }
  const libStats = { n: 0, worst: 0 };   // the smoke run's view of how often and how long the list refreshes
  function onLibThumb(d) {
    for (const th of $$(".libthumb", $("#liblist"))) if (th.dataset.url === d.url) { th.textContent = ""; const i = el("img"); i.src = d.src; th.appendChild(i); th.dataset.shown = d.url; delete th.dataset.url; }
  }
  function initLibrary() {
    $("#libback").addEventListener("click", closeLibrary);
    $("#libfind").addEventListener("click", libFindFiles);
    let typing = 0;
    $("#libsearch").addEventListener("input", e => { clearTimeout(typing); typing = setTimeout(() => { state.libFilter.text = e.target.value; state.libLimit = 40; libRefresh(); }, 120); });
    const kinds = () => [{ value: "all", label: t("Everything") }, { value: "video", label: t("Video") }, { value: "audio", label: t("Audio") }];
    const states = () => [{ value: "all", label: t("Any state") }, { value: "present", label: t("On disk") }, { value: "missing", label: t("File is gone") }, { value: "running", label: t("Downloading") }, { value: "paused", label: t("Paused") }, { value: "failed", label: t("Failed") }];
    const sorts = () => [{ value: "newest", label: t("Newest first") }, { value: "oldest", label: t("Oldest first") }, { value: "largest", label: t("Largest first") }, { value: "name", label: t("Name") }];
    for (const [id, list, key] of [["#libkind", kinds, "kind"], ["#libstate", states, "state"], ["#libsort", sorts, "sort"]])
      selectBox($(id), list, () => state.libFilter[key], v => { state.libFilter[key] = v; state.libLimit = 40; libRefresh(); });
  }

  // ================================================================== PLAYER
  // The picture is drawn by libmpv into a native window that sits over this page at the
  // rectangle of #stage. Anything that would cover it (a menu, a sheet, a moving view) hides
  // the native window for that moment and the page shows the last frame (#still) instead.
  const stage = (() => {
    let raf = 0, hold = 0, lastKey = "", lastVis = false;
    function covered() {
      if (!state.player.open) return true;
      if (sheets.length || $("#updatecard").classList.contains("on") && overlaps($("#updatecard"))) return true;
      // a preview scrolled partly out of the page (the downloads below it): mpv's window can't be cut
      if (!state.player.theater && state.player.where === "inline") {
        const a = $("#stage").getBoundingClientRect(), pane = $("#stage").closest(".downpane");
        const b = pane && pane.getBoundingClientRect();
        if (b && (a.top < b.top - 1 || a.bottom > b.bottom + 1)) return true;
      }
      if (!state.player.theater && (state.view !== "download" || state.libOpen)) return true;
      if (performance.now() < hold) return true;
      return false;
    }
    function overlaps(e) {
      const a = $("#stage").getBoundingClientRect(), b = e.getBoundingClientRect();
      return !(b.right <= a.left || b.left >= a.right || b.bottom <= a.top || b.top >= a.bottom);
    }
    // An open menu (speed, quality, the gear's) doesn't stop the picture: the native window
    // gets a hole where the menu is, the menu shows through it and the video plays on around it.
    // Its final place, not getBoundingClientRect: the menu may still be growing in.
    function holes(r) {
      if (!menu.isOpen) return [];
      const m = $("#menu"), pad = 4;
      const h = { left: m.offsetLeft - pad, top: m.offsetTop - pad, right: m.offsetLeft + m.offsetWidth + pad, bottom: m.offsetTop + m.offsetHeight + pad };
      if (h.right <= r.left || h.left >= r.right || h.bottom <= r.top || h.top >= r.bottom) return [];
      return [[h.left, h.top, h.right - h.left, h.bottom - h.top]];
    }
    function send() {
      raf = 0;
      const r = $("#stage").getBoundingClientRect();
      const vis = state.player.open && state.player.engine === "mpv" && !covered() && r.width > 20 && r.height > 20;
      const cut = vis ? holes(r) : [];
      const key = [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height), vis, cut.flat().map(Math.round)].join(",");
      if (key === lastKey) return;
      if (!vis && lastVis && state.player.engine === "mpv") still(true);
      lastKey = key; lastVis = vis;
      call("player_rect", r.left, r.top, r.width, r.height, window.devicePixelRatio || 1, vis, cut).then(() => { if (vis) setTimeout(() => still(false), 60); });
    }
    function sync(moving) {
      if (moving) hold = performance.now() + (state.still ? 0 : 420);   // while a view moves, show the still frame
      if (!raf) raf = requestAnimationFrame(send);
      if (moving && !state.still) setTimeout(() => { if (!raf) raf = requestAnimationFrame(send); }, 440);
    }
    // A snapshot takes a moment to arrive. If the video is back on screen by then (full screen
    // and other quick moves hide it for ~0.4 s), the late picture must not be laid over it: that
    // left one frame frozen over the playing video until the player was closed.
    let stillAsked = 0;
    function still(on) {
      const img = $("#still");
      const my = ++stillAsked;
      if (!on) { img.classList.remove("on"); return; }
      if (state.player.state === "playing") call("player_snapshot").then(src => { if (my === stillAsked && !lastVis && src) { img.src = src; img.classList.add("on"); } });
      else if (state.poster && !state.player.file) { img.src = state.poster; img.classList.add("on"); }
    }
    new ResizeObserver(() => sync()).observe($("#stage"));
    window.addEventListener("resize", () => sync());
    return { sync, reset() { lastKey = ""; lastVis = false; } };
  })();

  // ---------------------------------------------------------------- the window's own player
  // The page plays the video in its own <video>: WebView2's Chromium player, drawn with the rest
  // of the window, so it plays smoothly, sits under menus, scrolls with the page and goes full
  // screen without a separate window. HLS goes through hls.js. Python hands over the addresses
  // (always the local relay, which adds the site's headers) and takes over with mpv when a video
  // won't start here (fail).
  const web = (() => {
    const v = $("#vid"), a = $("#vaud");
    let plan = null, hv = null, ha = null, gen = 0, started = false, startAt = 0, wantPaused = false;
    let waiting = false, lastPos = -1, lastMove = 0, loadTimer = 0, failing = false, vol = 100, shown = "";
    const split = () => !!(plan && plan.audio);
    const sound = () => (split() ? a : v);
    const live = () => state.player.engine === "web" && plan;

    function hlsOn(el, url) {
      if (window.Hls && Hls.isSupported()) {
        const my = gen; let tries = 0;
        const h = new Hls({ maxBufferLength: 30, maxMaxBufferLength: 60, backBufferLength: 30, enableWorker: true, startPosition: startAt || -1 });
        h.on(Hls.Events.ERROR, (_, d) => {
          if (my !== gen || !d.fatal) return;
          if (d.type === Hls.ErrorTypes.MEDIA_ERROR && tries++ < 2) { h.recoverMediaError(); return; }
          if (d.type === Hls.ErrorTypes.NETWORK_ERROR && started && tries++ < 3) { h.startLoad(); return; }
          fail("hls: " + d.type + " " + d.details);
        });
        h.loadSource(url); h.attachMedia(el);
        return h;
      }
      el.src = url;                          // a WebView that plays HLS by itself
      return null;
    }
    function drop() {
      clearTimeout(loadTimer);
      for (const h of [hv, ha]) if (h) { try { h.destroy(); } catch (e) { /* already gone */ } }
      hv = ha = null;
      for (const el of [v, a]) { el.pause(); el.removeAttribute("src"); el.load(); }
      for (const t of [...v.querySelectorAll("track")]) { URL.revokeObjectURL(t.src); t.remove(); }
      shown = "";
    }
    function load(p, at = 0, paused = false) {
      drop();
      gen++; plan = p; started = false; failing = false; startAt = at || 0; wantPaused = paused;
      waiting = true; lastPos = -1; lastMove = performance.now();
      v.crossOrigin = a.crossOrigin = "anonymous";   // the relay allows it: snapshots and hls.js may read
      v.muted = split(); a.muted = false;
      const P = state.player;
      for (const el of [v, a]) { el.defaultPlaybackRate = el.playbackRate = Number(P.speed) || 1; }
      sound().volume = Math.max(0, Math.min(1, vol / 100));
      fitBox();
      if (p.hls) hv = hlsOn(v, p.video); else v.src = p.video;
      if (p.audio) { if (p.audio_hls) ha = hlsOn(a, p.audio); else a.src = p.audio; }
      v.classList.add("on");
      const my = gen;
      loadTimer = setTimeout(() => { if (my === gen && !started) fail("nothing to show after " + (p.local ? 10 : 25) + " s"); }, p.local ? 10000 : 25000);
      if (!paused) playBoth();
      emit();
    }
    function playBoth() {
      const go = el => el.play().catch(e => {
        if (e && e.name === "NotAllowedError" && !sound().muted) {
          // the window hasn't been clicked yet (a start with no click): play silently rather than not at all
          sound().muted = true; el.play().catch(() => {}); emit();
        }
      });
      go(v); if (split()) go(a);
    }
    function stop() { gen++; drop(); plan = null; v.classList.remove("on"); }
    async function fail(why) {
      if (!live() || failing) return;
      failing = true;
      const my = gen, pos = started ? v.currentTime : startAt, paused = wantPaused || (started && v.paused);
      if (!plan.local) {
        const again = await call("player_web_retry");
        if (my !== gen) return;
        if (again) { load(again, pos, paused); return; }
      }
      stop();
      const d = await call("player_fallback", pos, paused, why);
      if (my + 1 !== gen || !state.player.open) return;
      if (d) { useMpv(d); return; }
      render({ state: "error" });
    }
    // the picture's shape (the gear menu): the video's own, or stretched to 16:9 / 4:3
    function fitBox() {
      const f = state.player.fit;
      if (!f || f === "-1") { v.style.width = v.style.height = ""; v.style.objectFit = "contain"; return; }
      const [w, h] = f.split(":").map(Number), st = $("#stage"), W = st.clientWidth, H = st.clientHeight;
      const bw = Math.min(W, H * w / h);
      v.style.width = Math.round(bw) + "px"; v.style.height = Math.round(bw * h / w) + "px"; v.style.objectFit = "fill";
    }
    function duration() {
      if (isFinite(v.duration) && v.duration > 0) return v.duration;
      return v.seekable.length ? v.seekable.end(v.seekable.length - 1) : 0;
    }
    function emit() {
      if (!live()) return;
      const pos = v.currentTime || 0, now = performance.now();
      let cache = 0;
      for (let i = 0; i < v.buffered.length; i++) if (v.buffered.start(i) <= pos + 0.5 && v.buffered.end(i) >= pos) cache = v.buffered.end(i) - pos;
      if (v.paused || pos !== lastPos) { lastPos = pos; lastMove = now; }
      const buffering = started && !v.paused && !v.ended && (waiting || v.seeking);
      render({ state: started ? "playing" : "loading", pos, dur: duration(), cache, paused: v.paused || v.ended, eof: v.ended,
        buffering, stalled: started && !v.paused && !v.ended && !buffering && now - lastMove > 4000,
        volume: vol, mute: sound().muted, speed: v.playbackRate, index: state.player.index });
    }
    const on = (el, names, fn) => names.split(" ").forEach(n => el.addEventListener(n, e => { if (live()) fn(e); }));
    on(v, "loadedmetadata", () => {
      if (startAt && !hv && Math.abs(v.currentTime - startAt) > 1) v.currentTime = startAt;
      if (split()) a.currentTime = v.currentTime;
      for (const el of [v, a]) el.playbackRate = Number(state.player.speed) || 1;
      fitBox(); emit();
    });
    on(v, "loadeddata canplay", () => {
      // a file whose picture Chromium can't decode plays its sound over a black box: mpv instead
      if (plan.picture && v.readyState >= 2 && !v.videoWidth) { fail("no picture (its video can't be decoded here)"); return; }
      if (!started && v.readyState >= 2) { started = true; clearTimeout(loadTimer); }
      if (v.readyState >= 3) waiting = false;
      emit();
    });
    on(v, "playing", () => { started = true; waiting = false; clearTimeout(loadTimer); if (split() && a.paused) a.play().catch(() => {}); emit(); });
    on(v, "waiting", () => { waiting = true; if (split()) a.pause(); emit(); });
    on(v, "seeking", () => { waiting = true; if (split()) a.currentTime = v.currentTime; emit(); });
    on(v, "seeked", () => { if (v.readyState >= 3) waiting = false; emit(); });
    on(v, "play", () => { wantPaused = false; if (split()) a.play().catch(() => {}); emit(); });
    on(v, "pause", () => { if (split()) a.pause(); emit(); });
    on(v, "ended", () => { if (split()) a.pause(); emit(); });
    on(v, "ratechange", () => { if (split()) a.playbackRate = v.playbackRate; emit(); });
    on(v, "timeupdate progress durationchange volumechange", emit);
    on(a, "volumechange", emit);
    on(v, "error", () => { const e = v.error; fail("video: " + (e ? e.code + " " + (e.message || "") : "?")); });
    on(a, "error", () => { const e = a.error; fail("sound: " + (e ? e.code + " " + (e.message || "") : "?")); });
    // a double click means full screen, so a single click waits a moment before it pauses
    let clickTimer = 0;
    on(v, "click", () => { clearTimeout(clickTimer); clickTimer = setTimeout(() => onPointer("click"), 230); });
    on(v, "dblclick", () => { clearTimeout(clickTimer); onPointer("dblclick"); });
    setInterval(() => {
      if (!live()) return;
      // the separate sound (YouTube's best qualities come as picture + sound) follows the picture
      if (split() && started && !v.paused && !v.seeking && !waiting) {
        if (Math.abs(a.currentTime - v.currentTime) > 0.25) a.currentTime = v.currentTime;
        if (a.paused) a.play().catch(() => {});
      }
      emit();
    }, 250);
    new ResizeObserver(() => { if (live()) fitBox(); }).observe($("#stage"));

    async function cmd(name, value) {
      if (!plan) return null;
      const s = sound();
      if (name === "toggle") {
        if (v.ended) { v.currentTime = 0; playBoth(); }
        else if (v.paused) { wantPaused = false; playBoth(); }
        else { wantPaused = true; v.pause(); }
      } else if (name === "pause") { wantPaused = true; v.pause(); }
      else if (name === "play") playBoth();
      else if (name === "seek" || name === "nudge") {
        // a video that played to its end starts again from the new place, the way a person expects
        const d = duration(), ended = v.ended, to = name === "seek" ? Number(value) : v.currentTime + Number(value);
        v.currentTime = Math.max(0, Math.min(to, d ? d - 0.25 : 1e9));
        if (ended && !wantPaused) playBoth();
      }
      else if (name === "volume") {
        vol = Math.max(0, Math.min(100, Math.round(Number(value))));
        s.volume = vol / 100; if (vol > 0 && s.muted) s.muted = false;
        remember("volume", vol);
      } else if (name === "mute") s.muted = !s.muted;
      else if (name === "speed") { for (const el of [v, a]) el.defaultPlaybackRate = el.playbackRate = Number(value); call("player_remember", "speed", Number(value)); }
      else if (name === "fit") { fitBox(); call("player_remember", "fit", value); }
      else if (name === "quality") {
        const i = Number(value), pos = v.currentTime, paused = v.paused && started, sub = state.player.subCur;
        const my = gen, p = await call("player_web_quality", i);
        if (my !== gen) return null;
        state.player.index = i;
        if (p) { load(p, pos, paused); if (sub) subtitle(sub); }
        else { stop(); const d = await call("player_fallback", pos, paused, "this quality plays in mpv"); if (d && state.player.open) useMpv(d); }
      } else if (name === "subtitle") await subtitle(value);
      emit();
      return true;
    }
    let remTimer = 0;
    function remember(k, val) { clearTimeout(remTimer); remTimer = setTimeout(() => call("player_remember", k, val), 400); }
    async function subtitle(name) {
      const text = await call("player_web_sub", name);
      for (const t of [...v.querySelectorAll("track")]) { URL.revokeObjectURL(t.src); t.remove(); }
      shown = "";
      if (!text) return;
      const t = document.createElement("track");
      t.kind = "subtitles"; t.default = true; t.label = name;
      t.src = URL.createObjectURL(new Blob([text], { type: "text/vtt" }));
      v.appendChild(t);
      t.addEventListener("load", () => { t.track.mode = "showing"; });
      t.track.mode = "showing"; shown = name;
    }
    function stats() {
      const q = v.getVideoPlaybackQuality ? v.getVideoPlaybackQuality() : null;
      return q ? { frame_drop_count: q.droppedVideoFrames, decoder_frame_drop_count: 0, vo_delayed_frame_count: 0,
        total_frames: q.totalVideoFrames, engine: "web", time_pos: v.currentTime, width: v.videoWidth, height: v.videoHeight } : null;
    }
    function snapshot() {
      try {
        if (!v.videoWidth) return "";
        const c = document.createElement("canvas"), w = Math.min(640, v.videoWidth);
        c.width = w; c.height = Math.round(w * v.videoHeight / v.videoWidth);
        c.getContext("2d").drawImage(v, 0, 0, c.width, c.height);
        return c.toDataURL("image/jpeg", 0.7);
      } catch (e) { return ""; }
    }
    return { load, stop, cmd, stats, snapshot, fitBox, setVolume(x) { vol = Math.round(Number(x) || 0); }, get el() { return v; }, get plan() { return plan; } };
  })();
  function cmd(name, value) { return state.player.engine === "web" ? web.cmd(name, value) : call("player_cmd", name, value); }
  function playerStats() { return state.player.engine === "web" ? web.stats() : call("player_stats"); }
  function playerSnapshot() { return state.player.engine === "web" ? web.snapshot() : call("player_snapshot"); }
  // the window's player gave up on this video: mpv carries on in its own window over #stage
  function useMpv(d) {
    const P = state.player;
    P.engine = "mpv"; P.state = "loading";
    chromeLook();
    if (P.where === "inline" && !P.theater) sizeInline();
    if (d.labels) { P.labels = d.labels; P.index = d.index; $("#pquality").textContent = d.labels.length > 1 ? d.labels[d.index] : ""; }
    $("#stagespin").classList.add("on"); stageMsg("");
    stage.reset(); stage.sync(true);
  }

  function mountPlayer(where) {
    const p = $("#player");
    const host = where === "theater" ? $("#theaterhost") : $("#inlinehost");
    if (p.parentElement !== host) host.appendChild(p);
    p.classList.remove("parked");
    state.player.where = where;
  }
  // The preview grows to a 16:9 player beside the details. The page scrolls while it plays
  // (the downloads sit under it at full size, the "Downloads" button jumps there), so the player
  // only has to fit the window: never so tall that its control bar is cut off.
  const PW_MIN = 540;                     // the compact control bar fits from here
  function sizeInline() {
    // the window's own player lays its controls over the picture; mpv's bar sits under it
    const bar = state.player.engine === "web" ? 0 : 66;
    const wrap = $("#stub"), w = wrap.clientWidth - 24;
    let pw = Math.max(320, Math.min(Math.round(w * 0.62), 880));
    const pane = wrap.closest(".downpane");
    if (pane) {
      // the whole player, control bar included, fits under the pass bar without scrolling
      const top = wrap.getBoundingClientRect().top - pane.getBoundingClientRect().top + pane.scrollTop;
      const maxPh = pane.clientHeight - top - 24;
      pw = Math.max(Math.min(PW_MIN, w), Math.min(pw, Math.floor((maxPh - bar) * 16 / 9)));
    }
    const ph = Math.round(pw * 9 / 16) + bar;
    wrap.style.setProperty("--pw", pw + "px"); wrap.style.setProperty("--ph", ph + "px");
    wrap.classList.toggle("compact", pw < 660);
  }
  // the button that jumps between the playing preview and the downloads under it
  const jump = (() => {
    const pane = () => $("#v-download .downpane"), btn = $("#jump");
    let raf = 0;
    // While a preview plays, the card's own "Downloads" button (#todl) takes the page down to the
    // downloads; once the video has scrolled out of sight, a floating button brings it back. The
    // floating one never shows over the player itself, so it can't cover its controls.
    function place() {
      raf = 0;
      const p = pane(), watching = state.player.open && state.player.where === "inline" && !state.player.theater;
      mini.later();
      const scrolls = !!p && p.scrollHeight > p.clientHeight + 8;
      $("#todl").hidden = !watching || !scrolls;
      if (!watching || !scrolls) { btn.hidden = true; return; }
      const st = $("#stage").getBoundingClientRect(), box = p.getBoundingClientRect();
      btn.hidden = st.bottom > box.top + 90;             // most of the video is still in view
    }
    function later() { if (!raf) raf = requestAnimationFrame(place); }
    const go = down => {
      const p = pane(), box = p.getBoundingClientRect();
      // back up: the whole card in view, or as much as needed to show its control bar
      const back = Math.max(0, $("#stub").getBoundingClientRect().bottom - box.top + p.scrollTop + 12 - p.clientHeight);
      p.scrollTo({ top: down ? $(".boardhead").offsetTop - 16 : back, behavior: state.still ? "auto" : "smooth" });
    };
    btn.addEventListener("click", () => go(false));
    $("#todl").addEventListener("click", () => go(true));
    // mpv's own window (a video only it can play) follows the page as it scrolls
    const onScroll = () => { later(); if (state.player.open && state.player.engine === "mpv") stage.sync(); };
    requestAnimationFrame(() => { const p = pane(); if (p) { p.addEventListener("scroll", onScroll, { passive: true }); new ResizeObserver(later).observe(p); } });
    // a window too short for the whole card: scroll just enough to show the control bar
    function reveal() {
      const p = pane(); if (!p || !state.player.open || state.player.theater) return;
      const over = $("#stub").getBoundingClientRect().bottom + 12 - p.getBoundingClientRect().bottom;
      if (over > 0) p.scrollTo({ top: p.scrollTop + over, behavior: state.still ? "auto" : "smooth" });
    }
    return { later, reveal, down: () => go(true), top() { const p = pane(); if (p) p.scrollTo({ top: 0 }); } };
  })();
  // The downloads in a short list beside a playing preview (newest first), so they are in
  // sight while watching; a click on one goes down to the full board.
  const mini = (() => {
    let timer = 0;
    function draw() {
      timer = 0;
      const box = $("#minidl"), watching = state.player.open && state.player.where === "inline" && !state.player.theater;
      box.hidden = !watching;
      if (!watching) return;
      const list = Array.from(state.rows.values()).filter(x => x.data).sort((a, b) => b.seq - a.seq);
      $("#minidln").textContent = list.length ? String(list.length) : "";
      const host = $("#minidlrows"); host.textContent = "";
      if (!list.length) { host.appendChild(el("div", "steel small", t("Nothing downloading yet."))); return; }
      for (const { data: r } of list.slice(0, 30)) {
        const [word, cat] = statusOf(r);
        const row = el("div", "mrow"); row.dataset.id = r.id; row.title = r.title || r.url;
        row.appendChild(el("span", "mt", r.title || r.url));
        row.appendChild(el("span", "ms s-" + cat, word));
        if (cat === "active") { const b = el("div", "mb"); const i = el("i"); i.style.transform = `scaleX(${Math.min(1, (r.percent || 0) / 100)})`; b.appendChild(i); row.appendChild(b); }
        row.onclick = () => jump.down();
        host.appendChild(row);
      }
    }
    return { later() { if (!timer) timer = setTimeout(draw, 120); }, draw };
  })();
  let watchOpening = false;
  async function watchPreview() {
    if (!state.playable || watchOpening) return;
    watchOpening = true;
    let d;
    try { d = await call("player_open"); } finally { watchOpening = false; }
    if (!d) { toast(t("This video won't stream here. You can still download it."), 3600); return; }
    state.player.file = false;
    openPlayerUi(d, "inline");
  }
  // The big view grows out of the picture that was clicked and shrinks back into it. Only
  // transform moves (the fade is the stylesheet's), so nothing is laid out again on the way.
  const THEATER_MS = 260;
  let theaterFrom = null, theaterGen = 0;
  function theaterZoom(out) {
    if (state.still) return;
    const r = theaterFrom && theaterFrom.isConnected ? theaterFrom.getBoundingClientRect() : null;
    const seen = r && r.width && r.bottom > 0 && r.top < innerHeight;
    const small = seen ? `translate(${r.left}px, ${r.top}px) scale(${r.width / innerWidth}, ${r.height / innerHeight})`
      : `translate(${innerWidth * 0.03}px, ${innerHeight * 0.03}px) scale(.94)`;
    $("#theater").animate({ transform: out ? ["none", small] : [small, "none"] },
      { duration: THEATER_MS, easing: out ? "cubic-bezier(.4, 0, .2, 1)" : "cubic-bezier(.16, 1, .3, 1)" });
  }
  async function playFile(path, from) {
    const gen = ++theaterGen;
    theaterFrom = from || null;
    $("#theater").classList.add("on");      // answer the click at once; the video follows
    theaterZoom(false);
    const d = await call("player_file", path);
    if (gen !== theaterGen) return;
    if (!d) {                               // opened in Windows' own player instead
      if (!state.player.theater) $("#theater").classList.remove("on");
      return;
    }
    state.player.file = true;
    openPlayerUi(d, "theater");
    const picture = theaterFrom && theaterFrom.querySelector("img");
    if (picture) {                          // its picture stands in until the video runs
      const img = $("#still");
      img.src = picture.src; img.dataset.poster = "1"; img.classList.add("on");
    }
  }
  function openPlayerUi(d, where) {
    Object.assign(state.player, { open: true, state: "loading", labels: d.labels, index: d.index, subs: d.subs || [], audio: [], speed: d.speed, fit: d.fit, dur: 0, pos: 0,
      engine: d.engine || "mpv", subCur: null, audioCur: null, paused: false });
    web.setVolume(d.volume);
    if (state.player.engine === "web") web.load(d.web, 0, false); else web.stop();
    $("#pquality").textContent = d.labels.length > 1 ? d.labels[d.index] : "";
    $("#pspeed").textContent = fmtSpeed(d.speed);
    setVolume(d.volume, false);
    $("#still").classList.remove("on"); delete $("#still").dataset.poster;
    stageMsg(""); $("#stagespin").classList.add("on");
    if (where === "theater") enterTheater(true);
    else {
      sizeInline(); mountPlayer("inline");
      $("#stub").classList.add("watching");
      $("#v-download .downpane").classList.add("watching");
      jump.top(); setTimeout(() => { jump.reveal(); jump.later(); }, 450);
      $("#watch").textContent = t("Hide preview");
      stage.sync(true);
    }
  }
  function playerPause() { if (state.player.open) cmd("pause"); }
  function playerClose() {
    if (!state.player.open) return;
    if (state.player.theater) leaveTheater(true);
    state.player.open = false; state.player.state = "idle";
    web.stop();
    $("#stub").classList.remove("watching");
    $("#v-download .downpane").classList.remove("watching");
    jump.later();
    $("#watch").textContent = t("Watch preview");
    stage.reset(); stage.sync();
    call("player_stop");
  }
  function enterTheater(file) {
    state.player.theater = true;
    $("#pclose").hidden = !file;
    mountPlayer("theater");
    $("#theater").classList.add("on");
    // a library file opens inside the window (the full-screen button is one click away): the
    // window jumping to full screen cut across the animation. A preview's button still fills it.
    if (!file) setFull(true, false);
    stage.sync(true);
    jump.later();
  }
  // The window's own full screen. A file from the library only ever plays in this big view, so
  // its full-screen button just leaves or re-enters full screen and the video goes on (it used
  // to close the video).
  function setFull(on, sync = true) {
    state.player.full = on;
    $("#pfull").querySelector("use").setAttribute("href", on ? "#i-unfull" : "#i-full");
    call("fullscreen", on);
    if (sync) stage.sync(true);
  }
  function leaveTheater(closing) {
    const gen = ++theaterGen;
    if (!state.player.theater) { $("#theater").classList.remove("on"); return; }
    if (state.player.full) theaterFrom = null;   // the window is changing size: the rows move
    theaterZoom(true);
    state.player.theater = false; state.player.full = false;
    $("#theater").classList.remove("on");
    $("#pfull").querySelector("use").setAttribute("href", "#i-full");
    call("fullscreen", false);
    if (state.player.file || closing) {
      const wait = state.still ? 0 : THEATER_MS;
      setTimeout(() => { if (!state.player.theater) $("#player").classList.add("parked"); }, wait);
      if (state.player.file && !closing) {
        // the last frame stays on screen while it shrinks; the player stops after that
        playerPause();
        setTimeout(() => { if (gen === theaterGen) playerClose(); }, wait);
        stage.sync(true);
        return;
      }
    } else { mountPlayer("inline"); }
    stage.sync(true);
    jump.later();
  }
  function stageMsg(text) { const m = $("#stagemsg"); m.textContent = text; m.classList.toggle("on", !!text); }
  const fmtSpeed = v => (Number(v) === 1 ? "1×" : `${Number(v)}×`);

  // mpv's news, from Python (the window's own player reports through render directly)
  function onPlayer(c) { if (state.player.engine === "mpv") render(c); }
  function render(c) {
    const p = state.player; if (!p.open) return;
    p.state = c.state;
    const still = $("#still");
    if (still.dataset.poster && (c.state === "playing" || c.state === "paused" || c.state === "error")) {
      delete still.dataset.poster; still.classList.remove("on");
    }
    chromeLook(c);
    if (c.state === "error") {
      $("#stagespin").classList.remove("on");
      stageMsg(p.file ? t("This file can't be played. It may be damaged or not a video.") : t("This video won't stream here. You can still download it."));
      return;
    }
    if (c.state === "idle") return;
    p.paused = !!c.paused; p.mute = !!c.mute;
    const loading = c.state === "loading" || c.buffering;
    $("#stagespin").classList.toggle("on", loading);
    stageMsg("");
    if (c.dur != null) p.dur = c.dur || 0;
    if (!seeking) p.pos = c.pos || 0;
    $("#ptime").textContent = `${fmtTime(p.pos)} / ${fmtTime(p.dur)}`;
    $("#pstate").textContent = c.buffering ? t("Buffering…") : c.stalled ? t("Stalled…") : "";
    const icon = c.eof ? "#i-replay" : c.paused ? "#i-play" : "#i-pause";
    $("#pplay use").setAttribute("href", icon);
    const f = p.dur ? Math.min(1, p.pos / p.dur) : 0, b = p.dur ? Math.min(1, (p.pos + (c.cache || 0)) / p.dur) : 0;
    if (!seeking) { $("#seek .played").style.transform = `scaleX(${f})`; placeKnob($("#seek .knob"), $("#seek"), f); }
    $("#seek .buf").style.transform = `scaleX(${b})`;
    if (!volDrag) setVolume(c.mute ? 0 : c.volume, c.mute);
    if (c.speed) $("#pspeed").textContent = fmtSpeed(c.speed);
    if (typeof c.index === "number" && p.labels.length > 1) $("#pquality").textContent = p.labels[c.index];
  }
  function placeKnob(knob, bar, f) {
    const w = bar.clientWidth; const x = rtl() ? w * (1 - f) : w * f;
    knob.style.transform = (knob.parentElement.matches(":hover") || bar.classList.contains("drag") ? "" : "") + `translateX(${x}px)`;
    knob.style.left = "0";
    knob.style.translate = `${x}px 0`;
    knob.style.transform = "";
  }
  function setVolume(v, mute) {
    const f = Math.max(0, Math.min(1, (mute ? 0 : v) / 100));
    $("#pvol .track i").style.transform = `scaleX(${f})`;
    placeKnob($("#pvol .knob"), $("#pvol"), f);
    $("#pmute use").setAttribute("href", f === 0 ? "#i-mute" : "#i-vol");
  }
  function frac(e, bar) {
    const r = bar.getBoundingClientRect();
    let f = (e.clientX - r.left) / r.width; if (rtl()) f = 1 - f;
    return Math.max(0, Math.min(1, f));
  }
  let seeking = false, volDrag = false;
  function initPlayer() {
    const seek = $("#seek");
    seek.addEventListener("pointermove", e => {
      const f = frac(e, seek), tip = $("#seektip");
      tip.textContent = fmtTime(f * state.player.dur);
      const r = seek.getBoundingClientRect(); tip.style.left = Math.max(0, Math.min(e.clientX - r.left - 20, r.width - 44)) + "px";
      if (seeking) { $("#seek .played").style.transform = `scaleX(${f})`; placeKnob($("#seek .knob"), seek, f); state.player.pos = f * state.player.dur; $("#ptime").textContent = `${fmtTime(state.player.pos)} / ${fmtTime(state.player.dur)}`; }
    });
    seek.addEventListener("pointerdown", e => { seeking = true; seek.classList.add("drag"); seek.setPointerCapture(e.pointerId); seek.dispatchEvent(new PointerEvent("pointermove", e)); });
    const endSeek = e => { if (!seeking) return; seeking = false; seek.classList.remove("drag"); if (state.player.dur) cmd("seek", frac(e, seek) * state.player.dur); };
    seek.addEventListener("pointerup", endSeek); seek.addEventListener("pointercancel", () => { seeking = false; seek.classList.remove("drag"); });
    const vol = $("#pvol");
    const volAt = e => { const f = frac(e, vol); setVolume(f * 100, false); cmd("volume", Math.round(f * 100)); };
    vol.addEventListener("pointerdown", e => { volDrag = true; vol.setPointerCapture(e.pointerId); volAt(e); });
    vol.addEventListener("pointermove", e => { if (volDrag) volAt(e); });
    vol.addEventListener("pointerup", () => { volDrag = false; });
    vol.addEventListener("wheel", e => { e.preventDefault(); cmd("volume", Math.max(0, Math.min(100, Math.round(currentVol() + (e.deltaY < 0 ? 5 : -5))))); }, { passive: false });
    $("#pplay").onclick = () => cmd("toggle");
    $("#bigplay").onclick = () => { flash("#i-play"); cmd("toggle"); };
    for (const kind of ["pointermove", "pointerdown", "wheel"]) $("#player").addEventListener(kind, wake, { passive: true });
    $("#player").addEventListener("pointerleave", () => { if (state.player.open && state.player.engine === "web" && !state.player.paused) { clearTimeout(idleTimer); idleTimer = setTimeout(goIdle, 600); } });
    document.addEventListener("keydown", () => { if (state.player.open) wake(); });
    $("#pback").onclick = () => cmd("nudge", -10);
    $("#pfwd").onclick = () => cmd("nudge", 10);
    $("#pmute").onclick = () => cmd("mute");
    $("#pfull").onclick = toggleFull;
    $("#pclose").onclick = () => leaveTheater();
    $("#watch").onclick = () => { if (state.player.open && !state.player.theater && state.player.where === "inline") playerClose(); else watchPreview(); };
    $("#pspeed").onclick = e => menu.open(e.currentTarget, B.speeds.map(v => ({ value: v, label: fmtSpeed(v) })), state.player.speed, v => { state.player.speed = v; cmd("speed", v); }, { dark: true, up: true });
    $("#pquality").onclick = e => menu.open(e.currentTarget, state.player.labels.map((l, i) => ({ value: i, label: l })), state.player.index, v => { state.player.index = v; cmd("quality", v); }, { dark: true, up: true });
    $("#pgear").onclick = e => {
      const p = state.player, list = [{ head: t("Picture shape") }];
      B.fits.forEach(([label, v]) => list.push({ value: "fit:" + v, label, on: p.fit === v }));
      if (p.audio.length > 1) { list.push({ head: t("Audio track") }); p.audio.forEach(a => list.push({ value: "aud:" + a, label: a, on: p.audioCur === a })); }
      if (p.subs.length > 1) { list.push({ head: t("Subtitles") }); p.subs.forEach(s => list.push({ value: "sub:" + s, label: s, on: (p.subCur || p.subs[0]) === s })); }
      menu.open(e.currentTarget, list, null, v => {
        const [k, ...rest] = String(v).split(":"); const val = rest.join(":");
        if (k === "fit") { p.fit = val; cmd("fit", val); }
        else if (k === "aud") { p.audioCur = val; cmd("audio", val); }
        else if (k === "sub") { p.subCur = val; cmd("subtitle", val); }
      }, { dark: true, up: true });
    };
    document.addEventListener("keydown", e => {
      if (!state.player.open || sheets.length || menu.isOpen) return;
      const tag = (document.activeElement && document.activeElement.tagName) || "";
      if (tag === "INPUT" || tag === "TEXTAREA") return;
      if (!state.player.theater && (state.view !== "download" || state.libOpen)) return;
      const k = e.key, back = rtl() ? 5 : -5;
      const map = {
        " ": () => cmd("toggle"), k: () => cmd("toggle"), K: () => cmd("toggle"),
        ArrowLeft: () => cmd("nudge", back), ArrowRight: () => cmd("nudge", -back),
        ArrowUp: () => cmd("volume", Math.min(100, currentVol() + 5)), ArrowDown: () => cmd("volume", Math.max(0, currentVol() - 5)),
        f: toggleFull, F: toggleFull, m: () => cmd("mute"), M: () => cmd("mute"),
        Escape: () => { if (state.player.theater && state.player.file && state.player.full) setFull(false); else if (state.player.theater) leaveTheater(); },
      };
      if (map[k]) { e.preventDefault(); map[k](); }
    });
  }
  function currentVol() { const tr = $("#pvol .track i").style.transform.match(/[\d.]+/); return tr ? parseFloat(tr[0]) * 100 : 100; }
  function toggleFull() {
    const p = state.player;
    if (p.theater && p.file) setFull(!p.full);
    else if (p.theater) leaveTheater(); else enterTheater(false);
  }
  function onPointer(kind) {
    if (kind === "click") { flash(state.player.paused ? "#i-play" : "#i-pause"); cmd("toggle"); }
    else if (kind === "dblclick") toggleFull();
  }
  // the play or pause sign that pops in the middle of the picture for a click on it
  function flash(icon) {
    const f = $("#flash"); if (state.still || state.player.engine !== "web") return;
    f.querySelector("use").setAttribute("href", icon);
    f.classList.remove("go"); void f.offsetWidth; f.classList.add("go");
  }
  // overlay: controls over the picture (the window's own player); paused: the big play button;
  // idle: playing and the mouse hasn't moved for a while, so the controls step aside
  let idleTimer = 0;
  function chromeLook(c) {
    const p = state.player, el = $("#player"), web = p.engine === "web";
    el.classList.toggle("overlay", web);
    const loading = !c || c.state === "loading" || c.buffering || c.state === "error";
    el.classList.toggle("paused", web && !!c && !!c.paused && !loading);
    if (!web || !c || c.paused || loading) { el.classList.remove("idle"); clearTimeout(idleTimer); idleTimer = 0; }
    else if (!idleTimer && !el.classList.contains("idle")) idleTimer = setTimeout(goIdle, 2600);
  }
  function goIdle() {
    idleTimer = 0;
    const p = state.player, el = $("#player");
    if (!p.open || p.engine !== "web" || p.paused) return;
    // not while a menu of the player is open, a bar is being dragged or the mouse is on the controls
    if ($("#menu").classList.contains("on") || $("#chrome").matches(":hover") || $("#seek").classList.contains("drag")) { idleTimer = setTimeout(goIdle, 1500); return; }
    el.classList.add("idle");
  }
  function wake() {
    const el = $("#player"); el.classList.remove("idle");
    clearTimeout(idleTimer); idleTimer = 0;
    if (state.player.open && state.player.engine === "web" && !state.player.paused) idleTimer = setTimeout(goIdle, 2600);
  }

  // ================================================================== AUDIO LAB
  const lab = (() => {
    const L = { file: null, mode: "Split", how: "parts", parts: 2, every: 10, level: "medium", format: "mp3", kbps: 192, busy: false, finished: new Set(), cards: new Map(), shown: 30, plan: null, outDir: null, jobId: null };
    const LEVEL_WORDS = { light: ["High", "Hard to tell from the original."], medium: ["Medium", "Good for music."], small: ["Small", "Speech and casual music."], tiny: ["Tiny", "Speech only, one channel."] };
    const FORMAT_WORDS = { mp3: "Plays everywhere", m4a: "Small, good quality", aac: "Plain AAC", ogg: "Open format", opus: "Best for speech", flac: "Lossless, large", wav: "Uncompressed, largest", wma: "Older Windows players", aiff: "Uncompressed, Apple" };
    let placeHow = null;

    function init() {
      const lb = B.lab; L.outDir = lb.out_dir;
      $("#labchoose").onclick = choose; $("#labchange").onclick = choose;
      $("#labremove").onclick = () => { L.file = null; drawFile(); plan(); };
      $("#labplay").onclick = () => L.file && playFile(L.file.path);
      $$(".tooltile").forEach(b => b.onclick = () => setMode(b.dataset.mode));
      placeHow = toggle($("#splithow"), L.how, v => { L.how = v; drawChips(); plan(); });
      $("#laboutchange").onclick = () => call("lab_out_dir", true).then(r => { L.outDir = r.dir; drawOut(); });
      $("#laboutreset").onclick = () => call("lab_out_dir", false).then(r => { L.outDir = r.dir; drawOut(); });
      $("#labgo").onclick = go;
      $("#sessclear").onclick = async () => { if (await confirmBox(t("Clear the list?"), t("The files stay where they are. Only this list is cleared."), t("Clear list"), t("Cancel"))) { await call("lab_clear"); loadCards(); } };
      $("#sessmore").onclick = () => { L.shown += 30; loadCards(); };
      drawChips(); drawLevels(); drawFormats(); drawKbps(); drawOut(); setMode(L.mode, true); drawFile(); plan();
      drawGo(); loadCards();
    }
    function onShow() { if (placeHow) requestAnimationFrame(() => placeHow(L.how, true)); }
    async function choose() {
      const p = await call("lab_choose"); if (!p) return;
      const r = await call("lab_read", p);
      if (!r.ok) { status(r.why, true); return; }
      if (!r.has_audio) { status(t("This file has no sound to work on."), true); return; }
      L.file = r; status(""); drawFile(); drawFormats(); plan();
    }
    function drawFile() {
      const f = L.file;
      $("#fileempty").hidden = !!f; $("#filefull").hidden = !f;
      if (f) { $("#filename").textContent = f.name; $("#filename").title = f.path; $("#filefacts").textContent = f.facts.join("  ·  "); }
      drawChips(); drawOut();
    }
    function setMode(m, instant) {
      L.mode = m;
      $$(".tooltile").forEach(b => b.classList.toggle("on", b.dataset.mode === m));
      $$(".toolbody").forEach(b => b.classList.toggle("on", b.dataset.mode === m));
      if (m === "Split" && placeHow) requestAnimationFrame(() => placeHow(L.how, true));
      drawGo();
    }
    function chip(label, on, disabled, fn) { const b = el("button", on ? "on" : "", label); b.disabled = !!disabled; b.onclick = fn; return b; }
    function drawChips() {
      const host = $("#partchips"); host.textContent = "";
      const dur = L.file && L.file.duration;
      $("#partslabel").textContent = t(L.how === "every" ? "ONE PART EVERY" : "NUMBER OF PARTS");
      if (L.how === "parts") {
        for (const n of B.lab.parts) host.appendChild(chip(String(n), n === L.parts, dur && dur / n < 1, () => { L.parts = n; drawChips(); plan(); }));
      } else {
        for (const m of B.lab.every) host.appendChild(chip(t("{n} min", { n: m }), m === L.every, dur && (m * 60 >= dur || dur / (m * 60) > 24), () => { L.every = m; drawChips(); plan(); }));
      }
    }
    function drawLevels(est) {
      const host = $("#levels"); host.textContent = "";
      for (const lv of Object.keys(LEVEL_WORDS)) {
        const b = el("button", "opt" + (lv === L.level ? " on" : ""));
        b.appendChild(el("b", null, t(LEVEL_WORDS[lv][0])));
        b.appendChild(el("span", null, `${B.lab.levels[lv]} kbps`));
        b.appendChild(el("span", null, est && est[lv] ? est[lv] : t(LEVEL_WORDS[lv][1])));
        b.onclick = () => { L.level = lv; drawLevels(est); };
        host.appendChild(b);
      }
    }
    function drawFormats() {
      const host = $("#fmts"); host.textContent = "";
      const have = L.file && L.file.formats;
      for (const f of B.lab.formats) {
        const b = el("button", "opt" + (f === L.format ? " on" : ""));
        const ok = !have || have.includes(f);
        b.appendChild(el("b", null, f.toUpperCase()));
        b.appendChild(el("span", null, ok ? t(FORMAT_WORDS[f] || "") : t("Not in this ffmpeg")));
        b.disabled = !ok;
        b.onclick = () => { L.format = f; drawFormats(); drawKbps(); };
        host.appendChild(b);
      }
    }
    function drawKbps() {
      const host = $("#kbpschips"); host.textContent = "";
      const lossless = B.lab.lossless.includes(L.format);
      for (const k of B.lab.kbps) host.appendChild(chip(`${k} kbps`, k === L.kbps, lossless, () => { L.kbps = k; drawKbps(); }));
      $("#kbpsnote").textContent = lossless ? t("Lossless: every detail is kept, so there is no quality to pick.") : "";
    }
    function drawOut() {
      $("#labout").textContent = L.outDir || (L.file ? t("Next to the original file") + "  ·  " + L.file.dir : t("Next to the original file"));
      $("#labout").title = L.outDir || (L.file && L.file.dir) || "";
      $("#laboutreset").hidden = !L.outDir;
    }
    let planSeq = 0;
    async function plan() {
      const f = L.file, my = ++planSeq;
      const grid = $("#partsgrid");
      if (!f || !f.duration) {
        grid.textContent = ""; $("#planlabel").textContent = "";
        $("#splitnote").textContent = t("Choose a file to see its parts here. Each part can be saved on its own.");
        drawLevels(); return;
      }
      const r = await call("lab_plan", f.duration, L.how, L.parts, L.every, f.size, f.ext, f.bitrate || 0);
      if (my !== planSeq) return;
      drawLevels(r.levels);
      grid.textContent = "";
      if (!r.plan) { $("#planlabel").textContent = ""; $("#splitnote").textContent = r.error || ""; return; }
      const n = r.plan.length;
      $("#planlabel").textContent = t("{n} parts · press one to save just that part", { n });
      $("#splitnote").textContent = "";
      r.plan.forEach(([s, ln, a, b, len, size], i) => {
        const p = el("div", "part"); p.style.animationDelay = Math.min(i * 18, 200) + "ms";
        p.appendChild(el("b", null, t("Part {i} of {n}", { i: i + 1, n })));
        p.appendChild(el("span", null, `${a} – ${b}`));
        p.appendChild(el("span", null, size ? t("{t} long · ≈ {size}", { t: len, size }) : t("{t} long", { t: len })));
        const save = el("button", "textbtn", t("Save this part")); save.onclick = () => go([i + 1], n);
        p.appendChild(save); grid.appendChild(p);
      });
    }
    function drawGo() { const b = $("#labgo"); b.classList.toggle("busy", L.busy); b.querySelector(".lbl").textContent = L.busy ? t("Cancel") : t(L.mode); }
    function status(text, err) {
      const pr = $("#labprog"); $("#labstatus").textContent = text || ""; $("#labstatus").classList.toggle("err", !!err);
      pr.classList.toggle("msg", !!text && !L.busy); pr.classList.toggle("on", L.busy);
    }
    async function go(only, total) {
      if (L.busy) { call("lab_cancel"); status(t("Cancelling…")); return; }
      if (!L.file) { status(t("Choose a file first."), true); return; }
      const params = { path: L.file.path, mode: L.mode, how: L.how, parts: L.parts, every: L.every, level: L.level, format: L.format, kbps: L.kbps };
      if (Array.isArray(only)) { params.only = only; params.total = total; }
      const r = await call("lab_go", params);
      if (!r.ok) { status(r.why, true); return; }
      if (L.finished.has(r.card.id)) return;     // it already ended before this call came back
      L.busy = true; L.jobId = r.card.id; drawGo();
      $("#labprog .bar i").style.transform = "scaleX(0)";
      status(t("Working…"));
      addCard(r.card, true);
    }
    function onProgress(d) {
      if (d.id === L.jobId) { $("#labprog .bar i").style.transform = `scaleX(${d.p})`; status(t("Working…") + `  ${Math.round(d.p * 100)}%`); }
      const c = L.cards.get(d.id); if (c) { c.querySelector(".pill").textContent = t("Working {p}%", { p: Math.round(d.p * 100) }); c.querySelector(".bar i").style.transform = `scaleX(${d.p})`; }
    }
    function onDone(card) {
      L.finished.add(card.id);
      if (card.id === L.jobId) { L.busy = false; L.jobId = null; drawGo(); status(card.message, card.status === "failed"); }
      addCard(card, false);
    }
    async function loadCards() {
      const r = await call("lab_cards", 0, L.shown);
      $("#sesslist").textContent = ""; L.cards.clear();
      r.cards.forEach(c => addCard(c, false, true));
      $("#sessmore").hidden = r.total <= L.shown;
      sessHead(r.total);
    }
    function sessHead(n) {
      n = n == null ? L.cards.size : n;
      $("#sesslabel").textContent = t("SESSIONS") + (n ? `  ${n}` : "");
      $("#sessempty").hidden = n > 0; $("#sessclear").hidden = !n;
    }
    function pillText(c) { return c.status === "running" ? t("Working {p}%", { p: Math.round((c.progress || 0) * 100) }) : t({ done: "Done", failed: "Failed", cancelled: "Cancelled" }[c.status] || "Done"); }
    function addCard(c, top, append) {
      let e = L.cards.get(c.id); const open = e && e.classList.contains("open");
      const n = el("div", "scard" + (open ? " open" : ""));
      n.innerHTML = '<button class="scard-head"><svg class="disc"><use href="#i-wave"/></svg><div class="scard-text"><div class="t1"></div><div class="t2"></div></div><span class="pill"></span><span class="when"></span><svg class="chev"><use href="#i-chev"/></svg></button><div class="bar"><i></i></div><div class="scard-body"><div><div class="scard-in"></div></div></div>';
      n.querySelector(".t1").textContent = c.name; n.querySelector(".t1").title = c.src;
      n.querySelector(".t2").textContent = c.summary;
      const pill = n.querySelector(".pill"); pill.textContent = pillText(c); pill.className = "pill " + c.status;
      n.querySelector(".when").textContent = c.when;
      n.querySelector(".bar").hidden = c.status !== "running";
      n.querySelector(".bar i").style.transform = `scaleX(${c.progress || 0})`;
      n.querySelector(".scard-head").onclick = () => n.classList.toggle("open");
      fillCard(n.querySelector(".scard-in"), c);
      if (e) { n.style.animation = "none"; e.replaceWith(n); }
      else if (append) $("#sesslist").appendChild(n);
      else $("#sesslist").prepend(n);
      L.cards.set(c.id, n);
      sessHead(Math.max(L.cards.size, top ? L.cards.size : 0));
    }
    function fillCard(box, c) {
      const dl = el("dl", "facts");
      const tool = { split: "Split", compress: "Compress", convert: "Convert" }[c.tool] || c.tool;
      for (const [k, v] of [["TOOL", c.settings_text || t(tool)], ["FROM", c.src], ["SAVED TO", c.saved_to], ["TOOK", c.took_text], ["RESULT", c.status === "running" ? "" : c.message]]) {
        if (!v) continue; dl.appendChild(el("dt", null, t(k))); dl.appendChild(el("dd", null, v));
      }
      box.appendChild(dl);
      if (c.files && c.files.length) {
        box.appendChild(el("div", "label", t("FILES · {n}", { n: c.files.length })));
        for (const f of c.files) {
          const r = el("div", "sfile");
          const nm = el("span", "nm", f.name); nm.title = f.path; r.appendChild(nm);
          r.appendChild(el("span", "sz", f.size));
          if (f.there) {
            const a = el("button", "textbtn", t("Show in folder")); a.onclick = () => call("reveal", f.path); r.appendChild(a);
            const b = el("button", "textbtn", t("Save a copy…")); b.onclick = () => saving(box, call("lab_save_copy", f.path)); r.appendChild(b);
            const p = el("button", "textbtn", t("Play")); p.onclick = () => playFile(f.path); r.appendChild(p);
          }
          box.appendChild(r);
        }
      }
      const acts = el("div", "scard-acts");
      const add = (label, fn) => { const b = el("button", "textbtn", t(label)); b.onclick = fn; acts.appendChild(b); };
      if (c.status === "running") add("Cancel", () => { call("lab_cancel"); status(t("Cancelling…")); });
      else {
        if ((c.files || []).filter(f => f.there).length > 1) add("Save all to a folder…", () => saving(box, call("lab_save_all", c.id)));
        add("Use this file again", () => reuse(c));
        add("Remove from list", async () => { await call("lab_forget", c.id); const e = L.cards.get(c.id); if (e) { e.remove(); L.cards.delete(c.id); } sessHead(); });
      }
      box.appendChild(acts);
      box.appendChild(el("div", "scard-note"));
    }
    function saving(box, promise) {
      const note = box.querySelector(".scard-note"); note.textContent = t("Saving…");
      promise.then(r => { note.textContent = r ? r.text : ""; });
    }
    async function reuse(c) {
      const r = await call("lab_read", c.src);
      if (!r.ok) { status(r.why, true); return; }
      L.file = r; const s = c.settings || {};
      if (c.tool === "split") { L.how = s.how || "parts"; if (s.parts) L.parts = +s.parts; if (s.every) L.every = +s.every; placeHow && placeHow(L.how); }
      if (s.level) L.level = s.level; if (s.format) L.format = s.format; if (s.kbps) L.kbps = +s.kbps;
      setMode({ split: "Split", compress: "Compress", convert: "Convert" }[c.tool] || "Split");
      drawFile(); drawFormats(); drawKbps(); plan(); status("");
      $("#lab").scrollTo({ top: 0, behavior: state.still ? "auto" : "smooth" });
    }
    return { init, onShow, onProgress, onDone };
  })();

  // ================================================================== SETTINGS
  function initSettings() {
    const host = $("#settings"); host.textContent = "";
    const row = (title, hint, control) => {
      const r = el("div", "srow"), l = el("div", "sl");
      l.appendChild(el("div", "st1", t(title))); if (hint) l.appendChild(el("div", "st2", t(hint)));
      const c = el("div", "sc"); control(c); r.append(l, c); host.appendChild(r);
    };
    const sw = key => c => {
      const s = el("button", "switch" + (S[key] ? " on" : "")); s.setAttribute("role", "switch"); s.setAttribute("aria-checked", !!S[key]);
      s.onclick = () => { S[key] = !S[key]; s.classList.toggle("on", S[key]); s.setAttribute("aria-checked", S[key]); call("set_setting", key, S[key]); };
      c.appendChild(s);
    };
    const sel = (key, values, labels, after) => c => {
      const b = el("button", "select"); b.innerHTML = '<span class="val"></span><svg class="chev"><use href="#i-chev"/></svg>';
      c.appendChild(b);
      selectBox(b, () => values.map(v => ({ value: v, label: labels ? labels[v] || v : String(v) })), () => S[key], v => {
        if (after && after(v) === false) return;
        S[key] = v; if (key !== "language") call("set_setting", key, v);
      });
    };
    row("Download folder", "Where new videos and MP3s are saved.", c => {
      const p = el("span", "path"); p.id = "setdir"; p.textContent = S.download_dir; p.title = S.download_dir; c.appendChild(p);
      const b = el("button", "textbtn", t("Change")); b.onclick = () => call("choose_dir").then(d => d && setDir(d)); c.appendChild(b);
    });
    row("Downloads at the same time", "More is faster on a quick connection.", sel("concurrent", [1, 2, 3, 4, 5]));
    row("Prefer H.264 video", "Plays everywhere: Windows player, phones, editors. Turn off to get 4K and other high resolutions where only newer formats exist.", sw("prefer_h264"));
    row("Add cover art to MP3s", "Uses the video thumbnail, plus title and artist tags.", sw("embed_thumbnail"));
    row("Use cookies from browser", "For videos that need you to be signed in. Firefox works best; close the browser first if it fails.",
      sel("cookies_browser", B.browsers, { None: t("None") }));
    row("X account", "Optional: most X videos download without it. Sign in only for private accounts you follow; your password goes to X only.", c => {
      const s = el("span", "state"); s.id = "xstate"; c.appendChild(s);
      const i = el("button", "textbtn", t("Sign in…")); i.id = "xin"; i.onclick = () => { i.disabled = true; call("x_sign_in").then(opened => { if (!opened) i.disabled = false; }); }; c.appendChild(i);
      const o = el("button", "textbtn", t("Sign out")); o.id = "xout"; o.onclick = () => call("x_sign_out").then(onXLogin); c.appendChild(o);
    });
    row("Appearance", null, sel("appearance", ["Light", "Dark", "System"], { Light: t("Light"), Dark: t("Dark"), System: t("System") }, v => { S.appearance = v; applyAppearance(); }));
    row("Animations", "Off makes every change instant. Automatic follows Windows' own setting.", sel("animations", ["auto", "on", "off"], { auto: t("Automatic"), on: t("On"), off: t("Off") }, v => { S.animations = v; applyMotion(); }));
    const langs = { auto: t("Automatic"), en: "English", ar: "العربية" };
    row("Language / اللغة", null, sel("language", Object.keys(langs), langs, v => { changeLanguage(v); return false; }));
    row("Browser extension", "Download the video you are watching in Chrome or Edge. It pairs with a code shown here, and only this computer can reach it.", c => {
      const s = el("span", "state"); s.id = "extstate"; c.appendChild(s);
      const g = el("button", "textbtn", t("Install guide")); g.onclick = () => guide.open(); c.appendChild(g);
      const p = el("button", "textbtn", t("Pair…")); p.onclick = pair; c.appendChild(p);
      const d = el("button", "textbtn", t("Disconnect")); d.id = "extunpair"; d.onclick = () => call("extension_unpair").then(drawExt); c.appendChild(d);
    });
    row("Updates", "VidGrab looks for a new version when it starts and asks before installing it.", c => {
      const s = el("span", "state steel"); s.id = "updstate"; s.textContent = t("You have {v}", { v: B.version }); c.appendChild(s);
      const b = el("button", "textbtn", t("Check now")); b.id = "updbtn"; b.onclick = updateClicked; c.appendChild(b);
    });
    row("Check for updates on start", null, sw("check_updates"));
    row("What's new", "What changed in this version, with a picture for each.", c => {
      const b = el("button", "textbtn", t("Show")); b.onclick = () => whatsNew(); c.appendChild(b);
    });
    drawExt(B.extension); drawX(B.x);
  }
  function drawX(x) {
    if (!x) return; B.x = x;
    const s = $("#xstate"); if (s) s.textContent = x.text;
    const i = $("#xin"), o = $("#xout");
    if (i) { i.hidden = !!x.signed_in; i.disabled = false; }
    if (o) o.hidden = !x.signed_in;
  }
  function onXLogin(x) { drawX(x); if (x && x.note) toast(x.note); }
  function drawExt(x) { if (!x) return; const s = $("#extstate"); if (s) s.textContent = x.text; const d = $("#extunpair"); if (d) d.disabled = !x.paired; B.extension = x; }
  async function pair() {
    const x = await call("extension_state"); drawExt(x);
    if (!x.running) { await confirmBox(t("Browser extension"), t("VidGrab couldn't open its local door: another program is using the ports it needs. Close what's using them and try again."), t("OK")); return; }
    const again = await confirmBox(t("Pair the browser extension"), [t("In Chrome or Edge, open the VidGrab popup and type this code:"), t("The code changes when VidGrab closes. A new one costs nothing: press «New code».")],
      t("Done"), t("New code"), { code: x.code });
    if (again === false) { const y = await call("extension_new_code"); drawExt(y); pair(); }
  }
  async function changeLanguage(v) {
    if (v === S.language) return;
    const active = Array.from(state.rows.values()).filter(r => ["queued", "running", "processing"].includes(r.data.status)).length;
    const body = active ? t("Downloads in progress pause and wait on the board: Resume continues them.") : "";
    if (!await confirmBox(t("Restart VidGrab now to switch the language?"), body, t("Restart"), t("Not now"))) return;
    S.language = v;
    await call("language", v);
    toast(t("Restarting…"));
    call("restart");
  }

  // ================================================================== UPDATES
  function updateClicked() {
    if (state.update && state.update.state === "found") { showUpdate(state.update); return; }
    const b = $("#updbtn"); b.disabled = true; $("#updstate").textContent = t("Checking…");
    call("check_update", false);
  }
  function onUpdate(u) {
    const b = $("#updbtn"); if (b) b.disabled = false;
    const s = $("#updstate");
    if (u.state === "found") {
      state.update = u;
      if (s) s.textContent = t("VidGrab {v} is ready", { v: u.version });
      if (b) b.textContent = t("Install {v}", { v: u.version });
      if (u.show || !u.quiet) showUpdate(u);
    } else if (u.state === "latest") { if (s && !u.quiet) s.textContent = t("{v} is the latest version", { v: B.version }); }
    else if (u.state === "unreachable") { if (s) s.textContent = t("Couldn't reach GitHub. Check your connection."); }
    else if (u.state === "installing") card(t("Installing"), t("VidGrab restarts in a moment."), [], { indet: true });
    else if (u.state === "failed") card(t("The update didn't finish"), u.why || "", [[t("Try again"), () => install(true), true], [t("Later"), hideUpdate]]);
  }
  function card(h, p, actions, opts = {}) {
    const c = $("#updatecard"); c.textContent = "";
    const top = el("div", "uc-top"); const tile = el("div", "uc-tile"); tile.innerHTML = '<svg><use href="#i-down"/></svg>';
    const tx = el("div"); tx.appendChild(el("div", "uc-h", h)); if (p) tx.appendChild(el("div", "uc-p", p));
    top.append(tile, tx); c.appendChild(top);
    if (opts.notes && opts.notes.length) {
      const n = el("div", "uc-notes"); const inner = el("div"); const ul = el("ul"); ul.style.margin = "0"; ul.style.padding = "0";
      opts.notes.forEach(x => ul.appendChild(el("li", null, "• " + x))); inner.appendChild(ul); n.appendChild(inner); c.appendChild(n);
      c._notes = n;
    }
    if (opts.bar || opts.indet) { const b = el("div", "uc-bar" + (opts.indet ? " indet" : "")); b.appendChild(el("i")); c.appendChild(b); }
    if (actions.length) {
      const a = el("div", "uc-acts");
      for (const [label, fn, primary] of actions) { const b = el("button", primary ? "btn primary" : "btn", label); b.onclick = fn; a.appendChild(b); }
      c.appendChild(a);
    }
    c.classList.add("on"); stage.sync();
  }
  function hideUpdate() { $("#updatecard").classList.remove("on"); stage.sync(); }
  function showUpdate(u) {
    card(t("VidGrab {v} is ready", { v: u.version }), t("You have {v}. It takes a few seconds.", { v: B.version }),
      [[t("Update now"), () => install(false), true], [t("Later"), () => { call("skip_update"); hideUpdate(); }],
       ...(u.notes && u.notes.length ? [[t("What's new"), () => { const n = $("#updatecard")._notes; n && n.classList.toggle("on"); }]] : [])],
      { notes: u.notes });
  }
  async function install(confirmed) {
    const r = await call("install_update", confirmed);
    if (r.state === "confirm") {
      const n = r.running;
      card(t("Stop downloads and update?"), t(n === 1 ? "{n} download is still running." : "{n} downloads are still running.", { n }) + " " +
        t("They stop when VidGrab restarts and pick up where they left off if you download the same link again."),
        [[t("Update anyway"), () => install(true), true], [t("Not now"), hideUpdate]]);
    } else if (r.state === "started") {
      card(t("Updating to {v}", { v: state.update.version }), t("Downloading… keep VidGrab open."), [], { bar: true });
    } else if (r.state === "page") hideUpdate();
  }
  function onUpdateProgress(p) {
    const c = $("#updatecard"), i = c.querySelector(".uc-bar i"); if (i) i.style.transform = `scaleX(${p.frac || 0})`;
    const s = c.querySelector(".uc-p"); if (s) s.textContent = p.waiting ? t("Connection lost — retrying…") : t("Downloading… keep VidGrab open.") + `  ${Math.round((p.frac || 0) * 100)}%`;
  }

  // ================================================================== WELCOME
  const TIPS = [
    ["Paste, then Download", "Copy a video link in your browser, come back here, and press Ctrl+V then Enter. You can paste several links at once.",
      "A moment after you paste, VidGrab reads the link: the Quality list then shows the sizes that video really has, with how big each file will be."],
    ["Watch the board", "Every download gets its own row on the board below, with its progress.",
      "When it says READY, use Play or Show in folder. If it says FAILED, the reason is written under the title and Retry tries again."],
    ["Two more things", "For music, pick MP3 audio next to the link before you press Download: you get just the sound.",
      "If a video only plays when you're signed in, open Settings and pick your browser under “Use cookies from browser”."],
  ];
  function welcome(step = 0) {
    const w = $("#welcome"); w.textContent = "";
    const body = el("div", "sh-body stepslide"), foot = el("div", "sh-foot");
    const finish = () => { closeSheet(w); call("set_setting", "welcomed", true); S.welcomed = true;
      S.whats_new_seen = baseVersion(); call("set_setting", "whats_new_seen", S.whats_new_seen);
      // no second window straight after the welcome: the extension guide waits for the next
      // start, and the link box is ready for Ctrl+V at once
      linkEl.focus(); setTimeout(() => linkEl.focus(), 60); };
    if (step === 0) {
      body.appendChild(el("div", "label kicker", t("WELCOME TO VIDGRAB")));
      body.appendChild(el("h2", null, t("Where should your downloads go?")));
      body.appendChild(el("p", null, t("Pick a folder once. You can change it any time in Settings.")));
      const d = el("div", "welcome-dir"); d.innerHTML = '<svg><use href="#i-folder"/></svg>';
      const p = el("span", "path", S.download_dir); d.appendChild(p);
      const c = el("button", "textbtn", t("Choose another folder")); c.onclick = () => call("choose_dir").then(x => { if (x) { setDir(x); p.textContent = x; } }); d.appendChild(c);
      body.appendChild(d);
      const go = el("button", "btn primary", t("Use this folder")); go.onclick = () => welcome(1); foot.appendChild(go);
    } else {
      const [h, a, b] = TIPS[step - 1];
      body.appendChild(el("div", "label kicker", t("STEP {n} OF {total}", { n: step, total: TIPS.length })));
      body.appendChild(el("h2", null, t(h))); body.appendChild(el("p", null, t(a))); body.appendChild(el("p", null, t(b)));
      const skip = el("button", "textbtn lead", t("Skip tips")); skip.onclick = finish; foot.appendChild(skip);
      const back = el("button", "btn", t("Back")); back.onclick = () => welcome(step - 1); foot.appendChild(back);
      const next = el("button", "btn primary", step === TIPS.length ? t("Start") : t("Next")); next.onclick = () => step === TIPS.length ? finish() : welcome(step + 1);
      foot.appendChild(next);
    }
    w.append(body, foot); openSheet(w);
  }
  // ================================================================== WHAT'S NEW
  // Cards for what changed in this version, each with a small drawing. Shown once after an
  // update (not on a fresh install), and any time from Settings.
  const ART = {
    window: '<rect x="30" y="14" width="180" height="92" rx="9" class="a-d"/><rect x="30" y="14" width="180" height="20" rx="9" class="a-l2"/>' +
      '<rect x="60" y="21" width="26" height="6" rx="3" class="a-m"/><rect x="98" y="21" width="26" height="6" rx="3" class="a-t"/><rect x="136" y="21" width="26" height="6" rx="3" class="a-m"/>' +
      '<rect x="98" y="30" width="26" height="3" rx="1.5" class="a-y"/><rect x="74" y="46" width="118" height="48" rx="6" class="a-l2"/>' +
      '<rect x="84" y="56" width="60" height="7" rx="3.5" class="a-t"/><rect x="84" y="70" width="90" height="5" rx="2.5" class="a-m"/><rect x="84" y="80" width="70" height="5" rx="2.5" class="a-m"/>' +
      '<path d="M44 56h20M40 68h24M46 80h18" class="a-sy"/>',
    preview: '<rect x="44" y="12" width="152" height="86" rx="8" class="a-d"/><circle cx="120" cy="50" r="17" class="a-y"/><path d="M114 41v18l15-9z" class="a-k"/>' +
      '<rect x="56" y="86" width="128" height="4" rx="2" class="a-l2"/><rect x="56" y="86" width="72" height="4" rx="2" class="a-y"/><circle cx="128" cy="88" r="5" class="a-t"/>' +
      '<rect x="150" y="20" width="36" height="12" rx="6" class="a-l2"/><rect x="156" y="24.5" width="24" height="3" rx="1.5" class="a-t"/>',
    library: '<path d="M38 22c18 0 28 6 34 18" class="a-sy"/><path d="M66 34l7 7 2-10" class="a-sy"/>' +
      [0, 1, 2, 3].map(i => `<rect x="82" y="${14 + i * 24}" width="124" height="18" rx="5" class="a-d"/><rect x="86" y="${17 + i * 24}" width="20" height="12" rx="3" class="${i ? "a-l2" : "a-y"}"/><rect x="112" y="${19 + i * 24}" width="${64 - i * 8}" height="4" rx="2" class="a-t"/><rect x="112" y="${26 + i * 24}" width="36" height="3" rx="1.5" class="a-m"/>`).join(""),
    lab: Array.from({ length: 34 }, (_, i) => { const h = 8 + Math.round(Math.abs(Math.sin(i * 0.7) * 30 + Math.sin(i * 1.9) * 12)); return `<rect x="${34 + i * 5.2}" y="${60 - h / 2}" width="3" height="${h}" rx="1.5" class="${i > 11 && i < 22 ? "a-y" : "a-m"}"/>`; }).join("") +
      '<path d="M95 18v84M152 18v84" class="a-st"/><circle cx="95" cy="18" r="4" class="a-t"/><circle cx="152" cy="18" r="4" class="a-t"/>',
    extension: '<rect x="28" y="14" width="184" height="92" rx="9" class="a-d"/><rect x="28" y="14" width="184" height="22" rx="9" class="a-l2"/>' +
      '<rect x="40" y="21" width="110" height="8" rx="4" class="a-m"/><g transform="translate(178 16)" class="a-yi"><use href="#i-puzzle" width="20" height="20"/></g>' +
      '<rect x="44" y="46" width="152" height="50" rx="5" class="a-l2"/><path d="M110 61v20l16-10z" class="a-t"/>' +
      '<rect x="150" y="80" width="40" height="11" rx="5.5" class="a-y"/><path d="M164 83v5M161 86l3 3 3-3" class="a-sk"/>',
    paste: '<rect x="70" y="20" width="100" height="86" rx="8" class="a-d"/><rect x="100" y="13" width="40" height="14" rx="5" class="a-t"/>' +
      [0, 1, 2].map(i => `<rect x="80" y="${36 + i * 22}" width="80" height="16" rx="4" class="${i === 1 ? "a-y" : "a-l2"}"/><rect x="87" y="${42 + i * 22}" width="${i === 1 ? 52 : 44}" height="4" rx="2" class="${i === 1 ? "a-k" : "a-m"}"/>`).join("") +
      '<path d="M176 64h22M190 57l8 7-8 7" class="a-sy"/>',
    globe: '<circle cx="84" cy="60" r="38" class="a-d"/><ellipse cx="84" cy="60" rx="16" ry="38" class="a-sl"/><path d="M46 60h76M52 40h64M52 80h64" class="a-sl"/>' +
      '<path d="M112 38C140 16 170 22 184 44" class="a-sy"/><rect x="168" y="46" width="34" height="44" rx="6" class="a-l2"/><rect x="175" y="54" width="20" height="4" rx="2" class="a-y"/><rect x="175" y="63" width="20" height="4" rx="2" class="a-m"/><rect x="175" y="72" width="20" height="4" rx="2" class="a-m"/>',
    account: '<circle cx="92" cy="44" r="18" class="a-l2"/><path d="M58 104c4-22 18-32 34-32s30 10 34 32z" class="a-l2"/>' +
      '<rect x="134" y="30" width="74" height="58" rx="8" class="a-d"/><path d="M160 50l16 18M176 50l-16 18" class="a-sy"/>' +
      '<circle cx="190" cy="92" r="12" class="a-y"/><path d="M185 92l4 4 7-8" class="a-sk"/>',
    update: '<rect x="30" y="22" width="100" height="8" rx="4" class="a-y"/><rect x="30" y="40" width="84" height="8" rx="4" class="a-y"/>' +
      '<rect x="30" y="58" width="92" height="8" rx="4" class="a-y"/><rect x="30" y="76" width="76" height="8" rx="4" class="a-y"/>' +
      '<rect x="150" y="24" width="60" height="72" rx="10" class="a-l2"/><path d="M180 40v34M168 62l12 12 12-12" class="a-sy"/><path d="M164 86h32" class="a-sy"/>',
    size: '<path d="M64 14h52l20 20v72H64z" class="a-d"/><path d="M116 14v20h20" class="a-l2f"/><rect x="74" y="48" width="52" height="6" rx="3" class="a-m"/><rect x="74" y="60" width="40" height="6" rx="3" class="a-m"/>' +
      '<rect x="146" y="30" width="54" height="64" rx="8" class="a-l2"/><text x="173" y="58" class="a-tx">MB</text><rect x="154" y="70" width="38" height="5" rx="2.5" class="a-m"/><rect x="154" y="70" width="27" height="5" rx="2.5" class="a-y"/><path d="M181 66v13" class="a-st"/>',
  };
  // Each card belongs to the version that brought it. After an update only the cards newer than
  // the last version seen show; from Settings, all of them.
  const WHATS_NEW = [
    ["0.2.10", "globe", "X videos without an account", "Videos in posts X hides from visitors now download without signing in. When X is slow to show one, VidGrab keeps trying for you."],
    ["0.2.9", "preview", "Smoother videos", "A video from your library now grows out of its picture and shrinks back into it. Full screen is one button away."],
    ["0.2.9", "window", "Updates show up properly", "After an update VidGrab now shows its new screens, so buttons like Find files are there."],
    ["0.2.8", "library", "Find your moved videos", "Moved your download folder? Press Find files in the Library and pick the new folder: VidGrab finds your videos there."],
    ["0.2.7", "preview", "No more closing by itself", "VidGrab no longer closes on its own while a video plays or downloads when a site's server drops the connection."],
    ["0.2.6", "preview", "A cleaner player", "The buttons now sit over the video and step aside while you watch. Click the video to pause or play."],
    ["0.2.6", "library", "A tidier list", "Each download has its own x to remove it, Clear list empties the list, and your downloads show next to a playing preview."],
    ["0.2.5", "preview", "A new, smoother player", "Videos now play in the window's own player: smooth at 1080p, quick to jump around in, and steady in full screen."],
    ["0.2.5", "library", "Downloads while you watch", "The Downloads button under a playing preview takes you down to your downloads, and Back to the video brings you up again."],
    ["0.2.4", "library", "Nothing skipped, nothing stale", "A video with the same name as one you have is saved as a new copy, and the library notices files you moved or deleted."],
    ["0.2.4", "preview", "Fewer surprises", "Hide preview stays hidden, a file that can't play says so, and a stopped download can pick up where it left off."],
    ["0.2.3", "preview", "Player buttons that work", "The video keeps playing while a menu is open, and full screen no longer closes a video from your library."],
    ["0.2.3", "window", "A steadier start", "VidGrab no longer stops at its first screen when it opens."],
    ["0.2.2", "update", "Updates that finish, and faster", "Updates inside VidGrab install again, and they download over several connections at once, so they arrive much sooner."],
    ["0.2.1", "account", "Sign in to X once", "Some X posts show only to people who are signed in. Settings > X account signs you in with your own account, and those posts open."],
    ["0.2.1", "globe", "More file-host links work", "Newer LuluStream addresses open and download, and Loom previews play."],
    ["0.2.1", "library", "A steadier library while downloading", "The library updates in place as downloads move on, without jumping back to the top."],
    ["0.2.0", "window", "A new, smoother window", "Every screen was rebuilt. Tabs, the library and the player now move at a steady 60 frames a second, without the stutter."],
    ["0.2.0", "preview", "Watch before you download", "The preview plays right in the card or full screen, with quality, speed and subtitle menus."],
    ["0.2.0", "library", "Every download in the library", "Finished downloads slide into the library, which keeps all of them with search, filters and sorting."],
    ["0.2.0", "lab", "A clearer Audio Lab", "Split, compress or convert a file from one page, with the parts and their sizes shown before you save."],
    ["0.2.0", "extension", "Easier extension setup", "Four short steps for your browser, and a code to pair it with VidGrab."],
    ["0.2.0", "paste", "Paste any link", "Older links from Windows' clipboard history (Win+V), and links copied without https://, now paste straight in."],
    ["0.2.0", "globe", "Sites your internet blocks", "When your provider can't find a site's address, VidGrab looks it up another way, so those file hosts can work again."],
    ["0.2.0", "size", "Truer file sizes", "The sizes in the Quality menu now come from the site's own server, for the exact files the download will fetch."],
  ];
  const baseVersion = () => String(B.version || "").replace(/-test$/, "");
  function whatsNew(after) {
    const w = $("#whatsnew"); w.textContent = "";
    const x = el("button", "iconbtn closex"); x.innerHTML = '<svg><use href="#i-x"/></svg>'; x.setAttribute("aria-label", t("Close"));
    const body = el("div", "sh-body");
    body.appendChild(el("div", "label kicker", t("WHAT'S NEW · VERSION {v}", { v: baseVersion() })));
    const h = el("h2", null, t("What's new in VidGrab")); h.id = "wntitle"; body.appendChild(h);
    const grid = el("div", "wn-grid");
    const newer = (a, b) => { const x = a.split(".").map(Number), y = (b || "0").split(".").map(Number); for (let i = 0; i < 3; i++) if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0); return false; };
    const cards = after && S.whats_new_seen ? WHATS_NEW.filter(c => newer(c[0], S.whats_new_seen)) : WHATS_NEW;
    (cards.length ? cards : WHATS_NEW).forEach(([, art, title, text], i) => {
      const c = el("div", "wn-card"); c.style.animationDelay = Math.min(60 + i * 45, 400) + "ms";
      const pic = el("div", "wn-art"); pic.innerHTML = `<svg viewBox="0 0 240 120" aria-hidden="true">${ART[art]}</svg>`;
      c.append(pic, el("b", null, t(title)), el("p", null, t(text)));
      grid.appendChild(c);
    });
    body.appendChild(grid);
    const foot = el("div", "sh-foot"), ok = el("button", "btn primary", t("Got it"));
    foot.appendChild(ok);
    const done = () => {
      document.removeEventListener("keydown", key, true);
      closeSheet(w); S.whats_new_seen = baseVersion(); call("set_setting", "whats_new_seen", S.whats_new_seen);
      if (after) after();
    };
    const key = e => { if (e.key === "Escape" && sheets[sheets.length - 1] === w) { e.stopPropagation(); done(); } };
    x.onclick = done; ok.onclick = done;
    document.addEventListener("keydown", key, true);
    w.append(x, body, foot); openSheet(w); setTimeout(() => ok.focus(), 30);
  }
  function whatsNewDue() { return S.welcomed && S.whats_new_seen !== baseVersion(); }

  function maybeGuide() { if (B.first_guide && !guide.seen) setTimeout(() => guide.open(), state.still ? 0 : 600); }

  // ================================================================== EXTENSION GUIDE
  const guide = (() => {
    let data = null, sel = null, expanded = false;
    const g = { seen: false };
    g.open = async () => {
      data = await call("guide");
      sel = sel && data.browsers[sel] ? sel : (data.primary[0] || Object.keys(data.browsers)[0]);
      draw(); openSheet($("#guide"));
    };
    function close() { closeSheet($("#guide")); g.seen = true; call("set_setting", "extension_guide_seen", true); }
    function draw() {
      const s = $("#guide"); s.textContent = "";
      const x = el("button", "iconbtn closex"); x.innerHTML = '<svg><use href="#i-x"/></svg>'; x.onclick = close; s.appendChild(x);
      const body = el("div", "sh-body");
      body.appendChild(el("h2", null, t("Install the browser extension")));
      body.appendChild(el("p", null, t("Four steps, one time only. Then a download button appears on videos in your browser.")));
      if (!data.path) { body.appendChild(el("p", null, t("This copy of VidGrab doesn't carry the extension. Download it again from the releases page."))); }
      const chips = el("div", "bchips");
      body.appendChild(el("div", "label", t("Your browser")));
      const keys = expanded ? data.primary.concat(data.rest) : data.primary.slice();
      if (!keys.includes(sel)) keys.push(sel);
      for (const k of keys) { const b = el("button", k === sel ? "on" : "", data.browsers[k].name); b.onclick = () => { sel = k; draw(); }; chips.appendChild(b); }
      if (!expanded && data.rest.length) { const m = el("button", "more", t("More browsers")); m.onclick = () => { expanded = true; draw(); }; chips.appendChild(m); }
      body.appendChild(chips);
      const steps = el("div", "gsteps");
      data.browsers[sel].steps.forEach((st, i) => {
        const r = el("div", "gstep"); r.style.animationDelay = (i * 40) + "ms";
        r.appendChild(el("span", "gnum", String(i + 1)));
        const c = el("div"); c.style.minWidth = "0"; c.style.flex = "1";
        c.appendChild(el("div", "gt", st.title)); if (st.body && st.body !== st.value) c.appendChild(el("div", "gb", st.body));
        if (st.value) {
          const v = el("div", "gv"); v.appendChild(el("code", null, st.value));
          const cp = el("button", "textbtn", t("Copy")); cp.onclick = () => copyText(st.action === "code" ? st.value.replace(/\s/g, "") : st.value); v.appendChild(cp);
          if (st.action === "path") { const o = el("button", "textbtn", t("Open folder")); o.onclick = () => call("open_folder", st.value); v.appendChild(o); }
          c.appendChild(v);
        }
        r.appendChild(c); steps.appendChild(r);
      });
      body.appendChild(steps);
      const hint = el("div", "ghint"); hint.innerHTML = '<svg><use href="#i-puzzle"/></svg>';
      hint.appendChild(el("span", null, t("No VidGrab icon? Click the puzzle piece in the toolbar and pin it.")));
      body.appendChild(hint);
      const foot = el("div", "sh-foot"); const ok = el("button", "btn primary", t("Got it")); ok.onclick = close; foot.appendChild(ok);
      s.append(body, foot);
    }
    return g;
  })();

  // ================================================================== CLOSING
  async function askQuit(n) {
    const ok = await confirmBox(t(n === 1 ? "{n} download is still running. Quit anyway?" : "{n} downloads are still running. Quit anyway?", { n }),
      t("They wait on the board, paused, for next time: Resume continues where they stopped."), t("Quit"), t("Cancel"));
    if (ok) call("quit");
  }

  // ================================================================== EVENTS FROM PYTHON
  const handlers = {
    jobs: onJobs, "row-removed": onRowRemoved, preview: onPreview, "preview-thumb": onPreviewThumb, "preview-sizes": onPreviewSizes,
    player: onPlayer, "player-pointer": onPointer,
    "player-tracks": d => { state.player.audio = d.audio || []; state.player.audioCur = d.current; },
    "player-available": v => { B.player = v; },
    about: text => { $("#about").textContent = text; },
    update: onUpdate, "update-progress": onUpdateProgress,
    "x-login": onXLogin, "lib-thumb": onLibThumb, "lib-changed": () => state.libOpen && libRefresh(),
    "lab-progress": d => lab.onProgress(d), "lab-done": d => lab.onDone(d),
    "ask-quit": askQuit,
  };
  function recv(batch) {
    for (const [kind, data] of batch) {
      const h = handlers[kind];
      if (!h) { report("unknown event " + kind); continue; }
      try { h(data); } catch (e) { report(kind + ": " + (e.stack || e)); }
    }
  }


  // ================================================================== SMOKE (Windows CI only)
  // VIDGRAB_SMOKE=1 runs this tour inside the real WebView2 window: it moves through every view,
  // measures frames and what animates, plays a local clip in the native player when one is
  // given, and hands the numbers to Python, which writes them to smoke.json and quits.
  async function runSmoke() {
    const wait = ms => new Promise(r => setTimeout(r, ms));
    if (await call("smoke_zoom")) await wait(800);   // a run that draws the page larger (a scaled screen)
    const out = { ua: navigator.userAgent, dpr: devicePixelRatio, steps: {}, player: null };
    const frames = []; let rec = true;
    (function tick(t) { if (rec) { frames.push(t); requestAnimationFrame(tick); } })(performance.now());
    async function step(name, fn, ms = 700) {
      frames.length = 0; const props = new Set(); let look = true;
      (function l() { if (!look) return; for (const a of document.getAnimations()) props.add(a.transitionProperty || a.animationName); requestAnimationFrame(l); })();
      const t0 = performance.now();
      call("smoke_note", name);
      try { await fn(); } catch (e) { report("smoke " + name + ": " + (e.stack || e)); }
      await wait(ms); look = false;
      const gaps = []; for (let i = 1; i < frames.length; i++) gaps.push(frames[i] - frames[i - 1]);
      out.steps[name] = { frames: frames.length, ms: Math.round(performance.now() - t0), worst: Math.round(Math.max(0, ...gaps)), over34: gaps.filter(g => g > 34).length, props: [...props] };
    }
    await wait(1500);
    for (const v of ["lab", "settings", "download", "lab", "download"]) await step("tab-" + v, () => show(v));
    await step("format-audio", () => $('#format button[data-v="audio"]').click(), 400);
    await step("format-video", () => $('#format button[data-v="video"]').click(), 400);
    await step("library-open", () => openLibrary());
    await step("library-close", () => closeLibrary());
    await step("update-card", () => recv([["update", { state: "found", version: "9.9.9", notes: ["smoke"], show: true }]]));
    hideUpdate();
    async function playCheck(tag) {
      const p = { opened: false, states: [] };
      await step(tag + "-open", async () => { await playFile(B.smoke_video); p.opened = state.player.open; }, 300);
      for (let i = 0; i < 60 && state.player.state !== "playing" && state.player.state !== "error"; i++) { await wait(250); }
      p.states.push(state.player.state);
      const pos0 = state.player.pos, st0 = await playerStats();
      await step(tag + "-playing", () => wait(2000), 0);
      p.advanced = state.player.pos - pos0;
      const st1 = await playerStats();
      if (st0 && st1) p.stats = { dropped: (st1.frame_drop_count || 0) - (st0.frame_drop_count || 0),
        decoder_dropped: (st1.decoder_frame_drop_count || 0) - (st0.decoder_frame_drop_count || 0),
        late: (st1.vo_delayed_frame_count || 0) - (st0.vo_delayed_frame_count || 0),
        display_fps: st1.estimated_display_fps, video_fps: st1.container_fps,
        frames: st1.total_frames != null ? st1.total_frames - (st0.total_frames || 0) : undefined };
      p.muted_start = !!state.player.mute;
      p.dur = state.player.dur;
      const snap = await playerSnapshot(); p.snapshot_bytes = snap ? snap.length : 0;
      p.engine = state.player.engine;
      await step(tag + "-overlay-menu", () => $("#pspeed").click(), 500);
      menu.close();
      if (tag === "player") p.controls = await controlsCheck(true);
      await step(tag + "-leave-theater", () => leaveTheater(), 600);
      p.states.push(state.player.state);
      if (tag === "player") p.inline = await inlineCheck();
      return p;
    }
    // The same buttons on the small player in the link's card (the preview of a pasted link),
    // here with the test clip in it.
    async function inlineCheck() {
      const r = { opened: false };
      $("#stubwrap").classList.add("on");
      const d = await call("player_file", B.smoke_video);
      if (!d) return r;
      state.player.file = false;
      openPlayerUi(d, "inline");
      for (let i = 0; i < 60 && state.player.state !== "playing" && state.player.state !== "error"; i++) await wait(250);
      r.opened = state.player.state === "playing";
      await wait(900);                       // the card has grown to its full size
      if (r.opened) r.controls = await controlsCheck(false);
      playerClose(); $("#stubwrap").classList.remove("on"); await wait(400);
      return r;
    }
    // Every button of the control bar, pressed with a real mouse click (smoke_click), the way
    // a person presses it: each must reach the page and do what it says.
    async function controlsCheck(file) {
      const c = {}, P = state.player;
      const press = async (sel, frac = 0.5) => {
        call("smoke_note", "press " + sel);
        const r = $(sel).getBoundingClientRect();
        const hit = await call("smoke_click", r.left + r.width * frac, r.top + r.height / 2, devicePixelRatio || 1);
        await wait(700);
        return hit;
      };
      const rec = (name, hit, ok, extra) => { c[name] = Object.assign({ hit, ok: !!ok }, extra || {}); };
      let h = await press("#pplay"); rec("pause", h, P.paused === true);
      const at = P.pos;
      h = await press("#pback"); rec("back", h, P.pos < at - 0.5 || P.pos < 0.5, { from: at, to: P.pos });
      const at2 = P.pos;
      h = await press("#pfwd"); rec("forward", h, P.pos > at2 + 2, { from: at2, to: P.pos });
      h = await press("#pplay"); rec("play", h, P.paused === false);
      h = await press("#pmute"); rec("mute", h, P.mute === true);
      h = await press("#pmute"); rec("unmute", h, P.mute === false);
      h = await press("#pvol", 0.3); rec("volume", h, Math.abs(currentVol() - 30) < 12, { volume: Math.round(currentVol()) });
      h = await press("#seek", 0.25); rec("seek", h, P.dur && Math.abs(P.pos - P.dur * 0.25) < 2.5, { to: P.pos, dur: P.dur });
      h = await press("#pspeed"); rec("speed-menu", h, menu.isOpen); menu.close(); await wait(300);
      h = await press("#pgear"); rec("more-menu", h, menu.isOpen);
      c["menu-over-video"] = await menuLook(); menu.close(); await wait(300);
      if (file) {
        // a library file: the button fills the screen and leaves it, the video stays open
        h = await press("#pfull"); await wait(500);
        rec("full-screen", h, P.open && P.full, { open: !!P.open });
        h = await press("#pfull"); await wait(500);
        rec("leave-full-screen", h, P.open && P.theater && !P.full && P.paused === false, { open: !!P.open });
      } else {
        // a link's preview: the button fills the screen, and again brings it back into the card
        h = await press("#pfull"); await wait(600);
        rec("full-screen", h, P.open && P.theater && P.full);
        h = await press("#pfull"); await wait(600);
        rec("back-to-card", h, P.open && !P.theater && P.where === "inline" && P.paused === false);
        // the downloads below the preview, reached while it plays, and back
        const pane = $("#v-download .downpane"), board = () => $(".boardhead").getBoundingClientRect().top - pane.getBoundingClientRect().top;
        await wait(400);
        rec("downloads-button-shows", true, !$("#todl").hidden && $("#jump").hidden, { scrolls: pane.scrollHeight > pane.clientHeight });
        if (!$("#todl").hidden) {
          const pos0 = P.pos;
          h = await press("#todl"); await wait(600);
          rec("to-downloads", h, board() < 140 && P.paused === false, { board: Math.round(board()) });
          await wait(1200);
          rec("plays-while-scrolled", true, P.pos > pos0 + 1, { from: pos0, to: P.pos });
          h = await press("#jump"); await wait(800);
          const pb = $("#pplay").getBoundingClientRect(), pr = pane.getBoundingClientRect();
          rec("back-to-video", h, pb.top > pr.top && pb.bottom <= pr.bottom && $("#jump").hidden, { top: pane.scrollTop });
        }
      }
      return c;
    }
    // With a menu open over the picture: the menu must show (its own colour at its edge) and
    // the video beside it must keep moving (two looks 600 ms apart differ).
    async function menuLook() {
      await wait(400);
      const m = $("#menu"), st = $("#stage").getBoundingClientRect();
      const mx = m.offsetLeft, my = m.offsetTop, mw = m.offsetWidth, mh = m.offsetHeight;
      const bg = getComputedStyle(m).backgroundColor.match(/[\d.]+/g).slice(0, 3).map(Number);
      const edge = await call("smoke_grab", mx + mw - 4, my + mh / 2 - 2, 2, 4, devicePixelRatio || 1);
      const box = [st.left + 8, st.top + 8, Math.min(st.width * 0.35, Math.max(8, mx - st.left - 16)), st.height * 0.6];
      const a = await call("smoke_grab", ...box, devicePixelRatio || 1);
      await wait(600);
      const b = await call("smoke_grab", ...box, devicePixelRatio || 1);
      const near = edge && edge.mean.every((v, i) => Math.abs(v - bg[i]) <= 14);
      const moving = !!(a && b && a.hash !== b.hash);
      return { ok: !!(near && moving), menu_shows: !!near, edge: edge && edge.mean, menu_bg: bg, video_moves: moving };
    }
    // the player alone first, then again under load below: mpv's dropped-frame count only
    // means something next to the same clip on the same machine with nothing else going on
    // one real click on an empty spot first, as a person's first click would: the page may then
    // start videos with sound (a page nobody has clicked yet starts them muted)
    if (B.smoke_video) { await call("smoke_click", innerWidth * 0.45, 24, devicePixelRatio || 1); await wait(300); }
    if (B.smoke_video) out.player = await playCheck("player");
    // Links pasted and watched as previews, as a person would: each must play in the page's own
    // player at real speed, keep playing after seeks, and say so plainly if it can't.
    async function streamCheck(url) {
      const r = { url: url.replace(/^https?:\/\//, "").replace(/\/.*\//, "/"), local: /^http:\/\/127\.0\.0\.1[:/]/.test(url) }, P = state.player;
      const press = async (sel, frac = 0.5) => { const q = $(sel).getBoundingClientRect(); return call("smoke_click", q.left + q.width * frac, q.top + q.height / 2, devicePixelRatio || 1); };
      linkEl.value = url; linkEl.dispatchEvent(new Event("input")); maybePreview();
      for (let i = 0; i < 160 && !(state.playable && !$("#stub").classList.contains("loading")); i++) await wait(250);
      r.playable = !!state.playable;
      if (!r.playable) return r;
      await wait(800);
      const t0 = performance.now();
      r.hit = await press("#watch");
      for (let i = 0; i < 120 && P.state !== "playing" && P.state !== "error"; i++) await wait(250);
      r.start_ms = Math.round(performance.now() - t0); r.state = P.state; r.engine = P.engine;
      if (P.state !== "playing") { r.msg = $("#stagemsg").textContent; playerClose(); return r; }
      const st0 = await playerStats(), p0 = P.pos; await wait(3000);
      const st1 = await playerStats();
      r.rate = +((P.pos - p0) / 3).toFixed(2);
      if (st0 && st1) r.dropped = st1.frame_drop_count - st0.frame_drop_count, r.frames = st1.total_frames - st0.total_frames;
      r.seeks = [];
      for (const f of [0.7, 0.2, 0.5]) {
        await press("#seek", f); const s0 = performance.now(), want = f * P.dur;
        let ok = false;
        for (let i = 0; i < 60; i++) {
          await wait(200);
          if (P.state === "playing" && Math.abs(P.pos - want) < 2.5 && !P.paused) { ok = true; break; }
        }
        const a = P.pos; await wait(1500);
        const ms = Math.round(performance.now() - s0) - 1500;
        r.seeks.push({ to: Math.round(want), ok: ok && P.pos > a + 0.8 && ms < 4000, ms });
      }
      await press("#pfull"); await wait(900);
      const f0 = P.pos; await wait(1500); r.full_plays = P.theater && P.pos > f0 + 0.8;
      await press("#pfull"); await wait(900);
      r.back_in_card = P.where === "inline" && !P.theater && P.paused === false;
      playerClose(); await wait(500);
      r.ok = r.engine === "web" && r.rate > 0.85 && r.seeks.every(s => s.ok) && r.full_plays && r.back_in_card;
      return r;
    }
    if (B.smoke_fallback) {
      const f = out.fallback = {};
      await step("fallback-open", async () => { await playFile(B.smoke_fallback); }, 300);
      for (let i = 0; i < 60 && state.player.state !== "playing" && state.player.state !== "error"; i++) await wait(250);
      f.state = state.player.state; f.engine = state.player.engine;
      const p0 = state.player.pos; await wait(2000); f.advanced = +(state.player.pos - p0).toFixed(2);
      cmd("seek", 8); await wait(1500); f.after_seek = +state.player.pos.toFixed(2);
      f.ok = f.state === "playing" && f.engine === "mpv" && f.advanced > 1.2 && f.after_seek > 8.5;
      await step("fallback-close", () => leaveTheater(), 600);
    }
    if (B.smoke_streams && B.smoke_streams.length) {
      out.streams = [];
      for (const u of B.smoke_streams) { await step("stream-" + out.streams.length, async () => { out.streams.push(await streamCheck(u)); }, 300); }
      linkEl.value = ""; linkEl.dispatchEvent(new Event("input"));
    }
    // The same again with a window the way a long-used copy looks: 300 finished videos with
    // pictures, a long board and 6 downloads moving at the engine's own pace.
    if (await call("smoke_load", 300, 40, 6, 30)) {
      await wait(1200);
      const scroll = async (box, ms) => {
        const t0 = performance.now(), top = box.scrollHeight - box.clientHeight;
        while (performance.now() - t0 < ms) { box.scrollTop = top * (performance.now() - t0) / ms; await new Promise(requestAnimationFrame); }
        box.scrollTop = 0;
      };
      for (const v of ["lab", "settings", "download"]) await step("load-tab-" + v, () => show(v));
      await step("load-board-scroll", () => scroll($("#rows"), 1500), 300);
      libStats.n = 0; libStats.worst = 0;
      await step("load-library-open", () => openLibrary(), 900);
      await step("load-library-more", async () => { for (let i = 0; i < 4; i++) { state.libLimit += 40; await libRefresh(); } }, 500);
      await step("load-library-live", () => wait(3000), 0);
      await step("load-library-scroll", () => scroll($("#liblist"), 2000), 300);
      await step("load-library-close", () => closeLibrary());
      out.library = { refreshes: libStats.n, worst_ms: libStats.worst, rows: $$(".libitem").length };
    }
    if (B.smoke_video && out.library) out.player_load = await playCheck("load-player");
    rec = false;
    try { await document.fonts.ready; } catch (e) { /* the list below still says each one's state */ }
    out.fonts = [...document.fonts].map(f => ({ family: f.family.replace(/"/g, ""), weight: f.weight, status: f.status }));
    call("smoke_report", out);
  }

  // ================================================================== FIND FILES CHECK (Windows CI only)
  // VIDGRAB_FINDCHECK=1: CI moved the download folder (and renamed one file) before VidGrab
  // started. This presses Find files and a row's Find file with real mouse clicks; CI answers
  // the two Windows pickers. =2 is the same app started again: the rows must still be found.
  async function runFindCheck() {
    const wait = ms => new Promise(r => setTimeout(r, ms));
    const out = { phase: B.findcheck, dpr: devicePixelRatio, steps: [] };
    const note = s => { out.steps.push(s); call("smoke_note", "findcheck: " + s); };
    const rows = async () => {
      const r = await call("library_list", "", "all", "all", "name", 200, []);
      return r.items.map(it => ({ title: it.title, status: it.status, path: it.path }));
    };
    const press = async node => {
      node.scrollIntoView({ block: "center" }); await wait(300);
      const b = node.getBoundingClientRect();
      return call("smoke_click", b.left + b.width / 2, b.top + b.height / 2, devicePixelRatio);
    };
    const answer = async ms => {
      const end = performance.now() + ms;
      while (state.libFound === undefined && performance.now() < end) await wait(200);
      return state.libFound === undefined ? "no answer" : state.libFound;
    };
    try {
      await wait(1500);
      openLibrary(); await wait(2500); await libRefresh(); await wait(500);
      out.before = await rows(); note("library open");
      await call("smoke_shot", B.findcheck === "2" ? "5-after-restart" : "1-library-before");
      if (B.findcheck === "1") {
        out.button = { text: $("#libfind").textContent.trim(), attn: $("#libfind").classList.contains("attn") };
        state.libFound = undefined;
        out.click1 = await press($("#libfind")); note("Find files pressed: " + out.click1);
        out.result = await answer(90000); note("folder picked");
        await wait(900);
        out.message = $("#dialog").innerText; await call("smoke_shot", "2-message");
        const ok = $("#dialog .btn.primary"); if (ok) await press(ok);
        await wait(900); await libRefresh(); await wait(400);
        out.after = await rows(); await call("smoke_shot", "3-library-after");
        const gone = $$(".libitem", $("#liblist")).find(e => e.querySelector(".libstate.missing"));
        const btn = gone && [...gone.querySelectorAll(".libacts button")].find(b => b.textContent === t("Find file"));
        if (btn) {
          state.libFound = undefined;
          out.click2 = await press(btn); note("Find file pressed: " + out.click2);
          out.result2 = await answer(90000); note("file picked");
          await wait(700); await call("smoke_shot", "4-row-found");
          await wait(2600); await libRefresh(); out.after2 = await rows();
        } else note("no gone row with Find file");
      }
    } catch (e) { report("findcheck: " + (e.stack || e)); }
    call("smoke_report", { findcheck: out });
  }

  // ================================================================== START
  async function start() {
    api = window.pywebview.api;
    B = await call("boot");
    S = B.settings; STR = B.strings || {};
    document.documentElement.lang = B.lang;
    document.documentElement.dir = B.lang === "ar" ? "rtl" : "ltr";
    document.title = B.title;
    if (B.test) $("#testbadge").hidden = false;
    applyMotion(); applyAppearance();
    translateDom();
    $$(".tab").forEach(b => b.addEventListener("click", () => show(b.dataset.view)));
    initDownload(); initLibrary(); initPlayer(); initSettings(); lab.init();
    $("#player").classList.add("parked");
    for (const r of B.rows) drawRow(r, false);
    updateCounts();
    show("download");
    document.fonts.ready.then(() => { moveTabLine(); $$(".toggle").forEach(x => x.querySelector("button.on") && x.querySelector("button.on").offsetWidth); });
    window.addEventListener("resize", () => { moveTabLine(); if (state.player.where === "inline" && state.player.open) sizeInline(); });
    requestAnimationFrame(() => requestAnimationFrame(() => {
      document.body.classList.remove("booting"); document.body.classList.add("ready");
      call("ready");
      if (B.smoke) { if (B.findcheck) runFindCheck(); else runSmoke(); return; }
      if (!S.welcomed) setTimeout(() => welcome(0), state.still ? 0 : 500);
      else if (whatsNewDue()) setTimeout(() => whatsNew(() => { maybeGuide(); linkEl.focus(); }), state.still ? 0 : 400);
      else { maybeGuide(); linkEl.focus(); }
    }));
    document.addEventListener("keydown", e => {
      if (e.key === "Escape" && state.libOpen && !sheets.length && !menu.isOpen && !state.player.theater) closeLibrary();
      if ((e.ctrlKey || e.metaKey) && (e.key === "v" || e.key === "V") && document.activeElement !== linkEl && document.activeElement.tagName !== "INPUT" && state.view === "download" && !state.libOpen && !sheets.length) {
        // Let the system's own paste land in the link box (Windows' clipboard history, Win+V,
        // pastes this way too); read the clipboard ourselves only if nothing arrived.
        pasted = false; linkEl.focus(); linkEl.select();
        setTimeout(() => { if (!pasted) pasteFromClipboard(); }, 120);
      }
    });
  }

  if (window.pywebview && window.pywebview.api && window.pywebview.api.boot) start();
  else window.addEventListener("pywebviewready", start, { once: true });

  return { recv, t, _state: state, _playFile: playFile };   // the last two for tests
})();
window.VG = VG;
