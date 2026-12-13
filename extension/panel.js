/* What the app said about a video, drawn the same way on the video itself and in the popup.

   One copy, two places: the button on the video (content.js, inside its own shadow root) and the
   toolbar popup both call VidGrabPanel.render() with the app's probe answer. Every quality the
   app found is a row you can see, with its size, instead of a closed dropdown: the first version
   showed one box and a Download button, and the qualities were hidden behind a click nobody made.

   Nothing here talks to the app. The caller passes `download(spec)`, which goes through the
   service worker; this file only draws, and it never builds markup from a website: titles,
   names and sizes go in as text. */
(() => {
  "use strict";
  if (globalThis.VidGrabPanel) return;

  const CSS = `
    .vgp { font: 13px/1.45 "Segoe UI", Tahoma, system-ui, sans-serif; color: #101214; }
    .vgp * { box-sizing: border-box; }
    .vgp-head { display: flex; gap: 10px; align-items: flex-start; }
    .vgp-thumb {
      position: relative; flex: none; width: 112px; height: 63px; border-radius: 8px;
      overflow: hidden; background: #E7E7E4;
    }
    .vgp-thumb img { width: 100%; height: 100%; object-fit: cover; display: block; }
    .vgp-dur {
      position: absolute; bottom: 4px; inset-inline-end: 4px; padding: 0 5px; border-radius: 4px;
      background: rgba(16,18,20,.82); color: #fff; font-size: 11px; line-height: 17px;
      direction: ltr; unicode-bidi: isolate;
    }
    .vgp-info { min-width: 0; flex: 1; }
    .vgp-title {
      font-weight: 650; margin: 0; word-break: break-word;
      display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
    }
    .vgp-meta { color: #5C6166; font-size: 12px; margin-top: 2px; overflow: hidden;
      text-overflow: ellipsis; white-space: nowrap; }
    .vgp-facts { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 8px; }
    .vgp-fact {
      border: 1px solid #DCDDD9; background: #F3F3F1; color: #3A3F44; border-radius: 999px;
      padding: 0 8px; font-size: 11px; line-height: 20px; white-space: nowrap;
    }
    .vgp-fact.live { background: #FDECEA; border-color: #F3C5C0; color: #B3261E; }
    .vgp-seg {
      display: flex; gap: 0; margin: 11px 0 8px; padding: 3px; border-radius: 10px;
      background: #F3F3F1; border: 1px solid #DCDDD9;
    }
    .vgp-seg button {
      flex: 1; border: 0; background: transparent; color: #5C6166; border-radius: 7px;
      padding: 6px 0; font: inherit; cursor: pointer; transition: background .15s, color .15s;
    }
    .vgp-seg button[aria-pressed="true"] { background: #101214; color: #fff; font-weight: 600; }
    .vgp-seg small { opacity: .7; font-size: 11px; margin-inline-start: 4px; }
    .vgp-list { display: flex; flex-direction: column; gap: 5px; }
    .vgp-row {
      display: flex; align-items: center; gap: 9px; width: 100%; text-align: start;
      border: 1.5px solid #E2E3DF; background: #fff; border-radius: 9px; padding: 7px 10px;
      font: inherit; color: inherit; cursor: pointer; transition: border-color .12s, background .12s;
    }
    .vgp-row:hover { border-color: #C9CAC5; background: #FAFAF8; }
    .vgp-row[aria-checked="true"] { border-color: #F5C400; background: #FFF8DA; }
    .vgp-row:focus-visible, .vgp-go:focus-visible, .vgp-seg button:focus-visible {
      outline: 2px solid #101214; outline-offset: 1px;
    }
    .vgp-dot {
      flex: none; width: 14px; height: 14px; border-radius: 50%; border: 1.5px solid #9A9EA2;
      display: inline-flex; align-items: center; justify-content: center;
    }
    .vgp-row[aria-checked="true"] .vgp-dot { border-color: #101214; }
    .vgp-row[aria-checked="true"] .vgp-dot::after {
      content: ""; width: 6px; height: 6px; border-radius: 50%; background: #101214;
    }
    .vgp-q { font-weight: 650; direction: ltr; unicode-bidi: isolate; }
    .vgp-tag {
      font-size: 10.5px; font-weight: 700; letter-spacing: .2px; padding: 0 5px; border-radius: 4px;
      line-height: 16px; background: #101214; color: #F5C400; direction: ltr; unicode-bidi: isolate;
    }
    .vgp-tag.soft { background: #ECECE9; color: #5C6166; }
    .vgp-size { margin-inline-start: auto; color: #5C6166; font-size: 12px; white-space: nowrap;
      direction: ltr; unicode-bidi: isolate; }
    .vgp-go {
      width: 100%; margin-top: 10px; border: 0; border-radius: 9px; background: #F5C400;
      color: #101214; font: inherit; font-weight: 700; padding: 10px 0; cursor: pointer;
      display: flex; align-items: center; justify-content: center; gap: 8px;
    }
    .vgp-go:hover { background: #FFD633; }
    .vgp-go:disabled { opacity: .6; cursor: default; }
    .vgp-go svg { width: 16px; height: 16px; flex: none; }
    .vgp-go span { direction: ltr; unicode-bidi: isolate; font-weight: 600; opacity: .8; }
    .vgp-note { color: #5C6166; font-size: 12px; margin: 7px 0 0; }
    .vgp-note.err { color: #B3261E; }
    .vgp-done { text-align: center; padding: 6px 0 2px; }
    .vgp-done b { color: #2E7D52; display: block; font-size: 14px; margin-bottom: 2px; }
  `;

  /** The download arrow, built node by node (no markup string anywhere in this file). */
  function arrow() {
    const NS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    for (const [k, v] of [["fill", "none"], ["stroke", "currentColor"], ["stroke-width", "2.4"],
      ["stroke-linecap", "round"], ["stroke-linejoin", "round"]]) svg.setAttribute(k, v);
    for (const d of ["M12 4v10", "M7.5 10 12 14.5 16.5 10", "M5 19.5h14"]) {
      const p = document.createElementNS(NS, "path");
      p.setAttribute("d", d);
      svg.append(p);
    }
    return svg;
  }

  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;          // titles come from websites: text only
    return n;
  }

  function fmtSize(T, bytes) {
    if (!bytes || bytes < 1) return "";
    const mb = bytes / (1024 * 1024);
    if (mb >= 1024) return `${(mb / 1024).toFixed(1)} ${T("جيجا")}`;
    return `${mb < 10 ? mb.toFixed(1) : Math.round(mb)} ${T("ميجا")}`;
  }

  function fmtTime(sec) {
    const s = Math.round(sec || 0);
    if (!s) return "";
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
    const two = (n) => String(n).padStart(2, "0");
    return h ? `${h}:${two(m)}:${two(r)}` : `${m}:${two(r)}`;
  }

  /** The short name people know a resolution by. */
  function tagFor(res) {
    if (res >= 2160) return "4K";
    if (res >= 1440) return "2K";
    if (res >= 1080) return "Full HD";
    if (res >= 720) return "HD";
    return "";
  }

  /** The best the video offers, in a few words: "1080p60 HDR", for the pill and the facts row. */
  function best(data) {
    const v = (data && data.video_options) || [];
    return v.length ? (v[0].label || `${v[0].res}p`) : "";
  }

  function rowsFor(T, data, mode) {
    if (mode === "audio") {
      const list = ((data.audio_options) || []).map((o, i) => ({
        value: String(o.kbps), label: `${o.kbps} kbps`, size: o.size,
        tag: i === 0 ? "MP3" : "", soft: i !== 0,
      }));
      if (!list.length) list.push({ value: "320", label: "320 kbps", size: 0, tag: "MP3" });
      return list;
    }
    const opts = data.video_options || [];
    if (!opts.length) {
      // the site gave no list of qualities (one file, or a page player): the app picks the best
      return [{ value: "best", label: T("أفضل جودة"), size: data.best_size || 0, tag: "", text: true }];
    }
    return opts.map((o) => ({
      value: String(o.res), label: o.label || `${o.res}p`, size: o.size, tag: tagFor(o.res),
    }));
  }

  /**
   * Draw the answer into `root` (emptied first).
   *   opts.T          the strings function of the caller's language
   *   opts.download   async ({mode, quality}) => {ok, error}
   *   opts.done       called after a download was queued (the caller closes or shows "done")
   *   opts.failed     optional (error) => true when the caller handled it (re-pair, ...)
   *   opts.foot       optional (root) => void, appends the caller's own last line
   */
  function render(root, data, opts) {
    const T = opts.T;
    while (root.firstChild) root.removeChild(root.firstChild);
    const box = el("div", "vgp");
    root.append(box);

    const head = el("div", "vgp-head");
    if (data.thumbnail) {
      const frame = el("div", "vgp-thumb");
      const img = el("img");
      img.alt = "";
      img.referrerPolicy = "no-referrer";
      img.decoding = "async";
      // a host that serves the picture only to its own player, or a page whose rules refuse
      // outside pictures: no picture rather than an empty grey box
      img.onerror = () => frame.remove();
      img.src = data.thumbnail;
      frame.append(img);
      const dur = fmtTime(data.duration);
      if (dur) frame.append(el("span", "vgp-dur", dur));
      head.append(frame);
    }
    const info = el("div", "vgp-info");
    info.append(el("p", "vgp-title", data.title || T("بدون عنوان")));
    const bits = [];
    if (data.uploader) bits.push(data.uploader);
    if (!data.thumbnail && data.duration) bits.push(fmtTime(data.duration));
    if (data.domain) bits.push(String(data.domain).replace(/^www\./, ""));
    if (bits.length) info.append(el("div", "vgp-meta", bits.join(" · ")));
    head.append(info);
    box.append(head);

    const facts = el("div", "vgp-facts");
    if (data.is_live) facts.append(el("span", "vgp-fact live", T("بث مباشر")));
    if (best(data)) facts.append(el("span", "vgp-fact", T("لحد {q}", { q: best(data) })));
    if (data.vcodec) facts.append(el("span", "vgp-fact", data.vcodec));
    if (data.audio_source_kbps) facts.append(el("span", "vgp-fact", T("الصوت {n} kbps", { n: data.audio_source_kbps })));
    if (data.is_playlist && data.count) facts.append(el("span", "vgp-fact", T("بلاي ليست فيها {n}", { n: data.count })));
    if (facts.childNodes.length) box.append(facts);

    let mode = "video";
    const seg = el("div", "vgp-seg");
    seg.setAttribute("role", "group");
    const vTab = el("button", null, T("فيديو"));
    const aTab = el("button", null, T("صوت MP3"));
    vTab.type = "button";
    aTab.type = "button";
    const nV = (data.video_options || []).length;
    if (nV > 1) vTab.append(el("small", null, String(nV)));
    seg.append(vTab, aTab);
    box.append(seg);

    const list = el("div", "vgp-list");
    list.setAttribute("role", "radiogroup");
    box.append(list);

    const go = el("button", "vgp-go");
    go.type = "button";
    box.append(go);
    const note = el("p", "vgp-note", data.is_playlist
      ? T("هينزل الفيديو اللي في اللينك لوحده. البلاي ليست كلها من VidGrab نفسه.")
      : T("هينزل في VidGrab على جهازك."));
    box.append(note);

    let chosen = null;
    const paintGo = () => {
      go.textContent = "";
      go.append(arrow());
      go.append(document.createTextNode(T("تنزيل")));
      if (chosen && !chosen.text) {
        const size = fmtSize(T, chosen.size);
        go.append(el("span", null, chosen.label + (size ? ` · ${size}` : "")));
      }
    };
    const pick = (row, node) => {
      chosen = row;
      for (const n of list.children) n.setAttribute("aria-checked", String(n === node));
      paintGo();
    };
    const fill = () => {
      while (list.firstChild) list.removeChild(list.firstChild);
      const rows = rowsFor(T, data, mode);
      let first = null;
      for (const row of rows) {
        const n = el("button", "vgp-row");
        n.type = "button";
        n.setAttribute("role", "radio");
        n.dataset.value = row.value;
        n.append(el("span", "vgp-dot"));
        n.append(el("span", row.text ? null : "vgp-q", row.label));
        if (row.tag) n.append(el("span", row.soft ? "vgp-tag soft" : "vgp-tag", row.tag));
        const size = fmtSize(T, row.size);
        n.append(el("span", "vgp-size", size || T("الحجم مش معروف")));
        n.addEventListener("click", () => pick(row, n));
        n.addEventListener("dblclick", () => { pick(row, n); go.click(); });
        list.append(n);
        if (!first) first = [row, n];
      }
      if (first) pick(first[0], first[1]);
    };
    const sync = () => {
      vTab.setAttribute("aria-pressed", String(mode === "video"));
      aTab.setAttribute("aria-pressed", String(mode === "audio"));
      fill();
    };
    vTab.addEventListener("click", () => { if (mode !== "video") { mode = "video"; sync(); } });
    aTab.addEventListener("click", () => { if (mode !== "audio") { mode = "audio"; sync(); } });
    sync();

    go.addEventListener("click", async () => {
      if (go.disabled || !chosen) return;
      go.disabled = true;
      go.textContent = T("بيضيف…");
      let r = null;
      try {
        r = await opts.download({ mode, quality: chosen.value });
      } catch (e) {
        r = { ok: false, error: "failed" };
      }
      go.disabled = false;
      paintGo();
      if (r && r.ok) {
        while (box.firstChild) box.removeChild(box.firstChild);
        const done = el("div", "vgp-done");
        done.append(el("b", null, T("اتضاف للتحميل ✓")));
        done.append(el("span", "vgp-note", T("هتلاقيه في VidGrab على طول.")));
        box.append(done);
        if (opts.done) opts.done(r);
        return;
      }
      const why = r && r.error;
      if (opts.failed && opts.failed(why)) return;
      note.className = "vgp-note err";
      note.textContent = why === "app_closed" || why === "no_worker"
        ? T("VidGrab مش بيرد. اتأكد إنه مفتوح.")
        : why === "not_paired"
          ? T("اربط المتصفح بـ VidGrab من أيقونة الإضافة الأول.")
          : why === "too_many"
            ? T("طلبات كتير في وقت قصير. استنى دقيقة وجرّب.")
            : T("مش قادر أضيف التحميل.");
    });

    if (opts.foot) opts.foot(box);
  }

  globalThis.VidGrabPanel = { CSS, render, best, arrow, fmtSize, fmtTime };
})();
