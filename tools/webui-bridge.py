"""Serves VidGrab's web window to a normal browser, for tools/webui-check.mjs.

The page talks to the real vidgrab.webapp.Api over HTTP instead of pywebview: POST /api/<name>
with the arguments as a JSON list calls that method, GET /events hands over what the Api's Pump
sent (long poll). Only three things are stood in for, because a test machine has none of them:
the native folder dialog, the libmpv player, and the network answer for links on example.com
(a fixed video with real-looking qualities, so the preview can be checked).

    python tools/webui-bridge.py --port 8765 [--lang ar] [--state /tmp/state.json]

Everything else (the download manager, the board, the library, the Audio Lab, the extension's
local bridge, settings) is the app's own code.
"""
import argparse
import json
import os
import queue
import sys
import tempfile
import time
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--lang", default="en")
    ap.add_argument("--welcomed", action="store_true")
    args = ap.parse_args()

    data = tempfile.mkdtemp(prefix="vg-webui-")
    os.environ["APPDATA"] = data
    from vidgrab import config, engine, webapp

    settings = config.load()
    settings["language"] = args.lang
    settings["download_dir"] = os.path.join(data, "Downloads")
    settings["welcomed"] = args.welcomed
    settings["check_updates"] = False
    os.makedirs(settings["download_dir"], exist_ok=True)
    config.save(settings)

    real_probe = engine.probe

    def probe(url, s, *a, **kw):
        if "example.com" not in url:
            return real_probe(url, s, *a, **kw)
        if "slow" in url:                 # a link that takes a while to read
            time.sleep(2.5)
        thumb = {"thumbnail": "https://example.com/thumb/" + ("blue" if "blue" in url else "red")} if "thumb" in url else {}
        return {**thumb, "title": "Sample video — رحلة إلى الأقصر", "domain": "example.com", "uploader": "VidGrab test",
                "duration": 245, "width": 1920, "height": 1080, "fps": 30, "vcodec": "H.264",
                "best_size": 52_000_000, "audio_source_kbps": 160,
                "video_options": [{"label": "1080p", "res": 1080, "size": 52_000_000},
                                  {"label": "720p", "res": 720, "size": 26_000_000},
                                  {"label": "480p", "res": 480, "size": 12_000_000}],
                "audio_options": [{"kbps": 160, "size": 4_900_000}, {"kbps": 128, "size": 3_900_000}]}
    engine.probe = probe

    api = webapp.Api()

    def fetch_thumb(url, headers):       # a plain coloured picture for the example.com thumbnails
        from PIL import Image
        import base64
        import io
        buf = io.BytesIO()
        Image.new("RGB", (320, 180), (40, 90, 220) if url.endswith("blue") else (220, 40, 40)).save(buf, "JPEG")
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    api._fetch_thumb = fetch_thumb
    events: "queue.Queue[list]" = queue.Queue()
    errors: list = []
    api._send = lambda batch: events.put(batch)
    api.pump.send = api._send
    api._dialog = lambda kind, **kw: settings["download_dir"] if kind == "folder" else None
    real_log = api.log_error
    api.log_error = lambda text: (errors.append(text), real_log(text))[1]

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, obj, code=200):
            body = json.dumps(obj, ensure_ascii=False, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if not self.path.startswith("/api/"):
                return self._json({"error": "not found"}, 404)
            name = self.path[5:]
            n = int(self.headers.get("Content-Length") or 0)
            call_args = json.loads(self.rfile.read(n) or b"[]")
            fn = getattr(api, name, None)
            if name.startswith("_") or not callable(fn):
                return self._json({"error": f"no api.{name}"}, 404)
            try:
                return self._json({"result": fn(*call_args)})
            except Exception as e:
                import traceback
                traceback.print_exc()
                return self._json({"error": f"{type(e).__name__}: {e}"}, 500)

        def do_GET(self):
            if self.path == "/events":
                out = []
                try:
                    out.extend(events.get(timeout=1.0))
                    while True:
                        out.extend(events.get_nowait())
                except queue.Empty:
                    pass
                return self._json(out)
            if self.path == "/errors":
                return self._json(errors)
            # Like pywebview's own server: the page's folder is the whole site, so the page
            # can't reach anything outside vidgrab/webui (what works here works in the app).
            web = os.path.join(ROOT, "vidgrab", "webui")
            path = os.path.normpath(os.path.join(web, self.path.split("?")[0].lstrip("/")))
            if not path.startswith(web + os.sep) or not os.path.isfile(path):
                self.send_response(404)
                self.end_headers()
                return
            kind = {".html": "text/html", ".css": "text/css", ".js": "text/javascript", ".ttf": "font/ttf",
                    ".png": "image/png", ".svg": "image/svg+xml"}.get(os.path.splitext(path)[1], "application/octet-stream")
            with open(path, "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", args.port), H)
    print(f"serving on {args.port}", flush=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        api._close_down()


if __name__ == "__main__":
    main()
