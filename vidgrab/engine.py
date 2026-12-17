"""Download engine: a job queue on top of yt-dlp, safe to drive from a GUI."""
from __future__ import annotations

import copy
import logging
import importlib
import os
import queue
import re
import shutil
import sys
import threading
import time
import urllib.parse
import uuid
from dataclasses import dataclass, field

from . import DATA_DIR_NAME, plugin_path
from .config import app_data_dir
from .i18n import tr

log = logging.getLogger(__name__)

# yt-dlp takes over a second to import, so it loads on a background thread after the
# window is up (warm_up) instead of delaying the app's start.
_ytdlp_lock = threading.Lock()


def plugin_dir() -> str:
    """Where a site fix can be dropped without a new release (see vidgrab.plugin_path)."""
    try:
        return plugin_path()
    except Exception:
        return ""


def _ytdlp():
    with _ytdlp_lock:
        # Must happen before `import yt_dlp`: it reads sys.path once, at import, for plugins.
        folder = plugin_dir()
        if folder and os.path.isdir(folder) and folder not in sys.path:
            sys.path.insert(0, folder)
            importlib.invalidate_caches()
        import yt_dlp
        from yt_dlp.postprocessor.metadataparser import MetadataParserPP  # noqa: F401
        from yt_dlp.utils import DownloadCancelled  # noqa: F401
        from . import extractors  # noqa: F401  (imports yt-dlp's extractor base)
        from . import parallel
        _resend_dropped_requests(yt_dlp)
        parallel.register_downloader()   # single-file links: several connections at once
    return yt_dlp


def _resend_dropped_requests(yt_dlp):
    """Some networks reset one request in several. A site check makes many requests, so one
    usually fails: send a dropped request again instead of failing the whole check."""
    ydl_cls = yt_dlp.YoutubeDL
    if getattr(ydl_cls, "_vg_resend", False):
        return
    from yt_dlp.networking.exceptions import HTTPError, TransportError
    plain = ydl_cls.urlopen

    def urlopen(self, req):
        for n in range(3):
            try:
                return plain(self, req)
            except TransportError as e:
                if n == 2 or isinstance(e, HTTPError) or not dropped_connection(e):
                    raise
                time.sleep(0.5 * (n + 1))

    ydl_cls.urlopen = urlopen
    ydl_cls._vg_resend = True


def warm_up():
    """Import yt-dlp and its extractor list ahead of the first link check."""
    try:
        yt_dlp = _ytdlp()
        with yt_dlp.YoutubeDL({"quiet": True, "logger": _Logger(None)}) as ydl:
            ydl.get_info_extractor("Youtube")
    except Exception:
        pass


def ytdlp_version() -> str:
    try:
        from yt_dlp.version import __version__
        return __version__
    except Exception:
        return "?"


_ANSI = re.compile(r"\x1b\[[0-9;]*m")

# yt-dlp needs a JS runtime for YouTube; use whichever is installed.
JS_RUNTIMES = {"deno": {}, "node": {}, "bun": {}}
if os.environ.get("VIDGRAB_QJS"):     # Android build: the bundled QuickJS
    JS_RUNTIMES = {"quickjs": {"path": os.environ["VIDGRAB_QJS"]}}
# "dashy": YouTube streams come as 10 MB byte-range pieces, so they download over several
# connections at once (concurrent_fragment_downloads) instead of one slow sequential stream.
# Probe and download must use the same value: the download reuses the probe's format list.
EXTRACTOR_ARGS = {"youtube": {"formats": ["dashy"]}}

# --------------------------------------------------------------------------- probe cache
# Checking a link (probe) already does the slow part of a download: reading the page,
# solving YouTube's player challenge, listing formats. The download reuses that result
# instead of doing it all again. Media URLs expire, so entries are short-lived.
_CACHE_TTL = 15 * 60
_cache: dict[tuple, tuple[float, dict]] = {}
_inflight: dict[tuple, threading.Event] = {}
_cache_lock = threading.Lock()


def _cache_key(url, playlist, settings):
    return (url.strip(), bool(playlist), settings.get("cookies_browser", "None"), settings.get("cookie_file", ""))


def _cache_get(key):
    with _cache_lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < _CACHE_TTL:
            return copy.deepcopy(hit[1])
        _cache.pop(key, None)
    return None


def _cache_drop(key):
    with _cache_lock:
        _cache.pop(key, None)


# --------------------------------------------------------------------------- ffmpeg
_ffmpeg = None


def find_ffmpeg() -> str | None:
    global _ffmpeg
    if _ffmpeg:
        return _ffmpeg
    if getattr(sys, "frozen", False):
        for folder in (os.path.dirname(sys.executable), getattr(sys, "_MEIPASS", "")):
            path = os.path.join(folder, "ffmpeg.exe")
            if os.path.isfile(path):
                _ffmpeg = path
                return path
    _ffmpeg = os.environ.get("VIDGRAB_FFMPEG") or shutil.which("ffmpeg")
    if not _ffmpeg:
        try:
            import imageio_ffmpeg
            _ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            _ffmpeg = None
    return _ffmpeg


_WORK_MAX_AGE = 7 * 24 * 3600   # unfinished downloads are kept this long so they can resume


def work_dir(out_dir: str) -> str:
    """Where unfinished downloads live: %LOCALAPPDATA%\\VidGrab\\partial, so the downloads folder only
    ever gets finished files. When the downloads folder is on another drive, a hidden folder
    inside it instead, so the finished file is moved instantly rather than copied across drives."""
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    path = os.path.join(base, DATA_DIR_NAME, "partial")
    if os.path.splitdrive(os.path.abspath(out_dir))[0].lower() != os.path.splitdrive(path)[0].lower():
        path = os.path.join(out_dir, ".vidgrab-partial")
    os.makedirs(path, exist_ok=True)
    if path.endswith(".vidgrab-partial") and sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.kernel32.SetFileAttributesW(path, 0x02)   # FILE_ATTRIBUTE_HIDDEN
        except Exception:
            pass
    return path


def clean_work_dir(out_dir: str) -> None:
    """Drop unfinished downloads nobody came back for (older than a week)."""
    try:
        folder = work_dir(out_dir)
        cutoff = time.time() - _WORK_MAX_AGE
        for name in os.listdir(folder):
            path = os.path.join(folder, name)
            if os.path.isfile(path) and os.path.getmtime(path) < cutoff:
                _remove_quietly(path)
    except OSError:
        pass


def _backoff(n: int) -> float:
    """Seconds to wait before retry n (1, 2, 4, 8… up to 30)."""
    return min(2 ** max(0, n - 1), 30)


def _remove_quietly(path):
    if path and os.path.isfile(path):
        try:
            os.remove(path)
        except OSError:
            pass


def _can_impersonate() -> bool:
    try:
        import curl_cffi  # noqa: F401
        return True
    except Exception:
        return False


# --------------------------------------------------------------------------- helpers
def fmt_bytes(n) -> str:
    if not n:
        return "?"
    n = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.2f} TB"


def fmt_eta(s) -> str:
    if s is None:
        return ""
    s = int(s)
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


# What to do about a video that needs signing in (the Android app imports a cookies.txt instead).
COOKIE_HINT = "Try Settings → 'Use cookies from browser'."
_SIGN_IN = ("sign in to confirm", "authentication is required", "only works when logged-in",
            "login required", "registered users")


# A connection the network dropped mid-request (resets are common on some mobile and ISP
# networks): worth asking again, since the next try usually gets through.
# (Not timeouts: each one already waited socket_timeout, so retrying them only stretches a failure.)
_DROPPED = ("connection reset", "connection aborted", "errno 104", "10054", "remote end closed",
            "eof occurred in violation", "unexpected_eof")
NET_RETRIES = 2


def dropped_connection(msg) -> bool:
    low = str(msg).lower()
    return any(m in low for m in _DROPPED)


def worth_retrying(msg) -> bool:
    # Dailymotion answers a dropped request by retrying with browser impersonation, which fails
    # where curl_cffi is missing (Android): the plain request usually works on the next try.
    return dropped_connection(msg) or "impersonate targets are available" in str(msg)


def refused_plain(msg) -> bool:
    """The site answered "403 Forbidden" (a check on who is asking, not a missing file)."""
    return bool(re.search(r"HTTP Error 403|403: Forbidden|\b403 Forbidden", str(msg)))


def _host_of(url) -> str:
    return (urllib.parse.urlsplit(url).hostname or "?") if url else "?"


# Sites (by the link's host) that refused a plain request this session: their link check and
# download go straight to browser impersonation instead of failing once first.
_browser_hosts: set = set()


_UNRESOLVED = re.compile(r"(?:Could not resolve host:?|Failed to resolve ['\"]?|Name or service not known.*?host ['\"]?)"
                         r"\s*([\w.-]+\.[a-z]{2,})", re.I)


def clean_error(msg: str) -> str:
    msg = _ANSI.sub("", str(msg)).replace("ERROR: ", "").strip()
    if dropped_connection(msg):
        return tr("The connection to the site kept dropping. Check your internet and try again.")
    if "impersonate targets are available" in msg:
        return tr("This site only answers connections that look like a web browser, which this version can't make.")
    msg = re.sub(r"^\[[\w:]+\] (?:[\w.-]+: )?", "", msg)
    host = _UNRESOLVED.search(msg)
    if host:
        return tr("Your internet couldn't find {host}. Your provider may be blocking this site, or the site "
                  "may have moved to a new address.", host=host.group(1).rstrip(".:"))
    if "Unsupported URL" in msg:
        return tr("This site isn't supported (no video found on the page).")
    low = msg.lower()
    # X/Twitter hides some posts from logged-out visitors (an empty "tombstone"), which yt-dlp
    # reports as a missing video. Hidden posts are usually rescued by the relay fallback
    # (extractors.TwitterRelayIE), so reaching here mostly means deleted, private or no video.
    if re.match(r"video #\d+ is unavailable", low) or "no video could be found in this tweet" in low:
        from . import xlogin
        if not xlogin.signed_in():
            # what usually happened: X keeps posts marked sensitive for signed-in people
            return tr("X shows this post only to people who are signed in (or it was deleted). "
                      "Sign in to X in Settings, then try again.")
        return tr("X wouldn't show this video: the post may be deleted, from a private account you "
                  "don't follow, or have no video.")
    if any(m in low for m in _SIGN_IN) or "login" in low and "cookies" in low:
        # yt-dlp's advice is for its command line ("Use --cookies…"): keep only what happened
        first = re.split(r"\s*[Uu]se --|\s*See\s+https?://", msg)[0].strip().rstrip(".,")
        return f"{first}. {tr(COOKIE_HINT)}"
    return msg.split("\n")[0][:300]


# --------------------------------------------------------------------------- file names
_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f\u202a-\u202e\u2066-\u2069]')
_RESERVED = re.compile(r"(?i)^(con|prn|aux|nul|com\d|lpt\d)(\..*)?$")
_MEDIA_EXT = re.compile(r"(?i)\.(mp4|mkv|webm|mov|avi|m4a|mp3|opus|ogg|wav|flac)$")


def clean_filename(name: str) -> str:
    """A name the user typed, made safe to save under on Windows and Android: no characters
    those refuse, no extension (the download picks its own), short enough for a full path.
    "" when nothing usable is left, which means: name the file after the video."""
    name = _MEDIA_EXT.sub("", (name or "").strip())
    # what people mean by these: "Part 1: Intro" -> "Part 1 - Intro", "a/b" -> "a-b"
    name = name.replace(":", " - ").translate(str.maketrans("/\\|", "---"))
    name = _BAD_CHARS.sub("", re.sub(r"\s+", " ", name)).strip().rstrip(". ")
    name = name[:100].rstrip(". ")
    if not name.strip("-_ ") or _RESERVED.match(name):
        return ""
    return name


def _name_template(filename: str) -> str:
    # %(vg_suffix|)s is empty unless a file of that name is already there (_new_name_pp).
    name = clean_filename(filename)
    if not name:
        return "%(title).90B%(vg_suffix|)s.%(ext)s"
    return name.replace("%", "%%") + "%(vg_suffix|)s.%(ext)s"   # a typed % is text, not a template field


def _taken_stems(folder: str, mine: set) -> set:
    """Names (no extension, lower case) of the files already in `folder`, leaving out this job's own."""
    try:
        names = os.listdir(folder)
    except OSError:
        return set()
    return {os.path.splitext(n)[0].lower() for n in names
            if os.path.normcase(os.path.join(folder, n)) not in mine}


def _new_name_pp(job):
    """A second download with the same name used to be skipped: yt-dlp saw the old file, said
    "already downloaded", and the row pointed at the old file. An audio download replaced the old
    MP3 instead. When the name is taken by a file this job didn't make, this one is saved as
    "name (2).mp4". Playlist items keep their names, so a playlist that resumes after a restart
    doesn't download its finished items a second time."""
    from yt_dlp.postprocessor.common import PostProcessor

    class NewNamePP(PostProcessor):
        def run(self, info):
            if info.get("playlist_index") is not None or info.get("vg_suffix") is not None:
                return [], info
            path = self._downloader.prepare_filename(info)
            folder, stem = os.path.split(path)
            stem = os.path.splitext(stem)[0]
            mine = {os.path.normcase(p) for p in (*job.downloaded, job.filepath) if p}
            taken = _taken_stems(folder or job.out_dir, mine)
            if stem.lower() in taken:
                n = 2
                while f"{stem} ({n})".lower() in taken:
                    n += 1
                info["vg_suffix"] = f" ({n})"
                self.to_screen(f"{stem!r} is already in the folder: saving as {stem} ({n})")
            return [], info

    return NewNamePP()


# --------------------------------------------------------------------------- jobs
@dataclass
class Job:
    url: str
    mode: str            # "video" | "audio"
    quality: str         # video: "best" or max height e.g. "1080"; audio: kbps e.g. "320"
    playlist: bool
    out_dir: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    title: str = ""
    filename: str = ""       # the name the user chose (no extension); "" = the video's title
    status: str = "queued"   # queued, running, processing, done, error, cancelled
    percent: float = 0.0
    detail: str = field(default_factory=lambda: tr("Waiting…"))
    filepath: str = ""
    item: str = ""           # "3/12" while downloading a playlist
    size_text: str = ""
    done_at: str = ""        # when it finished, for the library ("" = unknown: use the file's time)
    thumb: str = ""          # the picture the site offered, so the library can cache it
    reencode: bool = False   # set after a failed remux: convert the video to H.264 instead
    gentle: bool = False     # set after the host sent bad data: one piece at a time, fresh files
    browser: bool = False    # set after a "403 Forbidden" from a host not known to need it: ask as a browser
    net_retries: int = 0     # times tried again after the network dropped the connection
    downloaded: list = field(default_factory=list)   # files written so far, for a clean retry
    cancel_event: threading.Event = field(default_factory=threading.Event)

    @property
    def finished(self) -> bool:
        return self.status in ("done", "error", "cancelled")


class _Logger:
    """yt-dlp's messages. Warnings used to be dropped, so a site that broke left no evidence at
    all; they now go to %APPDATA%\\VidGrab\\logs\\vidgrab.log, which is what makes a failure
    diagnosable without guessing."""

    def __init__(self, job: Job):
        self.job = job
        self.last_error = ""

    def debug(self, msg):
        pass

    info = debug

    def warning(self, msg):
        self._write("warning", msg)

    def error(self, msg):
        self.last_error = msg
        self._write("error", msg)

    @staticmethod
    def _write(kind, msg):
        text = _ANSI.sub("", str(msg)).strip()
        if not text or text.startswith("[debug]"):
            return
        try:
            folder = os.path.join(app_data_dir(), "logs")
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, "vidgrab.log")
            if os.path.isfile(path) and os.path.getsize(path) > 2 << 20:
                os.replace(path, path + ".1")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {kind}: {text}\n")
        except OSError:
            pass


_PP_LABELS = {
    "Merger": "Merging video and audio…",
    "ExtractAudio": "Converting to MP3…",
    "VideoRemuxer": "Converting to MP4…",
    "VideoConvertor": "Converting to MP4…",
    "EmbedThumbnail": "Adding cover art…",
    "FFmpegMetadata": "Writing tags…",
    "Metadata": "Writing tags…",
    "ThumbnailsConvertor": "Preparing cover art…",
    "Playable": "Converting so it plays on every device…",
}


def _playable_pp(yt_dlp, job):
    """A post-processor that re-encodes video ordinary devices can't decode (vidgrab.playable)."""
    from yt_dlp.postprocessor.common import PostProcessor
    from . import playable

    class PlayableCheckPP(PostProcessor):
        # yt-dlp reports every run as this step "started": it has no label, so the job only
        # shows "Converting…" (the Playable label) when a file really needs re-encoding.
        def run(self, info):
            path = info.get("filepath")
            ff = find_ffmpeg()
            if path and ff and os.path.isfile(path) and playable.unplayable(ff, path):
                self.to_screen(f"Re-encoding {path!r}: its video format doesn't play on phones/TVs")
                name, self.PP_NAME = self.PP_NAME, "Playable"
                try:
                    self._hook_progress({"status": "started"}, info)
                    playable.make_playable(ff, path, job.cancel_event)
                except InterruptedError:
                    raise yt_dlp.utils.DownloadCancelled()
                finally:
                    self.PP_NAME = name
            return [], info

    return PlayableCheckPP()


class DownloadManager:
    POOL_SIZE = 6

    def __init__(self, settings: dict, on_update):
        self.settings = settings
        self.on_update = on_update          # called from worker threads with a Job
        self._queue: queue.Queue[Job] = queue.Queue()
        self._cond = threading.Condition()
        self._active = 0
        for _ in range(self.POOL_SIZE):
            threading.Thread(target=self._worker, daemon=True).start()

    # ------------------------------------------------------------------ public
    def submit(self, job: Job):
        self._queue.put(job)
        self._emit(job)

    def cancel(self, job: Job):
        job.cancel_event.set()
        if job.status == "queued":
            job.status, job.detail = "cancelled", tr("Cancelled")
            self._emit(job)

    def concurrency_changed(self):
        with self._cond:
            self._cond.notify_all()

    # ------------------------------------------------------------------ internals
    def _emit(self, job):
        try:
            self.on_update(job)
        except Exception:
            pass

    def _limit(self):
        return max(1, min(self.POOL_SIZE, int(self.settings.get("concurrent", 2))))

    def _worker(self):
        while True:
            job = self._queue.get()
            if job.cancel_event.is_set():
                continue
            with self._cond:
                while self._active >= self._limit():
                    self._cond.wait()
                self._active += 1
            try:
                if not job.cancel_event.is_set():
                    self._run(job)
            except BaseException as e:      # never leave a row "downloading" forever
                job.status = "cancelled" if job.cancel_event.is_set() else "error"
                job.detail = tr("Cancelled") if job.status == "cancelled" else clean_error(str(e))
                self._emit(job)
            finally:
                if job.status in ("running", "processing"):
                    # _run ended without a verdict: the file is there or it isn't
                    ok = bool(job.filepath) and os.path.isfile(job.filepath)
                    job.status = "done" if ok else "error"
                    job.percent = 100.0 if ok else job.percent
                    job.detail = os.path.basename(job.filepath) if ok else tr("The download stopped unexpectedly")
                    self._emit(job)
                with self._cond:
                    self._active -= 1
                    self._cond.notify_all()

    def build_options(self, job: Job, logger: _Logger) -> dict:
        _ytdlp()
        from yt_dlp.postprocessor.metadataparser import MetadataParserPP
        from yt_dlp.utils import DownloadCancelled
        from . import extractors
        s = self.settings
        last_emit = [0.0]
        stream_state = {"key": None, "total": 0, "percent": 0.0}

        def progress_hook(d):
            if job.cancel_event.is_set():
                raise DownloadCancelled("Cancelled")
            info = d.get("info_dict") or {}
            if info.get("title") and not job.title:
                job.title = info["title"]
            if info.get("playlist_index") and (info.get("n_entries") or info.get("playlist_count")):
                job.item = f"{info['playlist_index']}/{info.get('n_entries') or info.get('playlist_count')}"
            if d["status"] == "downloading":
                done = d.get("downloaded_bytes") or 0
                key = d.get("filename") or d.get("tmpfilename") or ""
                if key != stream_state["key"]:          # next stream (video, then audio; playlist item)
                    stream_state.update(key=key, total=0, percent=0.0)
                # Fragmented downloads (YouTube, HLS) have no exact size: yt-dlp re-guesses
                # total_bytes_estimate from each piece, so it jumps around. Prefer the size the
                # site reports for the format, and only move a guess when it is clearly off.
                exact = d.get("total_bytes")
                known = info.get("filesize") or info.get("filesize_approx")
                guess = d.get("total_bytes_estimate")
                if exact:
                    total = exact
                elif known and done <= known * 1.05:
                    total = known
                elif guess:
                    shown = stream_state["total"]
                    total = guess if not shown or abs(guess - shown) > shown * 0.1 or done > shown else shown
                else:
                    total = None
                if total:
                    stream_state["total"] = total
                if d.get("fragment_count") and not exact:
                    pct = (d.get("fragment_index") or 0) / d["fragment_count"] * 100
                elif total:
                    pct = done / total * 100
                else:
                    pct = stream_state["percent"]
                pct = max(stream_state["percent"], min(100.0, pct))   # never runs backwards
                stream_state["percent"] = job.percent = pct
                if total:
                    job.size_text = ("" if exact else "~") + fmt_bytes(total)
                stream = ""
                if info.get("vcodec") == "none":
                    stream = tr("Audio") + " · "
                elif info.get("acodec") == "none":
                    stream = tr("Video") + " · "
                speed = f"{fmt_bytes(d.get('speed'))}/s" if d.get("speed") else "…"
                eta = " · " + tr("{t} left", t=fmt_eta(d.get('eta'))) if d.get("eta") is not None else ""
                job.status = "running"
                of = ("~" if total and not exact else "") + fmt_bytes(total)
                job.detail = stream + tr("{done} of {total}", done=fmt_bytes(done), total=of) + f" · {speed}{eta}"
                now = time.monotonic()
                if now - last_emit[0] < 0.2:
                    return
                last_emit[0] = now
            elif d["status"] == "finished":
                if d.get("filename"):
                    job.downloaded.append(d["filename"])
                job.percent = 100.0
                job.detail = tr("Download finished")
            self._emit(job)

        def pp_hook(d):
            pp = d.get("postprocessor", "")
            if d["status"] == "started" and pp in _PP_LABELS:
                job.status, job.detail = "processing", tr(_PP_LABELS[pp])
                self._emit(job)
            elif d["status"] == "finished" and pp.startswith("MoveFiles"):
                path = (d.get("info_dict") or {}).get("filepath")
                if path:
                    job.filepath = path

        opts = {
            "logger": logger,
            "progress_hooks": [progress_hook],
            "postprocessor_hooks": [pp_hook],
            # pieces, .part and .ytdl files live in a work folder; only the finished file is moved here
            "paths": {"home": job.out_dir, "temp": work_dir(job.out_dir)},
            # Short names: Windows paths break past 260 characters.
            # pl_thumbnail "": no stray playlist cover ("0 - Playlist.jpg") next to the MP3s
            "outtmpl": {"default": "%(playlist_index&{} - |)s" + _name_template(job.filename),
                        "pl_thumbnail": ""},
            "windowsfilenames": True,
            "trim_file_name": 110,
            "noplaylist": not job.playlist,
            "ignoreerrors": "only_download" if job.playlist else False,
            "retries": 10,
            "extractor_retries": 3,          # page requests: survive dropped connections
            "fragment_retries": 10,
            "concurrent_fragment_downloads": 8,   # HLS/DASH pieces in parallel
            # "429 Too Many Requests" and dropped pieces: wait longer before each retry
            "retry_sleep_functions": {"http": _backoff, "fragment": _backoff},
            "socket_timeout": 20,                 # a stalled connection retries instead of hanging
            "js_runtimes": JS_RUNTIMES,
            "extractor_args": EXTRACTOR_ARGS,
            "noprogress": True,
        }
        ff = find_ffmpeg()
        if ff:
            opts["ffmpeg_location"] = ff
        if extractors.match(job.url):
            # File hosts (LuluStream, DoodStream…) rate-limit: 8 parallel pieces get "429" or
            # junk instead of video, which then fails as "Invalid data found".
            opts["concurrent_fragment_downloads"] = 1 if job.gentle else 3
            if _can_impersonate():
                # They check the browser's TLS fingerprint on every video segment too.
                from yt_dlp.networking.impersonate import ImpersonateTarget
                opts["impersonate"] = ImpersonateTarget()
        elif (job.browser or _host_of(job.url) in _browser_hosts) and _can_impersonate():
            # A host VidGrab doesn't know by name refused the plain download (LuluStream's
            # players on other domains): page and video are asked for again as a browser.
            from yt_dlp.networking.impersonate import ImpersonateTarget
            opts["impersonate"] = ImpersonateTarget()
            opts["concurrent_fragment_downloads"] = 2 if job.gentle else 3
        else:
            # Plain file links come down in 10 MB ranges: some CDNs (Bilibili's) refuse a request
            # for the whole file with "403 Forbidden", and others throttle it. Not yt-dlp's own
            # http_chunk_size: that also reaches the pieces of DASH streams that are byte ranges
            # of one file (VK's low qualities), where yt-dlp asks past the piece's end ("Conflicting
            # range") and the download ends empty. parallel.py applies it to whole files only.
            opts["vidgrab_chunk_size"] = 10 << 20
            if job.gentle:
                opts["concurrent_fragment_downloads"] = 2
        browser = s.get("cookies_browser", "None")
        if browser and browser != "None":
            opts["cookiesfrombrowser"] = (browser.lower(),)
        if s.get("cookie_file") and os.path.isfile(s["cookie_file"]):   # Android: imported cookies.txt
            opts["cookiefile"] = s["cookie_file"]

        title_fix = {"key": "MetadataParser", "when": "pre_process", "actions": [
            (MetadataParserPP.Actions.REPLACE, "title", _COUNTS_PREFIX, "")]}

        if job.mode == "audio":
            opts["format"] = "ba/b"
            pps = [title_fix,
                   {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": job.quality}]
            pps.append({"key": "FFmpegMetadata", "add_metadata": True})
            if s.get("embed_thumbnail", True):
                opts["writethumbnail"] = True
                pps.insert(0, {"key": "FFmpegThumbnailsConvertor", "format": "jpg", "when": "before_dl"})
                pps.append({"key": "EmbedThumbnail", "already_have_thumbnail": False})
            opts["postprocessors"] = pps
        else:
            # Skip TikTok's watermarked "download" rendition whenever a clean one exists.
            opts["format"] = ("bv*[format_note!*=?watermark]+ba/b[format_note!*=?watermark]"
                              "/bv*+ba/b")
            sort = [] if job.quality == "best" else [f"res:{job.quality}"]
            if s.get("prefer_h264", True):
                sort += ["vcodec:h264", "acodec:aac"]
            sort += ["ext:mp4:m4a"]          # sites without codec info: still prefer MP4 files
            opts["format_sort"] = sort
            opts["merge_output_format"] = "mp4"
            # Remux is instant; re-encode only when the codecs can't live in MP4 (e.g. Theora).
            to_mp4 = ({"key": "FFmpegVideoConvertor", "preferedformat": "mp4"} if job.reencode
                      else {"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"})
            opts["postprocessors"] = [title_fix, to_mp4, {"key": "FFmpegMetadata", "add_metadata": True}]
        return opts

    def _run(self, job: Job):
        job.status, job.detail, job.percent = "running", tr("Fetching video info…"), 0.0
        self._emit(job)
        logger = _Logger(job)
        try:
            yt_dlp = _ytdlp()
            from yt_dlp.utils import DownloadCancelled
            from . import extractors
        except Exception as e:
            job.status, job.detail = "error", tr("Download engine failed to load: {e}", e=e)
            self._emit(job)
            return
        key = _cache_key(job.url, job.playlist, self.settings)
        pending = _inflight.get(key)
        if pending:                       # the link check for this URL is still running: wait for it
            pending.wait(60)
        try:
            os.makedirs(job.out_dir, exist_ok=True)
            with yt_dlp.YoutubeDL(self.build_options(job, logger)) as ydl:
                extractors.register(ydl)
                ydl.add_post_processor(_new_name_pp(job), when="video")
                if job.mode == "video" and self.settings.get("prefer_h264", True):
                    ydl.add_post_processor(_playable_pp(yt_dlp, job), when="post_process")
                ie_key = extractors.ie_for(job.url)
                info, cached = None, _cache_get(key)
                if cached is not None:
                    try:
                        info = ydl.process_ie_result(cached, download=True)
                    except DownloadCancelled:
                        raise
                    except Exception:
                        # e.g. the media link expired: fall back to a fresh look at the page
                        _cache_drop(key)
                        if job.cancel_event.is_set() or job.percent > 0:
                            raise
                        logger.last_error = ""
                        info = None
                if info is None:
                    try:
                        info = ydl.extract_info(job.url, download=True, ie_key=ie_key)
                    except yt_dlp.utils.DownloadError as e:
                        if ie_key or "Unsupported URL" not in str(e) or job.cancel_event.is_set():
                            raise
                        job.detail = tr("Scanning page for a video…")
                        self._emit(job)
                        info = ydl.extract_info(job.url, download=True, ie_key="PageScanner")
            _cache_drop(key)
            if info is None:
                raise yt_dlp.utils.DownloadError(logger.last_error or tr("Nothing was downloaded"))
            if not job.title:
                job.title = info.get("title") or job.url
            if not job.filepath:
                downloads = info.get("requested_downloads") or []
                if downloads:
                    job.filepath = downloads[-1].get("filepath", "")
            if job.filepath and not os.path.isfile(job.filepath):
                # yt-dlp may still name the file in the work folder it has since moved it out of
                moved = os.path.join(job.out_dir, os.path.basename(job.filepath))
                if os.path.isfile(moved):
                    job.filepath = moved
            if info.get("_type") == "playlist":
                n = len([e for e in info.get("entries") or [] if e])
                job.detail = tr("{n} item saved to {dir}" if n == 1 else "{n} items saved to {dir}", n=n, dir=job.out_dir)
                job.size_text = tr("{n} files", n=n)
            else:
                size = os.path.getsize(job.filepath) if job.filepath and os.path.isfile(job.filepath) else 0
                job.size_text = fmt_bytes(size) if size else job.size_text
                job.detail = os.path.basename(job.filepath) if job.filepath else tr("Saved")
            job.status, job.percent = "done", 100.0
        except DownloadCancelled:
            job.status, job.detail = "cancelled", tr("Cancelled")
        except Exception as e:
            _cache_drop(key)
            msg = str(logger.last_error or e)
            if (not job.gentle and not job.cancel_event.is_set()
                    and ("Invalid data found" in msg or "Error opening input" in msg)):
                # The host sent something that isn't video (rate limiting). Re-encoding can't fix
                # that, and yt-dlp would reuse the broken file: delete it and download again, slowly.
                job.gentle = True
                for path in {*job.downloaded, job.filepath}:
                    _remove_quietly(path)
                job.downloaded.clear()
                job.filepath, job.percent = "", 0.0
                job.detail = tr("The site sent damaged data. Downloading again, more slowly…")
                self._emit(job)
                return self._run(job)
            if (not job.browser and not job.cancel_event.is_set() and refused_plain(msg)
                    and not extractors.match(job.url) and _can_impersonate()):
                # Some video servers answer only connections that look like a web browser. The
                # preview gets through (it plays through the relay); the download asks again.
                log.info("download: %s refused a plain request; trying again as a browser", _host_of(job.url))
                job.browser = True
                _browser_hosts.add(_host_of(job.url))
                for path in {*job.downloaded}:
                    _remove_quietly(path)
                job.downloaded.clear()
                job.filepath, job.percent = "", 0.0
                job.detail = tr("The site refused the download. Trying again as a browser…")
                self._emit(job)
                logger.last_error = ""
                return self._run(job)
            if (job.mode == "video" and not job.reencode and not job.cancel_event.is_set()
                    and ("Conversion failed" in msg or "Postprocessing" in msg)):
                job.reencode = True
                job.detail = tr("Converting to MP4 (this one needs re-encoding)…")
                self._emit(job)
                return self._run(job)
            if (job.net_retries < NET_RETRIES and not job.cancel_event.is_set()
                    and worth_retrying(msg)):
                # The network dropped the connection: try again (a started file resumes).
                job.net_retries += 1
                job.detail = tr("Connection dropped. Trying again…")
                self._emit(job)
                if job.cancel_event.wait(_backoff(job.net_retries)):
                    job.status, job.detail = "cancelled", tr("Cancelled")
                    self._emit(job)
                    return
                logger.last_error = ""
                return self._run(job)
            if job.cancel_event.is_set():
                job.status, job.detail = "cancelled", tr("Cancelled")
            else:
                job.status, job.detail = "error", clean_error(logger.last_error or e)
        self._emit(job)


# --------------------------------------------------------------------------- probing
MP3_STEPS = (320, 256, 192, 128)


def _res(f) -> int:
    """yt-dlp's own 'res' measure: the short side, so a vertical 1080x1920 clip is 1080p."""
    return min((v for v in (f.get("height"), f.get("width")) if v), default=0)


def _size(f, duration) -> float:
    if not f:
        return 0
    size = f.get("filesize") or f.get("filesize_approx")
    if not size and f.get("tbr") and duration:
        size = f["tbr"] * 1000 / 8 * duration
    return size or 0


def _is_video(f) -> bool:
    """A format with a picture. yt-dlp writes vcodec "none" for audio-only and leaves it None
    when the site did not say (Twitch and Kick clips, Streamable, Loom, Imgur): those still
    have a picture when they have a resolution, and dropping them left only MP3 to choose."""
    return f.get("vcodec") != "none" and bool(_res(f))


def _has_audio(f) -> bool:
    """Sound in this format. Neither codec named means one ordinary file with both in it."""
    a = f.get("acodec")
    return a not in (None, "none") or (a is None and f.get("vcodec") is None)


def _is_h264(f) -> bool:
    return (f.get("vcodec") or "").startswith(("avc", "h264"))


def video_options(info: dict, prefer_h264: bool) -> list[dict]:
    """One entry per real resolution of this video, best first, with the size it will download at."""
    formats = info.get("formats") or []
    duration = info.get("duration")
    videos = [f for f in formats if _is_video(f)
              and "watermark" not in (f.get("format_note") or "").lower()]
    if not videos:
        videos = [f for f in formats if _is_video(f)]
    audios = [f for f in formats if f.get("vcodec") == "none" and f.get("acodec") not in (None, "none")]
    if prefer_h264:   # what the download's sort order (acodec:aac, ext:m4a) will pick
        audios.sort(key=lambda f: ((f.get("acodec") or "").startswith("mp4a"), f.get("abr") or f.get("tbr") or 0))
    else:
        audios.sort(key=lambda f: f.get("abr") or f.get("tbr") or 0)
    audio = audios[-1] if audios else None

    options = []
    for res in sorted({_res(f) for f in videos}, reverse=True):
        at = [f for f in videos if _res(f) == res]
        if prefer_h264 and any(_is_h264(f) for f in at):
            at = [f for f in at if _is_h264(f)]
        pick = max(at, key=lambda f: (f.get("fps") or 0, f.get("tbr") or 0))
        fps = round(pick.get("fps") or 0)
        has_audio = _has_audio(pick)
        size = _size(pick, duration) + (0 if has_audio else _size(audio, duration))
        label = f"{res}p" + (str(fps) if fps > 30 else "")
        if (pick.get("dynamic_range") or "SDR") != "SDR":
            label += " HDR"
        options.append({"res": res, "fps": fps, "label": label, "size": size,
                        "formats": [x["format_id"] for x in (pick, None if has_audio else audio) if x and x.get("format_id")]})
    # The download doesn't pick by this simple rule: it runs yt-dlp's own format choice with its
    # sort order. Ask that same choice which files each quality will really fetch.
    try:
        for o in options:
            picked = download_pick(info, prefer_h264, o["res"])
            if picked:
                o["formats"] = [f["format_id"] for f in picked if f.get("format_id")]
                o["size"] = sum(_size(f, duration) for f in picked)
    except Exception:
        log.info("couldn't ask yt-dlp which formats the download will use", exc_info=True)
    return options


VIDEO_FORMAT = "bv*[format_note!*=?watermark]+ba/b[format_note!*=?watermark]/bv*+ba/b"


def video_sort(quality, prefer_h264: bool) -> list[str]:
    """The download's format_sort for a quality ("best" or a resolution)."""
    sort = [] if str(quality) == "best" else [f"res:{quality}"]
    if prefer_h264:
        sort += ["vcodec:h264", "acodec:aac"]
    return sort + ["ext:mp4:m4a"]


def download_pick(info: dict, prefer_h264: bool, quality) -> list[dict]:
    """The formats a video download at this quality will fetch: yt-dlp's own choice, made with
    the download's format string and sort order. [] when it picks nothing."""
    formats = [f for f in info.get("formats") or [] if f.get("format_id")]
    if not formats:
        return []
    yt_dlp = _ytdlp()
    opts = {"quiet": True, "no_warnings": True, "logger": _Logger(None),
            "format": VIDEO_FORMAT, "format_sort": video_sort(quality, prefer_h264)}
    if find_ffmpeg():
        opts["ffmpeg_location"] = find_ffmpeg()
    with yt_dlp.YoutubeDL(opts) as ydl:
        work = {"formats": [dict(f) for f in formats], "_format_sort_fields": info.get("_format_sort_fields") or []}
        ydl.sort_formats(work)
        chosen = ydl._select_formats(work["formats"], ydl.build_format_selector(VIDEO_FORMAT))
    if not chosen:
        return []
    top = chosen[0]
    return list(top.get("requested_formats") or [top])


# --------------------------------------------------------------------------- real sizes
# The sites' own numbers are often missing (then size = bitrate × length, a guess) or rough. The
# preview asks the server instead: a file's real length from its headers, and for HLS streams
# the size of a few of its pieces spread over the video, scaled to the whole.
_MEASURE_TIMEOUT = 6


def _http_length(ydl, url, headers) -> int:
    from yt_dlp.networking import Request
    for method, extra in (("HEAD", {}), ("GET", {"Range": "bytes=0-0"})):
        try:
            with ydl.urlopen(Request(url, headers={**(headers or {}), **extra}, method=method)) as r:
                h = r.headers
                total = re.search(r"/(\d+)\s*$", h.get("Content-Range") or "")
                if total:
                    return int(total.group(1))
                if method == "HEAD" and (h.get("Content-Length") or "").isdigit():
                    n = int(h["Content-Length"])
                    if n > 1024:
                        return n
        except Exception as e:
            log.info("size check %s failed: %s", method, e)
    return 0


def _hls_size(ydl, url, headers) -> int:
    from yt_dlp.networking import Request
    from urllib.parse import urljoin
    with ydl.urlopen(Request(url, headers=headers or {})) as r:
        text = r.read(4 << 20).decode("utf-8", "replace")
    if "#EXT-X-STREAM-INF" in text:          # a master list, not the stream itself
        return 0
    segs, dur, byterange = [], None, None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXTINF:"):
            try:
                dur = float(line[8:].split(",")[0])
            except ValueError:
                dur = None
        elif line.startswith("#EXT-X-BYTERANGE:"):
            byterange = int(line.split(":", 1)[1].split("@")[0])
        elif line and not line.startswith("#"):
            segs.append((urljoin(url, line), dur or 0.0, byterange))
            dur, byterange = None, None
    if not segs:
        return 0
    if all(b for _, _, b in segs):            # the list itself says how big every piece is
        return sum(b for _, _, b in segs)
    total = sum(d for _, d, _ in segs)
    n = len(segs)
    picks = sorted({n // 4, n // 2, (3 * n) // 4} if n >= 4 else set(range(n)))
    got, got_dur = 0, 0.0
    for i in picks:
        u, d, _ = segs[i]
        size = _http_length(ydl, u, headers)
        if size and d:
            got += size
            got_dur += d
    if not got_dur or not total:
        return 0
    return int(got / got_dur * total)


def _measure(ydl, f) -> int:
    if f.get("filesize"):
        return int(f["filesize"])
    proto = f.get("protocol") or ""
    url, headers = f.get("url"), f.get("http_headers") or {}
    if not url:
        return 0
    if proto in ("http", "https"):
        return _http_length(ydl, url, headers)
    if proto in ("m3u8", "m3u8_native"):
        return _hls_size(ydl, url, headers)
    return 0


def measure_sizes(url: str, settings: dict, options: list[dict]) -> dict:
    """{format_id: real size in bytes} for the formats these options will download, as far as
    the servers tell. Formats it couldn't measure are left out."""
    info = cached_info(url, settings)
    if not info:
        return {}
    by_id = {f.get("format_id"): f for f in info.get("formats") or [] if f.get("format_id")}
    wanted = []
    for o in options:
        for fid in o.get("formats") or []:
            if fid in by_id and fid not in wanted:
                wanted.append(fid)
    if not wanted:
        return {}
    from . import extractors
    yt_dlp = _ytdlp()
    opts = {"quiet": True, "no_warnings": True, "logger": _Logger(None), "socket_timeout": _MEASURE_TIMEOUT}
    browser = settings.get("cookies_browser", "None")
    if browser and browser != "None":
        opts["cookiesfrombrowser"] = (browser.lower(),)
    if extractors.match(url) and _can_impersonate():
        from yt_dlp.networking.impersonate import ImpersonateTarget
        opts["impersonate"] = ImpersonateTarget()
    out = {}
    from concurrent.futures import ThreadPoolExecutor
    with yt_dlp.YoutubeDL(opts) as ydl:
        def one(fid):
            try:
                return fid, _measure(ydl, by_id[fid])
            except Exception as e:
                log.info("couldn't measure format %s: %s", fid, e)
                return fid, 0
        with ThreadPoolExecutor(max_workers=4) as pool:
            for fid, size in pool.map(one, wanted[:12]):
                if size:
                    out[fid] = size
    return out


def apply_sizes(options: list[dict], sizes: dict) -> list[dict]:
    """The options with each size replaced by the measured one, where all its files were measured."""
    for o in options:
        ids = o.get("formats") or []
        if ids and all(i in sizes for i in ids):
            o["size"] = sum(sizes[i] for i in ids)
            o["exact"] = True
    return options


def _best_video(info: dict, prefer_h264: bool) -> dict:
    """The format a "Best" video download will most likely use (for the preview's details)."""
    formats = [f for f in info.get("formats") or [] if _is_video(f)]
    if not formats:
        return info if _res(info) else {}
    top = max(_res(f) for f in formats)
    at = [f for f in formats if _res(f) == top]
    if prefer_h264 and any(_is_h264(f) for f in at):
        at = [f for f in at if _is_h264(f)]
    return max(at, key=lambda f: (f.get("fps") or 0, f.get("tbr") or 0))


def _codec_name(vcodec) -> str:
    v = (vcodec or "").lower()
    for prefix, name in (("avc", "H.264"), ("h264", "H.264"), ("hev", "H.265"), ("hvc", "H.265"),
                         ("h265", "H.265"), ("vp09", "VP9"), ("vp9", "VP9"), ("av01", "AV1"), ("vp8", "VP8")):
        if v.startswith(prefix):
            return name
    return ""


def audio_options(info: dict) -> tuple[list[dict], int]:
    """MP3 bitrates worth offering for this source (no point inflating 128 kbps to 320), with sizes."""
    formats = info.get("formats") or []
    audio_only = [f for f in formats if f.get("vcodec") == "none" and f.get("acodec") not in (None, "none")]
    pool = audio_only or [f for f in formats if f.get("acodec") not in (None, "none")]
    source = max((round(f.get("abr") or 0) for f in pool), default=0)
    if not source and not formats:
        source = round(info.get("abr") or 0)
    steps = list(MP3_STEPS)
    if source:
        ceiling = min((s for s in MP3_STEPS if s >= source * 0.95), default=MP3_STEPS[0])
        steps = [s for s in MP3_STEPS if s <= ceiling] or [MP3_STEPS[-1]]
    duration = info.get("duration")
    return [{"kbps": s, "size": s * 1000 / 8 * duration if duration else 0} for s in steps], source


def cached_info(url: str, settings: dict) -> dict | None:
    """The full yt-dlp result a recent probe() of this link kept (formats included), or None."""
    return _cache_get(_cache_key(url, settings.get("playlist"), settings))


# Facebook titles arrive as "9.9K views · 339 reactions | Real title"
_COUNTS_PREFIX = r"^(?:[\d.,]+[KMB]? (?:views|reactions|comments|shares)(?: · )?)+\s*[|｜]\s*"


def probe(url: str, settings: dict) -> dict:
    """Fetch title/thumbnail/real qualities without downloading; keeps the result for the download."""
    yt_dlp = _ytdlp()
    from . import extractors
    key = _cache_key(url, settings.get("playlist"), settings)
    event = threading.Event()
    with _cache_lock:
        _inflight[key] = event
    try:
        opts = {
            "logger": _Logger(None),
            "skip_download": True,
            "extract_flat": "in_playlist",
            "noplaylist": not settings.get("playlist"),
            "js_runtimes": JS_RUNTIMES,
            "extractor_args": EXTRACTOR_ARGS,
            "extractor_retries": 2,
            "socket_timeout": 20,
        }
        browser = settings.get("cookies_browser", "None")
        if browser and browser != "None":
            opts["cookiesfrombrowser"] = (browser.lower(),)
        if settings.get("cookie_file") and os.path.isfile(settings["cookie_file"]):
            opts["cookiefile"] = settings["cookie_file"]
        if find_ffmpeg():
            opts["ffmpeg_location"] = find_ffmpeg()
        if (extractors.match(url) or _host_of(url) in _browser_hosts) and _can_impersonate():   # as the download does (build_options)
            from yt_dlp.networking.impersonate import ImpersonateTarget
            opts["impersonate"] = ImpersonateTarget()
        for attempt in range(NET_RETRIES + 2):
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    extractors.register(ydl)
                    ie_key = extractors.ie_for(url)
                    try:
                        info = ydl.extract_info(url, download=False, ie_key=ie_key)
                    except yt_dlp.utils.DownloadError as e:
                        if ie_key or "Unsupported URL" not in str(e):
                            raise
                        info = ydl.extract_info(url, download=False, ie_key="PageScanner")
                    info = ydl.sanitize_info(info)
                    # The preview player streams these URLs itself. Sites like TikTok only serve them with
                    # every cookie the session collected, including ones set after the format list was
                    # built (so the formats' own "cookies" field lacks them): keep the full header.
                    # (single-link results such as DoodStream have no format list: the result is the format)
                    for f in info.get("formats") or ([info] if info.get("url") else []):
                        if f.get("url"):
                            try:
                                f["preview_cookie"] = ydl.cookiejar.get_cookie_header(f["url"]) or None
                            except Exception:
                                pass
                break
            except yt_dlp.utils.DownloadError as e:
                if refused_plain(e) and "impersonate" not in opts and _can_impersonate():
                    # the site answers only browser-like connections (Cloudflare's check, or a
                    # file host behind another domain): ask again as a browser, and download so too
                    from yt_dlp.networking.impersonate import ImpersonateTarget
                    opts["impersonate"] = ImpersonateTarget()
                    _browser_hosts.add(_host_of(url))
                    log.info("link check: %s refused a plain request; asking as a browser", _host_of(url))
                    continue
                # the network dropped the connection: ask the site again
                if attempt >= NET_RETRIES or not worth_retrying(e):
                    raise
                time.sleep(_backoff(attempt + 1))
        if info.get("_type") != "playlist" and (info.get("formats") or info.get("url")):
            cached = copy.deepcopy(info)
            if cached.get("formats"):
                # The check picked yt-dlp's default formats (best video + audio). The download picks
                # its own, but a leftover "requested_formats" would make it fetch these too: an MP3
                # of a 4K video downloaded the 4K video stream first.
                for k in ("requested_formats", "requested_downloads"):
                    cached.pop(k, None)
            with _cache_lock:
                _cache[key] = (time.monotonic(), cached)
    finally:
        with _cache_lock:
            _inflight.pop(key, None)
        event.set()

    thumb = info.get("thumbnail")
    if not thumb and info.get("thumbnails"):
        thumb = info["thumbnails"][-1].get("url")
    entries = info.get("entries")
    videos = video_options(info, settings.get("prefer_h264", True))
    audios, source_kbps = audio_options(info)
    best = _best_video(info, settings.get("prefer_h264", True))
    return {
        "upload_date": info.get("upload_date"),            # "20261130"
        "view_count": info.get("view_count"),
        "like_count": info.get("like_count"),
        "width": best.get("width"),
        "height": best.get("height"),
        "fps": round(best["fps"]) if best.get("fps") else None,
        "vcodec": _codec_name(best.get("vcodec")),
        "best_size": videos[0]["size"] if videos else 0,
        "is_live": bool(info.get("is_live")),
        "title": re.sub(_COUNTS_PREFIX, "", info.get("title") or "") or url,
        "uploader": info.get("uploader") or info.get("channel") or info.get("extractor_key", ""),
        "duration": info.get("duration"),
        "thumbnail": thumb,
        # some hosts (Abyss) serve the picture only to their own player's Referer
        "thumbnail_headers": next((t.get("http_headers") for t in info.get("thumbnails") or []
                                   if t.get("url") == thumb and t.get("http_headers")), None),
        "heights": [v["res"] for v in videos],
        "video_options": videos,
        "audio_options": audios,
        "audio_source_kbps": source_kbps,
        "is_playlist": info.get("_type") == "playlist",
        "count": len(list(entries)) if entries is not None else None,
        "site": info.get("extractor_key", ""),
        "domain": info.get("webpage_url_domain") or "",
    }
