"""Audio lab: split a recording into parts, make it smaller, or take the sound out of a video.

Everything here is plain Python around ffmpeg and runs with no window, so it is tested with the
real ffmpeg. The window (audiolab_ui.py) only picks a file and calls these on a worker thread.

Formats. Nothing is limited to a list of extensions: any file ffmpeg can read is accepted, and the
output keeps the input's own format whenever ffmpeg can write it.

  * split     cuts the audio into equal parts. Stream copy first (instant, no quality loss, the
              parts are the same format as the file); if the container cannot be cut that way
              the part is re-encoded instead.
  * compress  re-encodes at a lower bitrate in the same format when that format is lossy and
              ffmpeg can write it (mp3, m4a/aac, ogg, opus, wma). A lossless file (wav, flac,
              aiff, alac, ...) or a format ffmpeg cannot write goes to AAC in an .m4a: there is
              no bitrate to lower in the original. A level never raises the bitrate of a file
              that is already below it: the output would be bigger and no better.
  * convert   any video or audio file to mp3, m4a, aac, ogg, opus, flac, wav, wma or aiff.
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import threading
import time
from collections import deque

log = logging.getLogger(__name__)

_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

# what a level means, in kbit/s
LEVELS = {
    "light": 192,       # hard to tell from the original
    "medium": 128,      # the usual "good" size
    "small": 96,        # speech and casual music
    "tiny": 64,         # speech only
}
LEVEL_NAMES = ("light", "medium", "small", "tiny")
PARTS = tuple(range(2, 11))          # equal parts: 2 to 10 (the phone app offers 2, 3, 4)
EVERY_MIN = (5, 10, 15, 20, 30, 45, 60)   # or a part every so many minutes
MAX_PARTS = 24                       # "every 5 minutes" of a three-hour file is not a split
CONVERT_KBPS = (128, 192, 256, 320)  # what a lossy convert can be written at

# output format -> (extension, encoder, extra args). Lossless ones take no bitrate.
FORMATS = {
    "mp3": ("mp3", "libmp3lame", []),
    "m4a": ("m4a", "aac", []),
    "aac": ("aac", "aac", ["-f", "adts"]),
    "ogg": ("ogg", "libvorbis", []),
    "opus": ("opus", "libopus", []),
    "flac": ("flac", "flac", []),
    "wav": ("wav", "pcm_s16le", []),
    "wma": ("wma", "wmav2", []),
    "aiff": ("aiff", "pcm_s16be", []),
}
LOSSLESS = {"flac", "wav", "aiff"}
CONVERT_NAMES = ("mp3", "m4a", "aac", "ogg", "opus", "flac", "wav", "wma", "aiff")

# an input extension -> the output format that keeps it (lossy ones only, for compress)
_SAME = {".mp3": "mp3", ".m4a": "m4a", ".mp4": "m4a", ".aac": "aac", ".ogg": "ogg", ".oga": "ogg",
         ".opus": "opus", ".wma": "wma"}

# Split copies the stream only for the lossy formats in _SAME, where a cut is exact (tested).
# Lossless containers keep the whole recording's length in the header, so a copied piece would
# claim it: those are re-encoded losslessly in the same format. Anything else (mka, ac3, amr, ...)
# gave pieces of the wrong length when copied, so it is re-encoded into an .m4a.
_LOSSLESS_SAME = {".flac": "flac", ".wav": "wav", ".aiff": "aiff", ".aif": "aiff"}

# extensions the file picker offers first; ffmpeg is not limited to them ("All files" is there too)
AUDIO_EXTS = (".mp3", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wav", ".flac", ".wma", ".aiff", ".aif",
              ".alac", ".ac3", ".amr", ".mka", ".ape", ".wv", ".caf", ".au", ".mp2", ".m4b", ".weba")
VIDEO_EXTS = (".mp4", ".mkv", ".webm", ".avi", ".mov", ".flv", ".wmv", ".m4v", ".mpg", ".mpeg", ".3gp",
              ".ts", ".mts", ".ogv", ".vob")


class Cancelled(Exception):
    pass


class AudioLabError(Exception):
    """A message that can be shown to the user (the window runs it through tr())."""


# --------------------------------------------------------------------------- reading a file
_DUR = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_BITRATE = re.compile(r"Audio:.*?(\d+)\s*kb/s")
_AUDIO = re.compile(r"Stream #\S+.*?Audio:\s*([A-Za-z0-9_]+)[^,\n]*(?:,\s*(\d+)\s*Hz)?(?:,\s*([^,\n]+))?")
_TOTAL_BITRATE = re.compile(r"Duration:.*?bitrate:\s*(\d+)\s*kb/s")


def _info_text(ff: str, path: str) -> str:
    proc = subprocess.run([ff, "-hide_banner", "-i", path], stdout=subprocess.DEVNULL,
                          stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                          creationflags=_NO_WINDOW, timeout=60)
    return proc.stderr or ""


def parse_info(text: str) -> dict:
    """duration (seconds or None), whether there is an audio stream, its bitrate (kbit/s or None)."""
    d = _DUR.search(text)
    dur = int(d.group(1)) * 3600 + int(d.group(2)) * 60 + float(d.group(3)) if d else None
    b = _BITRATE.search(text)
    out = {"duration": dur, "has_audio": "Audio:" in text, "bitrate": int(b.group(1)) if b else None,
           "codec": None, "sample_rate": None, "channels": None, "has_video": "Video:" in text}
    a = _AUDIO.search(text)
    if a:
        out["codec"] = a.group(1)
        out["sample_rate"] = int(a.group(2)) if a.group(2) else None
        out["channels"] = (a.group(3) or "").strip() or None
    if out["bitrate"] is None:
        t = _TOTAL_BITRATE.search(text)
        if t and not out["has_video"]:
            out["bitrate"] = int(t.group(1))
    return out


def info(ff: str, path: str) -> dict:
    if not os.path.isfile(path):
        raise AudioLabError("That file is gone.")
    return parse_info(_info_text(ff, path))


# --------------------------------------------------------------------------- planning (pure)
def split_plan(duration: float, parts: int) -> list[tuple[float, float]]:
    """(start, length) of each equal part. The last one runs to the end, so rounding never
    leaves a sliver of the recording out."""
    parts = max(1, int(parts))
    if not duration or duration <= 0:
        raise AudioLabError("Couldn't read how long this file is.")
    step = duration / parts
    out = []
    for i in range(parts):
        start = round(step * i, 3)
        length = round(duration - start, 3) if i == parts - 1 else round(step, 3)
        out.append((start, length))
    return out


def split_plan_every(duration: float, seconds: float) -> list[tuple[float, float]]:
    """(start, length) of parts `seconds` long; the last one is what is left. A last piece
    shorter than a few seconds joins the one before it instead of becoming a file of its own."""
    if not duration or duration <= 0:
        raise AudioLabError("Couldn't read how long this file is.")
    if not seconds or seconds <= 0:
        raise AudioLabError("Pick a length.")
    out, start = [], 0.0
    while start < duration - 1e-6:
        length = min(seconds, duration - start)
        out.append((round(start, 3), round(length, 3)))
        start += seconds
    if len(out) > 1 and out[-1][1] < 5:
        s0, l0 = out[-2]
        out[-2:] = [(s0, round(duration - s0, 3))]
    return out


def plan_for(duration: float, parts: int | None = None, every: float | None = None) -> list[tuple[float, float]]:
    """The split the window shows and split() cuts: equal parts, or a part every `every` seconds."""
    if every:
        plan = split_plan_every(duration, every)
        if len(plan) > MAX_PARTS:
            raise AudioLabError("That makes too many parts. Pick a longer length.")
        return plan
    if parts not in PARTS:
        raise AudioLabError("Split into 2 to 10 parts.")
    return split_plan(duration, parts)


def estimate_size(duration: float | None, kbps: int | None) -> int | None:
    """Bytes a file of this length takes at this bitrate (for the size shown before a job)."""
    if not duration or not kbps:
        return None
    return int(duration * kbps * 1000 / 8)


def compress_target(src_ext: str, level: str, source_kbps: int | None) -> tuple[str, int]:
    """(output format, kbit/s): the format keeps the input's when it is lossy, else AAC; the
    bitrate is the level's, but never above what the file already has."""
    fmt = _SAME.get(src_ext.lower(), "m4a")
    kbps = LEVELS.get(level, LEVELS["medium"])
    if source_kbps:
        kbps = min(kbps, source_kbps)
    return fmt, max(24, kbps)


def unique_path(path: str) -> str:
    """`song.mp3` -> `song (2).mp3` when it already exists: the lab never overwrites a file."""
    if not os.path.exists(path):
        return path
    root, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(f"{root} ({n}){ext}"):
        n += 1
    return f"{root} ({n}){ext}"


_encoders = {}


def has_encoder(ff: str, name: str) -> bool:
    if ff not in _encoders:
        try:
            out = subprocess.run([ff, "-hide_banner", "-encoders"], capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", creationflags=_NO_WINDOW,
                                 timeout=30).stdout
        except Exception:
            out = ""
        _encoders[ff] = set(re.findall(r"^\s*[AVS][\w.]{5}\s+(\S+)", out, re.M))
    return name in _encoders[ff]


def available_formats(ff: str) -> list[str]:
    """The formats of FORMATS this ffmpeg can actually write, in display order."""
    return [f for f in CONVERT_NAMES if has_encoder(ff, FORMATS[f][1])]


# --------------------------------------------------------------------------- running ffmpeg
def _run(cmd: list[str], total: float | None, cancel: threading.Event | None, progress, out_path: str):
    """Run ffmpeg; progress(fraction 0..1) from its own -progress lines. Removes a half-written
    output on cancel or failure and raises."""
    full = cmd[:1] + ["-hide_banner", "-loglevel", "error", "-nostdin", "-progress", "pipe:1",
                      "-nostats"] + cmd[1:]
    proc = subprocess.Popen(full, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace", creationflags=_NO_WINDOW)
    tail = deque(maxlen=6)
    try:
        for line in proc.stdout:
            if cancel is not None and cancel.is_set():
                proc.kill()
                raise Cancelled()
            line = line.strip()
            if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                try:
                    secs = int(line.split("=", 1)[1]) / 1_000_000
                except ValueError:
                    continue
                if total and progress:
                    progress(max(0.0, min(1.0, secs / total)))
            elif line and "=" not in line:
                tail.append(line)
        proc.wait()
    except BaseException:
        try:
            proc.kill()
        except Exception:
            pass
        proc.wait()
        _remove(out_path)
        raise
    if proc.returncode != 0 or not os.path.isfile(out_path):
        _remove(out_path)
        raise AudioLabError(" ".join(tail)[-300:] or "ffmpeg could not process this file.")


def _remove(path: str, tries: int = 20, wait: float = 0.1):
    """Delete a half-written output. On Windows the file stays locked for a moment after ffmpeg
    is killed (WinError 32), so a single attempt left the partial file behind: retry for ~2 s."""
    for i in range(tries):
        try:
            os.remove(path)
            return
        except FileNotFoundError:
            return
        except OSError:
            if i + 1 < tries:
                time.sleep(wait)


def _codec_args(fmt: str, kbps: int | None) -> list[str]:
    ext, enc, extra = FORMATS[fmt]
    args = ["-c:a", enc]
    if fmt not in LOSSLESS and kbps:
        args += ["-b:a", f"{kbps}k"]
    return args + list(extra)


def _check_source(ff: str, src: str) -> dict:
    meta = info(ff, src)
    if not meta["has_audio"]:
        raise AudioLabError("This file has no sound to work on.")
    return meta


# --------------------------------------------------------------------------- the three jobs
def split(ff: str, src: str, parts: int | None = None, out_dir: str | None = None, cancel=None, progress=None,
          *, every: float | None = None, only=None) -> list[str]:
    """Cut `src` into `parts` equal pieces, or a piece every `every` seconds: name (part 1 of 3).ext
    ... `only` (1-based part numbers) cuts just those parts. Returns the new paths."""
    if not every and parts not in PARTS:
        raise AudioLabError("Split into 2 to 10 parts.")
    meta = _check_source(ff, src)
    plan = plan_for(meta["duration"], parts, every)
    total = len(plan)
    wanted = sorted({int(i) for i in only}) if only else list(range(1, total + 1))
    if not wanted or wanted[0] < 1 or wanted[-1] > total:
        raise AudioLabError("That part is not in this split.")
    out_dir = out_dir or os.path.dirname(os.path.abspath(src))
    stem, ext = os.path.splitext(os.path.basename(src))
    video_in = ext.lower() in VIDEO_EXTS
    out_ext = ".m4a" if video_in else ext
    made = []
    try:
        for n, i in enumerate(wanted):
            start, length = plan[i - 1]
            dest = unique_path(os.path.join(out_dir, f"{stem} (part {i} of {total}){out_ext}"))

            def piece(p, n=n):
                if progress:
                    progress((n + p) / len(wanted))
            cmd = [ff, "-y", "-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", src, "-vn", "-map", "0:a:0",
                   "-map_metadata", "0"]
            ok = False
            if not video_in and out_ext.lower() in _SAME:      # formats whose copied cuts are exact
                try:
                    _run(cmd + ["-c:a", "copy", dest], length, cancel, piece, dest)
                    ok = True
                except AudioLabError:
                    ok = False        # this container cannot be cut by copying: encode it instead
            if not ok:
                fmt = "m4a" if video_in else {**_SAME, **_LOSSLESS_SAME}.get(out_ext.lower())
                if fmt is None or not has_encoder(ff, FORMATS[fmt][1]):
                    fmt = "m4a"
                    dest = unique_path(os.path.join(out_dir, f"{stem} (part {i} of {total}).m4a"))
                kb = None if fmt in LOSSLESS else max(128, meta["bitrate"] or 192)
                _run(cmd + _codec_args(fmt, kb) + [dest], length, cancel, piece, dest)
            made.append(dest)
    except BaseException:
        for p in made:                  # a cancelled or failed job leaves no loose pieces behind
            _remove(p)
        raise
    if progress:
        progress(1.0)
    return made


def compress(ff: str, src: str, level: str, out_dir: str | None = None, cancel=None, progress=None) -> dict:
    """Re-encode `src` at a level. Returns {"path", "before", "after", "kbps", "format"}."""
    if level not in LEVELS:
        raise AudioLabError("Pick a level.")
    meta = _check_source(ff, src)
    fmt, kbps = compress_target(os.path.splitext(src)[1], level, meta["bitrate"])
    if not has_encoder(ff, FORMATS[fmt][1]):
        fmt = "m4a"
    out_dir = out_dir or os.path.dirname(os.path.abspath(src))
    stem = os.path.splitext(os.path.basename(src))[0]
    dest = unique_path(os.path.join(out_dir, f"{stem} ({level}).{FORMATS[fmt][0]}"))
    cmd = [ff, "-y", "-i", src, "-vn", "-map", "0:a:0", "-map_metadata", "0", *_codec_args(fmt, kbps)]
    if level == "tiny":
        cmd += ["-ac", "1"]            # speech level: one channel is half the data at the same clarity
    _run(cmd + [dest], meta["duration"], cancel, progress, dest)
    if progress:
        progress(1.0)
    return {"path": dest, "before": os.path.getsize(src), "after": os.path.getsize(dest),
            "kbps": kbps, "format": fmt}


def convert(ff: str, src: str, fmt: str, out_dir: str | None = None, cancel=None, progress=None,
            *, kbps: int | None = None) -> str:
    """The sound of any video or audio file, written as `fmt` (lossy ones at `kbps`, 192 by default)."""
    if fmt not in FORMATS:
        raise AudioLabError("Pick a format.")
    if not has_encoder(ff, FORMATS[fmt][1]):
        raise AudioLabError("This copy of ffmpeg can't write that format.")
    meta = _check_source(ff, src)
    out_dir = out_dir or os.path.dirname(os.path.abspath(src))
    stem = os.path.splitext(os.path.basename(src))[0]
    dest = unique_path(os.path.join(out_dir, f"{stem}.{FORMATS[fmt][0]}"))
    kb = None if fmt in LOSSLESS else (kbps if kbps in CONVERT_KBPS else 192)
    cmd = [ff, "-y", "-i", src, "-vn", "-map", "0:a:0", "-map_metadata", "0", *_codec_args(fmt, kb)]
    _run(cmd + [dest], meta["duration"], cancel, progress, dest)
    if progress:
        progress(1.0)
    return dest


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} B" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} B"


def fmt_time(secs: float | None) -> str:
    """1:05, 12:30, 1:02:03."""
    if secs is None:
        return ""
    secs = int(round(secs))
    h, rest = divmod(secs, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


# --------------------------------------------------------------------------- the list of sessions
SESSIONS_FILE = "audiolab.json"
SESSIONS_LIMIT = 200


def load_sessions(path: str) -> list[dict]:
    """The window's list of past jobs, newest first. A missing or broken file is an empty list
    (and a broken one is logged): the list is a convenience, never a reason not to open."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as e:
        log.warning("the audio lab's list could not be read (%s): %s", path, e)
        return []
    items = data.get("sessions") if isinstance(data, dict) else None
    return [d for d in (items or []) if isinstance(d, dict) and d.get("id")][:SESSIONS_LIMIT]


def save_sessions(path: str, sessions: list[dict]) -> bool:
    """Write the list whole (to a temporary file, then swapped in), so a crash mid-write never
    leaves half a file. Jobs still running are saved as they were last seen."""
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "sessions": list(sessions)[:SESSIONS_LIMIT]}, f, ensure_ascii=False)
        os.replace(tmp, path)
        return True
    except OSError as e:
        log.warning("the audio lab's list could not be saved (%s): %s", path, e)
        return False
