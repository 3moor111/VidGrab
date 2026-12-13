"""The departures board, kept between runs in %APPDATA%\\VidGrab\\history.json.

Finished downloads come back as history (Play / Show in folder while the file is still there).
Downloads that were still going when the app closed come back paused: Resume hands the same
link to the engine, and yt-dlp continues the partial file it left in engine.work_dir.
"""
import json
import logging
import os
import threading

from . import engine
from .config import app_data_dir
from .i18n import tr

log = logging.getLogger(__name__)

LIMIT = 200          # finished downloads kept on the board; unfinished ones are always kept
ARCHIVE_LIMIT = 3000  # finished downloads kept for the library after leaving the board
_PATH = os.path.join(app_data_dir(), "history.json")
_FIELDS = ("id", "url", "mode", "quality", "playlist", "out_dir", "title", "status", "percent",
           "detail", "filepath", "size_text", "filename", "done_at", "thumb")


def load() -> list[tuple[engine.Job, str]]:
    """(job, badge) for every saved board row, oldest first. Unfinished jobs come back as
    "paused". Downloads kept only for the library are load_all()'s."""
    return [(job, badge) for job, badge, on_board in load_all() if on_board]


def load_all() -> list[tuple[engine.Job, str, bool]]:
    """(job, badge, on_board) for everything saved, oldest first. on_board False: a finished
    download that was cleared off the board and is kept for the library."""
    try:
        with open(_PATH, encoding="utf-8") as f:
            saved = json.load(f)
    except (OSError, ValueError):
        return []
    rows = []
    for d in saved if isinstance(saved, list) else []:
        if not isinstance(d, dict):
            continue
        try:
            job = engine.Job(**{k: d[k] for k in _FIELDS if k in d})
        except TypeError:
            continue
        if not job.url:
            continue
        if not job.finished:
            job.status = "paused"
            job.detail = tr("Stopped at {p}% when VidGrab closed · Resume continues it", p=f"{job.percent:.0f}")
        on_board = d.get("board", True) is not False or not job.finished
        rows.append((job, d.get("badge") or ("MP3" if job.mode == "audio" else "MP4"), on_board))
    return rows


def snapshot(rows, archive=()) -> list[dict]:
    """rows: (job, badge) in board order (oldest first); archive: finished downloads cleared off
    the board, kept for the library (oldest first) -> what history.json holds.

    Cheap (attribute reads): taken on the window's thread, so the jobs are read while nothing
    else changes them; the slow part, the disk, is write()'s."""
    rows = list(rows)
    keep = {id(job) for job, _ in [r for r in rows if r[0].finished][-LIMIT:]}
    out = []
    # library-only entries first: the board's own come after, in board order
    for job, badge in list(archive)[-ARCHIVE_LIMIT:]:
        d = {k: getattr(job, k) for k in _FIELDS}
        d["badge"] = badge
        d["board"] = False
        out.append(d)
    for job, badge in rows:
        d = {k: getattr(job, k) for k in _FIELDS}
        d["badge"] = badge
        if job.finished and id(job) not in keep:
            d["board"] = False      # past the board's limit: the library still keeps it
        out.append(d)
    return out


def write(out: list[dict]) -> bool:
    """Write a snapshot whole, atomically (a crash never leaves half a file). False on failure,
    which is logged: the board stays as it is and the next save tries again."""
    tmp = _PATH + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        os.replace(tmp, _PATH)
        return True
    except OSError as e:
        log.warning("could not save the board to %s: %s", _PATH, e)
        return False


def save(rows) -> None:
    """rows: (job, badge) in board order (oldest first). Writes now, on the calling thread."""
    write(snapshot(rows))


class Writer:
    """Writes snapshots on a thread of its own, newest first, one at a time.

    Rewriting up to 200 rows on the window's thread took tens of milliseconds on a slow or
    busy disk (an antivirus scan, a cloud-synced profile) every time a row started or finished:
    the board stuttered exactly when it changed. Only the newest waiting snapshot is written;
    older ones are out of date before they reach the disk."""

    def __init__(self, write_fn=None):
        self._write = write_fn or write
        self._cond = threading.Condition()
        self._pending = None
        self._busy = False
        self._thread = None

    def submit(self, out: list[dict]) -> None:
        with self._cond:
            self._pending = out
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, daemon=True, name="history-writer")
                self._thread.start()
            self._cond.notify()

    def _run(self):
        while True:
            with self._cond:
                while self._pending is None:
                    self._cond.wait()
                out, self._pending = self._pending, None
                self._busy = True
            try:
                self._write(out)
            except Exception:
                log.exception("saving the board failed")
            finally:
                with self._cond:
                    self._busy = False
                    self._cond.notify_all()

    def flush(self, timeout: float = 5.0) -> bool:
        """Wait until every submitted snapshot is on disk (quitting). False on timeout."""
        with self._cond:
            return self._cond.wait_for(lambda: self._pending is None and not self._busy, timeout)
