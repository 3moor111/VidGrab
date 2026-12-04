"""VidGrab for Android: the desktop engine (vidgrab/engine.py, extractors.py, converter.py,
player.py, copied in at build time) driven over stdin/stdout by the Kotlin app.

Commands arrive as one JSON object per line on stdin; events leave as one JSON object per
line on stdout. Anything else the engine prints goes to stderr, so stdout stays clean.
"""
import json
import os
import sys
import threading
import traceback

_out = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1)


class _Tee:
    """stderr that also goes to a log file, for phones that hide app lines from logcat."""

    def __init__(self, stream, path):
        self.stream = stream
        self.file = None
        try:
            if os.path.exists(path) and os.path.getsize(path) > 2_000_000:
                os.replace(path, path + ".old")
            self.file = open(path, "a", encoding="utf-8", buffering=1)
        except OSError:
            pass

    def write(self, s):
        self.stream.write(s)
        if self.file:
            try:
                self.file.write(s)
            except (OSError, ValueError):
                pass
        return len(s)

    def flush(self):
        self.stream.flush()
        if self.file:
            try:
                self.file.flush()
            except (OSError, ValueError):
                pass

    def __getattr__(self, name):
        return getattr(self.stream, name)


if os.environ.get("VIDGRAB_LOG"):
    sys.stderr = _Tee(sys.stderr, os.environ["VIDGRAB_LOG"])
    import time as _time
    print(f"===== engine start {_time.strftime('%Y-%m-%d %H:%M:%S')} =====", file=sys.stderr, flush=True)
sys.stdout = sys.stderr
sys.path.insert(0, os.environ["VIDGRAB_YTDLP"])      # yt-dlp's zipapp
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

_lock = threading.Lock()


def emit(obj):
    line = json.dumps(obj, ensure_ascii=False, default=str)
    with _lock:
        _out.write(line + "\n")
        _out.flush()
    if obj.get("ev") not in ("job", "convert", "pong") or obj.get("status") not in ("downloading", "running", None):
        print("EV " + line[:1500], file=sys.stderr, flush=True)


from vidgrab import engine, converter, player  # noqa: E402


def _log(msg):        # yt-dlp's own messages go to logcat (stderr), for diagnosing a site
    if msg.startswith(("[download]  ", "[download] Destination")) and "%" in msg:
        return
    print(msg, file=sys.stderr, flush=True)


engine._Logger.debug = engine._Logger.info = lambda self, msg: _log(msg)
engine._Logger.warning = lambda self, msg: _log("WARNING: " + msg)
engine.COOKIE_HINT = "In Settings → Cookies, import a cookies.txt exported from a browser where you're signed in."

settings = dict(concurrent=2, prefer_h264=True, embed_thumbnail=True, cookies_browser="None",
                cookie_file="", playlist=False)
jobs = {}
converts = {}


def job_event(job):
    emit({"ev": "job", "id": job.id, "status": job.status, "percent": job.percent, "detail": job.detail,
          "filepath": job.filepath, "title": job.title, "item": job.item, "size_text": job.size_text})


manager = engine.DownloadManager(settings, job_event)


def _probe(req, url, playlist):
    s = dict(settings, playlist=playlist)
    try:
        info = engine.probe(url, s)
    except Exception as e:
        emit({"ev": "probe", "req": req, "ok": False, "error": engine.clean_error(e)})
        return
    srcs = []
    full = engine.cached_info(url, s)
    if full and not info.get("is_live"):
        try:
            for src in player.sources(full):
                if player.drm_locked(src):
                    continue
                v = src["video"]
                proto = v.get("protocol")
                if proto in ("mega", "abyss") or v.get("mega_key") or v.get("abyss_base"):
                    # Encrypted files: the player streams them through the engine's local relay
                    # (127.0.0.1), which decrypts as it goes, the same as on the desktop. Chosen by
                    # the source itself, so a page that embeds the player gets the relay too.
                    from vidgrab import streamrelay
                    mega = proto == "mega" or bool(v.get("mega_key"))
                    relay = streamrelay.wrap_mega(v) if mega else streamrelay.wrap_abyss(v)
                    srcs.append({"label": src["label"], "res": src["res"], "video": relay, "audio": None,
                                 "headers": {}, "hls": False, "audio_hls": False})
                    continue
                srcs.append({"label": src["label"], "res": src["res"], "video": src["video"].get("url"),
                             "audio": (src["audio"] or {}).get("url"), "headers": src["headers"],
                             "hls": "m3u8" in (src["video"].get("protocol") or "") or ".m3u8" in (src["video"].get("url") or ""),
                             "audio_hls": "m3u8" in ((src["audio"] or {}).get("protocol") or "")})
        except Exception:
            traceback.print_exc()
    # Each source also gets a converted stream for when the device can't decode the original
    # (H.264 4:4:4 or 10-bit): ffmpeg only starts if the player asks for it.
    from vidgrab import streamrelay
    for s in srcs:
        if s.get("video") and not s.get("hls"):
            s["convert"] = streamrelay.wrap_transcode(s["video"], s.get("headers") or {}, s.get("audio"))
    emit({"ev": "probe", "req": req, "ok": True, "info": info, "sources": srcs,
          "default_source": player.default_source(srcs) if srcs else 0})


def _convert(cid, src, fmt, bitrate, out_dir):
    cancel = threading.Event()
    converts[cid] = cancel
    emit({"ev": "convert", "id": cid, "status": "running", "percent": 0.0})
    try:
        os.makedirs(out_dir, exist_ok=True)
        out = converter.convert(src, fmt, bitrate, out_dir,
                                lambda p: emit({"ev": "convert", "id": cid, "status": "running", "percent": p}),
                                cancel)
        emit({"ev": "convert", "id": cid, "status": "done", "percent": 100.0, "filepath": out})
    except InterruptedError:
        emit({"ev": "convert", "id": cid, "status": "cancelled"})
    except Exception as e:
        emit({"ev": "convert", "id": cid, "status": "error", "error": str(e)[:300]})
    finally:
        converts.pop(cid, None)


def _warm():
    engine.warm_up()
    try:
        from vidgrab import playable
        print("video encoder for conversions:", playable.encoder(engine.find_ffmpeg()), file=sys.stderr, flush=True)
    except Exception:
        traceback.print_exc()
    emit({"ev": "ready", "ytdlp": engine.ytdlp_version(), "ffmpeg": bool(engine.find_ffmpeg())})


def handle(msg):
    cmd = msg.get("cmd")
    if cmd == "settings":
        settings.update(msg.get("settings") or {})
        manager.concurrency_changed()
    elif cmd == "probe":
        threading.Thread(target=_probe, args=(msg["req"], msg["url"], bool(msg.get("playlist"))),
                         daemon=True).start()
    elif cmd == "download":
        j = msg["job"]
        job = engine.Job(url=j["url"], mode=j["mode"], quality=str(j["quality"]), playlist=bool(j["playlist"]),
                         out_dir=j["out_dir"], id=j["id"])
        jobs[job.id] = job
        manager.submit(job)
    elif cmd == "cancel":
        job = jobs.get(msg["id"])
        if job:
            manager.cancel(job)
        ev = converts.get(msg["id"])
        if ev:
            ev.set()
    elif cmd == "convert":
        threading.Thread(target=_convert, args=(msg["id"], msg["src"], msg["fmt"], msg.get("bitrate", 192),
                                                 msg["out_dir"]), daemon=True).start()
    elif cmd == "clean":
        engine.clean_work_dir(msg.get("out_dir", ""))
    elif cmd == "log":          # the app's own notes (player errors…) for the same log file
        print("APP " + str(msg.get("msg"))[:2000], file=sys.stderr, flush=True)
    elif cmd == "ping":
        emit({"ev": "pong"})


def main():
    threading.Thread(target=_warm, daemon=True).start()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            handle(json.loads(line))
        except Exception as e:
            traceback.print_exc()
            emit({"ev": "log", "error": str(e)})


if __name__ == "__main__":
    main()
