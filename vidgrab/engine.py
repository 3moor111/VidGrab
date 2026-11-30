"""Download engine: a job queue on top of yt-dlp, safe to drive from a GUI."""
from __future__ import annotations

import copy
import os
import queue
import re
import shutil
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field

# yt-dlp takes over a second to import, so it loads on a background thread after the
# window is up (warm_up) instead of delaying the app's start.
_ytdlp_lock = threading.Lock()


def _ytdlp():
    with _ytdlp_lock:
        import yt_dlp
        from yt_dlp.postprocessor.metadataparser import MetadataParserPP  # noqa: F401
        from yt_dlp.utils import DownloadCancelled  # noqa: F401
        from . import extractors  # noqa: F401  (imports yt-dlp's extractor base)
    return yt_dlp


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
    return (url.strip(), bool(playlist), settings.get("cookies_browser", "None"))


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
    _ffmpeg = shutil.which("ffmpeg")
    if not _ffmpeg:
        try:
            import imageio_ffmpeg
            _ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            _ffmpeg = None
    return _ffmpeg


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


def clean_error(msg: str) -> str:
    msg = _ANSI.sub("", str(msg)).replace("ERROR: ", "").strip()
    msg = re.sub(r"^\[[\w:]+\] (?:[\w.-]+: )?", "", msg)
    if "Unsupported URL" in msg:
        return "This site isn't supported (no video found on the page)."
    if "Sign in to confirm" in msg or "login" in msg.lower() and "cookies" in msg.lower():
        return msg.split(". Use --cookies")[0] + ". Try Settings → 'Use cookies from browser'."
    return msg.split("\n")[0][:300]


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
    status: str = "queued"   # queued, running, processing, done, error, cancelled
    percent: float = 0.0
    detail: str = "Waiting…"
    filepath: str = ""
    item: str = ""           # "3/12" while downloading a playlist
    size_text: str = ""
    reencode: bool = False   # set after a failed remux: convert the video to H.264 instead
    cancel_event: threading.Event = field(default_factory=threading.Event)

    @property
    def finished(self) -> bool:
        return self.status in ("done", "error", "cancelled")


class _Logger:
    def __init__(self, job: Job):
        self.job = job
        self.last_error = ""

    def debug(self, msg):
        pass

    info = debug

    def warning(self, msg):
        pass

    def error(self, msg):
        self.last_error = msg


_PP_LABELS = {
    "Merger": "Merging video and audio…",
    "ExtractAudio": "Converting to MP3…",
    "VideoRemuxer": "Converting to MP4…",
    "VideoConvertor": "Converting to MP4…",
    "EmbedThumbnail": "Adding cover art…",
    "FFmpegMetadata": "Writing tags…",
    "Metadata": "Writing tags…",
    "ThumbnailsConvertor": "Preparing cover art…",
}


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
            job.status, job.detail = "cancelled", "Cancelled"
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
            finally:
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

        def progress_hook(d):
            if job.cancel_event.is_set():
                raise DownloadCancelled("Cancelled")
            info = d.get("info_dict") or {}
            if info.get("title") and not job.title:
                job.title = info["title"]
            if info.get("playlist_index") and (info.get("n_entries") or info.get("playlist_count")):
                job.item = f"{info['playlist_index']}/{info.get('n_entries') or info.get('playlist_count')}"
            if d["status"] == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                done = d.get("downloaded_bytes") or 0
                if total:
                    job.percent = min(100.0, done / total * 100)
                    job.size_text = fmt_bytes(total)
                elif d.get("fragment_count"):
                    job.percent = (d.get("fragment_index") or 0) / d["fragment_count"] * 100
                stream = ""
                if info.get("vcodec") == "none":
                    stream = "Audio · "
                elif info.get("acodec") == "none":
                    stream = "Video · "
                speed = f"{fmt_bytes(d.get('speed'))}/s" if d.get("speed") else "…"
                eta = f" · {fmt_eta(d.get('eta'))} left" if d.get("eta") is not None else ""
                job.status = "running"
                job.detail = f"{stream}{fmt_bytes(done)} of {fmt_bytes(total)} · {speed}{eta}"
                now = time.monotonic()
                if now - last_emit[0] < 0.2:
                    return
                last_emit[0] = now
            elif d["status"] == "finished":
                job.percent = 100.0
                job.detail = "Download finished"
            self._emit(job)

        def pp_hook(d):
            pp = d.get("postprocessor", "")
            if d["status"] == "started" and pp in _PP_LABELS:
                job.status, job.detail = "processing", _PP_LABELS[pp]
                self._emit(job)
            elif d["status"] == "finished" and pp == "MoveFiles":
                path = (d.get("info_dict") or {}).get("filepath")
                if path:
                    job.filepath = path

        opts = {
            "logger": logger,
            "progress_hooks": [progress_hook],
            "postprocessor_hooks": [pp_hook],
            "paths": {"home": job.out_dir},
            # Short names: Windows paths break past 260 characters.
            "outtmpl": "%(playlist_index&{} - |)s%(title).90B.%(ext)s",
            "windowsfilenames": True,
            "trim_file_name": 110,
            "noplaylist": not job.playlist,
            "ignoreerrors": "only_download" if job.playlist else False,
            "retries": 10,
            "extractor_retries": 3,          # page requests: survive dropped connections
            "fragment_retries": 10,
            "concurrent_fragment_downloads": 8,   # HLS/DASH pieces in parallel
            "socket_timeout": 20,                 # a stalled connection retries instead of hanging
            "js_runtimes": JS_RUNTIMES,
            "extractor_args": EXTRACTOR_ARGS,
            "noprogress": True,
        }
        ff = find_ffmpeg()
        if ff:
            opts["ffmpeg_location"] = ff
        if extractors.match(job.url) and _can_impersonate():
            # File hosts check the browser's TLS fingerprint on every video segment too.
            from yt_dlp.networking.impersonate import ImpersonateTarget
            opts["impersonate"] = ImpersonateTarget()
        browser = s.get("cookies_browser", "None")
        if browser and browser != "None":
            opts["cookiesfrombrowser"] = (browser.lower(),)

        # Facebook titles arrive as "9.9K views · 339 reactions | Real title"
        title_fix = {"key": "MetadataParser", "when": "pre_process", "actions": [
            (MetadataParserPP.Actions.REPLACE, "title",
             r"^(?:[\d.,]+[KMB]? (?:views|reactions|comments|shares)(?: · )?)+\s*[|｜]\s*", "")]}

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
        job.status, job.detail, job.percent = "running", "Fetching video info…", 0.0
        self._emit(job)
        logger = _Logger(job)
        try:
            yt_dlp = _ytdlp()
            from yt_dlp.utils import DownloadCancelled
            from . import extractors
        except Exception as e:
            job.status, job.detail = "error", f"Download engine failed to load: {e}"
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
                ie_key = extractors.match(job.url)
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
                        job.detail = "Scanning page for a video…"
                        self._emit(job)
                        info = ydl.extract_info(job.url, download=True, ie_key="PageScanner")
            _cache_drop(key)
            if info is None:
                raise yt_dlp.utils.DownloadError(logger.last_error or "Nothing was downloaded")
            if not job.title:
                job.title = info.get("title") or job.url
            if not job.filepath:
                downloads = info.get("requested_downloads") or []
                if downloads:
                    job.filepath = downloads[-1].get("filepath", "")
            if info.get("_type") == "playlist":
                n = len([e for e in info.get("entries") or [] if e])
                job.detail = f"{n} item{'s' if n != 1 else ''} saved to {job.out_dir}"
                job.size_text = f"{n} files"
            else:
                size = os.path.getsize(job.filepath) if job.filepath and os.path.isfile(job.filepath) else 0
                job.size_text = fmt_bytes(size) if size else job.size_text
                job.detail = os.path.basename(job.filepath) if job.filepath else "Saved"
            job.status, job.percent = "done", 100.0
        except DownloadCancelled:
            job.status, job.detail = "cancelled", "Cancelled"
        except Exception as e:
            _cache_drop(key)
            msg = str(logger.last_error or e)
            if (job.mode == "video" and not job.reencode and not job.cancel_event.is_set()
                    and ("Conversion failed" in msg or "Postprocessing" in msg)):
                job.reencode = True
                job.detail = "Converting to MP4 (this one needs re-encoding)…"
                self._emit(job)
                return self._run(job)
            if job.cancel_event.is_set():
                job.status, job.detail = "cancelled", "Cancelled"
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


def _is_h264(f) -> bool:
    return (f.get("vcodec") or "").startswith(("avc", "h264"))


def video_options(info: dict, prefer_h264: bool) -> list[dict]:
    """One entry per real resolution of this video, best first, with the size it will download at."""
    formats = info.get("formats") or []
    duration = info.get("duration")
    videos = [f for f in formats if f.get("vcodec") not in (None, "none") and _res(f)
              and "watermark" not in (f.get("format_note") or "").lower()]
    if not videos:
        videos = [f for f in formats if f.get("vcodec") not in (None, "none") and _res(f)]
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
        has_audio = pick.get("acodec") not in (None, "none")
        size = _size(pick, duration) + (0 if has_audio else _size(audio, duration))
        label = f"{res}p" + (str(fps) if fps > 30 else "")
        if (pick.get("dynamic_range") or "SDR") != "SDR":
            label += " HDR"
        options.append({"res": res, "fps": fps, "label": label, "size": size})
    return options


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
        if find_ffmpeg():
            opts["ffmpeg_location"] = find_ffmpeg()
        with yt_dlp.YoutubeDL(opts) as ydl:
            extractors.register(ydl)
            ie_key = extractors.match(url)
            try:
                info = ydl.extract_info(url, download=False, ie_key=ie_key)
            except yt_dlp.utils.DownloadError as e:
                if ie_key or "Unsupported URL" not in str(e):
                    raise
                info = ydl.extract_info(url, download=False, ie_key="PageScanner")
            info = ydl.sanitize_info(info)
        if info.get("_type") != "playlist" and info.get("formats"):
            with _cache_lock:
                _cache[key] = (time.monotonic(), copy.deepcopy(info))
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
    return {
        "title": info.get("title") or url,
        "uploader": info.get("uploader") or info.get("channel") or info.get("extractor_key", ""),
        "duration": info.get("duration"),
        "thumbnail": thumb,
        "heights": [v["res"] for v in videos],
        "video_options": videos,
        "audio_options": audios,
        "audio_source_kbps": source_kbps,
        "is_playlist": info.get("_type") == "playlist",
        "count": len(list(entries)) if entries is not None else None,
        "site": info.get("extractor_key", ""),
        "domain": info.get("webpage_url_domain") or "",
    }
