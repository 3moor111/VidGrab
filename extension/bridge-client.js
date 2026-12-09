/* One copy of the conversation with the desktop app, used by the popup and by the service
   worker (the button on the video asks the worker, never the app directly).

   Loaded as a classic script in the popup and through importScripts() in the worker. */
(function () {
  "use strict";
  const HOST = "127.0.0.1";
  const PORTS = Array.from({ length: 10 }, (_, i) => 8731 + i);   // the app's bridge range

  async function request(port, path, opts) {
    const o = opts || {};
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), o.timeout || 8000);
    const headers = { "Content-Type": "application/json" };
    if (o.token) headers["X-VidGrab-Token"] = o.token;
    try {
      const r = await fetch(`http://${HOST}:${port}${path}`, {
        method: o.method || "GET",
        signal: ctrl.signal,
        cache: "no-store",
        headers,
        body: o.body === undefined ? undefined : JSON.stringify(o.body),
      });
      let data = null;
      try { data = await r.json(); } catch (e) { data = null; }
      return { status: r.status, data };
    } catch (e) {
      return null;                            // nothing listening, or the app closed
    } finally {
      clearTimeout(timer);
    }
  }

  async function stored() {
    const got = await chrome.storage.local.get({ bridge: null });
    return got.bridge && typeof got.bridge === "object" ? got.bridge : null;
  }

  async function remember(b) {
    await chrome.storage.local.set({ bridge: { port: b.port, token: b.token } });
  }

  async function forget() {
    await chrome.storage.local.remove("bridge");
  }

  /** The app, if it is running: {port, token, info}. token is null when not paired yet. */
  async function discover() {
    const saved = await stored();
    const order = saved && saved.port
      ? [saved.port].concat(PORTS.filter((p) => p !== saved.port))
      : PORTS.slice();
    for (const port of order) {
      const r = await request(port, "/v1/status", {
        token: saved && saved.port === port ? saved.token : null,
        timeout: 1500,
      });
      if (!r || !r.data || r.data.bridge !== 1) continue;
      if (r.status === 200) return { port, token: saved.token, info: r.data };
      if (r.status === 401) return { port, token: null, info: r.data };
    }
    return null;
  }

  globalThis.VidGrabBridge = { HOST, PORTS, request, stored, remember, forget, discover };
})();
