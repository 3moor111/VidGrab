"""Updates from GitHub Releases.

A release is tagged vX.Y.Z and carries VidGrab-X.Y.Z-win64.zip: the dist\\VidGrab folder.
Installing downloads and unpacks it, then a small script waits for VidGrab to close, copies the
new files over the install folder and starts the new version.
"""
from __future__ import annotations

import inspect
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
import hashlib
from dataclasses import dataclass

from . import APP_NAME, APP_VERSION, EXE_NAME, GITHUB_REPO, TEST_BUILD
from .i18n import tr

API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{GITHUB_REPO}/releases/latest"
_HEADERS = {"User-Agent": f"{APP_NAME}/{APP_VERSION}", "Accept": "application/vnd.github+json"}


@dataclass
class Release:
    version: str
    notes: str
    asset_url: str | None
    asset_size: int
    page: str
    sums_url: str | None = None     # the release's SHA256SUMS.txt, when it publishes one
    asset_name: str | None = None   # the zip's name on the release, as SHA256SUMS.txt lists it


def _parse(v: str) -> tuple:
    return tuple(int(n) for n in re.findall(r"\d+", v)[:3]) or (0,)


def is_newer(remote: str, local: str = APP_VERSION) -> bool:
    return _parse(remote) > _parse(local)


# --- download resilience -------------------------------------------------
# The update download used to be a single urlopen() with no retry: any Wi-Fi
# blip mid-download failed the whole update and threw the partial file away
# (the next "Try again" started from byte 0). The helpers below give it the
# same treatment the main engine already has (engine._backoff / .part files).

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Hand 30x back to the caller instead of following it: the chain is walked here, so
    every hop can be counted and required to be https."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_NO_REDIRECT = urllib.request.build_opener(_NoRedirect)

_MAX_DOWNLOAD_ATTEMPTS = 5
_MAX_LATEST_ATTEMPTS = 3
_CHUNK = 256 * 1024

# The update is ~115 MB. GitHub's file host gives each connection its own speed, and on many
# home connections one connection is the slow part, so a big update comes down in pieces over
# several connections at once (as single-file videos do, see parallel.py). Finished pieces are
# listed next to the .part file, so a dropped or quit download resumes where it stopped.
_PAR_MIN = 8 << 20              # smaller files: one connection
_PAR_CONNECTIONS = 4
_PAR_PIECE = 4 << 20
_PIECES_EXT = ".pieces"


def _backoff(n: int) -> float:
    """Seconds to wait before retry n (1, 2, 4, 8... up to 30).

    Deliberately duplicated from engine._backoff instead of importing it:
    updater must stay importable on its own (it runs before the engine's
    yt-dlp warm-up), and this one-liner is not worth coupling the two.
    """
    return min(2 ** max(0, n - 1), 30)


def _is_transient(exc: BaseException) -> bool:
    """True for failures worth retrying: network errors and 5xx/408/429.

    HTTPError is a URLError subclass, so check it first: 404/403 (bad asset
    URL, GitHub API rate limit) are permanent and must fail at once.
    """
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code >= 500 or exc.code in (408, 429)
    return isinstance(exc, (urllib.error.URLError, OSError, TimeoutError))


def _accepts_waiting(progress) -> bool:
    """True if a progress callback accepts a ``waiting`` keyword argument.

    Lets download() report a "waiting for connection" state to new callers
    without breaking old ones (see _emit in download()).
    """
    if progress is None:
        return False
    try:
        params = inspect.signature(progress).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(p.kind == inspect.Parameter.VAR_KEYWORD or p.name == "waiting"
               for p in params)


# --- update integrity ----------------------------------------------------
# An update is code that runs on the user's machine with their permissions. The
# download used to be trusted because it came from GitHub over HTTPS: the bytes
# were never checked against anything the release published, and a redirect
# chain had no limit (a hijacked or misconfigured host could bounce the request
# anywhere, including down to plain HTTP).
_MAX_REDIRECTS = 5


def _require_https(url: str) -> None:
    """Refuse anything that is not https. A release asset is fetched over the network and
    then executed: a single plain-HTTP hop in a redirect chain is enough to swap it."""
    scheme = urllib.parse.urlsplit(url or "").scheme.lower()
    if scheme != "https":
        raise ValueError(f"refusing a non-https update address: {scheme or 'none'}")


def parse_sha256sums(text: str, name: str) -> str | None:
    """The hex digest for ``name`` from a SHA256SUMS file ("<hex>  <name>" per line)."""
    for line in (text or "").splitlines():
        line = line.strip().lstrip("*")
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) >= 2 and parts[-1].lstrip("*").lstrip("./") == name:
            digest = parts[0].lower()
            if len(digest) == 64 and all(c in "0123456789abcdef" for c in digest):
                return digest
    return None


def file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_sha256(path: str, expected: str) -> None:
    """Raise unless ``path`` hashes to ``expected``. Nothing runs before this passes."""
    got = file_sha256(path)
    if got != (expected or "").lower():
        raise RuntimeError(f"the update package failed its SHA-256 check ({got[:12]}…)")


def _resolve_final_url(url: str, timeout: float = 10) -> str:
    """Follow redirects once (no Range) and return the final download URL.

    GitHub release assets redirect (github.com -> objects.githubusercontent.com).
    urllib's redirect handler rebuilds the request on a 30x and, while CPython
    currently copies most headers, that is not guaranteed across versions or
    handlers -- a Range header stripped on the redirect would silently turn a
    resume into a from-scratch download. A HEAD request follows the same
    redirect chain and ``geturl()`` is the final URL, which the download then
    GETs with Range set directly, so no redirect hop is left to lose it.
    Any failure here is non-fatal: the original URL is returned and the
    200-vs-206 handling in _fetch_once() copes (a lost Range just restarts).
    """
    for _hop in range(_MAX_REDIRECTS + 1):
        _require_https(url)
        req = urllib.request.Request(
            url, method="HEAD", headers={"User-Agent": _HEADERS["User-Agent"]})
        try:
            with _NO_REDIRECT.open(req, timeout=timeout) as r:
                return url
        except urllib.error.HTTPError as e:
            if e.code not in (301, 302, 303, 307, 308):
                return url          # HEAD unsupported or rejected: fall back to the original
            location = e.headers.get("Location") if e.headers else None
            if not location:
                return url
            url = urllib.parse.urljoin(url, location)
        except ValueError:
            raise                   # non-https: never fall back to it
        except Exception:  # noqa: BLE001 - network trouble: fall back
            return url
    raise ValueError("the update address redirected too many times")


def _part_size(part: str, total: int) -> int:
    """Bytes of a usable .part file, or 0 (deleting it if it is unusable).

    A part larger than the known total can only be stale -- from a different,
    smaller release with the same version string -- so it is discarded rather
    than resumed. With an unknown total (0) any size is kept; the server's
    206/416 answer then decides.
    """
    try:
        size = os.path.getsize(part)
    except OSError:
        return 0
    if total and size > total:
        try:
            os.remove(part)
        except OSError:
            pass
        return 0
    return size


def _parse_content_range(value: str | None) -> tuple[int, int]:
    """(start, total) from a ``Content-Range: bytes <start>-<end>/<total>``."""
    m = re.match(r"bytes (\d+)-\d+/(\d+)", value or "")
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def _fetch_once(url: str, part: str, done: int, total: int, emit) -> tuple[int, int]:
    """One download attempt: resume/restart, read to EOF, return (done, total).

    Raises URLError/OSError/HTTPError on failure; the .part file is left on
    disk with everything written so far, so the next attempt resumes from it.
    Raises ConnectionError if the response ends before ``total`` bytes when
    the total is known -- an incomplete file must never reach the extractor.
    """
    headers = {"User-Agent": _HEADERS["User-Agent"]}
    if done:
        headers["Range"] = f"bytes={done}-"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as r:
        status = getattr(r, "status", 200)
        if done and status == 200:
            # Server ignored Range (or a redirect stripped it): the only safe
            # move is to restart from byte 0, truncating the partial file.
            done = 0
            mode = "wb"
        elif done and status == 206:
            ranged = r.headers.get("Content-Range")
            start, ranged_total = _parse_content_range(ranged)
            if ranged_total:
                total = ranged_total
            elif r.headers.get("Content-Length"):
                total = done + int(r.headers["Content-Length"])
            if ranged and start != done:
                # Server resumed from somewhere else than where we asked;
                # a 0 start is a restart, anything else is not trustworthy.
                if start == 0:
                    done, mode = 0, "wb"
                else:
                    raise urllib.error.URLError(
                        f"server resumed at byte {start}, expected {done}")
            else:
                # No Content-Range to check: a 206 means the server honoured
                # our Range, so append.
                mode = "ab"
        else:
            mode = "wb"
            if r.headers.get("Content-Length"):
                total = int(r.headers["Content-Length"])
        with open(part, mode) as f:
            while chunk := r.read(_CHUNK):
                f.write(chunk)
                done += len(chunk)
                if total:
                    emit(done / total)
    if total and done < total:
        raise ConnectionError(f"download incomplete: {done} of {total} bytes")
    return done, total


class _NoRanges(Exception):
    """The file host did not prove it serves byte ranges: download over one connection."""


def _pieces(total: int) -> list[tuple[int, int]]:
    return [(o, min(o + _PAR_PIECE, total)) for o in range(0, total, _PAR_PIECE)]


def _load_finished(part: str, total: int) -> set[int]:
    """Pieces already on disk: from the .pieces list, or the prefix of an old one-connection .part."""
    state = part + _PIECES_EXT
    pieces = _pieces(total)
    if os.path.exists(state):
        try:
            with open(state, encoding="utf-8") as f:
                data = json.load(f)
            if data.get("total") == total and data.get("piece") == _PAR_PIECE and os.path.exists(part):
                return {i for i in data.get("done", []) if isinstance(i, int) and 0 <= i < len(pieces)}
        except (OSError, ValueError):
            pass
        return set()
    try:
        prefix = os.path.getsize(part)
    except OSError:
        return set()
    return {i for i, (_a, b) in enumerate(pieces) if b <= prefix}


def _save_finished(part: str, total: int, finished: set[int]) -> None:
    tmp = part + _PIECES_EXT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"total": total, "piece": _PAR_PIECE, "done": sorted(finished)}, f)
    os.replace(tmp, part + _PIECES_EXT)


def _ranged(url: str, start: int, end: int):
    """GET bytes [start, end) and check the host answered with exactly that range."""
    req = urllib.request.Request(url, headers={"User-Agent": _HEADERS["User-Agent"],
                                               "Range": f"bytes={start}-{end - 1}"})
    r = urllib.request.urlopen(req, timeout=30)
    first, size = _parse_content_range(r.headers.get("Content-Range"))
    if getattr(r, "status", 200) != 206 or first != start:
        r.close()
        raise _NoRanges(f"no range answer for bytes {start}-{end - 1}")
    return r, size


def _fetch_parallel(asset_url: str, url: str, part: str, total: int, emit) -> tuple[int, int]:
    """Download ``total`` bytes into ``part`` over several connections; return (total, total).

    Raises _NoRanges before touching the disk when the host doesn't serve ranges of a file
    this size. Any other failure leaves the finished pieces listed for the next attempt and
    re-raises the first error (URLError/OSError/HTTPError), which download() retries.
    """
    r, size = _ranged(url, 0, 1)
    r.close()
    if size != total:
        raise _NoRanges(f"the host reports {size} bytes, the release {total}")

    pieces = _pieces(total)
    finished = _load_finished(part, total)
    with open(part, "ab"):
        pass
    with open(part, "r+b") as f:
        f.truncate(total)
    _save_finished(part, total, finished)

    lock = threading.Lock()
    todo = [i for i in range(len(pieces)) if i not in finished]
    state = {"url": url, "live": 0, "error": None}
    stop = threading.Event()

    def fresh_url(old: str) -> str:
        # The file host's address is signed and runs out after a few minutes; a long
        # download asks GitHub for a new one when the old one is refused.
        with lock:
            if state["url"] == old:
                state["url"] = _resolve_final_url(asset_url)
            return state["url"]

    def fetch(i: int) -> None:
        start, end = pieces[i]
        url_now = state["url"]
        for renewed in (False, True):
            got = 0
            try:
                r, _size = _ranged(url_now, start, end)
                with r, open(part, "r+b") as f:
                    f.seek(start)
                    while not stop.is_set() and (chunk := r.read(min(_CHUNK, end - start - got))):
                        f.write(chunk)
                        got += len(chunk)
                        with lock:
                            state["live"] += len(chunk)
                        if got >= end - start:
                            break
                if got != end - start:
                    raise ConnectionError(f"piece {i} stopped at {got} of {end - start} bytes")
                with lock:
                    state["live"] -= got
                    finished.add(i)
                    _save_finished(part, total, finished)
                return
            except urllib.error.HTTPError as e:
                with lock:
                    state["live"] -= got
                if renewed or e.code not in (401, 403, 410):
                    raise
                url_now = fresh_url(url_now)
            except BaseException:
                with lock:
                    state["live"] -= got
                raise

    def worker() -> None:
        while not stop.is_set():
            with lock:
                if not todo:
                    return
                i = todo.pop(0)
            try:
                fetch(i)
            except BaseException as e:  # noqa: BLE001 - handed to the caller below
                with lock:
                    if state["error"] is None:
                        state["error"] = e
                stop.set()
                return

    def progress() -> float:
        with lock:
            have = sum(pieces[i][1] - pieces[i][0] for i in finished) + state["live"]
        return have / total

    threads = [threading.Thread(target=worker, daemon=True, name=f"update-piece-{n}")
               for n in range(min(_PAR_CONNECTIONS, len(todo)))]
    for t in threads:
        t.start()
    emit(progress())
    while any(t.is_alive() for t in threads):
        for t in threads:
            t.join(0.25)
        emit(progress())
    if state["error"] is not None:
        raise state["error"]
    if len(finished) != len(pieces):
        raise ConnectionError(f"download incomplete: {len(finished)} of {len(pieces)} pieces")
    try:
        os.remove(part + _PIECES_EXT)
    except OSError:
        pass
    return total, total


def latest(timeout: float = 10) -> Release:
    """The newest published release. Raises on network or API errors.

    Retries transient failures (network errors, 5xx, 408/429) up to 3 times
    with a short backoff; a 404/403 (e.g. GitHub API rate limit) fails at once.
    """
    last_exc: Exception | None = None
    for attempt in range(1, _MAX_LATEST_ATTEMPTS + 1):
        try:
            req = urllib.request.Request(API, headers=_HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.load(r)
            break
        except Exception as e:  # noqa: BLE001 - classified below, then re-raised
            if not _is_transient(e) or attempt == _MAX_LATEST_ATTEMPTS:
                raise
            last_exc = e
            time.sleep(_backoff(attempt))
    else:  # pragma: no cover - only reached if the loop never breaks/raises
        raise last_exc  # type: ignore[misc]
    asset = next((a for a in data.get("assets", []) if a["name"].lower().endswith("-win64.zip")), None)
    sums = next((a for a in data.get("assets", []) if a["name"].lower() in ("sha256sums.txt", "sha256sums")), None)
    return Release(
        version=data.get("tag_name", "").lstrip("vV"),
        notes=(data.get("body") or "").strip(),
        asset_url=asset["browser_download_url"] if asset else None,
        asset_size=asset["size"] if asset else 0,
        page=data.get("html_url") or RELEASES_PAGE,
        sums_url=sums["browser_download_url"] if sums else None,
        asset_name=asset["name"] if asset else None,
    )


def check() -> Release | None:
    """The latest release if it is newer than this copy, else None."""
    if TEST_BUILD:      # a test copy never replaces itself (or the install next to it)
        return None
    rel = latest()
    return rel if rel.version and is_newer(rel.version) else None


def install_dir() -> str | None:
    """The folder VidGrab.exe runs from, when it is a packaged build we can write to."""
    if not getattr(sys, "frozen", False):
        return None
    folder = os.path.dirname(sys.executable)
    try:
        probe = os.path.join(folder, ".vidgrab-write-test")
        with open(probe, "w"):
            pass
        os.remove(probe)
    except OSError:
        return None
    return folder


def can_self_update() -> bool:
    return install_dir() is not None


def _published_sha256(rel: Release, name: str, *also: str) -> str:
    """The digest the release publishes for this file. Refuses to continue without one.

    ``name`` is the asset's own name on the release (what SHA256SUMS.txt lists); ``also`` are
    other names tried after it. Until 0.2.2 this looked up the local temp name
    ("VidGrab-<version>.zip"), which no release ever listed, so every in-app update stopped here.
    """
    if not rel.sums_url:
        raise RuntimeError(tr("This release doesn't publish a SHA-256 checksum, so it can't be "
                              "installed. Ask for a release that includes SHA256SUMS.txt."))
    url = _resolve_final_url(rel.sums_url)
    req = urllib.request.Request(url, headers={"User-Agent": _HEADERS["User-Agent"]})
    with urllib.request.urlopen(req, timeout=20) as r:
        text = r.read(65536).decode("utf-8", "replace")
    digest = next((d for d in (parse_sha256sums(text, n) for n in (name, *also) if n) if d), None)
    if not digest:
        raise RuntimeError(tr("The release's checksum file has no entry for {name}", name=name))
    return digest


def download(rel: Release, progress=None) -> str:
    """Download and unpack the release; returns the folder holding the new VidGrab.exe.

    Resumable: bytes land in ``<name>-<version>.zip.part`` in %TEMP%\\VidGrab-update
    and the file is kept between attempts and between runs -- a failed download
    (or a quit mid-download) resumes from where it stopped on the next try
    instead of starting from byte 0. On success the .part is renamed to the
    .zip, unpacked, and the .zip deleted exactly as before; on final failure
    the .part is left on disk for the next attempt.

    Progress contract: ``progress(frac)`` is called exactly as before (frac
    0..1), plus ``progress(frac, waiting=True)`` while backing off between
    retries -- but only if the callback accepts a ``waiting`` keyword argument
    (checked once via inspect.signature); old one-argument callbacks keep
    receiving plain ``progress(frac)`` calls and simply hold the last
    percentage while waiting. The UI side should therefore define
    ``def progress(frac, waiting=False)`` and show "Waiting for
    connection..." when waiting is True.
    """
    work = os.path.join(tempfile.gettempdir(), f"{APP_NAME}-update")
    os.makedirs(work, exist_ok=True)
    zpath = os.path.join(work, f"{APP_NAME}-{rel.version}.zip")
    part = zpath + ".part"
    total = int(rel.asset_size or 0)
    done = _part_size(part, total)
    if os.path.exists(part + _PIECES_EXT):
        done = 0    # a .part from the several-connection download is full size from the start
    parallel = total >= _PAR_MIN

    supports_waiting = _accepts_waiting(progress)

    def emit(frac: float, waiting: bool = False) -> None:
        if not progress:
            return
        if supports_waiting:
            progress(frac, waiting=waiting)
        else:
            progress(frac)

    if total and done:
        # Resuming: show the already-downloaded share at once, before the
        # first new chunk arrives.
        emit(done / total)
    if not (total and done == total):
        # A previous run finished the bytes but died before unpacking:
        # skip the fetch and go straight to validation/extraction below.
        last_exc: Exception | None = None
        for attempt in range(1, _MAX_DOWNLOAD_ATTEMPTS + 1):
            try:
                # Re-resolved per attempt: the redirect target is a signed
                # URL that can expire during a long backoff.
                url = _resolve_final_url(rel.asset_url)
                if parallel:
                    try:
                        done, total = _fetch_parallel(rel.asset_url, url, part, total, emit)
                        break
                    except _NoRanges:
                        parallel = False
                        for leftover in (part, part + _PIECES_EXT):
                            try:
                                os.remove(leftover)
                            except OSError:
                                pass
                        done = 0
                done, total = _fetch_once(url, part, done, total, emit)
                break
            except urllib.error.HTTPError as e:
                if e.code == 416 and done:
                    # Our .part is past the end of the file on the server
                    # (e.g. the release was republished smaller): discard it
                    # and retry from 0, without a backoff sleep.
                    try:
                        os.remove(part)
                    except OSError:
                        pass
                    done = 0
                    continue
                if not _is_transient(e) or attempt == _MAX_DOWNLOAD_ATTEMPTS:
                    raise
                last_exc = e
            except Exception as e:  # noqa: BLE001 - URLError/OSError/etc.
                if not _is_transient(e) or attempt == _MAX_DOWNLOAD_ATTEMPTS:
                    raise
                last_exc = e
            emit(done / total if total else 0.0, waiting=True)
            time.sleep(_backoff(attempt))
        else:  # pragma: no cover - the last attempt re-raises above
            raise last_exc or ConnectionError("download failed")

    # _fetch_once already refuses to return short of total; this is the
    # last gate before extraction, so a short file is an incomplete
    # download to resume -- never a corrupt-zip error -- and the .part
    # stays on disk for the next attempt.
    if total and done != total:
        raise ConnectionError(f"download incomplete: {done} of {total} bytes")
    os.replace(part, zpath)
    # Nothing is unpacked, and nothing runs, until the bytes match what the release published.
    expected = _published_sha256(rel, rel.asset_name or os.path.basename(zpath), os.path.basename(zpath))
    verify_sha256(zpath, expected)
    out = os.path.join(work, rel.version)
    if os.path.isdir(out):
        subprocess.run(["cmd", "/c", "rmdir", "/s", "/q", out], creationflags=0x08000000)
    with zipfile.ZipFile(zpath) as z:
        z.extractall(out)
    os.remove(zpath)
    # the zip holds a VidGrab folder; accept a flat zip too
    for cand in (os.path.join(out, APP_NAME), out):
        if os.path.isfile(os.path.join(cand, f"{APP_NAME}.exe")):
            return cand
    raise RuntimeError(tr("The update package doesn't contain VidGrab.exe"))


def apply(new_dir: str) -> None:
    """Start the swap script. The caller must quit right after so the files can be replaced."""
    if TEST_BUILD:
        raise RuntimeError(tr("This is a test copy: it doesn't update itself"))
    dest = install_dir()
    if not dest:
        raise RuntimeError(tr("VidGrab can't update itself from this folder"))
    exe = os.path.join(dest, f"{EXE_NAME}.exe")
    script = os.path.join(tempfile.gettempdir(), f"{EXE_NAME}-update", "apply-update.cmd")
    log = os.path.join(tempfile.gettempdir(), f"{EXE_NAME}-update", "update.log")
    with open(script, "w", encoding="utf-8") as f:
        f.write(f"""@echo off
chcp 65001 >nul
rem wait for VidGrab (pid {os.getpid()}) to close
:wait
tasklist /fi "PID eq {os.getpid()}" 2>nul | find "{os.getpid()}" >nul && (ping -n 2 127.0.0.1 >nul & goto wait)
robocopy "{new_dir}\\_internal" "{dest}\\_internal" /MIR /R:5 /W:1 /NFL /NDL /NP > "{log}"
robocopy "{new_dir}" "{dest}" "{EXE_NAME}.exe" /R:5 /W:1 /NFL /NDL /NP >> "{log}"
start "" "{exe}"
rmdir /s /q "{os.path.dirname(new_dir) if os.path.basename(new_dir) == EXE_NAME else new_dir}"
(goto) 2>nul & del "%~f0"
""")
    # CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW: a hidden console the copy tools share
    subprocess.Popen(["cmd", "/c", script], creationflags=0x00000200 | 0x08000000,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     close_fds=True, cwd=tempfile.gettempdir())
