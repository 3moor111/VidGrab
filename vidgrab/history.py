"""The departures board, kept between runs in %APPDATA%\\VidGrab\\history.json.

Finished downloads come back as history (Play / Show in folder while the file is still there).
Downloads that were still going when the app closed come back paused: Resume hands the same
link to the engine, and yt-dlp continues the partial file it left in engine.work_dir.
"""
import json
import os

from . import engine
from .config import app_data_dir
from .i18n import tr

LIMIT = 200          # finished downloads kept; unfinished ones are always kept
_PATH = os.path.join(app_data_dir(), "history.json")
_FIELDS = ("id", "url", "mode", "quality", "playlist", "out_dir", "title", "status", "percent",
           "detail", "filepath", "size_text", "filename", "done_at", "thumb")


def load() -> list[tuple[engine.Job, str]]:
    """(job, badge) for every saved row, oldest first. Unfinished jobs come back as "paused"."""
    try:
        with open(_PATH, encoding="utf-8") as f:
            saved = json.load(f)
    except (OSError, ValueError):
        return []
    rows = []
    for d in saved if isinstance(saved, list) else []:
        try:
            job = engine.Job(**{k: d[k] for k in _FIELDS if k in d})
        except TypeError:
            continue
        if not job.url:
            continue
        if not job.finished:
            job.status = "paused"
            job.detail = tr("Stopped at {p}% when VidGrab closed · Resume continues it", p=f"{job.percent:.0f}")
        rows.append((job, d.get("badge") or ("MP3" if job.mode == "audio" else "MP4")))
    return rows


def save(rows) -> None:
    """rows: (job, badge) in board order (oldest first)."""
    rows = list(rows)
    keep = {id(job) for job, _ in [r for r in rows if r[0].finished][-LIMIT:]}
    out = []
    for job, badge in rows:
        if job.finished and id(job) not in keep:
            continue
        d = {k: getattr(job, k) for k in _FIELDS}
        d["badge"] = badge
        out.append(d)
    tmp = _PATH + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        os.replace(tmp, _PATH)
    except OSError:
        pass
