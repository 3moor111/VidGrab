"""Streaming preview: libmpv draws the video straight into a Tk frame.

libmpv-2.dll ships next to the app (PyInstaller puts it in <bundle>/mpv); from source it is
read from vendor/mpv. Without it the preview simply isn't offered.
"""
from __future__ import annotations

import os
import logging
import queue
import re
import sys
import threading
from contextlib import contextmanager

from . import engine

log = logging.getLogger(__name__)
_lock = threading.Lock()
_mpv = None
_tried = False



def _dll_dirs():
    here = os.path.dirname(os.path.abspath(__file__))
    base = getattr(sys, "_MEIPASS", None)
    if base:
        yield os.path.join(base, "mpv")
        yield base
    yield os.path.join(os.path.dirname(here), "vendor", "mpv")


def load():
    """Import python-mpv with the bundled DLL; returns the module or None. Safe from any thread."""
    global _mpv, _tried
    with _lock:
        if _tried:
            return _mpv
        _tried = True
        for d in _dll_dirs():
            if os.path.isfile(os.path.join(d, "libmpv-2.dll")):
                os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
                if hasattr(os, "add_dll_directory"):
                    try:
                        os.add_dll_directory(d)
                    except OSError:
                        pass
                break
        try:
            import mpv
            _mpv = mpv
        except Exception:
            _mpv = None
        return _mpv


def available() -> bool:
    return load() is not None


# --------------------------------------------------------------------------- sources
# Cheapest-to-decode first: AV1 at 1080p+ stutters on PCs without AV1 hardware decoding.
_CODEC_RANK = (("avc", 0), ("h264", 0), ("vp9", 1), ("vp09", 1), ("hev", 2), ("hvc", 2), ("av01", 3))


def _codec_rank(f):
    v = (f.get("vcodec") or "").lower()
    return next((r for p, r in _CODEC_RANK if v.startswith(p)), 4)


def _has(f, kind):
    return f.get(kind) not in (None, "none")


def _headers(f: dict, info: dict) -> dict:
    h = dict(f.get("http_headers") or info.get("http_headers") or {})
    if "Cookie" not in h:          # the session's cookies for this URL (engine.probe), else the format's
        cookie = f.get("preview_cookie") or (f.get("cookies") and _cookie_pairs(f["cookies"]))
        if cookie:
            h["Cookie"] = cookie
    return h


def _cookie_pairs(raw: str) -> str:
    """yt-dlp's 'cookies' field ("a=1; Domain=x; Path=/; b=2; …") -> "a=1; b=2"."""
    attrs = {"domain", "path", "expires", "secure", "max-age", "httponly", "samesite"}
    pairs = [p.strip() for p in raw.split(";") if "=" in p]
    return "; ".join(p for p in pairs if p.split("=", 1)[0].strip().lower() not in attrs)


def sources(info: dict) -> list[dict]:
    """One playable source per resolution, best first: {label, res, video, audio, headers}."""
    formats = [f for f in info.get("formats") or [] if f.get("url")]
    if not formats and info.get("url"):
        formats = [info]
    audios = [f for f in formats if _has(f, "acodec") and not _has(f, "vcodec") and not engine._res(f)]
    audios.sort(key=lambda f: ((f.get("acodec") or "").startswith("mp4a"), f.get("abr") or f.get("tbr") or 0))
    best_audio = audios[-1] if audios else None
    # a site that names no codec still has a picture when it has a size (engine._is_video)
    videos = [f for f in formats if engine._is_video(f)
              and "watermark" not in (f.get("format_note") or "").lower()]
    out = []
    for res in sorted({engine._res(f) for f in videos}, reverse=True):
        at = [f for f in videos if engine._res(f) == res]
        # complete files beat split streams, then the cheapest codec, then direct over HLS
        pick = min(at, key=lambda f: (not engine._has_audio(f) and best_audio is not None, _codec_rank(f),
                                      "m3u8" in (f.get("protocol") or ""), -(f.get("fps") or 0),
                                      -(f.get("tbr") or 0)))
        fps = round(pick.get("fps") or 0)
        out.append({
            "label": f"{res}p" + (str(fps) if fps > 30 else ""),
            "res": res,
            "video": pick,
            "audio": None if engine._has_audio(pick) else best_audio,
            "headers": _headers(pick, info),
        })
    if not out and formats:   # unknown resolution (some file hosts): still playable
        f = formats[-1]
        out.append({"label": "Auto", "res": 0, "video": f, "audio": None,
                    "headers": _headers(f, info)})
    return out


_DRM = re.compile(r'#EXT-X-(?:SESSION-)?KEY:[^\n]*(?:METHOD=SAMPLE-AES|KEYFORMAT="(?!identity")|URI="skd:)')


def local_src(path: str) -> dict:
    """A file already on this computer, as a source the player can open.

    Same shape a probe returns, so the player, the seek bar and the ticks do not care where the
    video came from. mpv opens a plain path directly; there is no relay and no header for a
    file that is sitting on the disk, which is also why it starts instantly."""
    import os
    # the keys Player.open, default_source and the quality chip read on every source: without
    # "video"/"res" the library's Play raised KeyError and fell back to the system player
    return {"url": path, "video": {"url": path}, "audio": None, "res": 0, "headers": {},
            "local": True, "label": os.path.basename(path)}


def drm_locked(src: dict) -> bool:
    """True when an HLS source is DRM-encrypted (FairPlay/Widevine): no outside player can
    decode it, so the preview isn't offered. Plain AES-128 HLS (LuluStream) is fine."""
    v = src["video"]
    if "m3u8" not in (v.get("protocol") or "") and ".m3u8" not in v.get("url", ""):
        return False
    try:
        import urllib.request
        h = {k: val for k, val in src["headers"].items() if k.lower() in ("user-agent", "referer", "origin", "cookie")}
        if src.get("relay"):            # asked the way the relay will ask (streamrelay.wrap)
            from curl_cffi import requests as creq
            from . import streamrelay
            h = {k: val for k, val in src["headers"].items()
                 if k.lower() in ("referer", "origin", "cookie", "accept-language")}
            text = creq.get(v["url"], headers=h, impersonate=streamrelay.browser_target(), timeout=3).text[:65536]
        else:
            with urllib.request.urlopen(urllib.request.Request(v["url"], headers=h), timeout=3) as r:
                text = r.read(65536).decode("utf-8", "replace")
    except Exception:
        return False                   # can't tell: let the player try
    return bool(_DRM.search(text))


# --------------------------------------------------------------------------- the window's own player
# The preview plays in the page's own <video> (WebView2's Chromium player: smooth, drawn with the
# rest of the window, scrolls and sits under menus like any picture). mpv stays for what Chromium
# can't decode; the page falls back to it by itself when a video won't start.
_WEB_VCODECS = ("avc", "h264", "vp8", "vp9", "vp09", "av01")
_WEB_ACODECS = ("mp4a", "aac", "opus", "vorbis", "mp3", "flac")
WEB_EXTS = (".mp4", ".m4v", ".mov", ".webm", ".mp3", ".m4a", ".aac", ".ogg", ".oga", ".opus",
            ".wav", ".flac", ".weba")


def _codec_ok(codec, known) -> bool:
    c = (codec or "").lower()
    return not c or c == "none" or c.startswith(known)


def web_ok(src: dict) -> bool:
    """Can the window's own player take this source (else it goes straight to mpv)."""
    if src.get("local"):
        return True                       # the file's own codecs are checked by web_file_ok
    for f in (src.get("video"), src.get("audio")):
        if not f:
            continue
        if not _codec_ok(f.get("vcodec"), _WEB_VCODECS) or not _codec_ok(f.get("acodec"), _WEB_ACODECS):
            return False
        if (f.get("ext") or "") in ("flv", "3gp", "wmv", "avi"):
            return False
    return True


def web_file_ok(path: str) -> bool:
    """A file on this computer the window's own player can play: its kind of file, its video
    (8-bit H.264, VP8/9, AV1) and its sound (one track of AAC, MP3, Opus, Vorbis, FLAC, PCM).
    Anything else (HEVC, AC-3, several audio tracks to choose from...) plays in mpv."""
    import os
    ext = os.path.splitext(path)[1].lower()
    if ext not in WEB_EXTS and ext != ".mkv":
        return False
    ff = engine.find_ffmpeg()
    if not ff:
        return ext in WEB_EXTS
    import subprocess
    from . import playable
    try:
        err = subprocess.run([ff, "-hide_banner", "-i", path], capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=20,
                             creationflags=playable._NO_WINDOW).stderr
    except Exception:
        return ext in WEB_EXTS
    return streams_web_ok(err)


def streams_web_ok(ffmpeg_info: str) -> bool:
    """`ffmpeg -i`'s stream lines -> True when Chromium can play every stream that matters."""
    from . import playable
    videos = [ln for ln in ffmpeg_info.splitlines() if re.search(r"Stream #.*: Video:", ln)
              and "attached pic" not in ln]
    audios = [ln for ln in ffmpeg_info.splitlines() if re.search(r"Stream #.*: Audio:", ln)]
    if not videos and not audios:
        return False
    for ln in videos:
        codec = re.search(r"Video: (\w+)", ln).group(1).lower()
        if codec not in ("h264", "vp8", "vp9", "av1"):
            return False
        if playable._UNPLAYABLE.search(ln):
            return False
    if len(audios) > 1:
        return False                       # the gear menu's audio tracks need mpv
    for ln in audios:
        codec = re.search(r"Audio: (\w+)", ln).group(1).lower()
        if codec not in ("aac", "mp3", "opus", "vorbis", "flac") and not codec.startswith("pcm_"):
            return False
    return True


def _is_hls(f: dict) -> bool:
    return "m3u8" in (f.get("protocol") or "") or ".m3u8" in (f.get("url") or "").split("?")[0]


def web_plan(src: dict) -> dict:
    """Where the page's <video> reads this source: always through the relay (the page can't
    send a site's headers, and hls.js needs answers it is allowed to read)."""
    from . import streamrelay
    v = src["video"]
    if src.get("local"):
        import os
        sound_only = os.path.splitext(src["url"])[1].lower() in (".mp3", ".m4a", ".aac", ".ogg", ".oga",
                                                                  ".opus", ".wav", ".flac", ".weba")
        return {"video": streamrelay.wrap_file(src["url"]), "audio": None, "hls": False, "local": True,
                "picture": not sound_only}
    extra = v.get("extra_param_to_segment_url") or ""
    plain = not (src.get("relay") or extra)
    if v.get("mega_key"):
        video, hls = streamrelay.wrap_mega(v), False
    elif v.get("abyss_base"):
        video, hls = streamrelay.wrap_abyss(v), False
    else:
        video, hls = streamrelay.wrap(v["url"], src["headers"], extra, plain=plain), _is_hls(v)
    a = src.get("audio")
    audio = a and streamrelay.wrap(a["url"], src["headers"], a.get("extra_param_to_segment_url") or "", plain=plain)
    return {"video": video, "audio": audio or None, "hls": hls, "audio_hls": bool(a and _is_hls(a)),
            "local": False, "relay": not plain, "picture": bool(engine._is_video(v))}


def default_source(srcs: list[dict]) -> int:
    """Start at 720p or the best below it: starts fast and plays smoothly on most connections;
    higher qualities are one click away in the player."""
    return next((i for i, s in enumerate(srcs) if s["res"] <= 720), 0)


# --------------------------------------------------------------------------- player
_WATCHED = ("pause", "eof_reached", "duration", "time_pos", "demuxer_cache_time", "paused_for_cache",
            "seeking", "mute", "volume", "speed")


class _Closed(Exception):
    """The player was closed: its libmpv handle is gone (or about to go)."""


class Player:
    """One libmpv instance drawing into a window handle. Events arrive on mpv's thread and
    are handed to on_event(name), which must pass them to the UI thread.

    Every call into libmpv goes through _using(), and close() destroys the handle only once no
    call is running and none can start. Before, close() destroyed it at once from the page's
    thread while the command thread could be inside a call on it (and later queued commands ran
    on the dead handle: "access violation reading 0x40" in app.log). A call that is cut off like
    that writes into freed memory, and the app is then killed by Windows' heap check."""

    def __init__(self, wid: int, on_event):
        mpv = load()
        self._mpv = mpv
        self.m = mpv.MPV(
            wid=str(wid), vo="gpu-next", hwdec="auto-safe",
            # mpv's default scalers cost the GPU a lot each frame: on weak or busy graphics (and
            # on Windows' software renderer) it dropped 20+ frames a second, which looked like
            # stutter, and a seek took seconds to settle. "fast" draws with plain scaling: no
            # drops in the same tests, and the difference in the picture is hard to see.
            profile="fast",
            input_default_bindings=False, input_vo_keyboard=False, osc=False,
            input_cursor_passthrough=True,          # clicks reach the Tk frame
            cursor_autohide="no",                   # the player panel hides it (fullscreen only)
            keep_open="yes", idle="yes", force_window="no", cache="yes",
            demuxer_max_bytes="200MiB", demuxer_readahead_secs=30,
            audio_pitch_correction=True, ytdl=False, background_color="#0B0C0E",
            terminal=False)
        self.on_event = on_event
        self._gate = threading.Condition()
        self._busy = 0                    # calls into libmpv running right now
        self._closed = False
        # Setting a property or sending a command waits for mpv's core, which is busy for up to
        # ~100 ms while a stream opens or seeks: that froze the window (Hide preview stalled
        # before it moved). They go to one worker thread, in order, and the UI never waits.
        self._jobs: queue.Queue = queue.Queue()
        threading.Thread(target=self._work, daemon=True, name="mpv-commands").start()
        # The UI polls these several times a second. Reading a property waits for mpv's core,
        # which is busy while a stream opens (10+ ms a read, enough to stall animations): mpv
        # reports changes on its own thread instead, and get() answers from this copy.
        self._props: dict = {}
        for name in _WATCHED:
            self.m.observe_property(name.replace("_", "-"), self._observed)

        @self.m.event_callback("playback-restart")
        def _restart(_):
            on_event("playing")

        @self.m.event_callback("end-file")
        def _end(ev):
            reason = getattr(ev.data, "reason", None)
            if reason == mpv.MpvEventEndFile.ERROR:
                on_event("error")
            elif reason == mpv.MpvEventEndFile.EOF:
                on_event("ended")

    @contextmanager
    def _using(self):
        """Hold the libmpv handle alive for one call (raises _Closed once close() has begun)."""
        with self._gate:
            if self._closed:
                raise _Closed()
            self._busy += 1
        try:
            yield self.m
        finally:
            with self._gate:
                self._busy -= 1
                self._gate.notify_all()

    def _work(self):
        while True:
            fn = self._jobs.get()
            if fn is None:
                self._destroy()
                return
            try:
                with self._using():
                    fn()
            except _Closed:
                return
            except Exception:
                # a refused property or a stream mpv couldn't open: the player carries on with
                # the next command, but the reason is on record (it was dropped)
                log.warning("mpv command failed", exc_info=True)

    def _later(self, fn):
        self._jobs.put(fn)

    def _observed(self, name, value):
        self._props[name.replace("-", "_")] = value

    def open(self, src: dict, start: float = 0.0, paused: bool = False):
        m = self.m
        self._props.update(time_pos=start or 0.0, duration=None, eof_reached=False,
                           demuxer_cache_time=0.0, paused_for_cache=False, seeking=False,
                           pause=paused)
        video, audio = src["video"]["url"], src["audio"]["url"] if src["audio"] else None
        props = {}
        # pieces that need the playlist's signature added (Loom): mpv can't do that, the relay can
        extra = src["video"].get("extra_param_to_segment_url") or ""
        if src.get("relay") or extra:
            # file hosts: the relay sends the headers and passes their browser check
            from . import streamrelay
            if src["video"].get("mega_key"):   # encrypted: the relay decrypts it while playing
                video = streamrelay.wrap_mega(src["video"])
            elif src["video"].get("abyss_base"):   # its start is encrypted, and it may come in parts
                video = streamrelay.wrap_abyss(src["video"])
            else:
                video = streamrelay.wrap(video, src["headers"], extra)
            audio = audio and streamrelay.wrap(
                audio, src["headers"], (src["audio"] or {}).get("extra_param_to_segment_url") or "")
            props = {"referrer": "", "http-header-fields": []}
        else:
            h = dict(src["headers"])
            ua = h.pop("User-Agent", None)
            ref = h.pop("Referer", None)
            if ua:
                props["user-agent"] = ua
            props["referrer"] = ref or ""
            props["http-header-fields"] = [f"{k}: {v}" for k, v in h.items()]
        opts = {}
        if start:
            opts["start"] = f"{start:.2f}"
        if audio:
            opts["audio-files"] = audio

        def go():
            for k, v in props.items():
                m[k] = v
            m.pause = paused
            m.loadfile(video, "replace", **opts)
        self._later(go)

    def stop(self):
        self._later(lambda: self.m.command("stop"))

    def get(self, name, default=None):
        if name in self._props:                 # watched: no wait on mpv
            v = self._props[name]
            return default if v is None else v
        try:
            with self._using() as m:
                v = getattr(m, name)
            return default if v is None else v
        except Exception:
            return default

    def screenshot_raw(self, what="video"):
        """The current frame as a PIL image, or None (also once the player is closed)."""
        try:
            with self._using() as m:
                return m.screenshot_raw(what)
        except Exception:
            return None

    def set(self, name, value):
        if name in _WATCHED:
            self._props[name] = value           # show it at once; mpv confirms through the observer
        self._later(lambda: setattr(self.m, name, value))

    def command(self, *args):
        """Run any mpv command off the window's thread (sub-add, aid, ...)."""
        self._later(lambda: self.m.command(*args))

    def seek(self, seconds, mode="absolute"):
        self._later(lambda: self.m.seek(seconds, mode, "keyframes" if mode == "relative" else "exact"))

    def close(self):
        """Stop taking commands; the command thread destroys libmpv after the one it is running
        (the caller doesn't wait for mpv to shut down)."""
        self._jobs.put(None)

    def _destroy(self):
        with self._gate:
            self._closed = True
            while self._busy:                   # a property read or a still frame in progress
                self._gate.wait(0.5)
        try:
            self.m.terminate()
        except Exception:
            log.warning("mpv did not shut down cleanly", exc_info=True)
