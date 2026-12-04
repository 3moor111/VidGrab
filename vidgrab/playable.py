"""Videos that phones, tablets and most players can't decode, made playable.

Some uploads are H.264 in a professional flavour (High 4:4:4 / 4:2:2, or 10-bit): VLC copes,
but Android's decoders, the Photos app and most TVs refuse them. After a download, such a file
is re-encoded to ordinary 8-bit 4:2:0 H.264 (audio copied); the preview player gets the same
conversion live, through the stream relay.
"""
from __future__ import annotations

import os
import re
import subprocess
import threading

_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
_lock = threading.Lock()
_encoder: str | None = None

# what the "Video:" line of `ffmpeg -i` shows for streams ordinary decoders can't handle
_UNPLAYABLE = re.compile(r"\b(?:yuvj?4(?:44|22)p|yuv4(?:44|22)p\d+le|yuv420p1[02]le|gbrp\w*)\b"
                         r"|High 4:4:4|High 4:2:2|High 10")


def encoder(ff: str) -> str:
    """The best H.264 encoder this ffmpeg has, else MPEG-4 Part 2 (plays everywhere too)."""
    global _encoder
    with _lock:
        if _encoder is None:
            try:
                out = subprocess.run([ff, "-hide_banner", "-encoders"], capture_output=True, text=True,
                                     encoding="utf-8", errors="replace", timeout=20,
                                     creationflags=_NO_WINDOW).stdout
            except Exception:
                out = ""
            _encoder = next((e for e in ("libx264", "libopenh264") if re.search(rf"\s{e}\s", out)), "mpeg4")
        return _encoder


def encoder_args(ff: str, live: bool = False) -> list[str]:
    # 4:2:0 needs even sizes (405x720 uploads exist): round down, keeping the shape
    return ["-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", *_codec_args(ff, live)]


def _codec_args(ff: str, live: bool) -> list[str]:
    enc = encoder(ff)
    if enc == "libx264":
        return ["-c:v", "libx264", "-preset", "ultrafast" if live else "veryfast", "-crf", "21",
                "-pix_fmt", "yuv420p", "-profile:v", "high"]
    if enc == "libopenh264":
        return ["-c:v", "libopenh264", "-b:v", "2500k", "-pix_fmt", "yuv420p"]
    return ["-c:v", "mpeg4", "-q:v", "3", "-pix_fmt", "yuv420p"]


def video_line(ff: str, path: str) -> str:
    try:
        err = subprocess.run([ff, "-hide_banner", "-i", path], capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=60,
                             creationflags=_NO_WINDOW).stderr
    except Exception:
        return ""
    return next((ln for ln in err.splitlines() if "Video:" in ln), "")


def unplayable(ff: str, path: str) -> bool:
    return bool(_UNPLAYABLE.search(video_line(ff, path)))


def make_playable(ff: str, path: str, cancel_event=None) -> bool:
    """Re-encodes `path` in place when its video can't be decoded on ordinary devices.
    True when it did. Raises on an ffmpeg failure (the original file is kept)."""
    if not unplayable(ff, path):
        return False
    root, ext = os.path.splitext(path)
    tmp = f"{root}.playable{ext}"
    cmd = [ff, "-hide_banner", "-loglevel", "error", "-y", "-i", path,
           "-map", "0:v:0", "-map", "0:a?", "-map_metadata", "0",
           *encoder_args(ff), "-c:a", "copy", "-movflags", "+faststart", tmp]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                            encoding="utf-8", errors="replace", creationflags=_NO_WINDOW)
    while True:
        try:
            _, err = proc.communicate(timeout=1)
            break
        except subprocess.TimeoutExpired:
            if cancel_event is not None and cancel_event.is_set():
                proc.kill()
                proc.wait()
                _remove(tmp)
                raise InterruptedError("cancelled")
    if proc.returncode != 0 or not os.path.isfile(tmp):
        _remove(tmp)
        raise RuntimeError(f"Couldn't convert the video to a playable format: {(err or '').strip()[-300:]}")
    os.replace(tmp, path)
    return True


def live_command(ff: str, url: str, headers: dict, audio_url: str | None = None) -> list[str]:
    """ffmpeg reading `url` (and a separate audio stream, if any) and writing a playable
    MPEG-TS stream to stdout, for the preview."""
    h = dict(headers or {})
    ua = h.pop("User-Agent", None) or h.pop("user-agent", None)
    per_input = []
    if ua:
        per_input += ["-user_agent", ua]
    if h:
        per_input += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in h.items())]
    cmd = [ff, "-hide_banner", "-loglevel", "error", *per_input, "-i", url]
    if audio_url:
        cmd += [*per_input, "-i", audio_url, "-map", "0:v:0", "-map", "1:a:0"]
    else:
        cmd += ["-map", "0:v:0", "-map", "0:a:0?"]
    return cmd + [*encoder_args(ff, live=True), "-c:a", "aac", "-b:a", "128k", "-f", "mpegts", "pipe:1"]


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass
