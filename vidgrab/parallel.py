"""Single-file video links (one plain MP4/WebM URL) downloaded over several connections at once.

yt-dlp fetches such a file over one connection, start to end. Many hosts and CDNs cap the
speed of each connection (30-200 KB/s is common behind Cloudflare), not the total, so one
connection crawls while a browser or download manager is fast. Here the file is split into
byte ranges that come down in parallel, each written straight to its place in the file.

Only when the server proves it serves ranges (a "206 Partial Content" with the full size);
otherwise yt-dlp's own downloader runs as before. Finished pieces are remembered next to the
.part file, so a paused or dropped download resumes. A .part left by the old one-connection
downloader resumes too: everything before its end counts as done.
"""
from __future__ import annotations

import collections
import json
import os
import re
import threading
import time

CONNECTIONS = 8
MIN_SIZE = 3 << 20              # smaller files: one connection is fine
MIN_PIECE, MAX_PIECE = 1 << 20, 8 << 20
BLOCK = 64 * 1024
STATE_EXT = ".pieces"

_RANGE_RE = re.compile(r"bytes\s+(\d+)-(\d+)/(\d+)", re.I)


def plan(size: int, connections: int) -> int:
    """Piece size: about four pieces per connection, so a slow tail piece doesn't hold the end."""
    piece = size // (connections * 4)
    return max(MIN_PIECE, min(MAX_PIECE, piece)) // BLOCK * BLOCK


def pieces_of(size: int, piece: int):
    return [(o, min(o + piece, size)) for o in range(0, size, piece)]


def whole_file_chunks(info_dict: dict, chunk: int | None) -> dict:
    """The format with VidGrab's range size for a whole-file download (see engine: "vidgrab_
    chunk_size"). Only this downloader, the one for plain http(s) files, applies it; the pieces
    of HLS/DASH streams come through yt-dlp's fragment downloader and never see it. A format
    that is itself one byte range (a Range header) or names its own size is left alone."""
    if not chunk:
        return info_dict
    opts = info_dict.get("downloader_options") or {}
    headers = {k.lower() for k in (info_dict.get("http_headers") or {})}
    if opts.get("http_chunk_size") or "range" in headers:
        return info_dict
    return {**info_dict, "downloader_options": {**opts, "http_chunk_size": chunk}}


def _downloader_class():
    from yt_dlp.downloader.http import HttpFD
    from yt_dlp.networking import Request
    from yt_dlp.networking.exceptions import HTTPError, RequestError
    from yt_dlp.utils import DownloadCancelled, DownloadError
    from yt_dlp.utils.networking import HTTPHeaderDict

    class NoRanges(Exception):
        """The server stopped honouring byte ranges: go back to one connection."""

    class ParallelHttpFD(HttpFD):
        def real_download(self, filename, info_dict):
            info_dict = whole_file_chunks(info_dict, self.params.get("vidgrab_chunk_size"))
            conns = int(self.params.get("concurrent_fragment_downloads") or 1)
            headers = HTTPHeaderDict({"Accept-Encoding": "identity"}, info_dict.get("http_headers"))
            if (conns < 2 or filename == "-" or self.params.get("test") or self.params.get("ratelimit")
                    or info_dict.get("request_data") or info_dict.get("is_live") or "Range" in headers
                    or 0 < int(info_dict.get("filesize") or 0) < MIN_SIZE):
                return super().real_download(filename, info_dict)
            extensions = {}
            target = self._get_impersonate_target(info_dict)
            if target is not None:
                extensions["impersonate"] = target
            url = info_dict["url"]

            def open_range(start, end):
                return self.ydl.urlopen(Request(
                    url, headers={**headers, "Range": f"bytes={start}-{end - 1}"}, extensions=extensions))

            size = self._probe(open_range)
            if not size or size < MIN_SIZE:
                return super().real_download(filename, info_dict)
            try:
                return self._parallel(filename, info_dict, open_range, size, conns)
            except NoRanges as e:
                self.report_warning(f"{e}; downloading over one connection")
                tmp = self.temp_name(filename)
                for path in (tmp, tmp + STATE_EXT):
                    if os.path.isfile(path):
                        os.remove(path)
                return super().real_download(filename, info_dict)

        def _probe(self, open_range):
            """The file's full size when the server serves byte ranges, else None."""
            try:
                r = open_range(0, 1024)
            except (HTTPError, RequestError, OSError):
                return None      # one connection will report the real error
            try:
                m = _RANGE_RE.match(r.headers.get("Content-Range") or "")
                if r.status != 206 or not m or m.group(1) != "0":
                    return None
                return int(m.group(3))
            finally:
                r.close()

        def _parallel(self, filename, info_dict, open_range, size, conns):
            tmp = self.temp_name(filename)
            state_path = tmp + STATE_EXT
            piece = plan(size, conns)
            pieces = pieces_of(size, piece)
            done: set[int] = set()
            fresh = True
            if os.path.isfile(tmp):
                have = os.path.getsize(tmp)
                saved = None
                if os.path.isfile(state_path):
                    try:
                        with open(state_path) as f:
                            saved = json.load(f)
                    except (OSError, ValueError):
                        saved = None
                if saved is not None:
                    if saved.get("size") == size and have == size:
                        piece = int(saved.get("piece") or piece)
                        pieces = pieces_of(size, piece)
                        done = {i for i in saved.get("done") or [] if 0 <= i < len(pieces)}
                        fresh = False
                elif 0 < have < size:
                    # a .part from the one-connection downloader: its start is good
                    done = {i for i, (_, end) in enumerate(pieces) if end <= have}
                    fresh = False
            with open(tmp, "wb" if fresh else "r+b") as f:
                f.truncate(size)
            self.report_destination(filename)
            if done:
                self.to_screen(f"[download] Resuming: {len(done)} of {len(pieces)} pieces already here")

            lock = threading.Lock()
            todo = collections.deque(i for i in range(len(pieces)) if i not in done)
            received = [sum(pieces[i][1] - pieces[i][0] for i in done)]
            failure: list[BaseException] = []
            stop = threading.Event()
            limit = [min(conns, len(todo))]   # lowered when the host says "too many requests"
            retries = int(self.params.get("fragment_retries") or 10)

            def save_state():
                new = state_path + ".new"
                with open(new, "w") as f:
                    json.dump({"size": size, "piece": piece, "done": sorted(done)}, f)
                os.replace(new, state_path)

            def fetch(i, out):
                start, end = pieces[i]
                pos, attempt = start, 0
                while not stop.is_set():
                    try:
                        r = open_range(pos, end)
                        try:
                            m = _RANGE_RE.match(r.headers.get("Content-Range") or "")
                            if r.status != 206 or not m or int(m.group(1)) != pos:
                                raise NoRanges("The server stopped sending parts of the file")
                            if "text/html" in (r.headers.get("Content-Type") or "").lower():
                                raise OSError("the server sent a web page instead of video")
                            out.seek(pos)
                            while pos < end and not stop.is_set():
                                block = r.read(min(BLOCK, end - pos))
                                if not block:
                                    break
                                out.write(block)
                                pos += len(block)
                                with lock:
                                    received[0] += len(block)
                        finally:
                            r.close()
                        if pos >= end:
                            with lock:
                                done.add(i)
                                save_state()
                            return
                        if stop.is_set():
                            return
                        raise OSError("connection closed early")
                    except HTTPError as e:
                        if e.status in (429, 503):
                            with lock:      # too many connections for this host: use fewer
                                limit[0] = max(1, limit[0] - 1)
                        elif e.status not in (500, 502, 504, 520, 522, 524):
                            raise
                        err = e
                    except (RequestError, OSError) as e:
                        err = e
                    attempt += 1
                    if attempt > retries:
                        raise err
                    self.to_screen(f"[download] Piece {i + 1}: {err}. Retrying ({attempt}/{retries})")
                    stop.wait(min(2 ** (attempt - 1), 30))

            def worker(n):
                try:
                    with open(tmp, "r+b") as out:
                        while not stop.is_set() and n < limit[0]:
                            with lock:
                                if not todo:
                                    return
                                i = todo.popleft()
                            try:
                                fetch(i, out)
                            finally:
                                if i not in done and not stop.is_set():
                                    with lock:
                                        todo.appendleft(i)   # handed back if this worker retires
                except BaseException as e:   # noqa: BLE001 - reported on the main thread
                    failure.append(e)
                    stop.set()

            threads = [threading.Thread(target=worker, args=(n,), daemon=True) for n in range(limit[0])]
            for t in threads:
                t.start()
            began = time.monotonic()
            window = collections.deque([(began, received[0])])
            try:
                while any(t.is_alive() for t in threads):
                    time.sleep(0.25)
                    now, got = time.monotonic(), received[0]
                    window.append((now, got))
                    while now - window[0][0] > 4 and len(window) > 2:
                        window.popleft()
                    span = now - window[0][0]
                    speed = (got - window[0][1]) / span if span > 0.5 else None
                    self._hook_progress({
                        "status": "downloading", "downloaded_bytes": got, "total_bytes": size,
                        "tmpfilename": tmp, "filename": filename, "speed": speed,
                        "eta": (size - got) / speed if speed else None, "elapsed": now - began,
                    }, info_dict)    # raises DownloadCancelled when the user cancels or pauses
            except (DownloadCancelled, KeyboardInterrupt):
                stop.set()
                raise
            finally:
                stop.set()
                deadline = time.monotonic() + 3   # workers stop after their current read
                for t in threads:
                    t.join(max(0.0, deadline - time.monotonic()))
            if failure:
                e = failure[0]
                if isinstance(e, NoRanges):
                    raise e
                if isinstance(e, HTTPError):
                    raise DownloadError(f"HTTP Error {e.status}: {e.reason}")
                raise DownloadError(f"Download stopped: {e}")
            if len(done) != len(pieces):
                raise DownloadError("Download stopped before the end. Retry to resume it.")
            try:
                os.remove(state_path)
            except OSError:
                pass
            self.try_rename(tmp, filename)
            self._hook_progress({
                "status": "finished", "downloaded_bytes": size, "total_bytes": size,
                "filename": filename, "elapsed": time.monotonic() - began,
            }, info_dict)
            return True

    return ParallelHttpFD


_registered = False


def register_downloader():
    """Plain http(s) file downloads go through ParallelHttpFD. Pieces of HLS/DASH streams
    are not affected: those downloaders use their own HTTP class."""
    global _registered
    if _registered:
        return
    from yt_dlp.downloader import PROTOCOL_MAP
    cls = _downloader_class()
    PROTOCOL_MAP["http"] = PROTOCOL_MAP["https"] = cls
    _registered = True
