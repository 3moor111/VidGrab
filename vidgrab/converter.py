"""Local file conversion with ffmpeg (video -> MP3, etc.)."""
import os
import re
import subprocess
import time

from .engine import find_ffmpeg

_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

FORMATS = {
    "MP3 (audio)": ("mp3", ["-vn", "-c:a", "libmp3lame", "-b:a", "{bitrate}k"]),
    "M4A (audio)": ("m4a", ["-vn", "-c:a", "aac", "-b:a", "{bitrate}k"]),
    "WAV (audio)": ("wav", ["-vn", "-c:a", "pcm_s16le"]),
    "MP4 (H.264 video)": ("mp4", ["-c:v", "libx264", "-preset", "medium", "-crf", "20",
                                  "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"]),
}


def _duration(ff, src):
    proc = subprocess.run([ff, "-hide_banner", "-i", src], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", creationflags=_NO_WINDOW)
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", proc.stderr)
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else None


def _unique(path):
    base, ext = os.path.splitext(path)
    n = 1
    while os.path.exists(path):
        path = f"{base} ({n}){ext}"
        n += 1
    return path


def convert(src, fmt_label, bitrate, out_dir, on_progress, cancel_event):
    """Blocking. on_progress(percent). Returns the output path; raises on failure."""
    ff = find_ffmpeg()
    if not ff:
        raise RuntimeError("ffmpeg not found")
    ext, args = FORMATS[fmt_label]
    args = [a.format(bitrate=bitrate) for a in args]
    name = os.path.splitext(os.path.basename(src))[0]
    out = _unique(os.path.join(out_dir or os.path.dirname(src), f"{name}.{ext}"))
    duration = _duration(ff, src)

    cmd = [ff, "-hide_banner", "-nostdin", "-loglevel", "error", "-i", src, *args,
           "-progress", "pipe:1", "-nostats", "-y", out]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace", creationflags=_NO_WINDOW)
    errors = []
    # Throttle progress callbacks to ~5 Hz: ffmpeg emits a progress line per frame-ish
    # interval, and each callback makes the UI do a full row.refresh() + board resort
    # (ui.py _add_convert). Coalesce lines into one UI update per 0.2 s, as engine.py
    # does for download progress; the final 100% below is always emitted.
    last_emit = 0.0
    for line in proc.stdout:
        if cancel_event.is_set():
            proc.kill()
            break
        line = line.strip()
        if line.startswith("out_time_us=") and duration:
            try:
                pct = min(99.0, int(line.split("=")[1]) / 1e6 / duration * 100)
            except ValueError:
                continue
            now = time.monotonic()
            if now - last_emit >= 0.2:
                last_emit = now
                on_progress(pct)
        elif "=" not in line and line:
            errors.append(line)
    proc.wait()
    if cancel_event.is_set():
        if os.path.exists(out):
            os.remove(out)
        raise InterruptedError("Cancelled")
    if proc.returncode != 0:
        if os.path.exists(out):
            os.remove(out)
        raise RuntimeError(errors[-1] if errors else f"ffmpeg failed ({proc.returncode})")
    on_progress(100.0)
    return out
