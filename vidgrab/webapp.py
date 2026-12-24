"""VidGrab's window, drawn by the system's web engine.

Why this exists
---------------
The window used to be CustomTkinter. Tk draws every widget on one thread, on the CPU, and
CustomTkinter redraws a widget by rebuilding its picture: an animation is Python code moving
and repainting widgets ~60 times a second while downloads, link checks and the player compete
for the same thread. However carefully each animation was tuned, any of them could stall the
moment something else ran, and the window flickered when views were swapped. That is the
lag, the stutter and the glitches people saw, and it could not be fixed inside Tk.

Here the window is a page in WebView2 (the Edge engine that ships with Windows 10 and 11),
through pywebview. Layout, text, the right-to-left Arabic layout and every animation are the
browser's: transitions run on the GPU compositor and keep running while Python is busy.
Nothing below the window changed: the download engine, the extension bridge, the library,
the Audio Lab's ffmpeg work, the updater and the history file are the same modules, called
the same way. This module is only the glue:

* Api: the methods the page calls (window.pywebview.api.*). Each call runs on its own thread
  (pywebview's doing), so a slow one never blocks the page. They return plain JSON values.
* Events go the other way through one pump thread: changes are collected (the newest state of
  each download replaces the older one) and sent to the page in one batch at most 20 times a
  second, as VG.recv([...]).
* The preview's video is drawn by libmpv into a native panel over the page (webplayer.py).

If WebView2 or pywebview can't start, run() falls back to the Tk window (ui.run), so nobody is
left without an app.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser

from . import (APP_NAME, APP_TITLE, APP_VERSION, TEST_BUILD, audiolab, bridge, config, engine,
               extractors, history, i18n, install_guide, library, player, subtitles, updater)
from .i18n import tr

log = logging.getLogger(__name__)

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "webui")
URL_RE = re.compile(r"https?://\S+?(?=https?://|\s|$)")
VIDEO_QUALITIES = ["Best", "2160p", "1440p", "1080p", "720p", "480p", "360p"]
AUDIO_QUALITIES = ["320 kbps", "256 kbps", "192 kbps", "128 kbps"]
BROWSERS = ["None", "Firefox", "Edge", "Chrome", "Brave", "Opera", "Vivaldi"]
SPEEDS = [0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0]
FITS = [("Original shape", "-1"), ("Stretch to 16:9", "16:9"), ("Stretch to 4:3", "4:3")]
STALL_S = 4.0


# --------------------------------------------------------------------------- small helpers
def _short(text, limit):
    text = str(text or "")
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _reveal(path, fallback_dir=""):
    try:
        if path and os.path.exists(path):
            if sys.platform == "win32":
                subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')
            else:
                _open(os.path.dirname(path))
        elif fallback_dir and os.path.isdir(fallback_dir):
            _open(fallback_dir)
    except OSError:
        log.warning("could not show %s", path, exc_info=True)


def _open(path):
    if sys.platform == "win32":
        os.startfile(path)
    else:
        subprocess.Popen(["xdg-open", path])


def _link_shape_ok(url):
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    host = parts.hostname or ""
    return bool(host) and "." in host and not host.startswith(".") and not host.endswith(".")


def _release_points(notes, limit=5):
    out = []
    for line in (notes or "").splitlines():
        line = line.strip()
        if not line or line.lower().startswith(("what's new", "what’s new", "#")):
            continue
        line = re.sub(r"^[-*•]\s*", "", line)
        line = re.sub(r"[*_`]", "", line)
        out.append(_short(line, 110))
        if len(out) == limit:
            break
    return out


def _badge(job):
    badge = "MP4" if job.mode == "video" else "MP3"
    if job.mode == "video" and job.quality not in ("best", "", None):
        badge += f" {job.quality}p"
    return badge


def _clipboard_text() -> str:
    """The clipboard's text (Windows). The page can't read it without a permission prompt."""
    if sys.platform != "win32":
        return ""
    import ctypes
    from ctypes import wintypes
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    u.GetClipboardData.restype = wintypes.HANDLE
    k.GlobalLock.restype = ctypes.c_void_p
    k.GlobalLock.argtypes = [wintypes.HGLOBAL]
    k.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    for _ in range(5):                    # another program may hold it for a moment
        if u.OpenClipboard(None):
            break
        time.sleep(0.03)
    else:
        return ""
    try:
        h = u.GetClipboardData(13)        # CF_UNICODETEXT
        if not h:
            return ""
        p = k.GlobalLock(h)
        try:
            return ctypes.wstring_at(p) if p else ""
        finally:
            k.GlobalUnlock(h)
    finally:
        u.CloseClipboard()


def _system_dark():
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False


# --------------------------------------------------------------------------- the event pump
class Pump:
    """Changes for the page, sent in batches. The newest state of a download replaces an older
    one still waiting; everything else goes in order."""

    def __init__(self, send, hz=20):
        self.send = send
        self.period = 1.0 / hz
        self._lock = threading.Lock()
        self._jobs: dict = {}
        self._items: list = []
        self._latest: dict = {}           # kind -> payload, only the newest counts (player clock)
        self._wake = threading.Event()
        self._stop = False
        threading.Thread(target=self._run, name="vidgrab-pump", daemon=True).start()

    def job(self, jid, payload):
        with self._lock:
            self._jobs[jid] = payload
        self._wake.set()

    def emit(self, kind, data=None):
        with self._lock:
            if kind == "row-removed":
                # a newer state of that row may still be waiting: sent after this, it would draw
                # the row again (jobs go at the end of the batch)
                self._jobs.pop(data, None)
            self._items.append([kind, data])
        self._wake.set()

    def latest(self, kind, data=None):
        with self._lock:
            self._latest[kind] = data
        self._wake.set()

    def stop(self):
        self._stop = True
        self._wake.set()

    def _run(self):
        while not self._stop:
            self._wake.wait()
            self._wake.clear()
            start = time.monotonic()
            with self._lock:
                jobs, items, latest = self._jobs, self._items, self._latest
                self._jobs, self._items, self._latest = {}, [], {}
            batch = items
            if jobs:
                batch.append(["jobs", list(jobs.values())])
            batch.extend([k, v] for k, v in latest.items())
            if batch:
                try:
                    self.send(batch)
                except Exception:
                    log.warning("sending %d events to the page failed", len(batch), exc_info=True)
            # at most `hz` batches a second: progress lands smoothly, the page never floods
            rest = self.period - (time.monotonic() - start)
            if rest > 0 and not self._stop:
                time.sleep(rest)


# --------------------------------------------------------------------------- the player's control
class PlayerControl:
    """What PlayerPanel did around mpv, without the widgets: sources and quality, the loading /
    playing / error state, one retry through the relay, subtitles next to a file, and the
    clock the page draws its seek bar from."""

    def __init__(self, api):
        self.api = api
        self.video = None                 # webplayer.NativeVideo, made once the window is up
        self.srcs: list = []
        self.idx = 0
        self.state = "idle"
        self.current = None
        self.current_start = 0.0
        self.retried: set = set()
        self.sub_files: dict = {}
        self.audio_ids: dict = {}
        self._pos_seen, self._pos_at = None, 0.0
        self._ticking = False
        self.engine = "mpv"               # "web": the page's own <video> plays it (open_web)

    # --------------------------------------------------------------- set up
    def attach(self, window):
        from . import webplayer
        self.video = webplayer.NativeVideo(window, self._event)

    def available(self):
        return self.video is not None and self.video.available()

    def _setting(self, key, default):
        return self.api.settings.get(key, default)

    def _player(self):
        return self.video.ensure_player() if self.video is not None else None

    # --------------------------------------------------------------- opening
    def describe(self):
        labels = [s["label"] for s in self.srcs]
        return {"labels": labels, "index": self.idx, "subs": list(self.sub_files),
                "speed": self._setting("player_speed", 1.0), "fit": self._setting("player_fit", "-1"),
                "volume": self._setting("player_volume", 100)}

    def open_sources(self, srcs, local_path=None):
        p = self._player()
        if p is None:
            return False
        self.srcs = list(srcs)
        if not self.srcs:
            return False
        self.engine = "mpv"
        self.idx = player.default_source(self.srcs) if not local_path else 0
        self.retried = set()
        self._refresh_subs(local_path)
        self._prep(p, local_path)
        self._open(self.srcs[self.idx], 0.0)
        return True

    def _prep(self, p, local):
        self.audio_ids = {}
        p.set("speed", float(self._setting("player_speed", 1.0)))
        p.set("video-aspect-override", self._setting("player_fit", "-1"))
        p.set("volume", float(self._setting("player_volume", 100)))
        p.set("mute", False)
        if local:
            p.set("sub-auto", "no")         # the picker starts at Off

    # --------------------------------------------------------------- the window's own player
    # The page plays the video in its own <video> (player.web_plan); Python hands it the
    # addresses, keeps the settings and the subtitles, and takes over with mpv when the page
    # says the video won't start there (fallback).
    def open_web(self, srcs, local_path=None):
        srcs = list(srcs)
        if not srcs:
            return None
        idx = 0 if local_path else player.default_source(srcs)
        ok = player.web_file_ok(local_path) if local_path else player.web_ok(srcs[idx])
        if not ok:
            return None
        if self.engine == "mpv" and self.state != "idle":
            self.stop()
        self.srcs, self.idx, self.retried = srcs, idx, set()
        self.engine, self.state, self.local_path = "web", "web", local_path
        self.current, self.current_start = srcs[idx], 0.0
        self._refresh_subs(local_path)
        d = self.describe()
        d.update(engine="web", web=player.web_plan(srcs[idx]))
        return d

    def web_quality(self, i):
        """The page's quality menu: where that quality plays, or None when only mpv can."""
        i = int(i)
        if self.engine != "web" or not 0 <= i < len(self.srcs):
            return None
        self.idx = i
        self.current = self.srcs[i]
        if not player.web_ok(self.current):
            return None
        return player.web_plan(self.current)

    def web_retry(self):
        """The page's video didn't start: once more through the relay as a browser (file hosts
        that refuse anything else), else None and the page asks for mpv."""
        src = self.current
        if self.engine != "web" or src is None or src.get("local") or id(src) in self.retried:
            return None
        if src.get("relay") or src["video"].get("mega_key") or src["video"].get("abyss_base"):
            return None
        self.retried.add(id(src))
        src["relay"] = True
        log.info("player: %s didn't start in the window's player; trying it through the relay", src.get("label"))
        return player.web_plan(src)

    def fallback(self, pos=0.0, paused=False):
        """The window's player couldn't play it: mpv takes over at the same place."""
        if self.engine != "web" or self.current is None:
            return None
        p = self._player()
        if p is None:
            return None
        log.info("player: %s plays in mpv instead of the window's player", self.current.get("label"))
        self.engine = "mpv"
        self._prep(p, self.current.get("local"))
        self._open(self.current, max(0.0, float(pos or 0)), bool(paused))
        d = self.describe()
        d["engine"] = "mpv"
        return d

    def remember(self, name, value):
        """The page's player changed a setting the next video starts with."""
        if name == "volume":
            self.api._set("player_volume", round(max(0.0, min(100.0, float(value)))))
        elif name == "speed" and float(value) in SPEEDS:
            self.api._set("player_speed", float(value))
        elif name == "fit" and value in dict((v, k) for k, v in FITS):
            self.api._set("player_fit", value)
        return True

    def web_sub(self, name):
        """A subtitle file next to the video, as WebVTT for the page's <track> ("" = Off)."""
        path = self.sub_files.get(name)
        if not path:
            return ""
        try:
            with open(path, "rb") as f:
                return subtitles.to_vtt(subtitles.parse(f.read()))
        except (OSError, ValueError):
            log.warning("player: subtitle %s couldn't be read", path, exc_info=True)
            return ""

    def _open(self, src, start, paused=False):
        self.state = "loading"
        self.current, self.current_start = src, start
        self._pos_seen = None
        self.api.pump.latest("player", self._clock())
        self.video.player.open(src, start, paused)
        self._start_ticking()
        if src.get("local"):
            # A damaged file can leave mpv reading it without ever saying it failed (random bytes
            # can look like a sound stream). A file on this computer starts within a second or
            # two, so one still loading after LOCAL_LOAD_LIMIT seconds is shown as one that can't play.
            threading.Timer(self.LOCAL_LOAD_LIMIT, self._local_too_slow, args=(src,)).start()

    LOCAL_LOAD_LIMIT = 10.0

    def _local_too_slow(self, src):
        if self.current is src and self.state == "loading":
            log.warning("player: %s did not start in %.0f s; showing it as unplayable",
                        src.get("label"), self.LOCAL_LOAD_LIMIT)
            self.state = "error"
            self.api.pump.latest("player", self._clock())

    def _refresh_subs(self, path):
        files = subtitles.sidecars(path) if path else []
        self.sub_files = {tr("Off"): None}
        for p in files:
            name = subtitles.label(p)
            if name in self.sub_files:
                name = "%s (%s)" % (name, os.path.basename(p))
            self.sub_files[name] = p

    def _retry_through_relay(self):
        src = self.current
        # a file on this computer has nothing to gain from the relay (it fetches web addresses):
        # trying it left a broken file on a black "loading" screen with no message
        if src is None or src.get("local") or id(src) in self.retried or self.state != "loading":
            return False
        self.retried.add(id(src))
        src["relay"] = True
        self.video.player.open(src, self.current_start, False)
        return True

    # --------------------------------------------------------------- mpv's news
    def _event(self, name, data):
        if name in ("click", "dblclick", "move"):
            self.api.pump.emit("player-pointer", name)
            return
        if name == "playing":
            if self.state == "loading":
                self.state = "playing"
                self._refresh_audio()
        elif name == "error":
            if self.state not in ("loading", "playing"):
                return
            if self._retry_through_relay():
                return
            self.state = "error"
        elif name == "ended":
            pass
        self.api.pump.latest("player", self._clock())

    def _refresh_audio(self):
        p = self.video.player if self.video else None
        try:
            tracks = [t for t in (p.get("track_list", []) or []) if t.get("type") == "audio"]
        except Exception:
            tracks = []
        self.audio_ids = {}
        if len(tracks) >= 2:
            for n, t in enumerate(tracks, 1):
                name = " ".join(x for x in (t.get("title"), (t.get("lang") or "").upper()) if x) \
                    or "%s %d" % (tr("Audio"), n)
                while name in self.audio_ids:
                    name += " "
                self.audio_ids[name] = t.get("id")
        cur = next((k for k, v in self.audio_ids.items() if v == p.get("aid")), None) if p else None
        self.api.pump.emit("player-tracks", {"audio": list(self.audio_ids), "current": cur})

    def _clock(self):
        p = self.video.player if self.video is not None else None
        if p is None:
            return {"state": self.state}
        pos = p.get("time_pos", 0.0) or 0.0
        paused = bool(p.get("pause", False) or p.get("eof_reached", False))
        stalled = False
        now = time.monotonic()
        if paused or pos != self._pos_seen:
            self._pos_seen, self._pos_at = pos, now
        elif self.state == "playing" and self._pos_at and now - self._pos_at >= STALL_S:
            stalled = True
        return {"state": self.state, "pos": pos, "dur": p.get("duration"),
                "cache": p.get("demuxer_cache_time", 0.0) or 0.0, "paused": paused,
                "eof": bool(p.get("eof_reached", False)),
                # after a seek mpv waits for the new part without "paused for cache": show the
                # spinner then too, not a still picture that looks stuck
                "buffering": bool(p.get("paused_for_cache", False) or (p.get("seeking", False) and not paused))
                             and self.state == "playing",
                "stalled": stalled, "volume": p.get("volume", 100), "mute": bool(p.get("mute", False)),
                "speed": p.get("speed", 1.0), "index": self.idx, "at": time.time()}

    def _start_ticking(self):
        if self._ticking:
            return
        self._ticking = True

        def tick():
            try:
                while self.state != "idle" and self.engine == "mpv" and self.video is not None \
                        and self.video.player is not None:
                    self.api.pump.latest("player", self._clock())
                    time.sleep(0.25)
            finally:
                self._ticking = False
        threading.Thread(target=tick, name="vidgrab-player-clock", daemon=True).start()

    # --------------------------------------------------------------- the page's commands
    def command(self, name, value=None):
        p = self.video.player if self.video is not None else None
        if p is None:
            return None
        if name == "toggle":
            if p.get("eof_reached", False):
                p.seek(0)
                p.set("pause", False)
            else:
                p.set("pause", not p.get("pause", False))
        elif name == "pause":
            p.set("pause", True)
        elif name == "play":
            p.set("pause", False)
        elif name == "seek":                       # value: seconds, absolute
            p.seek(max(0.0, float(value)))
        elif name == "nudge":
            p.seek(float(value), "relative")
        elif name == "volume":
            v = max(0.0, min(100.0, float(value)))
            p.set("volume", v)
            self.api._set("player_volume", round(v))
            if v > 0 and p.get("mute", False):
                p.set("mute", False)
        elif name == "mute":
            p.set("mute", not p.get("mute", False))
        elif name == "speed":
            v = float(value)
            if v in SPEEDS:
                p.set("speed", v)
                self.api._set("player_speed", v)
        elif name == "fit":
            if value in dict((v, k) for k, v in FITS):
                p.set("video-aspect-override", value)
                self.api._set("player_fit", value)
        elif name == "quality":
            i = int(value)
            if 0 <= i < len(self.srcs) and i != self.idx:
                self.idx = i
                pos, paused = p.get("time_pos", 0.0) or 0.0, p.get("pause", False)
                self._open(self.srcs[i], pos, paused)
        elif name == "audio":
            i = self.audio_ids.get(value)
            if i is not None:
                p.set("aid", i)
        elif name == "subtitle":
            path = self.sub_files.get(value)
            if path is None:
                p.set("sub-visibility", False)
            else:
                p.set("sub-visibility", True)
                p.command("sub-add", path, "select")
        self.api.pump.latest("player", self._clock())
        return True

    def stop(self):
        self.state = "idle"
        self.current = None
        if self.video is not None and self.video.player is not None:
            self.video.player.stop()
            self.video.place(0, 0, 1, 1, False)
        self.api.pump.latest("player", {"state": "idle"})

    def close(self):
        self.state = "idle"
        if self.video is not None:
            self.video.close()


# --------------------------------------------------------------------------- the API

class _FileCheck:
    """os.path.isfile with a short memory: the library refreshes a few times a second while
    downloads run, and looking at every file on disk each time adds up with a big library."""

    def __init__(self, ttl=3.0):
        self.ttl, self._seen = ttl, {}

    def __call__(self, path):
        now = time.monotonic()
        hit = self._seen.get(path)
        if hit and now - hit[1] < self.ttl:
            return hit[0]
        ok = os.path.isfile(path)
        if ok:      # only "there" is remembered, so a file that just finished shows at once
            if len(self._seen) > 5000:
                self._seen.clear()
            self._seen[path] = (True, now)
        return ok

    def forget(self):
        self._seen.clear()

class Api:
    """Everything the page can ask for. Public methods are exposed to JavaScript."""

    def __dir__(self):
        # pywebview builds window.pywebview.api by walking every public attribute of this object,
        # and of those objects in turn, from a background thread while the page loads. That walk
        # reached the window's WinForms form, the video panel and the download engine: reading
        # .NET controls off their own thread can stall, and the page then waited for its API
        # forever (a Windows test run stuck on the splash screen). Only the methods are the API.
        return [n for n in dir(type(self)) if not n.startswith("_") and callable(getattr(type(self), n))]

    def __init__(self):
        self.settings = config.load()
        i18n.set_language(self.settings.get("language"))
        self.window = None
        self._lock = threading.RLock()
        self._quitting = False
        self._fs = False
        self.pump = Pump(self._send)
        self._page_errors: list = []
        # the board: rows in the order they were added, with their badge and number
        self.rows: dict[str, dict] = {}
        self._seq = 0
        self.archive: list = []
        self.disk_items: list = []
        self._history_writer = history.Writer()
        self._history_shape = None
        self._history_saved = 0.0
        self.manager = engine.DownloadManager(self.settings, self._job_changed)
        self.bridge = bridge.Bridge(self.settings, probe=lambda url: engine.probe(url, self.settings),
                                    queue=self._bridge_queue, info=self._bridge_info,
                                    save=lambda: config.save(self.settings))
        if self.settings.get("bridge_enabled", True):
            try:
                self.bridge.start()
            except Exception:
                log.exception("the extension bridge did not start")
        # the link being previewed
        self._preview_token = 0
        self._probed_url = None
        self._poster_url = ""
        self._video_opts: list = []
        self._audio_opts: list = []
        self._play_srcs: list = []
        self.playerctl = PlayerControl(self)
        # library
        self._file_check = _FileCheck()
        self._lib = library.Library(exists=self._file_check)
        self._thumbs = library.Thumbs()
        self._scan_token = 0
        # updates
        self._update: updater.Release | None = None
        self._updating = False
        # audio lab
        self.lab_sessions_path = os.path.join(config.app_data_dir(), audiolab.SESSIONS_FILE)
        self.lab_sessions = audiolab.load_sessions(self.lab_sessions_path)
        for s in self.lab_sessions:
            if s.get("status") == "running":
                s["status"], s["message"] = "cancelled", "The app was closed while this was running."
        self._lab_busy = False
        self._lab_cancel = threading.Event()
        self._lab_save_lock = threading.Lock()
        self._lab_save_pending = None
        self._lab_formats = None
        self._restore_history()

    # =========================================================== plumbing
    def _send(self, batch):
        w = self.window
        if w is None or self._quitting:
            return
        w.evaluate_js("window.VG && VG.recv(%s)" % json.dumps(batch, ensure_ascii=False, default=str))

    def _set(self, key, value):
        self.settings[key] = value
        config.save(self.settings)

    def _dialog(self, kind, **kw):
        import webview
        kinds = {"folder": webview.FileDialog.FOLDER, "open": webview.FileDialog.OPEN,
                 "save": webview.FileDialog.SAVE}
        try:
            r = self.window.create_file_dialog(kinds[kind], **kw)
        except Exception:
            log.exception("the %s dialog failed", kind)
            return None
        if not r:
            return None
        return r if isinstance(r, str) else r[0]

    # =========================================================== start-up
    def boot(self):
        """Everything the page needs to draw itself the first time."""
        log.info("boot: the page asked for its first state")
        s = self.settings
        lang = i18n.language()
        return {
            "app": APP_NAME, "title": APP_TITLE, "version": APP_VERSION, "test": TEST_BUILD,
            "lang": lang, "strings": i18n.AR if lang == "ar" else {},
            "platform": sys.platform,
            "settings": {k: s.get(k) for k in (
                "download_dir", "mode", "video_quality", "audio_bitrate", "concurrent", "prefer_h264",
                "embed_thumbnail", "cookies_browser", "appearance", "language", "check_updates",
                "animations", "welcomed", "whats_new_seen", "player_speed", "player_fit", "player_volume",
                "audiolab_out_dir", "playlist")},
            "system_dark": _system_dark(),
            "browsers": BROWSERS, "video_qualities": VIDEO_QUALITIES, "audio_qualities": AUDIO_QUALITIES,
            "speeds": SPEEDS, "fits": [[tr(k), v] for k, v in FITS],
            "rows": [self._row_json(r) for r in self._ordered_rows()],
            "extension": self.extension_state(),
            "x": self.x_state(),
            "first_guide": install_guide.is_first_run(s),
            "player": self.playerctl.available(),
            "lab": self._lab_boot(),
            # VIDGRAB_SMOKE=1: the page tours itself, reports, and the app quits (Windows CI)
            "smoke": bool(os.environ.get("VIDGRAB_SMOKE")),
            "smoke_video": os.environ.get("VIDGRAB_SMOKE_VIDEO") or "",
            # links (local test servers in CI) the smoke run pastes and watches as previews
            "smoke_streams": (os.environ.get("VIDGRAB_SMOKE_STREAMS") or "").split(),
            # a file the page's player can't decode (HEVC): it must still play, in mpv
            "smoke_fallback": os.environ.get("VIDGRAB_SMOKE_FALLBACK") or "",
            # VIDGRAB_FINDCHECK=1/2: instead of the tour, the library's Find files is tried on a
            # moved folder (CI sets the folders up and answers the folder picker), 2 after a restart
            "findcheck": (os.environ.get("VIDGRAB_FINDCHECK") or "") if os.environ.get("VIDGRAB_SMOKE") else "",
        }

    def ready(self):
        """The page is on screen: start the work that would compete with its first frames."""
        log.info("ready: the page is on screen")
        threading.Thread(target=self._warm_up, name="vidgrab-warm-up", daemon=True).start()
        if self.settings.get("check_updates", True) and not TEST_BUILD:
            threading.Timer(4.0, lambda: self.check_update(True)).start()
        return True

    def _warm_up(self):
        try:
            engine.warm_up()
            player.load()
            engine.clean_work_dir(self.settings["download_dir"])
        except Exception:
            log.exception("warming up failed")
        js = next((n for n in ("deno", "node", "bun") if shutil.which(n)), None)
        ff = engine.find_ffmpeg()
        about = "  ·  ".join((
            f"{APP_NAME} {APP_VERSION}", tr("download engine {v}", v=engine.ytdlp_version()),
            tr("MP3 and MP4 converter ready" if ff else "Converter missing: MP3 and merging will fail"),
            tr("YouTube support ready" if js else "For YouTube, install Node.js from nodejs.org")))
        self.pump.emit("about", about)
        self.pump.emit("player-available", self.playerctl.available())

    def set_setting(self, key, value):
        allowed = {"mode", "video_quality", "audio_bitrate", "concurrent", "prefer_h264", "embed_thumbnail",
                   "cookies_browser", "appearance", "animations", "check_updates", "welcomed", "playlist",
                   "whats_new_seen",
                   install_guide.SEEN_KEY}
        if key not in allowed:
            return False
        if key == "concurrent":
            value = max(1, min(5, int(value)))
        self._set(key, value)
        if key == "concurrent":
            self.manager.concurrency_changed()
        return True

    def titlebar(self, dark):
        """Colour Windows' own title bar to match the page (Windows 10 20H1+ and 11)."""
        if sys.platform != "win32" or self.window is None:
            return False
        try:
            import ctypes
            form = self.window.native
            hwnd = int(form.Handle.ToInt64())
            val = ctypes.c_int(1 if dark else 0)
            for attr in (20, 19):          # DWMWA_USE_IMMERSIVE_DARK_MODE (and its old number)
                if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val),
                                                              ctypes.sizeof(val)) == 0:
                    break
            # Windows repaints the frame only when the window changes: nudge it
            ctypes.windll.user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0020)
            return True
        except Exception:
            log.info("title bar colour not set", exc_info=True)
            return False

    def language(self, value):
        """A new language takes a restart: the page is laid out for one direction."""
        self._set("language", value if value in ("auto", "en", "ar") else "auto")
        return True

    # =========================================================== the board
    def _row_json(self, r):
        job = r["job"]
        exists = bool(job.filepath) and os.path.isfile(job.filepath)
        return {"id": job.id, "seq": r["seq"], "badge": r["badge"], "url": job.url, "title": job.title,
                "mode": job.mode, "quality": job.quality, "status": job.status, "percent": job.percent,
                "detail": job.detail, "item": job.item, "size": job.size_text, "path": job.filepath,
                "exists": exists, "lit": r.get("lit", False)}

    def _ordered_rows(self):
        return sorted(self.rows.values(), key=lambda r: r["seq"])

    def _job_changed(self, job):
        r = self.rows.get(job.id)
        if r is None or r["job"] is not job:
            return
        if job.finished and not job.done_at:
            job.done_at = time.strftime("%Y-%m-%d %H:%M")
        self.pump.job(job.id, self._row_json(r))
        self._save_history()

    def _add_row(self, job, badge=None, submit=True, lit=False):
        with self._lock:
            self._seq += 1
            r = {"job": job, "badge": badge or _badge(job), "seq": self._seq, "lit": lit}
            self.rows[job.id] = r
        if submit:
            self.manager.submit(job)
        else:
            self.pump.job(job.id, self._row_json(r))
        return r

    def _restore_history(self):
        for job, badge, on_board in history.load_all():
            if not on_board:
                self.archive.append((job, badge))
                continue
            self._seq += 1
            self.rows[job.id] = {"job": job, "badge": badge, "seq": self._seq, "lit": False}
        self._history_shape = self._board_shape()
        self._history_saved = time.monotonic()

    def _board_shape(self):
        return (len(self.archive),) + tuple((r["job"].id, r["job"].status) for r in self._ordered_rows())

    def _save_history(self, force=False):
        with self._lock:
            shape = self._board_shape()
            now = time.monotonic()
            busy = any(not r["job"].finished and r["job"].status != "paused" for r in self.rows.values())
            if not (force or shape != self._history_shape or (busy and now - self._history_saved > 15)):
                return
            self._history_shape, self._history_saved = shape, now
            out = history.snapshot(((r["job"], r["badge"]) for r in self._ordered_rows()), self.archive)
        if force:
            self._history_writer.flush()
            history.write(out)
        else:
            self._history_writer.submit(out)

    def download(self, text, mode, quality, playlist, name):
        """The Download button. Returns what the button says for a moment, and whether the link
        box should be cleared (several links at once)."""
        urls = URL_RE.findall(text or "")
        if not urls:
            return {"ok": False, "flash": True}
        bad = [u for u in urls if not _link_shape_ok(u)]
        if bad:
            log.warning("refused link(s), not a video address: %s", bad)
            return {"ok": False, "flash": True, "bad": _short(bad[0], 70)}
        mode = "audio" if mode == "audio" else "video"
        quality = str(quality or ("best" if mode == "video" else "320"))
        urls = list(dict.fromkeys(urls))
        with self._lock:
            busy = {(r["job"].url, r["job"].mode, r["job"].quality) for r in self.rows.values()
                    if not r["job"].finished}
        todo = [u for u in urls if (u, mode, quality) not in busy]
        if not todo:
            return {"ok": True, "note": tr("Already downloading")}
        name = engine.clean_filename(name or "") if len(urls) == 1 else ""
        for url in todo:
            self._add_row(engine.Job(url=url, mode=mode, quality=quality, playlist=bool(playlist),
                                     out_dir=self.settings["download_dir"], filename=name, title=name,
                                     thumb=self._poster_url if url == self._probed_url else ""))
        self._save_history()
        if len(urls) == 1:
            return {"ok": True, "note": tr("Added ✓")}
        return {"ok": True, "clear": True}

    def _row(self, jid):
        r = self.rows.get(jid)
        return r

    def cancel(self, jid):
        r = self._row(jid)
        if r:
            self.manager.cancel(r["job"])
        return True

    def retry(self, jid):
        r = self._row(jid)
        if not r:
            return False
        old = r["job"]
        self.remove(jid)
        self._add_row(engine.Job(url=old.url, mode=old.mode, quality=old.quality, playlist=old.playlist,
                                 out_dir=old.out_dir, filename=old.filename))
        return True

    def resume(self, jid):
        r = self._row(jid)
        if not r:
            return False
        old = r["job"]
        job = engine.Job(url=old.url, mode=old.mode, quality=old.quality, playlist=old.playlist,
                         out_dir=old.out_dir, id=old.id, title=old.title, percent=old.percent,
                         filename=old.filename, size_text=old.size_text, detail=tr("Resuming…"))
        r["job"] = job
        self.manager.submit(job)
        return True

    def remove(self, jid, keep_in_archive=True):
        with self._lock:
            r = self.rows.pop(jid, None)
            if r is None:
                return False
            job = r["job"]
            if keep_in_archive and job.finished and job.filepath:
                self.archive.append((job, r["badge"]))
                del self.archive[:-history.ARCHIVE_LIMIT]
        self.pump.emit("row-removed", jid)
        self._save_history()
        return True

    def clear_finished(self):
        for r in [r for r in self._ordered_rows() if r["job"].finished]:
            self.remove(r["job"].id)
        return True

    def clear_board(self):
        """The board's Clear list: everything that isn't downloading right now (finished, failed,
        stopped, and downloads paused when VidGrab closed). Finished files stay in the library."""
        for r in [r for r in self._ordered_rows() if r["job"].finished or r["job"].status == "paused"]:
            self.remove(r["job"].id)
        return True

    def play_path(self, path):
        """Board's Play: the file in Windows' own player, as before."""
        if path and os.path.isfile(path):
            try:
                _open(path)
                return True
            except OSError:
                _reveal(path, os.path.dirname(path))
        return False

    def reveal(self, path, fallback=""):
        _reveal(path, fallback or (os.path.dirname(path) if path else ""))
        return True

    def reveal_row(self, jid):
        r = self._row(jid)
        if r:
            _reveal(r["job"].filepath, r["job"].out_dir)
        return True

    def choose_dir(self):
        d = self._dialog("folder", directory=self.settings.get("download_dir") or "")
        if d:
            self._set("download_dir", os.path.normpath(d))
            return self.settings["download_dir"]
        return None

    def open_dir(self):
        d = self.settings["download_dir"]
        os.makedirs(d, exist_ok=True)
        _open(d)
        return True

    def clipboard(self):
        try:
            return _clipboard_text()
        except Exception:
            log.info("clipboard not readable", exc_info=True)
            return ""

    # =========================================================== the preview
    def probe(self, url, playlist):
        """Read a link in the background; the answer arrives as a "preview" event with the
        token this call returns. A newer call makes an older answer count for nothing."""
        with self._lock:
            self._preview_token += 1
            token = self._preview_token
            self._probed_url = url
            self._poster_url = ""
            self._play_srcs = []
        self.playerctl.stop()
        settings = dict(self.settings, playlist=bool(playlist))

        def work():
            try:
                info = engine.probe(url, settings)
            except Exception as e:
                if token == self._preview_token:
                    self._video_opts, self._audio_opts = [], []
                    self.pump.emit("preview", {"token": token, "ok": False, "title": tr("This link can't be read"),
                                               "meta": engine.clean_error(e) + " " + tr("You can still press Download to try.")})
                return
            srcs = []
            note = ""
            try:
                if not info.get("is_playlist"):
                    full = engine.cached_info(url, settings)
                    srcs = player.sources(full) if full else []
                    # a file host's player found inside another page: its stream is signed for a
                    # browser when the page had to be opened as one, and only the relay asks so
                    if (extractors.match(url) or full.get("impersonate")
                            or any(s["video"].get("protocol") in ("mega", "abyss") for s in srcs)):
                        for s in srcs:
                            s["relay"] = True
                    if srcs and player.drm_locked(srcs[player.default_source(srcs)]):
                        srcs = []
                        note = tr("copy-protected, no preview")
            except Exception:
                log.exception("preparing the preview's sources failed")
                srcs = []
            if token != self._preview_token:
                return
            self._video_opts = info.get("video_options") or []
            self._audio_opts = info.get("audio_options") or []
            self._play_srcs = srcs
            self.pump.emit("preview", dict(self._preview_text(info, note), token=token, ok=True,
                                           playable=bool(srcs) and (player.web_ok(srcs[player.default_source(srcs)])
                                                                    or self.playerctl.available()),
                                           title=info.get("title") or url,
                                           name=engine.clean_filename(info.get("title") or ""),
                                           qualities=self.qualities()))
            if self._video_opts and not info.get("is_playlist"):
                threading.Thread(target=self._measure_sizes, args=(token, url, settings, info, note),
                                 name="vidgrab-sizes", daemon=True).start()
            if info.get("thumbnail"):
                self._poster_url = info["thumbnail"]
                data = self._fetch_thumb(info["thumbnail"], info.get("thumbnail_headers") or {})
                if data and token == self._preview_token:
                    self.pump.emit("preview-thumb", {"token": token, "src": data})
        threading.Thread(target=work, name="vidgrab-probe", daemon=True).start()
        return token

    def _measure_sizes(self, token, url, settings, info, note):
        """Ask the servers how big the files really are, then put those sizes in the menus."""
        try:
            sizes = engine.measure_sizes(url, settings, self._video_opts)
        except Exception:
            log.exception("measuring the sizes failed")
            return
        if not sizes or token != self._preview_token:
            return
        opts = engine.apply_sizes([dict(o) for o in self._video_opts], sizes)
        if token != self._preview_token:
            return
        self._video_opts = opts
        info = dict(info, best_size=opts[0]["size"] if opts else info.get("best_size"),
                    best_exact=bool(opts and opts[0].get("exact")))
        self.pump.emit("preview-sizes", {"token": token, "qualities": self.qualities(),
                                         "details": self._preview_text(info, note)["details"]})

    def _fetch_thumb(self, url, headers):
        try:
            from PIL import Image
            import io
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", **headers})
            img = Image.open(io.BytesIO(urllib.request.urlopen(req, timeout=10).read())).convert("RGB")
            img.thumbnail((1280, 720))
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=85)
            return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
        except Exception as e:
            log.info("thumbnail not loaded: %s", e)
            return ""

    def _preview_text(self, info, note=""):
        site = info.get("domain") or info.get("site")
        uploader = info.get("uploader")
        meta = [site, uploader if uploader and uploader != info.get("site") else ""]
        if info.get("is_live"):
            meta.append(tr("LIVE"))
        elif info.get("duration"):
            meta.append(engine.fmt_eta(info["duration"]))
        meta.append(i18n.nice_date(info.get("upload_date")))
        meta.append(i18n.count(info.get("view_count"), "view"))
        meta.append(i18n.count(info.get("like_count"), "like"))
        if info.get("is_playlist"):
            meta.append(tr("playlist of {n}", n=info.get("count") or "?"))
        details = []
        if info.get("width") and info.get("height"):
            details.append(f"{info['width']}×{info['height']}")
        elif info.get("video_options"):
            details.append(tr("up to {q}", q=info["video_options"][0]["label"]))
        if info.get("fps"):
            details.append(tr("{n} fps", n=info["fps"]))
        details.append(info.get("vcodec"))
        if info.get("best_size"):
            details.append(("" if info.get("best_exact") else "~") + engine.fmt_bytes(info["best_size"]))
        if info.get("audio_source_kbps"):
            details.append(tr("audio {n} kbps", n=info["audio_source_kbps"]))
        if note:
            details.append(note)
        return {"meta": "  ·  ".join(p for p in meta if p), "details": "  ·  ".join(p for p in details if p)}

    def qualities(self):
        """Both menus: this link's real qualities once read, else the usual caps.
        [label, value] pairs; value 0 means best."""
        if self._video_opts:
            video = [[o["label"] + (f"  ·  {engine.fmt_bytes(o['size'])}" if o.get("size") else ""), o["res"]]
                     for o in self._video_opts]
        else:
            video = [[tr(q) if q == "Best" else q, 0 if q == "Best" else int(q.rstrip("p"))]
                     for q in VIDEO_QUALITIES]
        if self._audio_opts:
            audio = [[f"{o['kbps']} kbps" + (f"  ·  {engine.fmt_bytes(o['size'])}" if o.get("size") else ""),
                      o["kbps"]] for o in self._audio_opts]
        else:
            audio = [[q, int(q.split()[0])] for q in AUDIO_QUALITIES]
        return {"video": video, "audio": audio, "real": bool(self._video_opts or self._audio_opts)}

    def forget_preview(self):
        with self._lock:
            self._preview_token += 1
            self._probed_url = None
            self._poster_url = ""
            self._video_opts, self._audio_opts, self._play_srcs = [], [], []
        self.playerctl.stop()
        return self.qualities()

    # =========================================================== the player
    def player_open(self):
        """Watch preview: start the checked link's sources, in the window's own player when it
        can take them, else in mpv."""
        srcs = self._play_srcs
        if not srcs:
            return None
        d = self.playerctl.open_web(srcs)
        if d:
            log.info("player: opens in the window's player (%s)", "HLS stream" if d["web"].get("hls") else "file")
            return d
        log.info("player: the window's player can't take this video's format; using mpv")
        if not self.playerctl.open_sources(srcs):
            return None
        d = self.playerctl.describe()
        d["engine"] = "mpv"
        return d

    def player_file(self, path):
        """A file on this computer (library, Audio Lab) in VidGrab's own player."""
        if not path or not os.path.isfile(path):
            return None
        d = self.playerctl.open_web([player.local_src(path)], path)
        if not d:
            if not self.playerctl.available() or not self.playerctl.open_sources([player.local_src(path)], path):
                try:
                    _open(path)
                except OSError:
                    _reveal(path, os.path.dirname(path))
                return None
            d = self.playerctl.describe()
            d["engine"] = "mpv"
        d["title"] = os.path.basename(path)
        return d

    def player_web_quality(self, i):
        return self.playerctl.web_quality(i)

    def player_web_retry(self):
        return self.playerctl.web_retry()

    def player_fallback(self, pos=0.0, paused=False, why=""):
        if why:
            log.info("player: the window's player gave up: %s", str(why)[:300])
        return self.playerctl.fallback(pos, paused)

    def player_remember(self, name, value):
        return self.playerctl.remember(name, value)

    def player_web_sub(self, name):
        return self.playerctl.web_sub(name)

    def player_rect(self, x, y, w, h, dpr, visible, holes=None):
        """Where the video goes, in the page's CSS pixels. holes: [x, y, w, h] boxes of the page
        (an open menu) that stay visible over the video while it keeps playing."""
        if self.playerctl.video is None:
            return False
        dpr = float(dpr or 1.0)
        X, Y = round(x * dpr), round(y * dpr)
        cut = []
        for hx, hy, hw, hh in holes or ():
            left, top = round(hx * dpr) - X, round(hy * dpr) - Y      # in the panel's own pixels
            cut.append((left, top, round((hx + hw) * dpr) - X - left, round((hy + hh) * dpr) - Y - top))
        self.playerctl.video.place(X, Y, round(w * dpr), round(h * dpr), visible, cut)
        return True

    def player_cmd(self, name, value=None):
        return self.playerctl.command(name, value)

    # =========================================================== X sign-in
    def x_state(self):
        from . import xlogin
        on = xlogin.signed_in()
        return {"signed_in": on, "text": tr("Signed in") if on else tr("Not signed in")}

    def x_sign_in(self):
        """Open X's own sign-in page in a window of its own. The user signs in there (the
        password goes to X only); once X has set its session cookie, VidGrab keeps X's cookies
        (xlogin) and closes the window. The page hears "x-login" either way."""
        from . import xlogin
        if getattr(self, "_x_window", None) is not None:
            return False
        import webview
        w = webview.create_window(tr("Sign in to X"), xlogin.LOGIN_URL, width=520, height=760,
                                  min_size=(420, 600))
        self._x_window = w
        closed = threading.Event()
        w.events.closed += lambda *a: closed.set()

        def as_dicts(found):
            out = []
            for sc in found or []:
                for name, m in sc.items():
                    out.append({"name": name, "value": m.value, "domain": m["domain"], "path": m["path"],
                                "expires": m["expires"], "secure": bool(m["secure"]), "httponly": bool(m["httponly"])})
            return out

        def watch():
            ok = False
            last, same_for = None, 0
            try:
                deadline = time.monotonic() + 20 * 60
                while not closed.is_set() and time.monotonic() < deadline:
                    closed.wait(1.5)
                    if closed.is_set():
                        break
                    try:
                        cookies = as_dicts(w.get_cookies())
                    except Exception:
                        continue
                    # X replaces ct0 just after it sets the session, and refuses the pair when
                    # the two don't match: keep them only once both stayed the same a few looks
                    now = xlogin.session_pair(cookies)
                    same_for = same_for + 1 if now and now == last else 0
                    last = now
                    if same_for >= 3:
                        ok = xlogin.save(cookies)
                        if ok:
                            break
                if not closed.is_set():
                    try:
                        w.destroy()
                    except Exception:
                        pass
            except Exception:
                log.exception("the X sign-in window failed")
            finally:
                self._x_window = None
                st = self.x_state()
                st["note"] = tr("Signed in to X ✓") if ok else ("" if st["signed_in"] else tr("X sign-in closed before it finished."))
                self.pump.emit("x-login", st)
        threading.Thread(target=watch, name="vidgrab-x-login", daemon=True).start()
        return True

    def x_sign_out(self):
        from . import xlogin
        xlogin.sign_out()
        try:
            # the sign-in window shares this window's web profile: without this, the next
            # sign-in would find X still signed in there
            if self.window is not None:
                self.window.clear_cookies()
        except Exception:
            log.info("clearing the window's cookies failed", exc_info=True)
        st = self.x_state()
        st["note"] = tr("Signed out of X")
        return st

    def player_stats(self):
        """mpv's own count of frames it dropped or showed late (the smoke run's stutter measure)."""
        p = self.playerctl.video.player if self.playerctl.video is not None else None
        if p is None:
            return None
        names = ("frame_drop_count", "decoder_frame_drop_count", "vo_delayed_frame_count",
                 "estimated_display_fps", "container_fps", "estimated_vf_fps")
        return {n: p.get(n) for n in names}

    def smoke_load(self, archive_n=300, board_n=40, active_n=6, secs=20):
        """VIDGRAB_SMOKE / VIDGRAB_LOADTEST only: fill the window the way a long-used copy looks
        (a full library with pictures, a long board, downloads running at the engine's own pace)
        so the smoke run measures the window under that load, not only empty."""
        if not (os.environ.get("VIDGRAB_SMOKE") or os.environ.get("VIDGRAB_LOADTEST")):
            return False
        from PIL import Image
        out_dir = self.settings["download_dir"]
        os.makedirs(out_dir, exist_ok=True)
        os.makedirs(self._thumbs.folder, exist_ok=True)

        def thumb(i):
            url = f"https://example.com/load-thumb/{i % 60}"
            path = self._thumbs.path_for(url)
            if not os.path.isfile(path):
                Image.new("RGB", (480, 270), ((i * 37) % 255, (i * 91) % 255, (i * 53) % 255)).save(path, "JPEG", quality=85)
            return url

        def made(i, finished=True):
            video = i % 3 != 0
            j = engine.Job(url=f"https://example.com/load/{i}", mode="video" if video else "audio",
                           quality="best" if video else "320", playlist=False, out_dir=out_dir)
            j.title = f"Load test {i}: a long-ish video title, رحلة إلى الأقصر"
            j.thumb = thumb(i)
            if finished:
                path = os.path.join(out_dir, f"load-{i}.{'mp4' if video else 'mp3'}")
                if not os.path.isfile(path):
                    with open(path, "wb") as f:
                        f.write(b"\0" * 2048)
                j.filepath, j.status, j.percent = path, "done", 100.0
                j.size_text, j.detail = "48.2 MB", os.path.basename(path)
                j.done_at = time.strftime("%Y-%m-%d %H:%M")
            return j

        with self._lock:
            for i in range(archive_n):
                j = made(i)
                self.archive.append((j, _badge(j)))
        for i in range(archive_n, archive_n + board_n):
            self._add_row(made(i), submit=False)
        active = [made(i, False) for i in range(archive_n + board_n, archive_n + board_n + active_n)]
        for j in active:
            self._add_row(j, submit=False)

        def run(job, k):
            total, start = 52_000_000 + k * 7_000_000, time.monotonic()
            length = secs * (0.7 + 0.1 * k)
            while True:
                frac = min(1.0, (time.monotonic() - start) / length)
                job.status, job.percent = "running", frac * 100
                job.size_text = "~" + engine.fmt_bytes(total)
                job.detail = tr("{done} of {total}", done=engine.fmt_bytes(total * frac), total="~" + engine.fmt_bytes(total)) + " · 3.1 MB/s"
                self._job_changed(job)
                if frac >= 1.0:
                    break
                time.sleep(0.2)           # the engine's own pace: one update a fifth of a second
            path = os.path.join(out_dir, f"load-{job.id}.mp4")
            with open(path, "wb") as f:
                f.write(b"\0" * 2048)
            job.filepath, job.status, job.detail, job.size_text = path, "done", os.path.basename(path), engine.fmt_bytes(total)
            self._job_changed(job)
        for k, j in enumerate(active):
            threading.Thread(target=run, args=(j, k), name="vidgrab-load", daemon=True).start()
        self.pump.emit("lib-changed")
        return True

    def player_snapshot(self):
        v = self.playerctl.video
        return v.snapshot() if v is not None else ""

    def player_stop(self):
        self.playerctl.stop()
        return True

    def fullscreen(self, on):
        w = self.window
        if w is None:
            return False
        try:
            if bool(on) != self._fs:
                log.info("full screen %s", "on" if on else "off")
                w.toggle_fullscreen()
                self._fs = bool(on)
        except Exception:
            log.exception("fullscreen failed")
            return False
        return True

    # =========================================================== the library
    def _library_pairs(self):
        out, seen = [], set()

        def key(job):
            path = getattr(job, "filepath", "") or ""
            return os.path.normcase(os.path.abspath(path)) if path else ("id", job.id)

        with self._lock:
            rows = [(r["job"], r["badge"]) for r in self._ordered_rows()] + list(reversed(self.archive))
            disk = list(self.disk_items)
        for job, badge in rows:
            k = key(job)
            if k in seen:
                continue
            seen.add(k)
            out.append((job, badge))
        for job, badge in disk:
            if key(job) not in seen:
                out.append((job, badge))
        return out

    def library_list(self, text="", kind="all", state="all", sort="newest", limit=200, have=None):
        """have: the pictures the page already shows. They aren't sent again, so a refresh while
        downloads run stays small (it used to resend every picture, a few times a second)."""
        have = set(have or [])
        lib = self._lib
        lib.reload(self._library_pairs())
        lib.text, lib.kind, lib.state, lib.sort = text or "", kind or "all", state or "all", sort or "newest"
        items = lib.visible()
        counts = lib.counts()
        out = []
        for it in items[:max(1, int(limit))]:
            out.append({"id": it.id, "title": it.title or it.url, "url": it.url, "site": it.site,
                        "kind": it.kind, "badge": it.badge, "size": it.size_text, "when": it.done_at,
                        "status": it.status, "path": it.path, "thumb": it.thumb,
                        "thumb_src": "" if it.thumb in have else self._thumb_cached(it.thumb),
                        "percent": it.percent})
        return {"items": out, "shown": len(out), "total": len(items), "all": len(lib.items), "counts": counts}

    def _thumb_cached(self, url):
        if not url:
            return ""
        path = self._thumbs.cached(url)
        if not path:
            return ""
        try:
            with open(path, "rb") as f:
                return "data:image/jpeg;base64," + base64.b64encode(f.read()).decode("ascii")
        except OSError:
            return ""

    def library_thumbs(self, urls):
        """Fetch the pictures the library is missing, one at a time; each arrives as an event."""
        urls = [u for u in dict.fromkeys(urls or []) if u][:200]

        def work():
            for u in urls:
                try:
                    path = self._thumbs.get(u)
                except Exception:
                    path = ""
                src = self._thumb_cached(u) if path else ""
                if src:
                    self.pump.emit("lib-thumb", {"url": u, "src": src})
        threading.Thread(target=work, name="vidgrab-thumbs", daemon=True).start()
        return True

    def library_scan(self):
        self._file_check.forget()
        self._scan_token += 1
        token = self._scan_token
        folders = [self.settings.get("download_dir") or ""]
        folders += [f for f in self.settings.get("library_folders") or [] if isinstance(f, str)]
        if TEST_BUILD:
            folders.append(os.path.join(os.path.expanduser("~"), "Downloads", APP_NAME))
        with self._lock:
            jobs = [r["job"] for r in self.rows.values()] + [j for j, _ in self.archive]
        for job in jobs:
            if getattr(job, "filepath", ""):
                folders.append(os.path.dirname(job.filepath))
        folders = list(dict.fromkeys(f for f in folders if f))[:40]
        known = [getattr(j, "filepath", "") for j in jobs]

        def work():
            try:
                found = library.scan_folders(folders, known)
            except Exception:
                log.exception("scanning the download folders failed")
                return
            if token != self._scan_token:
                return
            before = {j.id for j, _ in self.disk_items}
            self.disk_items = found
            if {j.id for j, _ in found} != before:
                self.pump.emit("lib-changed")
        threading.Thread(target=work, name="library-scan", daemon=True).start()
        return True

    def _lib_item(self, item_id):
        self._lib.reload(self._library_pairs())
        return self._lib.find(item_id)

    def library_reveal(self, item_id):
        it = self._lib_item(item_id)
        if it:
            _reveal(it.path, os.path.dirname(it.path) or it.path)
        return True

    def library_redownload(self, item_id):
        it = self._lib_item(item_id)
        if it is None:
            return False
        if item_id in self.rows:
            return self.retry(item_id)
        if not it.url:
            return False
        # under the name the file had, so it comes back where it was and the library finds it again
        name = os.path.splitext(os.path.basename(it.path))[0] if it.path else ""
        folder = os.path.dirname(it.path) if it.path else ""
        self._add_row(engine.Job(url=it.url, mode=it.mode, quality="best", playlist=False,
                                 out_dir=folder if os.path.isdir(folder) else self.settings["download_dir"],
                                 filename=engine.clean_filename(name),
                                 title=it.title if it.title and it.title != it.url else ""))
        return True

    def library_delete_text(self, item_id):
        it = self._lib_item(item_id)
        if it is None or not library.deletable(it):
            return None
        ok = "Remove row" if it.status == library.MISSING else "Delete"
        return {"title": tr(ok), "body": library.confirm_text(it, tr), "ok": tr(ok)}

    def library_delete(self, item_id):
        it = self._lib_item(item_id)
        if it is None or not library.deletable(it):
            return {"ok": False}
        ok, reason = library.delete(it)
        self._file_check.forget()
        if not ok:
            log.warning("could not delete %s: %s", it.path, reason)
            return {"ok": False, "why": tr("VidGrab could not delete this file: {reason}", reason=reason)}
        if item_id in self.rows:
            self.remove(item_id, keep_in_archive=False)
        with self._lock:
            self.archive = [(j, b) for j, b in self.archive if j.id != item_id]
            self.disk_items = [(j, b) for j, b in self.disk_items if j.id != item_id]
        self._save_history(force=True)
        return {"ok": True}

    # ------------------------------------------------ files that were moved: Find files
    def _saved_jobs(self):
        """Every finished download the library keeps (board and archive), as job objects."""
        with self._lock:
            return [r["job"] for r in self._ordered_rows()] + [j for j, _ in self.archive]

    def _relink(self, folder, only=None):
        """Look under `folder` for the files the library can't find any more and point their
        rows at where they are now. only: a set of row ids to look for (None: every gone file).
        Saves history at once, so the rows keep their new place after VidGrab closes."""
        jobs = self._saved_jobs()
        gone = [j for j in jobs if j.finished and j.filepath and not os.path.isfile(j.filepath)
                and (only is None or j.id in only)]
        gone_ids = {id(j) for j in gone}
        known = [j.filepath for j in jobs if j.filepath and id(j) not in gone_ids]
        # one look per old path: the same file can be on the board and in the archive
        by_path: dict[str, list] = {}
        for j in gone:
            by_path.setdefault(os.path.normcase(j.filepath), []).append(j)
        wanted = [(k, js[0].filepath, library.size_of_text(js[0].size_text)) for k, js in by_path.items()]
        found = library.find_moved(wanted, folder, known)
        moved = []
        with self._lock:
            for k, new in found.items():
                for j in by_path[k]:
                    j.filepath = new
                    j.out_dir = os.path.dirname(new)
                    moved.append(j)
        log.info("find files in %s: %d of %d found", folder, len(found), len(by_path))
        self._file_check.forget()
        for j in moved:
            r = self.rows.get(j.id)
            if r is not None and r["job"] is j:
                self.pump.job(j.id, self._row_json(r))
        if found:
            self._save_history(force=True)
        return len(found), len(by_path)

    def _remember_library_folder(self, folder):
        folder = os.path.normpath(folder)
        have = [f for f in self.settings.get("library_folders") or []
                if isinstance(f, str) and os.path.normcase(f) != os.path.normcase(folder)]
        self._set("library_folders", (have + [folder])[-20:])

    def _find_start_dir(self):
        """Where the folder picker opens: the last folder picked, the download folder, or the
        nearest folder above it that still exists."""
        for d in list(reversed(self.settings.get("library_folders") or [])) + [self.settings.get("download_dir") or ""]:
            d = d if isinstance(d, str) else ""
            while d and not os.path.isdir(d):
                up = os.path.dirname(d)
                d = "" if up == d else up
            if d:
                return d
        return os.path.expanduser("~")

    def library_find_files(self):
        """The library's Find files: pick the folder the videos are in now. Every file the
        library lists as gone that is in that folder (or a folder inside it) is found again,
        and the folder's other videos show in the library from now on."""
        d = self._dialog("folder", directory=self._find_start_dir())
        if not d:
            return None
        d = os.path.normpath(d)
        self._remember_library_folder(d)
        found, missing = self._relink(d)
        self.library_scan()
        return {"found": found, "missing": missing, "left": missing - found, "folder": d}

    def library_find_file(self, item_id):
        """A gone row's Find file: pick that one file wherever it is now, even under another
        name. Other gone files in that folder (and the folders inside it) are found with it."""
        jobs = [j for j in self._saved_jobs() if j.id == item_id]
        if not jobs:
            return None
        old = jobs[0].filepath
        start = self._find_start_dir()
        types = ("Video and audio (" + ";".join("*" + e for e in sorted(library.VIDEO_EXTS | library.AUDIO_EXTS)) + ")",
                 "All files (*.*)")
        p = self._dialog("open", directory=start, file_types=types)
        if not p or not os.path.isfile(p):
            return None
        p = os.path.normpath(p)
        with self._lock:
            for j in self._saved_jobs():
                if j.id == item_id or (old and j.filepath and os.path.normcase(j.filepath) == os.path.normcase(old)):
                    j.filepath, j.out_dir = p, os.path.dirname(p)
                    r = self.rows.get(j.id)
                    if r is not None and r["job"] is j:
                        self.pump.job(j.id, self._row_json(r))
        log.info("find file: a row now points at %s", p)
        self._file_check.forget()
        self._save_history(force=True)
        also, _ = self._relink(os.path.dirname(p))
        return {"ok": True, "also": also}

    # =========================================================== the extension
    def _bridge_queue(self, spec):
        job = engine.Job(url=spec["url"], mode=spec["mode"], quality=spec["quality"], playlist=False,
                         out_dir=self.settings["download_dir"])
        self._add_row(job)
        self._save_history()
        return job.id

    def _bridge_info(self):
        return {"app": APP_NAME, "version": APP_VERSION, "test": TEST_BUILD, "language": i18n.language()}

    def extension_state(self):
        b = self.bridge
        running = bool(b and b.running)
        n = len(b._tokens) if running else 0
        if not running:
            text = tr("Couldn't start on this computer")
        elif not n:
            text = tr("No browser connected")
        else:
            text = tr("One browser connected") if n == 1 else tr("{n} browsers connected", n=n)
        return {"running": running, "paired": n, "text": text, "code": install_guide.code_text(b.code) if running else ""}

    def extension_new_code(self):
        if self.bridge and self.bridge.running:
            self.bridge.new_code()
        return self.extension_state()

    def extension_unpair(self):
        if self.bridge and self.bridge.paired:
            self.bridge.unpair_all()
        return self.extension_state()

    def guide(self):
        """The install guide's content: browsers found first, every step's words filled in."""
        try:
            path = install_guide.ensure_copy(config.app_data_dir())
        except Exception:
            log.exception("copying the extension failed")
            path = ""
        primary, rest = install_guide.sections()
        code = self.bridge.code if self.bridge and self.bridge.running else ""
        browsers = {}
        for key in primary + rest:
            b = install_guide.BY_KEY[key]
            raw = install_guide.fields_for(key, code, path)
            f = {k: (v if k in ("path", "page", "code") else tr(v) if isinstance(v, str) else v)
                 for k, v in raw.items()}
            steps = []
            for s in install_guide.steps(key):
                try:
                    title, body = tr(s["title"], **f), tr(s["body"], **f)
                except (KeyError, IndexError):
                    title, body = s["title"], s["body"]
                value = {"path": path, "page": raw["page"], "code": raw["code"]}.get(s["action"], "")
                steps.append({"title": title, "body": body, "action": s["action"], "value": value})
            browsers[key] = {"name": b["name"], "steps": steps}
        return {"primary": primary, "rest": rest, "browsers": browsers, "path": path,
                "running": bool(self.bridge and self.bridge.running), "code": install_guide.code_text(code)}

    def open_folder(self, path):
        if path and os.path.isdir(path):
            _open(path)
            return True
        return False

    # =========================================================== updates
    def check_update(self, quiet=False):
        if self._updating:
            return False

        def work():
            try:
                rel = updater.check()
            except Exception:
                if not quiet:
                    self.pump.emit("update", {"state": "unreachable"})
                return
            self._update = rel
            if not rel:
                self.pump.emit("update", {"state": "latest", "quiet": quiet})
                return
            skipped = quiet and self.settings.get("skipped_version") == rel.version
            self.pump.emit("update", {"state": "found", "version": rel.version, "quiet": quiet,
                                      "show": not skipped, "notes": _release_points(rel.notes)})
        threading.Thread(target=work, name="vidgrab-update-check", daemon=True).start()
        return True

    def skip_update(self):
        if self._update:
            self._set("skipped_version", self._update.version)
        return True

    def install_update(self, confirmed=False):
        rel = self._update
        if self._updating or not rel:
            return {"state": "none"}
        if not rel.asset_url or not updater.can_self_update():
            webbrowser.open(rel.page)
            return {"state": "page"}
        active = [r for r in self.rows.values() if not r["job"].finished and r["job"].status != "paused"]
        if active and not confirmed:
            return {"state": "confirm", "running": len(active)}
        self._updating = True

        def progress(frac, *args, **kwargs):
            waiting = bool(kwargs.get("waiting", args[0] if args else False))
            self.pump.latest("update-progress", {"frac": frac, "waiting": waiting})

        def work():
            try:
                new_dir = updater.download(rel, progress)
            except Exception as e:
                self._updating = False
                self.pump.emit("update", {"state": "failed", "why": _short(str(e), 90)})
                return
            self.pump.emit("update", {"state": "installing"})
            time.sleep(0.4)          # let the card say it before the window goes
            try:
                updater.apply(new_dir)
            except Exception as e:
                self._updating = False
                self.pump.emit("update", {"state": "failed", "why": _short(str(e), 90)})
                return
            self._close_down()
            self._destroy()
        threading.Thread(target=work, name="vidgrab-update", daemon=True).start()
        return {"state": "started"}

    # =========================================================== audio lab
    def _lab_boot(self):
        return {"sessions": self.lab_sessions, "formats": list(audiolab.CONVERT_NAMES),
                "parts": list(audiolab.PARTS), "every": list(audiolab.EVERY_MIN),
                "kbps": list(audiolab.CONVERT_KBPS), "levels": {k: audiolab.LEVELS[k] for k in audiolab.LEVEL_NAMES},
                "lossless": sorted(audiolab.LOSSLESS), "out_dir": self._lab_out_dir()}

    def _lab_out_dir(self):
        d = self.settings.get("audiolab_out_dir")
        return d if d and os.path.isdir(d) else None

    def lab_choose(self):
        exts = ";".join("*" + e for e in audiolab.AUDIO_EXTS + audiolab.VIDEO_EXTS)
        return self._dialog("open", file_types=(f"{tr('Audio and video')} ({exts})", f"{tr('All files')} (*.*)"))

    def lab_read(self, path):
        ff = engine.find_ffmpeg()
        if not ff:
            return {"ok": False, "why": tr("ffmpeg is needed for this and could not be found.")}
        try:
            meta = audiolab.info(ff, path)
            if self._lab_formats is None:
                self._lab_formats = audiolab.available_formats(ff)
            size = os.path.getsize(path)
        except Exception as e:
            log.warning("reading %s for the audio lab failed: %s", path, e)
            return {"ok": False, "why": tr("This file can't be read.")}
        facts = []
        if meta.get("duration"):
            facts.append(audiolab.fmt_time(meta["duration"]))
        facts.append(audiolab.human_size(size))
        ext = os.path.splitext(path)[1].lstrip(".").upper()
        if ext:
            facts.append(ext + (" · " + tr("video") if meta.get("has_video") else ""))
        if meta.get("bitrate"):
            facts.append("%d kbps" % meta["bitrate"])
        if meta.get("sample_rate"):
            facts.append("%.1f kHz" % (meta["sample_rate"] / 1000))
        if meta.get("channels"):
            facts.append(tr(meta["channels"].capitalize()) if meta["channels"] in ("mono", "stereo")
                         else meta["channels"])
        return {"ok": True, "path": path, "name": os.path.basename(path), "dir": os.path.dirname(path),
                "duration": meta.get("duration"), "bitrate": meta.get("bitrate"), "size": size,
                "has_audio": bool(meta.get("has_audio")), "facts": facts, "formats": self._lab_formats,
                "ext": os.path.splitext(path)[1]}

    def lab_plan(self, duration, how, parts, every, size, ext, bitrate):
        """The parts list and the compress estimates for the chosen file."""
        out = {"plan": None, "error": "", "levels": {}}
        if duration:
            try:
                plan = (audiolab.plan_for(duration, every=every * 60) if how == "every"
                        else audiolab.plan_for(duration, parts=parts))
                out["plan"] = [[s, ln, audiolab.fmt_time(s), audiolab.fmt_time(s + ln), audiolab.fmt_time(ln),
                                audiolab.human_size(size * ln / duration) if size else ""] for s, ln in plan]
            except audiolab.AudioLabError as e:
                out["error"] = tr(str(e))
            for lv in audiolab.LEVEL_NAMES:
                _f, kb = audiolab.compress_target(ext or "", lv, bitrate)
                est = audiolab.estimate_size(duration, kb)
                out["levels"][lv] = (tr("About the same size") if size and est and est >= size * 0.95
                                     else tr("About {size}", size=audiolab.human_size(est)))
        return out

    def lab_out_dir(self, choose=True):
        if choose:
            d = self._dialog("folder", directory=self._lab_out_dir() or "")
            if not d:
                return {"dir": self._lab_out_dir()}
            self._set("audiolab_out_dir", d)
        else:
            self.settings.pop("audiolab_out_dir", None)
            config.save(self.settings)
        return {"dir": self._lab_out_dir()}

    def lab_go(self, params):
        if self._lab_busy:
            return {"ok": False, "why": tr("One job at a time. Wait for this one to finish, or cancel it.")}
        ff = engine.find_ffmpeg()
        path = params.get("path")
        if not path:
            return {"ok": False, "why": tr("Choose a file first."), "file": True}
        if not ff:
            return {"ok": False, "why": tr("ffmpeg is needed for this and could not be found.")}
        only = params.get("only")
        mode = "Split" if only else params.get("mode", "Split")
        how = params.get("how", "parts")
        parts = int(params.get("parts", 2)) if how == "parts" else None
        every = int(params.get("every", 10)) * 60 if how == "every" else None
        level, fmt, kbps = params.get("level", "medium"), params.get("format", "mp3"), int(params.get("kbps", 192))
        out_dir = self._lab_out_dir()
        settings = {"how": how, "parts": params.get("parts"), "every": params.get("every"), "only": only,
                    "level": level, "format": fmt, "kbps": kbps}
        job = {"id": "%x%04x" % (int(time.time() * 1000), int.from_bytes(os.urandom(2), "big")),
               "tool": mode.lower(), "src": path, "name": os.path.basename(path), "out_dir": out_dir,
               "settings": settings, "status": "running", "progress": 0.0, "started": time.time(),
               "outputs": [], "message": ""}
        if only:
            job["total"] = params.get("total")
        self._lab_busy = True
        self._lab_cancel = threading.Event()
        cancel = self._lab_cancel
        self.lab_sessions.insert(0, job)
        last = [0.0]

        def progress(p):
            now = time.perf_counter()
            if p < 1 and now - last[0] < 0.1:
                return
            last[0] = now
            job["progress"] = p
            self.pump.latest("lab-progress", {"id": job["id"], "p": p})

        def finish(outs, msg, status):
            self._lab_busy = False
            job.update(status=status, outputs=outs, message=msg,
                       progress=1.0 if outs else job.get("progress", 0),
                       took=round(time.time() - job["started"], 1))
            self.pump.emit("lab-done", self._lab_card(job))
            self._lab_save()

        def work():
            try:
                if mode == "Split":
                    outs = audiolab.split(ff, path, parts, out_dir, cancel=cancel, progress=progress,
                                          every=every, only=only)
                    msg = tr("Done: part saved.") if only else tr("Done: {n} files saved.", n=len(outs))
                elif mode == "Compress":
                    r = audiolab.compress(ff, path, level, out_dir, cancel=cancel, progress=progress)
                    outs = [r["path"]]
                    msg = tr("Done: {before} → {after} ({kbps} kbps).", before=audiolab.human_size(r["before"]),
                             after=audiolab.human_size(r["after"]), kbps=r["kbps"])
                else:
                    outs = [audiolab.convert(ff, path, fmt, out_dir, cancel=cancel, progress=progress, kbps=kbps)]
                    msg = tr("Done: saved.")
                finish(outs, msg, "done")
            except audiolab.Cancelled:
                finish([], tr("Cancelled."), "cancelled")
            except audiolab.AudioLabError as e:
                finish([], tr(str(e)), "failed")
            except Exception as e:
                log.exception("audio lab failed")
                finish([], tr("Something went wrong: {why}", why=str(e)[-160:]), "failed")
        threading.Thread(target=work, name="vidgrab-audiolab", daemon=True).start()
        self._lab_save()
        return {"ok": True, "card": self._lab_card(job)}

    def lab_cancel(self):
        if self._lab_busy:
            self._lab_cancel.set()
        return True

    def _lab_card(self, d):
        """One session as the page shows it: the stored dict plus the words around it."""
        outs = []
        for p in d.get("outputs") or []:
            if not p:
                continue
            there = os.path.isfile(p)
            outs.append({"path": p, "name": os.path.basename(p), "there": there,
                         "size": audiolab.human_size(os.path.getsize(p)) if there else tr("Moved or deleted")})
        took = d.get("took")
        took_text = "" if took is None else (tr("{t} s", t="%.1f" % took) if took < 60 else audiolab.fmt_time(took))
        return dict(d, files=outs, summary=self._lab_summary(d), settings_text=self._lab_summary(dict(d, status=None)),
                    when=self._lab_when(d.get("started")), took_text=took_text,
                    saved_to=d.get("out_dir") or os.path.dirname(d.get("src") or ""))

    def lab_cards(self, start=0, count=30):
        part = self.lab_sessions[start:start + count]
        return {"cards": [self._lab_card(d) for d in part], "total": len(self.lab_sessions)}

    @staticmethod
    def _lab_when(ts):
        if not ts:
            return ""
        lt, now = time.localtime(ts), time.localtime()
        if lt[:3] == now[:3]:
            return time.strftime("%H:%M", lt)
        return time.strftime("%d/%m", lt) if lt[0] == now[0] else time.strftime("%d/%m/%Y", lt)

    def _lab_summary(self, d):
        s = d.get("settings") or {}
        tool = d.get("tool")
        words = {"light": "High", "medium": "Medium", "small": "Small", "tiny": "Tiny"}
        if tool == "split":
            if s.get("only"):
                base = tr("Part {i} only", i=s["only"][0])
            elif s.get("how") == "every":
                base = tr("Split · a part every {n} min", n=s.get("every"))
            else:
                base = tr("Split into {n} parts", n=s.get("parts"))
        elif tool == "compress":
            base = tr("Compress · {level}", level=tr(words.get(s.get("level"), "Medium")))
        else:
            fm = s.get("format") or ""
            base = tr("Convert to {fmt}", fmt=fm.upper()) + (
                "" if fm in audiolab.LOSSLESS else " · %s kbps" % s.get("kbps", 192))
        outs = [p for p in d.get("outputs") or [] if p]
        if d.get("status") == "done" and outs:
            base += "  ·  " + (tr("{n} files", n=len(outs)) if len(outs) > 1 else tr("1 file"))
        elif d.get("status") == "failed" and d.get("message"):
            base += "  ·  " + _short(d["message"], 70)
        return base

    def lab_forget(self, sid):
        self.lab_sessions = [s for s in self.lab_sessions if s.get("id") != sid or s.get("status") == "running"]
        self._lab_save()
        return True

    def lab_clear(self):
        self.lab_sessions = [s for s in self.lab_sessions if s.get("status") == "running"]
        self._lab_save()
        return True

    def _lab_save(self):
        snapshot = [dict(s) for s in self.lab_sessions]
        self._lab_save_pending = snapshot

        def write():
            with self._lab_save_lock:
                data = self._lab_save_pending
                if data is None:
                    return
                self._lab_save_pending = None
                audiolab.save_sessions(self.lab_sessions_path, data)
        threading.Thread(target=write, daemon=True).start()

    def lab_save_copy(self, path):
        base = os.path.basename(path)
        ext = os.path.splitext(base)[1]
        dest = self._dialog("save", save_filename=base,
                            file_types=(f"{ext.lstrip('.').upper() or '*'} (*{ext})", f"{tr('All files')} (*.*)"))
        if not dest:
            return None
        return self._lab_copy([(path, dest)])

    def lab_save_all(self, sid):
        d = next((s for s in self.lab_sessions if s.get("id") == sid), None)
        outs = [p for p in (d or {}).get("outputs") or [] if os.path.isfile(p)]
        if not outs:
            return None
        folder = self._dialog("folder")
        if not folder:
            return None
        return self._lab_copy([(p, audiolab.unique_path(os.path.join(folder, os.path.basename(p)))) for p in outs])

    def _lab_copy(self, pairs):
        done, err = 0, None
        for src, dest in pairs:
            if os.path.normcase(os.path.abspath(src)) == os.path.normcase(os.path.abspath(dest)):
                done += 1
                continue
            try:
                shutil.copy2(src, dest)
                done += 1
            except OSError as e:
                log.warning("copying %s to %s failed: %s", src, dest, e)
                err = e
        if err is not None:
            return {"ok": False, "text": tr("Couldn't save: {why}", why=str(err)[-120:])}
        return {"ok": True, "text": tr("Saved {n} of {total}.", n=done, total=len(pairs)) if len(pairs) > 1
                else tr("Saved.")}

    # =========================================================== closing
    def _active(self):
        return [r for r in self.rows.values() if not r["job"].finished and r["job"].status != "paused"]

    def _on_closing(self):
        """The window's close button. Running downloads: the page asks first."""
        if self._quitting:
            return True
        n = len(self._active())
        if n:
            self.pump.emit("ask-quit", n)
            return False
        self._close_down()
        return True

    def quit(self):
        self._close_down()
        self._destroy()
        return True

    def restart(self):
        cmd = [sys.executable] + (sys.argv[1:] if getattr(sys, "frozen", False) else sys.argv)
        self._close_down()
        try:
            subprocess.Popen(cmd, cwd=os.getcwd(), close_fds=True)
        except OSError:
            log.exception("restart failed")
        self._destroy()
        return True

    def _close_down(self):
        if self._quitting:
            return
        self._quitting = True
        self.pump.stop()
        try:
            if self.bridge:
                self.bridge.stop()
        except Exception:
            log.exception("stopping the bridge failed")
        config.save(self.settings)
        try:
            self._save_history(force=True)
        except Exception:
            log.exception("saving the board failed")
        self.playerctl.close()

    def _destroy(self):
        w = self.window
        if w is not None:
            try:
                w.destroy()
            except Exception:
                log.exception("closing the window failed")

    def log_error(self, text):
        """An error the page caught: on record in app.log, not swallowed."""
        self._page_errors.append(_short(text, 2000))
        log.error("page: %s", _short(text, 2000))
        return True

    def smoke_zoom(self):
        """VIDGRAB_SMOKE only: VIDGRAB_SMOKE_ZOOM=1.5 draws the page 1.5x larger, the way a screen
        scaled to 150% does, so the video's place and the clicks are worked out at that scale."""
        z = os.environ.get("VIDGRAB_SMOKE_ZOOM")
        v = self.playerctl.video
        if not os.environ.get("VIDGRAB_SMOKE") or not z or v is None or sys.platform != "win32":
            return False
        form = v._form()
        v._ui(lambda: setattr(form.webview, "ZoomFactor", float(z)))
        log.info("smoke: page zoom %s", z)
        return True

    def smoke_note(self, text):
        """VIDGRAB_SMOKE only: the tour says which step it is on, so a run that never finishes
        shows in app.log where it stopped."""
        if not os.environ.get("VIDGRAB_SMOKE"):
            return None
        log.info("smoke: %s", _short(text, 200))
        return True

    def smoke_click(self, x, y, dpr):
        """VIDGRAB_SMOKE only: a real mouse click at a point of the page (CSS pixels), arriving
        the way a person's click does, so the smoke run finds out whether the player's buttons
        get it. Answers which window was under the point: "page", "video" (the mpv panel) or
        the class name of whatever else it was."""
        if not os.environ.get("VIDGRAB_SMOKE") or sys.platform != "win32":
            return None
        import ctypes
        from ctypes import wintypes
        v = self.playerctl.video
        form = v._form() if v is not None else None
        if form is None:
            return None
        got = {}

        def where():
            from System.Drawing import Point
            web = getattr(form, "webview", None) or form
            o = web.PointToScreen(Point(0, 0))
            got["x"], got["y"] = o.X + round(x * dpr), o.Y + round(y * dpr)
            got["web"] = int(web.Handle.ToInt64())
        v._ui(where)
        u = ctypes.windll.user32
        u.WindowFromPoint.argtypes = [wintypes.POINT]
        u.WindowFromPoint.restype = wintypes.HWND
        u.GetAncestor.restype = wintypes.HWND
        hwnd = u.WindowFromPoint(wintypes.POINT(got["x"], got["y"])) or 0
        if v.hwnd and hwnd == v.hwnd:
            hit = "video"
        else:
            # WebView2 draws in child windows of its control: walk up to see whose it is
            h, hit = hwnd, None
            while h:
                if h == got["web"]:
                    hit = "page"
                    break
                if v.hwnd and h == v.hwnd:
                    hit = "video"
                    break
                h = u.GetParent(h)
            if hit is None:
                buf = ctypes.create_unicode_buffer(128)
                u.GetClassNameW(hwnd, buf, 128)
                hit = buf.value or "nothing"
        if hit not in ("page", "video"):
            return hit                      # something else is there (the taskbar...): no click
        u.SetCursorPos(got["x"], got["y"])
        u.mouse_event(0x0002, 0, 0, 0, 0)       # left down
        u.mouse_event(0x0004, 0, 0, 0, 0)       # left up
        return hit

    def smoke_grab(self, x, y, w, h, dpr):
        """VIDGRAB_SMOKE only: what the screen shows at a box of the page (CSS pixels): a hash of
        its pixels and their mean colour, so the smoke run can tell a menu that shows from one
        hidden under the video, and a moving picture from a still one."""
        if not os.environ.get("VIDGRAB_SMOKE") or sys.platform != "win32":
            return None
        import hashlib
        from PIL import ImageGrab, ImageStat
        v = self.playerctl.video
        form = v._form() if v is not None else None
        if form is None:
            return None
        got = {}

        def where():
            from System.Drawing import Point
            web = getattr(form, "webview", None) or form
            o = web.PointToScreen(Point(0, 0))
            got["x"], got["y"] = o.X, o.Y
        v._ui(where)
        left, top = got["x"] + round(x * dpr), got["y"] + round(y * dpr)
        img = ImageGrab.grab((left, top, left + max(1, round(w * dpr)), top + max(1, round(h * dpr))))
        return {"hash": hashlib.md5(img.tobytes()).hexdigest(),
                "mean": [round(c) for c in ImageStat.Stat(img.convert("RGB")).mean]}

    def smoke_shot(self, name):
        """VIDGRAB_SMOKE only: a picture of the whole screen, saved as logs/shot-<name>.jpg, so a
        CI run shows what the window looked like at a step."""
        if not os.environ.get("VIDGRAB_SMOKE") or sys.platform != "win32":
            return None
        from PIL import ImageGrab
        folder = os.path.join(config.app_data_dir(), "logs")
        os.makedirs(folder, exist_ok=True)
        img = ImageGrab.grab().convert("RGB")
        img.thumbnail((1440, 1440))
        safe = re.sub(r"[^A-Za-z0-9_-]+", "-", str(name))[:40]
        img.save(os.path.join(folder, f"shot-{safe}.jpg"), "JPEG", quality=78)
        return True

    def smoke_report(self, data):
        """The end of a VIDGRAB_SMOKE run: what the page measured, written next to the log, then quit."""
        if not os.environ.get("VIDGRAB_SMOKE"):
            return False
        data = dict(data or {}, page_errors=list(self._page_errors), version=APP_VERSION)
        try:
            from webview.platforms import winforms
            data["renderer"] = getattr(winforms, "renderer", "")
        except Exception as e:
            data["renderer"] = f"unknown ({e})"
        with open(os.path.join(config.app_data_dir(), "smoke.json"), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        threading.Timer(0.5, self.quit).start()
        return True


# --------------------------------------------------------------------------- start
def _unblock_own_files():
    """Windows marks every file taken out of a zip that came from a browser as "from the
    internet" (a Zone.Identifier stream). .NET Framework then refuses to load the app's own
    DLLs (pythonnet's Python.Runtime.dll, WebView2's), pythonnet fails with "Failed to resolve
    Python.Runtime.Loader.Initialize", and the window fell back to the classic one with the old
    player. Omar's copies 0.2.0-0.2.4 all started that way. Take the mark off VidGrab's own
    files, as Windows' Properties > Unblock does, before .NET loads anything."""
    base = getattr(sys, "_MEIPASS", None)
    if sys.platform != "win32" or not base:
        return 0
    n = 0
    for folder, _, files in os.walk(base):
        for name in files:
            if name.lower().endswith((".dll", ".exe", ".pyd")):
                try:
                    os.remove(os.path.join(folder, name) + ":Zone.Identifier")
                    n += 1
                except OSError:
                    pass              # no mark on this file (the usual case), or not ours to change
    if n:
        log.warning("took the downloaded-from-the-internet mark off %d of VidGrab's own files", n)
    return n


def _drop_old_page_cache():
    """The page is served on the same local address in every version, and WebView2 keeps a copy
    of it. pywebview means to send "no-store", but bottle.static_file replaces the response that
    carries it, so after an update the old page and scripts could still be shown (0.2.8 opened
    with 0.2.7's library, without Find files). Empty the web cache when the version changes."""
    root = os.path.join(config.app_data_dir(), "webview")
    stamp = os.path.join(root, "page-version.txt")
    try:
        with open(stamp, encoding="utf-8") as f:
            if f.read().strip() == APP_VERSION:
                return
    except OSError:
        pass                          # first run with this check
    caches = [os.path.join(root, "EBWebView", "Default", name) for name in ("Cache", "Code Cache")]
    for path in caches:
        shutil.rmtree(path, ignore_errors=True)
    if any(os.path.exists(path) for path in caches):
        log.warning("the old web cache is in use; trying again at the next start")
        return
    try:
        os.makedirs(root, exist_ok=True)
        with open(stamp, "w", encoding="utf-8") as f:
            f.write(APP_VERSION)
    except OSError:
        log.warning("could not note the page's version", exc_info=True)


def _webview_ok():
    """True when pywebview can show this window with WebView2 (never the old IE engine)."""
    if os.environ.get("VIDGRAB_UI") == "tk":
        return False
    try:
        import webview  # noqa: F401
    except Exception:
        log.warning("pywebview is not available; using the classic window", exc_info=True)
        return False
    if sys.platform == "win32":
        try:
            from webview.platforms import winforms
            if getattr(winforms, "renderer", "") != "edgechromium":
                log.warning("WebView2 runtime not found; using the classic window")
                return False
        except Exception:
            log.warning("WebView2 could not be loaded; using the classic window", exc_info=True)
            return False
    return True


def run():
    from .ui import _setup_logging
    from . import crashlog
    _setup_logging()
    # the player's choices (window's player, relay, mpv) are rare and say what a viewer saw
    logging.getLogger(__name__).setLevel(logging.INFO)
    _unblock_own_files()             # before anything loads .NET (the crash record's hook does)
    crashlog.start(APP_VERSION)      # a run that closes by itself leaves a reason in app.log
    try:
        _run_window()
    finally:
        crashlog.stop()


def _run_window():
    if os.environ.get("VIDGRAB_SMOKE"):
        # CI smoke run: if the tour has not finished after 120 s, write where every thread is
        # (logs\\smoke-stacks.txt), so a start that hangs can be told apart from a slow one.
        import faulthandler
        folder = os.path.join(config.app_data_dir(), "logs")
        os.makedirs(folder, exist_ok=True)
        faulthandler.dump_traceback_later(120, file=open(os.path.join(folder, "smoke-stacks.txt"), "w"))
    if not _webview_ok():
        log.warning("VidGrab %s: using the classic window", APP_VERSION)
        from .ui import run as tk_run
        return tk_run()
    log.warning("VidGrab %s: using the WebView2 window", APP_VERSION)
    import webview
    _drop_old_page_cache()           # before WebView2 opens its files
    api = Api()
    dark = {"Dark": True, "Light": False}.get(api.settings.get("appearance"), _system_dark())
    window = webview.create_window(
        APP_TITLE, url=os.path.join(WEB_DIR, "index.html"), js_api=api, width=1080, height=700,
        min_size=(900, 600), maximized=bool(os.environ.get("VIDGRAB_SMOKE_MAXIMIZED")), background_color="#1B1D20" if dark else "#EDEDEB", text_select=False)
    api.window = window
    api.playerctl.attach(window)
    window.events.closing += api._on_closing
    if sys.platform == "win32":
        from .theme import fine_timer
        fine_timer(True)
    icon = os.path.join(os.path.dirname(WEB_DIR), "assets", "icon.ico")
    try:
        webview.start(gui="edgechromium" if sys.platform == "win32" else None,
                      debug=bool(os.environ.get("VIDGRAB_DEVTOOLS")), private_mode=False,
                      storage_path=os.path.join(config.app_data_dir(), "webview"),
                      icon=icon if os.path.isfile(icon) else None)
    finally:
        api._close_down()
