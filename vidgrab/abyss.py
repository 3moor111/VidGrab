"""Abyss (abyss.to, also known as Hydrax) videos: read the player page, download, preview.

The player page (abysscdn.com/?v=SLUG, player.abyssplayer.com/SLUG…) carries the video list
encrypted: AES-CTR keyed with md5("user_id:slug:md5_id"). Each quality is a plain MP4 on a
video server, except that its first 64 KiB are AES-CTR encrypted too (keyed with md5 of the
file's name), so a browser can't play the bare link. Large files are split in parts: part 0
is <url>, part n is <url>n. The video servers only want the player's Referer.

Downloads fetch pieces over a few connections at once, decrypt the start, and resume where
they stopped. The preview plays through the local relay, which does the same per request.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import struct
import threading
import time
import urllib.error
import urllib.request

HEAD = 64 * 1024                 # the encrypted start of every file
CONNECTIONS = 6
PIECE = 4 * 1024 * 1024
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")


class AbyssError(Exception):
    pass


def _cipher(secret: str):
    """The player's AES-CTR: key = md5 hex of `secret` (32 bytes), counter starts at its first 16."""
    from Cryptodome.Cipher import AES
    from Cryptodome.Util import Counter
    key = hashlib.md5(secret.encode()).hexdigest().encode()
    return AES.new(key, AES.MODE_CTR, counter=Counter.new(128, initial_value=int.from_bytes(key[:16], "big")))


def page_data(webpage: str) -> dict:
    """The player page's data, with its "media" list decrypted."""
    m = re.search(r"""\bdatas\s*=\s*["']([A-Za-z0-9+/=]+)["']""", webpage)
    if not m:
        raise AbyssError("Video not found or removed (no player data on the page)")
    try:
        data = json.loads(base64.b64decode(m.group(1)).decode("latin-1"))
    except ValueError:
        raise AbyssError("Abyss changed its player; this video can't be read yet")
    media = data.get("media")
    if isinstance(media, str):
        try:
            plain = _cipher(f"{data['user_id']}:{data['slug']}:{data['md5_id']}").decrypt(media.encode("latin-1"))
            data["media"] = json.loads(plain.decode("utf-8"))
        except (KeyError, ValueError, UnicodeError):
            raise AbyssError("Abyss changed its player; this video can't be read yet")
    return data


def file_key(fmt: dict) -> str:
    return fmt["abyss_base"].rsplit("/", 1)[-1]


def parts(fmt: dict) -> list[tuple[str, int, int]]:
    """(url, start, end-exclusive) of every part of a format from the Abyss extractor."""
    size, part = int(fmt["filesize"]), int(fmt.get("abyss_part") or 0) or int(fmt["filesize"])
    return [(fmt["abyss_base"] + (str(i) if i else ""), o, min(o + part, size))
            for i, o in enumerate(range(0, size, part))]


def _request(url: str, start: int, end: int, referer: str, timeout=30, tries=3):
    """GET bytes start..end-1 of one part (offsets inside that part). The file servers drop a
    request now and then (a reset, a 5xx, a name that won't resolve for a moment): ask again."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": referer,
                                               "Range": f"bytes={start}-{end - 1}"})
    for attempt in range(tries):
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code < 500 and e.code != 429 or attempt == tries - 1:
                raise
        except OSError:
            if attempt == tries - 1:
                raise
        time.sleep(0.6 * (attempt + 1))


_plain: dict[str, bool] = {}       # file -> its start is NOT encrypted (some older uploads)


def head_encrypted(fmt: dict) -> bool:
    """Whether the file's first 64 KiB are encrypted. The player checks the same way: an MP4
    starts with an "ftyp" box, so readable "ftyp" at byte 4 means the file came unencrypted."""
    base = fmt["abyss_base"]
    if base not in _plain:
        with _request(base, 0, 16, fmt["abyss_referer"], timeout=20) as r:
            _plain[base] = r.read(16)[4:8] == b"ftyp"
    return not _plain[base]


class _Decryptor:
    """Decrypts bytes that pass through, when they fall inside the file's first 64 KiB."""

    def __init__(self, fmt: dict, offset: int):
        self.pos = offset
        self.c = None
        if offset < HEAD and head_encrypted(fmt):
            self.c = _cipher(file_key(fmt))
            if offset:
                self.c.decrypt(bytes(offset))          # move the counter (CTR): cheap, < 64 KiB

    def __call__(self, block: bytes) -> bytes:
        if self.c and self.pos < HEAD:
            n = min(len(block), HEAD - self.pos)
            block = self.c.decrypt(block[:n]) + block[n:]
        self.pos += len(block)
        return block


def read_range(fmt: dict, start: int, end: int):
    """Yields the plain bytes start..end (inclusive) of the whole file, across its parts."""
    referer = fmt["abyss_referer"]
    dec = _Decryptor(fmt, start)
    for url, p0, p1 in parts(fmt):
        if p1 <= start or p0 > end:
            continue
        a, b = max(start, p0), min(end + 1, p1)
        with _request(url, a - p0, b - p0, referer, timeout=25) as r:
            while True:
                block = r.read(64 * 1024)
                if not block:
                    break
                yield dec(block)


def mp4_duration(head: bytes) -> float | None:
    """Seconds, from the movie header (mvhd) in the first bytes of a fast-start MP4."""
    i = head.find(b"mvhd")
    if i < 4 or len(head) < i + 32:
        return None
    if head[i + 4] == 1:                                   # version 1: 64-bit times
        scale, length = struct.unpack(">IQ", head[i + 24:i + 36])
    else:
        scale, length = struct.unpack(">II", head[i + 16:i + 24])
    return round(length / scale, 3) if scale else None


# --------------------------------------------------------------------------- downloader
def _downloader_class():
    from yt_dlp.downloader.common import FileDownloader
    from yt_dlp.utils import DownloadCancelled, DownloadError

    class AbyssFD(FileDownloader):
        """Parallel, resumable download of one Abyss file, with its start decrypted."""

        def real_download(self, filename, info_dict):
            size = int(info_dict.get("filesize") or 0)
            if not size:
                raise DownloadError("Abyss didn't report the file size")
            referer = info_dict["abyss_referer"]
            tmp = self.temp_name(filename)
            state_path = tmp + ".abyss"
            # pieces never cross a part boundary: each is one request to one part
            pieces = []
            for url, p0, p1 in parts(info_dict):
                pieces += [(url, p0, o, min(o + PIECE, p1)) for o in range(p0, p1, PIECE)]
            done = set()
            if os.path.isfile(tmp) and os.path.isfile(state_path):
                try:
                    with open(state_path) as f:
                        saved = json.load(f)
                    if saved.get("size") == size and saved.get("piece") == PIECE:
                        done = set(saved.get("done") or [])
                except (OSError, ValueError):
                    pass
            if not done:
                with open(tmp, "wb") as f:
                    f.truncate(size)
            self.report_destination(filename)

            lock = threading.Lock()
            todo = [i for i in range(len(pieces)) if i not in done]
            received = [sum(pieces[i][3] - pieces[i][2] for i in done)]
            failure: list = []
            stop = threading.Event()

            def save_state():
                tmp_state = state_path + ".new"
                with open(tmp_state, "w") as f:
                    json.dump({"size": size, "piece": PIECE, "done": sorted(done)}, f)
                os.replace(tmp_state, state_path)

            def fetch(i):
                url, p0, start, end = pieces[i]
                for attempt in range(8):
                    if stop.is_set():
                        return
                    got = 0
                    try:
                        dec = _Decryptor(info_dict, start)
                        with _request(url, start - p0, end - p0, referer) as r, open(tmp, "r+b") as out:
                            out.seek(start)
                            while not stop.is_set():
                                block = r.read(64 * 1024)
                                if not block:
                                    break
                                out.write(dec(block))
                                got += len(block)
                                with lock:
                                    received[0] += len(block)
                        if got == end - start:
                            with lock:
                                done.add(i)
                                save_state()
                            return
                        if stop.is_set():
                            return
                        raise OSError("connection closed early")
                    except (OSError, urllib.error.URLError) as e:
                        with lock:
                            received[0] -= got
                        code = getattr(e, "code", None)
                        if attempt == 7 or code in (404, 410):
                            failure.append(f"Abyss download failed (HTTP {code})" if code
                                           else f"Abyss download failed: {getattr(e, 'reason', e)}")
                            stop.set()
                            return
                    time.sleep(min(2 ** attempt, 20))

            queue_lock = threading.Lock()

            def worker():
                while not stop.is_set():
                    with queue_lock:
                        if not todo:
                            return
                        i = todo.pop(0)
                    fetch(i)

            threads = [threading.Thread(target=worker, daemon=True)
                       for _ in range(min(CONNECTIONS, len(todo)))]
            for t in threads:
                t.start()
            began, base = time.monotonic(), received[0]
            try:
                while any(t.is_alive() for t in threads):
                    time.sleep(0.25)
                    now = received[0]
                    elapsed = time.monotonic() - began
                    speed = (now - base) / elapsed if elapsed > 0.5 else None
                    eta = (size - now) / speed if speed else None
                    self._hook_progress({
                        "status": "downloading", "downloaded_bytes": now, "total_bytes": size,
                        "tmpfilename": tmp, "filename": filename, "speed": speed, "eta": eta,
                        "elapsed": elapsed,
                    }, info_dict)    # raises DownloadCancelled when the user cancels
            except (DownloadCancelled, KeyboardInterrupt):
                stop.set()
                raise
            finally:
                stop.set()
                deadline = time.monotonic() + 3
                for t in threads:
                    t.join(max(0.0, deadline - time.monotonic()))
            if failure:
                raise DownloadError(failure[0])
            if len(done) != len(pieces):
                raise DownloadError("Abyss download stopped before the end. Retry to resume it.")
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

    return AbyssFD


_registered = False


def register_downloader():
    """Teach yt-dlp the "abyss" protocol (the extractor marks Abyss formats with it)."""
    global _registered
    if _registered:
        return
    from yt_dlp.downloader import PROTOCOL_MAP
    PROTOCOL_MAP["abyss"] = _downloader_class()
    _registered = True
