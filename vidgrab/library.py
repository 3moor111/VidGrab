"""The library: everything downloaded, in one place, read from the board itself.

There is no second store. The board rows are the truth (they are what history.json is written
from), so the library is a *view* of them: `Library.reload(rows)` takes the same (job, badge)
pairs the board holds, and every fact in a row - title, size, date, path, status - comes from
the job. The only things added to the job for this are `done_at` (when it finished) and `thumb`
(the picture the site offered), both saved in history.json like every other field.

Three things the view must not get wrong, and that are decided here rather than in the widgets:

  * a file that is gone. `status` is computed against the disk every time the library opens, so
    a row whose file was moved, renamed or deleted says so instead of looking fine.
  * delete. `deletable` refuses anything still downloading, `confirm_text` names exactly the
    file that will go, and `delete` removes the file and nothing else.
  * speed. `Pool` binds a fixed set of rows to whatever is visible; a filter change re-binds
    them and rebuilds nothing. The board's own lesson: laying the list out again on every
    change is what made it stutter.
"""
from __future__ import annotations

import hashlib
import os
import queue
import re
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass

from .config import app_data_dir

# what a row can be, in the order the filter offers them
RUNNING = "running"        # still downloading: never deletable, never "missing"
PAUSED = "paused"          # stopped when VidGrab closed
PRESENT = "present"        # finished, and the file is where we left it
MISSING = "missing"        # finished, but the file is not there any more
FAILED = "failed"          # the download did not finish

STATES = (PRESENT, MISSING, RUNNING, PAUSED, FAILED)
KINDS = ("all", "video", "audio")


def site_of(url: str) -> str:
    """The site's name for the row: 'www.youtube.com' -> 'youtube.com'."""
    try:
        host = urllib.parse.urlparse(url).netloc.lower()
    except Exception:
        host = ""
    if not host:
        host = url.split("//")[-1].split("/")[0].split("?")[0].lower()
    host = host.split("@")[-1].split(":")[0]
    return host[4:] if host.startswith("www.") else host


def when_text(stamp: str, path: str = "") -> str:
    """The date to show: what history saved, else the file's own time, else ''."""
    if isinstance(stamp, (int, float)) and stamp > 0:     # an epoch from an edited history.json
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(stamp))
    if stamp and isinstance(stamp, str):
        return stamp
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(path)))
    except OSError:
        return ""


@dataclass
class Item:
    id: str
    title: str
    url: str
    site: str
    mode: str
    badge: str
    size_text: str
    done_at: str
    status: str
    path: str
    detail: str
    thumb: str
    percent: float = 0.0

    @property
    def kind(self) -> str:
        return "audio" if self.mode == "audio" else "video"

    @property
    def present(self) -> bool:
        return self.status == PRESENT

    @property
    def sort_time(self) -> float:
        """Newest first: the saved stamp if we have one, else the file's time, else 0."""
        for text in (self.done_at, ""):
            if not text:
                continue
            for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
                try:
                    return time.mktime(time.strptime(text, fmt))
                except ValueError:
                    pass
        try:
            return os.path.getmtime(self.path)
        except OSError:
            return 0.0


def item_of(job, badge: str, exists=os.path.isfile) -> Item:
    """One board row as a library item, with its status decided against the disk."""
    finished = bool(getattr(job, "finished", False))
    path = getattr(job, "filepath", "") or ""
    if not finished:
        status = PAUSED if getattr(job, "status", "") == "paused" else RUNNING
    elif path and exists(path):
        status = PRESENT
    elif path:
        status = MISSING
    else:
        status = FAILED
    return Item(
        id=getattr(job, "id", "") or "",
        title=getattr(job, "title", "") or getattr(job, "url", "") or "",
        url=getattr(job, "url", "") or "",
        site=site_of(getattr(job, "url", "") or ""),
        mode=getattr(job, "mode", "video") or "video",
        badge=badge or ("MP3" if getattr(job, "mode", "") == "audio" else "MP4"),
        size_text=getattr(job, "size_text", "") or "",
        done_at=when_text(getattr(job, "done_at", "") or "", path) if finished else "",
        status=status,
        path=path,
        detail=getattr(job, "detail", "") or "",
        thumb=getattr(job, "thumb", "") or "",
        percent=float(getattr(job, "percent", 0.0) or 0.0),
    )


class Library:
    """Every item, plus the query that narrows them. Pure: no widgets, no disk beyond `exists`."""

    def __init__(self, exists=os.path.isfile):
        self._exists = exists
        self.items: list[Item] = []
        self.text = ""
        self.kind = "all"
        self.state = "all"
        self.sort = "newest"

    def reload(self, rows) -> list[Item]:
        """rows: the board's (job, badge) pairs, oldest first."""
        self.items = [item_of(job, badge, self._exists) for job, badge in rows]
        self.items.reverse()                       # newest first, the way the library reads
        return self.items

    def visible(self) -> list[Item]:
        text = self.text.strip().lower()
        out = []
        for it in self.items:
            if self.kind != "all" and it.kind != self.kind:
                continue
            if self.state != "all":
                if self.state == MISSING and it.status != MISSING:
                    continue
                if self.state != MISSING and it.status != self.state:
                    continue
            if text and text not in f"{it.title} {it.site} {it.url} {it.badge}".lower():
                continue
            out.append(it)
        if self.sort == "oldest":
            out.sort(key=lambda i: i.sort_time)
        elif self.sort == "largest":
            out.sort(key=lambda i: (i.size_bytes(), i.sort_time), reverse=True)
        elif self.sort == "name":
            out.sort(key=lambda i: i.title.lower())
        else:
            out.sort(key=lambda i: i.sort_time, reverse=True)
        return out

    def counts(self) -> dict:
        out = {state: 0 for state in STATES}
        for it in self.items:
            out[it.status] = out.get(it.status, 0) + 1
        return out

    def find(self, item_id: str):
        for it in self.items:
            if it.id == item_id:
                return it
        return None


# --------------------------------------------------------------------------- files on disk
VIDEO_EXTS = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".flv", ".ts", ".3gp", ".wmv"}
AUDIO_EXTS = {".mp3", ".m4a", ".aac", ".opus", ".ogg", ".wav", ".flac", ".wma"}


@dataclass
class FileJob:
    """A media file found in a download folder that no saved row describes (downloaded before
    the board kept its history, or by an older VidGrab). Shaped like the fields item_of reads
    from an engine.Job, so the library shows it like any other finished download."""
    id: str
    title: str
    filepath: str
    mode: str
    size_text: str
    url: str = ""
    status: str = "done"
    finished: bool = True
    done_at: str = ""
    detail: str = ""
    thumb: str = ""
    percent: float = 100.0


def _norm(path: str) -> str:
    return os.path.normcase(os.path.abspath(path)) if path else ""


def scan_folders(folders, known_paths=(), depth: int = 2, limit: int = 2000) -> list[tuple[FileJob, str]]:
    """(FileJob, badge) for every video or audio file in these folders (and their sub-folders,
    `depth` levels down: playlists get a folder of their own) that `known_paths` doesn't hold.
    Oldest first, like the board. Reads the disk: call it off the window's thread."""
    known = {_norm(p) for p in known_paths if p}
    seen, found = set(), []

    def walk(folder, level):
        if len(found) >= limit:
            return
        try:
            entries = list(os.scandir(folder))
        except OSError:
            return
        for e in entries:
            if len(found) >= limit:
                return
            try:
                if e.is_dir(follow_symlinks=False):
                    if level < depth and not e.name.startswith("."):
                        walk(e.path, level + 1)
                    continue
                ext = os.path.splitext(e.name)[1].lower()
                if ext not in VIDEO_EXTS and ext not in AUDIO_EXTS:
                    continue
                key = _norm(e.path)
                if key in known or key in seen:
                    continue
                seen.add(key)
                st = e.stat()
            except OSError:
                continue
            audio = ext in AUDIO_EXTS
            job = FileJob(id="file:" + hashlib.sha1(key.encode("utf-8", "replace")).hexdigest()[:16],
                          title=os.path.splitext(e.name)[0], filepath=e.path,
                          mode="audio" if audio else "video", size_text=_human(st.st_size),
                          done_at=time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime)))
            found.append((st.st_mtime, job, ext[1:].upper()))

    for folder in dict.fromkeys(f for f in folders if f and os.path.isdir(f)):
        walk(folder, 0)
    found.sort(key=lambda t: t[0])
    return [(job, badge) for _, job, badge in found]


def _parts(path: str) -> list[str]:
    """A path's folders and name, lower case, whichever slash it was written with."""
    return [p for p in re.split(r"[\\/]+", (path or "").lower()) if p]


def find_moved(missing, folder: str, known_paths=(), depth: int = 8, limit: int = 100000) -> dict:
    """Where files that are gone from where VidGrab saved them are now, under `folder`.

    missing: (key, old_path, size_bytes) for each file the library can't find (size 0 when
    unknown). The folder and its sub-folders (`depth` levels) are searched for a file with the
    same name. When more than one has it (the same song in two playlists), the one whose
    folders end the way the old path's did wins ("Playlist A/01.mp3" over "Playlist B/01.mp3"),
    then the one of the same size. A file another row already shows (`known_paths`) is never
    taken, and no file is given to two rows. Reads the disk: call it off the window's thread.
    Returns {key: new_path} for the ones found."""
    wanted = {}
    for key, old, size in missing:
        name = os.path.basename(old.replace("\\", "/")) if old else ""
        if name:
            wanted.setdefault(name.lower(), []).append((key, old, int(size or 0)))
    if not wanted or not folder or not os.path.isdir(folder):
        return {}
    known = {_norm(p) for p in known_paths if p}
    found: dict[str, list[str]] = {}
    count = 0

    def walk(where, level):
        nonlocal count
        try:
            entries = list(os.scandir(where))
        except OSError:
            return
        for e in entries:
            if count >= limit:
                return
            count += 1
            try:
                if e.is_dir(follow_symlinks=False):
                    if level < depth and not e.name.startswith("."):
                        walk(e.path, level + 1)
                elif e.name.lower() in wanted and _norm(e.path) not in known:
                    found.setdefault(e.name.lower(), []).append(e.path)
            except OSError:
                continue

    walk(folder, 0)
    out, used = {}, set()
    for name, rows in wanted.items():
        cands = found.get(name, [])
        for key, old, size in rows:
            best, best_score = None, None
            old_parts = _parts(old)[:-1]
            for path in cands:
                if path in used:
                    continue
                tail, new_parts = 0, _parts(path)[:-1]
                while (tail < len(old_parts) and tail < len(new_parts)
                       and old_parts[-1 - tail] == new_parts[-1 - tail]):
                    tail += 1
                try:
                    same = 1 if size and os.path.getsize(path) == size else 0
                except OSError:
                    same = 0
                score = (tail, same, -len(path))
                if best_score is None or score > best_score:
                    best, best_score = path, score
            if best:
                used.add(best)
                out[key] = best
    return out


def _human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} B" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def size_of_text(text: str) -> int:
    """'12.5 MB' -> bytes. 0 when the text says nothing usable."""
    text = (text or "").strip().replace(",", "")
    num, unit = "", ""
    for ch in text:
        if ch.isdigit() or ch == ".":
            num += ch
        elif ch.isalpha():
            unit += ch
    try:
        value = float(num)
    except ValueError:
        value = 0.0
    mult = {"B": 1, "KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3, "TB": 1024 ** 4}.get(unit.upper(), 0)
    return int(value * mult) if value and mult else 0


def size_bytes(item: Item) -> int:
    """The size the row shows, as a number: the saved text if it parses, else the file."""
    n = size_of_text(item.size_text)
    if n:
        return n
    try:
        return os.path.getsize(item.path)
    except OSError:
        return 0


Item.size_bytes = size_bytes          # a method on the dataclass, kept next to the parser


class Pool:
    """A fixed number of rows, re-bound to whatever is visible.

    `assign` says which slots changed and which are now empty; the view touches only those.
    Nothing is created after the first `ensure`, so scrolling or filtering costs the same with
    two hundred items as with five.
    """

    def __init__(self, size: int = 40):
        self.size = size
        self.slots: list = [None] * size
        self.created = 0            # widgets built so far (never more than `size`)
        self.bound = 0              # how many binds have happened, for the tests and the log

    def ensure(self, make) -> None:
        """make(index) builds one row widget. Called once per slot, ever."""
        for i in range(self.size):
            if self.slots[i] is None:
                self.slots[i] = make(i)
                self.created += 1

    def assign(self, items) -> tuple[list, list]:
        """(changed, freed): slots whose item changed, and slots that became empty."""
        changed, freed = [], []
        items = list(items)[:self.size]
        for i in range(self.size):
            new = items[i] if i < len(items) else None
            if new is not self.slots[i]:
                self.slots[i] = new
                if new is None:
                    freed.append(i)
                else:
                    changed.append((i, new))
                self.bound += 1
        return changed, freed

    def grow(self, extra: int) -> None:
        self.size += extra
        self.slots.extend([None] * extra)


def deletable(item: Item) -> bool:
    """Never a file that is still being written, and never a file we do not know about."""
    return item.status in (PRESENT, MISSING) and bool(item.path)


def confirm_text(item: Item, tr=lambda s, **k: s.format(**k) if k else s) -> str:
    """Exactly what the confirmation says will go: the title, the file, and its size."""
    if item.status == MISSING:
        return tr("“{title}” is already gone from the disk. Removing it only clears the row.",
                  title=item.title)
    size = item.size_text or ""
    line = tr("Delete “{title}” from your disk?", title=item.title)
    where = tr("File: {path}", path=item.path)
    if size:
        where += tr("  ·  {size}", size=size)
    return f"{line}\n\n{where}"


def delete(item: Item) -> tuple[bool, str]:
    """Remove the file. Returns (removed, reason); never raises, never deletes a running file."""
    if not deletable(item):
        return False, "busy" if item.status in (RUNNING, PAUSED) else "no path"
    if item.status == MISSING or not item.path:
        return True, "already gone"
    try:
        os.remove(item.path)
        return True, "deleted"
    except OSError as e:
        return False, str(e)


class Thumbs:
    """A local cache of the pictures the sites offered, so the library does not fetch them twice.

    One file per URL, named by its hash. A missing or failed fetch is not an error: the row
    draws its own placeholder and the next open tries again.
    """

    def __init__(self, folder: str | None = None, fetch=None):
        self.folder = folder or os.path.join(app_data_dir(), "thumbs")
        self._fetch = fetch or _fetch_jpeg

    def path_for(self, url: str) -> str:
        name = hashlib.sha1((url or "").encode("utf-8")).hexdigest()[:20] + ".jpg"
        return os.path.join(self.folder, name)

    def cached(self, url: str) -> str:
        """The file if it is already on disk, else ''."""
        if not url:
            return ""
        path = self.path_for(url)
        return path if os.path.isfile(path) and os.path.getsize(path) > 0 else ""

    def get(self, url: str) -> str:
        """The file, fetching it once if needed. '' when there is nothing to show."""
        hit = self.cached(url)
        if hit or not url:
            return hit
        try:
            os.makedirs(self.folder, exist_ok=True)
        except OSError:
            return ""
        path = self.path_for(url)
        try:
            if not self._fetch(url, path):
                return ""
        except Exception:
            return ""
        return path if os.path.isfile(path) and os.path.getsize(path) > 0 else ""

    def clear(self) -> None:
        try:
            for name in os.listdir(self.folder):
                if name.endswith(".jpg"):
                    os.remove(os.path.join(self.folder, name))
        except OSError:
            pass


def _fetch_jpeg(url: str, path: str) -> bool:
    """Download one picture and store it as a small jpeg. False if it did not work."""
    import io
    from PIL import Image
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 VidGrab"})
    data = urllib.request.urlopen(req, timeout=10).read()
    img = Image.open(io.BytesIO(data)).convert("RGB")
    img.thumbnail((320, 180))
    tmp = path + ".part"
    img.save(tmp, "JPEG", quality=82)
    os.replace(tmp, path)
    return True


class ThumbQueue:
    """One background worker for the pictures: the window never waits on a site."""

    def __init__(self, thumbs: Thumbs):
        self.thumbs = thumbs
        self._q: queue.Queue = queue.Queue()
        self._done: queue.Queue = queue.Queue()
        self._worker = None

    def ask(self, url: str) -> None:
        if url and self.thumbs.cached(url) == "":
            self._q.put(url)

    def poll(self) -> list[tuple[str, str]]:
        """(url, path) for every picture that finished since the last poll."""
        out = []
        while True:
            try:
                out.append(self._done.get_nowait())
            except queue.Empty:
                return out

    def start(self) -> None:
        if self._worker and self._worker.is_alive():
            return
        self._worker = threading.Thread(target=self._run, name="vidgrab-thumbs", daemon=True)
        self._worker.start()

    def _run(self) -> None:
        while True:
            url = self._q.get()
            try:
                path = self.thumbs.get(url)
            except Exception:
                path = ""
            self._done.put((url, path))
