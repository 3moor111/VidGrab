"use strict";

/* VidGrab's popup. It is a thin client on purpose: it holds no extractor and no download code.
   It asks the desktop app what the open tab is, shows the qualities the app reported, and asks
   the app to download. Everything else (yt-dlp, the site plugins, ffmpeg, the queue) is the
   app's, so the extension can never drift out of step with it. */

const S = globalThis.VidGrabStrings;      // strings.js: every word, both languages
const P = globalThis.VidGrabPanel;        // panel.js: the answer, drawn as on the video
let LANG = "ar";                         // chosen at init: override, else the app, else the browser
const T = (text, fields) => S.t(LANG, text, fields);

const B = globalThis.VidGrabBridge;      // bridge-client.js: one copy of the conversation

const VIEW = document.getElementById("view");
const FOOT = document.getElementById("foot");
const RECONNECT = document.getElementById("reconnect");

let bridge = null;      // {port, token}
let appInfo = null;     // what /v1/status said
let probe = null;       // the app's answer about pageUrl
let pageUrl = null;

/* --- small helpers ---------------------------------------------------------------------- */

function node(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;     // never innerHTML: titles come from websites
  return n;
}

function clear() {
  VIEW.textContent = "";
}

function setFoot() {
  if (!appInfo) { FOOT.hidden = true; return; }
  FOOT.hidden = false;
  const bits = [appInfo.app || "VidGrab", appInfo.version || ""].filter(Boolean);
  if (appInfo.test) bits.push(T("نسخة تجريبية"));
  FOOT.textContent = bits.join(" · ");
}

function browserName() {
  return /Edg\//.test(navigator.userAgent) ? "Edge" : "Chrome";
}

/* --- talking to the app ----------------------------------------------------------------- */

async function call(port, path, opts) {
  return B.request(port, path, opts);
}

/** The worker's answer. Probes and downloads go through it, as the button on the video does:
    one answer cache for both, and one question at a time to the app, so the popup and a button
    on the page never collide in the app's one-at-a-time check. */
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

async function saveBridge(b) {
  bridge = b;
  await B.remember(b);
}

async function forgetBridge() {
  bridge = null;
  appInfo = null;
  await B.forget();
}

async function discover() {
  return B.discover();
}

async function activeTab() {
  const forced = new URLSearchParams(location.hash.slice(1)).get("url");
  if (forced) return { id: null, url: forced };     // lets the popup be opened as a tab for a check
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    return tab || null;
  } catch (e) {
    return null;
  }
}

/* --- states ------------------------------------------------------------------------------ */

function renderLoading(text) {
  clear();
  const box = node("div", "center");
  box.append(node("div", "spinner"));
  box.append(node("div", "meta", text));
  VIEW.append(box);
  setFoot();
}

function renderError(text, retry) {
  clear();
  const card = node("div", "card");
  card.append(node("p", "err", text));
  if (retry) {
    const again = node("button", "primary", T("جرّب تاني"));
    again.onclick = retry;
    card.append(again);
  }
  VIEW.append(card);
  setFoot();
}

function renderNoPage(text) {
  clear();
  const card = node("div", "card center");
  card.append(node("p", null, text));
  card.append(node("p", "hint", T("افتح فيديو في تاب عادي، وبعدين اضغط أيقونة VidGrab.")));
  VIEW.append(card);
  setFoot();
}

function renderNothing(text) {
  clear();
  const card = node("div", "card");
  card.append(node("h2", null, T("مفيش حاجة أنزّلها هنا")));
  card.append(node("p", "hint", text));
  card.append(node("p", "hint", T("لو الصفحة فيها فيديو مشغّل، جرّب تشغّله الأول وبعدين اضغط الأيقونة تاني.")));
  VIEW.append(card);
  setFoot();
}

function renderAppClosed() {
  clear();
  const card = node("div", "card");
  card.append(node("h2", null, T("VidGrab مقفول")));
  card.append(node("p", "hint", T("افتح VidGrab على الجهاز، وسيبه مفتوح وانت بتستخدم المتصفح. البرنامج هو اللي بينزّل، مش المتصفح.")));
  const again = node("button", "primary", T("دوّر عليه تاني"));
  again.onclick = init;
  card.append(again);
  VIEW.append(card);
  setFoot();
}

function renderPair(message) {
  clear();
  RECONNECT.hidden = true;
  const card = node("div", "card");
  card.append(node("h2", null, T("اربط المتصفح بـ VidGrab")));
  card.append(node("p", "hint",
    T("في VidGrab: الإعدادات ← إضافة المتصفح. هتلاقي كود من ٦ أرقام. اكتبه هنا مرة واحدة بس.")));
  const input = node("input");
  input.type = "text";
  input.inputMode = "numeric";
  input.autocomplete = "one-time-code";
  // no maxLength: a pasted "123 456" is 7 characters, and the browser would cut it before the
  // input handler below strips the space and keeps six digits
  input.placeholder = "••••••";
  input.addEventListener("input", () => { input.value = input.value.replace(/\D/g, "").slice(0, 6); });
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") submit(); });
  card.append(input);
  const btn = node("button", "primary", T("ربط"));
  card.append(btn);
  const err = node("p", "err");
  card.append(err);
  if (message) err.textContent = message;
  VIEW.append(card);
  setFoot();
  input.focus();

  async function submit() {
    const code = input.value.replace(/\D/g, "");
    if (code.length !== 6) { err.textContent = T("الكود ٦ أرقام."); return; }
    btn.disabled = true;
    const r = await call(bridge.port, "/v1/pair", { method: "POST", body: { code, label: browserName() }, timeout: 8000 });
    btn.disabled = false;
    if (r && r.status === 200 && r.data && r.data.token) {
      appInfo = r.data;
      await saveBridge({ port: bridge.port, token: r.data.token });
      return renderProbe();
    }
    const why = r && r.data && r.data.error;
    err.textContent = why === "locked"
      ? T("محاولات غلط كتير. استنى ٥ دقايق، أو اعمل كود جديد من VidGrab.")
      : why === "wrong_code"
        ? T("الكود غلط. اتأكد منه من VidGrab.")
        : T("مش قادر أربط. اتأكد إن VidGrab مفتوح وجرّب تاني.");
  }
  btn.onclick = submit;
}

function renderResult() {
  clear();
  const card = node("div", "card");
  VIEW.append(card);
  P.render(card, probe || {}, {
    T,
    download: (spec) => ask({ type: "vg-download", spec: { url: pageUrl, mode: spec.mode, quality: spec.quality } }),
    done: () => renderDone(),
    failed: (why) => {
      if (why !== "not_paired") return false;
      forgetBridge().then(() => renderPair(T("الجلسة اتلغت من VidGrab. اربط من جديد.")));
      return true;
    },
  });
  RECONNECT.hidden = false;
  setFoot();
}

function renderDone() {
  clear();
  const card = node("div", "card center");
  card.append(node("p", "ok", T("اتضاف للتحميل ✓")));
  card.append(node("p", "hint", T("هتلاقيه في VidGrab على طول، والملف بينزل في فولدر التحميل بتاعك.")));
  const close = node("button", "primary", T("تمام"));
  close.onclick = () => window.close();
  card.append(close);
  VIEW.append(card);
  setFoot();
}

function renderCandidates(found) {
  clear();
  const card = node("div", "card");
  card.append(node("h2", null, T("لقيت الفيديو ده في الصفحة")));
  card.append(node("p", "hint", T("VidGrab مش بيعرف الصفحة دي بنفسه، فاختار اللينك اللي فيه الفيديو:")));
  for (const c of found.candidates) {
    const row = node("div", "cand");
    row.append(node("div", "u", c.url.length > 90 ? c.url.slice(0, 88) + "…" : c.url));
    const tryIt = node("button", null, T("جرّب"));
    tryIt.onclick = () => probeCandidate(c.url);
    row.append(tryIt);
    card.append(row);
  }
  VIEW.append(card);
  RECONNECT.hidden = false;
  setFoot();
}

async function probeCandidate(url) {
  renderLoading(T("بيدوّر على الفيديو…"));
  const r = await ask({ type: "vg-probe", url });
  if (r && r.ok && r.data) {
    pageUrl = url;
    probe = r.data;
    return renderResult();
  }
  if (r && r.error === "not_paired") {
    await forgetBridge();
    return renderPair(T("الجلسة اتلغت من VidGrab. اربط من جديد."));
  }
  renderError(T("الفيديو ده مش مدعوم، أو محتاج تسجيل دخول."), () => scanPage());
}

/* Runs inside the page (chrome.scripting.executeScript): reads only what the page shows. */
function collectMedia() {
  const out = [];
  const seen = new Set();
  let blobs = 0;
  const add = (url) => {
    if (!url || typeof url !== "string") return;
    if (/^(blob:|data:|filesystem:)/i.test(url)) { blobs += 1; return; }
    if (!/^https?:/i.test(url) || seen.has(url)) return;
    seen.add(url);
    out.push({ url });
  };
  document.querySelectorAll("video").forEach((v) => add(v.currentSrc || v.src || v.getAttribute("src")));
  document.querySelectorAll("video source, audio source").forEach((s) => add(s.src || s.getAttribute("src")));
  document.querySelectorAll(
    'meta[property="og:video"], meta[property="og:video:url"], meta[property="og:video:secure_url"], meta[name="twitter:player:stream"]'
  ).forEach((m) => add(m.content));
  document.querySelectorAll('script[type="application/ld+json"]').forEach((s) => {
    let data = null;
    try { data = JSON.parse(s.textContent || "{}"); } catch (e) { return; }
    const walk = (o) => {
      if (!o || typeof o !== "object") return;
      if (Array.isArray(o)) { o.forEach(walk); return; }
      if (typeof o.contentUrl === "string") add(o.contentUrl);
      for (const v of Object.values(o)) walk(v);
    };
    walk(data);
  });
  return { pageUrl: location.href, candidates: out.slice(0, 8), blobs };
}

async function scanPage() {
  const tab = await activeTab();
  if (!tab || tab.id == null) return renderNothing(T("مش قادر أقرا الصفحة دي من هنا."));
  let found = null;
  try {
    const [res] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: collectMedia });
    found = res && res.result;
  } catch (e) {
    found = null;
  }
  if (!found) return renderNothing(T("الصفحة دي بتمنع القراءة، أو مش صفحة ويب عادية."));
  if (!found.candidates.length) {
    return renderNothing(found.blobs
      ? T("الفيديو في الصفحة دي بيتشغّل من مشغل مخفي (blob)، ومفيش لينك مباشر أنزّله منه.")
      : T("مش لاقي فيديو في الصفحة دي."));
  }
  renderCandidates(found);
}

async function renderProbe(fresh) {
  const tab = await activeTab();
  if (!tab || !tab.url) return renderNoPage(T("مش قادر أقرا التاب ده."));
  if (!/^https?:/i.test(tab.url)) return renderNoPage(T("الصفحة دي مش صفحة ويب عادية."));
  pageUrl = tab.url;
  probe = null;
  renderLoading(T("بيدوّر على الفيديو…"));
  const r = await ask({ type: "vg-probe", url: pageUrl, fresh: !!fresh });
  if (r && r.ok && r.data) {
    probe = r.data;
    return renderResult();
  }
  const why = r && r.error;
  if (why === "app_closed" || why === "no_worker" || why === "no_reply") {
    return renderError(T("VidGrab مش بيرد. اتأكد إنه لسه مفتوح."), init);
  }
  if (why === "not_paired") {
    await forgetBridge();
    return renderPair(T("الجلسة اتلغت من VidGrab. اربط من جديد."));
  }
  if (why === "busy") {
    return renderError(T("VidGrab مشغول بفيديو تاني. استنى لحظة وجرّب."), () => renderProbe(true));
  }
  return scanPage();       // the app could not read this page: look for the media in it
}

async function applyLanguage() {
  let lang = "";
  try {
    lang = await new Promise((res) => chrome.runtime.sendMessage({ type: "vg-lang" }, (r) => res(r && r.lang)));
  } catch (e) {
    lang = "";
  }
  LANG = lang || (await S.language());
  document.documentElement.lang = LANG;
  document.documentElement.dir = LANG === "ar" ? "rtl" : "ltr";   // the whole popup turns
  const pair = document.getElementById("reconnect");
  if (pair) pair.textContent = T("ربط تاني");
  const label = document.getElementById("opt-label");
  if (label) label.textContent = T("الزرار على الفيديوهات");
  const langLabel = document.getElementById("lang-label");
  if (langLabel) langLabel.textContent = T("اللغة");
  const select = document.getElementById("lang");
  if (select) {
    const names = { auto: T("تلقائي"), ar: T("عربي"), en: T("English") };
    for (const option of select.options) option.textContent = names[option.value] || option.value;
    select.value = (await chrome.storage.sync.get({ language: "auto" })).language;
  }
}

// the panel's look, once, from the same file that draws it on the video
const PANEL_STYLE = document.createElement("style");
PANEL_STYLE.textContent = P.CSS;
document.head.append(PANEL_STYLE);

async function init() {
  await applyLanguage();
  clear();
  renderLoading(T("بدوّر على VidGrab…"));
  RECONNECT.hidden = true;
  const found = await discover();
  if (!found) return renderAppClosed();
  bridge = found;
  appInfo = found.info;
  if (!found.token) return renderPair("");
  return renderProbe();
}

RECONNECT.onclick = async () => {
  await forgetBridge();
  renderPair("");
};

// The switch that hides the button on videos. It is remembered across restarts (sync storage),
// and content.js listens for the change, so it takes effect on open tabs at once.
const OVERLAY = document.getElementById("overlay");
chrome.storage.sync.get({ overlay: true }).then((got) => {
  OVERLAY.checked = got.overlay !== false;
}).catch(() => { OVERLAY.checked = true; });
OVERLAY.addEventListener("change", () => {
  chrome.storage.sync.set({ overlay: OVERLAY.checked });
});

const LANG_SELECT = document.getElementById("lang");
if (LANG_SELECT) {
  LANG_SELECT.addEventListener("change", async (e) => {
    await chrome.storage.sync.set({ language: e.target.value });   // remembered, and it wins
    await init();
  });
}

init();
