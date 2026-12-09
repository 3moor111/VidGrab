"""Subtitles as cues: the text, when it starts, when it ends.

Used by two things: the player's subtitle track picker (which needs a cue list to show and to
seek against) and the "download the subtitle with the video" feature (which needs to know
whether what arrived is a subtitle at all before writing it next to the file).

Both formats are the same shape - a timing line, then the text until a blank line - so one
parser handles SRT and WebVTT. Nothing here touches mpv, the network or the window: it takes
bytes and gives cues, which is what makes it testable without a display.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

TIME = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})")
ARROW = re.compile(r"\s*-{1,2}>\s*")
TAG = re.compile(r"<[^>]+>")


@dataclass
class Cue:
    start: float
    end: float
    text: str


def _seconds(text: str) -> float | None:
    m = TIME.search(text)
    if not m:
        return None
    h, mnt, sec, frac = m.groups()
    return (int(h or 0) * 3600 + int(mnt) * 60 + int(sec)
            + int(frac) / (10 ** len(frac)))


def looks_like_subtitles(data: bytes) -> bool:
    """Cheap check before saving: a WEBVTT header or an SRT index with an arrow."""
    head = data[:400].lstrip(b"\xef\xbb\xbf \r\n\t").lower()
    if head.startswith(b"webvtt"):
        return True
    return bool(ARROW.search(data[:2000].decode("utf-8", "replace"))) and b"-->" in data[:2000]


def decode(data: bytes) -> str:
    """Subtitles arrive in whatever the site had: UTF-8 (with or without a BOM), UTF-16 when it
    says so with a BOM, else cp1256 - the Arabic Windows codepage most Arabic subtitle files
    from the wild are still in - and latin-1 as the last resort that never fails."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return data.decode("utf-16")
        except UnicodeError:
            pass
    for enc in ("utf-8-sig", "cp1256"):
        try:
            text = data.decode(enc)
        except (UnicodeDecodeError, UnicodeError):
            continue
        if "\ufffd" not in text:
            return text
    return data.decode("latin-1")


def parse(data: bytes | str) -> list[Cue]:
    """Every cue, in order, with the tags and the markup removed. Never raises."""
    text = decode(data) if isinstance(data, bytes) else data
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    cues: list[Cue] = []
    block: list[str] = []

    def flush():
        if not block:
            return
        lines = [ln for ln in block if ln.strip()]
        block.clear()
        timing = next((i for i, ln in enumerate(lines) if ARROW.search(ln)), None)
        if timing is None:
            return
        parts = ARROW.split(lines[timing], 1)
        if len(parts) != 2:
            return
        start, end = _seconds(parts[0]), _seconds(parts[1])
        if start is None:
            return
        body = "\n".join(lines[timing + 1:]).strip()
        if not body:
            return
        cues.append(Cue(start, end if end is not None and end >= start else start + 2.0,
                        TAG.sub("", body).strip()))

    for line in text.split("\n"):
        if line.strip():
            block.append(line)
        else:
            flush()
    flush()
    return cues


SIDECAR_EXTS = (".srt", ".vtt", ".ass", ".ssa", ".sub")


def sidecars(video_path: str) -> list[str]:
    """Subtitle files sitting next to a video under the same name.

    `film.mp4` finds `film.srt`, `film.en.srt`, `film.ar.vtt` and so on. Sorted so the
    plain name comes first and languages follow alphabetically: the picker shows them in
    that order, which is the order people look for them in."""
    import os
    folder = os.path.dirname(os.path.abspath(video_path))
    stem = os.path.splitext(os.path.basename(video_path))[0]
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    out = []
    for name in names:
        base, ext = os.path.splitext(name)
        if ext.lower() not in SIDECAR_EXTS:
            continue
        if base == stem or base.startswith(stem + "."):
            out.append(os.path.join(folder, name))
    return sorted(out, key=lambda p: (os.path.basename(p) != stem + os.path.splitext(p)[1].lower(), p.lower()))


def label(path: str) -> str:
    """Short name for a subtitle file in the picker: `film.en.srt` reads `en`, `film.srt`
    reads `film.srt`. The video's own name is dropped because the picker is already
    showing that video."""
    import os
    name = os.path.basename(path)
    base, ext = os.path.splitext(name)
    stem = base.split(".")[0]
    rest = base[len(stem):].lstrip(".")
    return (rest or name) if rest else name


def find(cues: list[Cue], at: float) -> Cue | None:
    """The cue being spoken at `at`, if any."""
    for cue in cues:
        if cue.start <= at < cue.end:
            return cue
    return None


def to_vtt(cues: list[Cue]) -> str:
    """The cue list as WebVTT: what the player is handed when a subtitle came as SRT."""
    def stamp(t: float) -> str:
        h, rest = divmod(max(0.0, t), 3600)
        m, s = divmod(rest, 60)
        return f"{int(h):02d}:{int(m):02d}:{s:06.3f}"
    out = ["WEBVTT", ""]
    for cue in cues:
        out += [f"{stamp(cue.start)} --> {stamp(cue.end)}", cue.text, ""]
    return "\n".join(out)
