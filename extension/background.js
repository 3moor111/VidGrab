/* The extension's only other half: it answers the button on the video, and it is the only place
   that talks to the app for it. Two rules keep the feature from hammering the app:

     1. nothing is asked until the person clicks the button (the badge itself is pure DOM), and
     2. an answer is kept for ten minutes per address, so a second click is free.

   The toolbar badge is set here too. */
importScripts("bridge-client.js", "strings.js");

const B = globalThis.VidGrabBridge;
const S = globalThis.VidGrabStrings;

let appLang = "";                    // what the app's own window is set to, read from /v1/status
let appLangAt = 0;                   // when the app last answered
const LANG_TTL = 30 * 1000;          // an answer is trusted this long; a silence is not cached at
                                     // all, so pairing the browser or opening the app is noticed
                                     // by the very next question (a closed port refuses instantly)

async function languageForThisBrowser() {
  if (appLang && Date.now() - appLangAt <= LANG_TTL) return S.language(appLang);
  try {
    const saved = await B.stored();
    if (saved) {
      const r = await B.request(saved.port, "/v1/status", { token: saved.token, timeout: 3000 });
      if (r && r.status === 200 && r.data) {      // B.request answers {status, data}, not {ok}
        appLang = r.data.language || "";
        appLangAt = Date.now();
      }
    }
  } catch (e) {
    // the app is closed or the browser is not paired yet: answer from the browser
  }
  return S.language(appLang);
}
const TTL = 10 * 60 * 1000;          // a probe answer stays good for ten minutes
const cache = new Map();             // url -> {at, ok, data}
const inflight = new Map();          // url -> Promise, so two clicks share one probe

function remembered(url) {
  const hit = cache.get(url);
  if (!hit) return null;
  if (Date.now() - hit.at > TTL) { cache.delete(url); return null; }
  return hit;
}

function remember(url, ok, data) {
  cache.set(url, { at: Date.now(), ok, data });
  if (cache.size > 20) cache.delete(cache.keys().next().value);
}

async function client() {
  const found = await B.discover();
  if (!found) return { error: "app_closed" };
  if (!found.token) return { error: "not_paired" };
  return found;
}

async function probe(url) {
  const hit = remembered(url);
  if (hit) return hit.ok ? { ok: true, data: hit.data, cached: true } : { ok: false, error: hit.data, cached: true };
  if (inflight.has(url)) return inflight.get(url);
  const job = (async () => {
    const c = await client();
    if (c.error) return { ok: false, error: c.error };
    const r = await B.request(c.port, "/v1/probe", {
      method: "POST", token: c.token, body: { url }, timeout: 90000,
    });
    if (!r) return { ok: false, error: "app_closed" };
    if (r.status === 200 && r.data) {
      remember(url, true, r.data);
      return { ok: true, data: r.data };
    }
    if (r.status === 401) { await B.forget(); return { ok: false, error: "not_paired" }; }
    const why = (r.data && r.data.error) || "probe_failed";
    remember(url, false, why);
    return { ok: false, error: why };
  })().finally(() => inflight.delete(url));
  inflight.set(url, job);
  return job;
}

async function download(spec) {
  const c = await client();
  if (c.error) return { ok: false, error: c.error };
  const r = await B.request(c.port, "/v1/download", { method: "POST", token: c.token, body: spec, timeout: 15000 });
  if (!r) return { ok: false, error: "app_closed" };
  if (r.status === 200 && r.data && r.data.job_id) return { ok: true, job: r.data.job_id };
  if (r.status === 401) { await B.forget(); return { ok: false, error: "not_paired" }; }
  return { ok: false, error: (r.data && r.data.error) || "failed" };
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || typeof msg !== "object") return undefined;
  if (msg.type === "vg-status") {
    client().then((c) => sendResponse(c.error ? { ok: false, error: c.error } : { ok: true, info: c.info }));
    return true;
  }
  if (msg.type === "vg-probe") {
    probe(String(msg.url || "")).then(sendResponse);
    return true;
  }
  if (msg.type === "vg-download") {
    download(msg.spec || {}).then(sendResponse);
    return true;
  }
  if (msg.type === "vg-page-url") {
    // the top page's address, for a video inside an iframe that cannot read it itself
    const id = sender && sender.tab && sender.tab.id;
    if (typeof id !== "number") { sendResponse({ url: "" }); return undefined; }
    chrome.tabs.get(id).then((t) => sendResponse({ url: (t && t.url) || "" })).catch(() => sendResponse({ url: "" }));
    return true;
  }
  if (msg.type === "vg-lang") {
    // the popup and the button on the video both ask here: one answer, one rule
    languageForThisBrowser().then((lang) => sendResponse({ lang })).catch(() => sendResponse({ lang: "ar" }));
    return true;
  }
  if (msg.type === "badge") {
    chrome.action.setBadgeBackgroundColor({ color: "#2E7D52" });
    chrome.action.setBadgeText({ text: "✓" });
    setTimeout(() => chrome.action.setBadgeText({ text: "" }), 4000);
  }
  return undefined;
});
