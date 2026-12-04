"""MEGA (mega.nz) links: read file and folder links, download fast, play in the preview.

MEGA stores every file encrypted; the key travels in the link after "#" and never reaches
MEGA's servers. The website decrypts in the browser and buffers the whole file there, which
is why it is slow. Here the file comes down over several connections at once, each piece is
decrypted on the fly (AES-128-CTR can start at any 16-byte boundary) and written straight to
its place in the file. An unfinished download keeps its finished pieces, so a retry resumes.

MEGA's own limits still apply: without an account, each IP address gets a few GB per few
hours. When MEGA says the limit is reached, the error says so and how long it lasts.
"""
from __future__ import annotations

import base64
import json
import os
import random
import re
import struct
import threading
import time
import http.client
import socket
import urllib.parse
import urllib.error
import urllib.request

API = "https://g.api.mega.co.nz/cs"
CONNECTIONS = 16                 # parallel pieces: MEGA caps each connection (~40 KB/s seen), not the total
PIECE = 1024 * 1024             # a multiple of 16, so every piece starts on a cipher block

MEDIA_EXTS = {
    "mp4", "mkv", "webm", "mov", "avi", "m4v", "ts", "m2ts", "mts", "flv", "wmv", "mpg", "mpeg",
    "3gp", "ogv", "vob", "mp3", "m4a", "aac", "flac", "wav", "ogg", "opus", "wma", "alac", "aiff",
}
AUDIO_EXTS = {"mp3", "m4a", "aac", "flac", "wav", "ogg", "opus", "wma", "alac", "aiff"}

# https://mega.nz/file/H#K   https://mega.nz/#!H!K   https://mega.nz/embed/H#K
# https://mega.nz/folder/H#K[/file/N]   https://mega.nz/#F!H!K[!N]
URL_RE = (r"https?://(?:www\.)?mega(?:\.co)?\.nz/"
          r"(?:(?P<kind>file|folder|embed)/(?P<h1>[\w-]{8})#(?P<k1>[\w,-]+)(?:/(?:file|folder)/(?P<n1>[\w-]{8}))?"
          r"|#(?P<f>F?)!(?P<h2>[\w-]{8})!(?P<k2>[\w,-]+)(?:!(?P<n2>[\w-]{8}))?)")

_ERRORS = {
    -2: "MEGA says the link is malformed. Copy the whole link, including the part after #.",
    -9: "This MEGA file or folder doesn't exist (it was removed or the link is wrong).",
    -11: "MEGA refused access to this file.",
    -16: "MEGA has taken this file down.",
    -17: "MEGA's free download limit for your connection has been reached.",
    -18: "MEGA is temporarily unavailable. Try again in a minute.",
}


class MegaError(Exception):
    pass


def parse(url: str):
    """(handle, key_bytes, is_folder, node_in_folder) for a MEGA link, or None."""
    m = re.match(URL_RE, url.strip())
    if not m:
        return None
    if m.group("h1"):
        handle, key, node = m.group("h1", "k1", "n1")
        folder = m.group("kind") == "folder"
    else:
        handle, key, node = m.group("h2", "k2", "n2")
        folder = bool(m.group("f"))
    return handle, b64decode(key), folder, node


def b64decode(s: str) -> bytes:
    s = s.replace(",", "").replace("-", "+").replace("_", "/")
    return base64.b64decode(s + "=" * (-len(s) % 4))


def _a32(b: bytes):
    b += b"\0" * (-len(b) % 4)
    return struct.unpack(f">{len(b) // 4}I", b)


def file_key(raw: bytes):
    """A 32-byte MEGA file key -> (aes_key, ctr_nonce)."""
    if len(raw) < 32:
        raise MegaError("This MEGA link's key is incomplete. Copy the whole link, including the part after #.")
    a = _a32(raw[:32])
    key = struct.pack(">4I", a[0] ^ a[4], a[1] ^ a[5], a[2] ^ a[6], a[3] ^ a[7])
    return key, raw[16:24]


def cipher_at(key: bytes, nonce: bytes, offset: int):
    """An AES-CTR decryptor positioned at byte `offset` (a multiple of 16)."""
    from Cryptodome.Cipher import AES
    return AES.new(key, AES.MODE_CTR, nonce=nonce, initial_value=offset // 16)


def _attrs(blob: str, key: bytes) -> dict:
    from Cryptodome.Cipher import AES
    try:
        data = AES.new(key, AES.MODE_CBC, iv=b"\0" * 16).decrypt(b64decode(blob))
        data = data.rstrip(b"\0")
        if not data.startswith(b"MEGA"):
            return {}
        return json.loads(data[4:].decode("utf-8", "replace"))
    except Exception:
        return {}


def api(cmd: dict, folder: str | None = None, retries: int = 6):
    """One MEGA API command; MEGA answers "busy, try again" (-3) often under load."""
    url = f"{API}?id={random.randint(0, 2**31)}" + (f"&n={folder}" if folder else "")
    body = json.dumps([cmd]).encode()
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as r:
                res = json.loads(r.read())
        except (urllib.error.URLError, OSError, ValueError) as e:
            if attempt == retries - 1:
                raise MegaError(f"Couldn't reach MEGA: {e}") from e
            time.sleep(min(2 ** attempt, 10))
            continue
        if isinstance(res, int):
            res = [res]
        res = res[0] if isinstance(res, list) and res else res
        if isinstance(res, int) and res < 0:
            if res in (-3, -4, -6, -18) and attempt < retries - 1:   # busy / rate limited: wait
                time.sleep(min(2 ** attempt, 10))
                continue
            raise MegaError(_ERRORS.get(res, f"MEGA refused the request (error {res})."))
        return res
    raise MegaError("MEGA is busy. Try again in a minute.")


# --------------------------------------------------------------------------- files
def file_info(handle: str, raw_key: bytes, folder: str | None = None) -> dict:
    """{name, size, url} for one file; url is a fresh, temporary encrypted-download link."""
    cmd = {"a": "g", "g": 1, "ssl": 0}
    cmd["n" if folder else "p"] = handle
    res = api(cmd, folder)
    key, _ = file_key(raw_key)
    if not res.get("g"):
        if res.get("efq") or res.get("tl"):
            raise MegaError(_ERRORS[-17])
        raise MegaError("MEGA didn't give a download link for this file (it may have been taken down).")
    name = _attrs(res.get("at", ""), key).get("n") or handle
    return {"name": name, "size": int(res.get("s") or 0), "url": res["g"]}


def folder_files(handle: str, share_key: bytes) -> list[dict]:
    """Every file in a shared folder, subfolders included: {node, name, path, size, key}."""
    from Cryptodome.Cipher import AES
    res = api({"a": "f", "c": 1, "ca": 1, "r": 1}, folder=handle)
    ecb = AES.new(share_key[:16], AES.MODE_ECB)
    nodes, names = res.get("f") or [], {}
    files = []
    for n in nodes:
        k = n.get("k") or ""
        enc = k.split("/")[0].split(":", 1)[-1] if k else ""
        if not enc:
            continue
        try:
            raw = ecb.decrypt(b64decode(enc)[:32 if n.get("t") == 0 else 16])
        except ValueError:
            continue
        if n.get("t") == 0:   # file
            key, _ = file_key(raw)
            attrs = _attrs(n.get("a", ""), key)
            files.append({"node": n["h"], "parent": n.get("p"), "name": attrs.get("n") or n["h"],
                          "size": int(n.get("s") or 0), "key": raw})
        elif n.get("t") == 1:  # folder
            names[n["h"]] = (_attrs(n.get("a", ""), raw[:16]).get("n") or "", n.get("p"))
    for f in files:
        parts, p = [], f["parent"]
        while p in names and len(parts) < 30:
            name, parent = names[p]
            parts.append(name)
            p = parent
        f["path"] = "/".join(reversed(parts[:-1] if parts else parts))   # without the root folder
    files.sort(key=lambda f: (f["path"].lower(), _natural(f["name"])))
    return files


def _natural(s: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def ext_of(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def fresh_url(info: dict) -> str:
    """A new download link for an info dict made by the MEGA extractor (links expire)."""
    return file_info(info["mega_handle"], bytes.fromhex(info["mega_key"]), info.get("mega_folder"))["url"]


CONNECT_TIMEOUT = 6


def _connect_v4_first(address, timeout=None, source_address=None, *args, **kwargs):
    """socket.create_connection, but IPv4 addresses first and a short connect timeout: on
    networks without IPv6 (or with a flaky route to MEGA's servers) a hung connect would
    otherwise hold a download piece, or the preview, for the whole read timeout."""
    host, port = address
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    infos.sort(key=lambda i: i[0] != socket.AF_INET)
    err = None
    for fam, typ, proto, _, sa in infos:
        s = socket.socket(fam, typ, proto)
        s.settimeout(CONNECT_TIMEOUT)
        try:
            s.connect(sa)
            s.settimeout(timeout)
            return s
        except OSError as e:
            err = e
            s.close()
    raise err or OSError(f"no address for {host}")


def open_range(url: str, timeout: float = 30, tries: int = 4):
    """GET `url` (a MEGA storage link with its "/start-end" range) and return the response.
    Connection failures are retried at once, a few times: MEGA's servers drop some connects."""
    parts = urllib.parse.urlsplit(url)
    cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    path = parts.path + (f"?{parts.query}" if parts.query else "")
    for attempt in range(tries):
        conn = cls(parts.hostname, parts.port, timeout=timeout)
        conn._create_connection = _connect_v4_first
        try:
            conn.request("GET", path, headers={"User-Agent": "Mozilla/5.0"})
            r = conn.getresponse()
        except OSError:
            conn.close()
            if attempt == tries - 1:
                raise
            time.sleep(0.5)
            continue
        if r.status >= 400:
            headers = r.headers
            conn.close()
            raise urllib.error.HTTPError(url, r.status, r.reason, headers, None)
        return r


def quota_message(headers) -> str:
    left = 0
    try:
        left = int(headers.get("X-MEGA-Time-Left") or 0)
    except (TypeError, ValueError):
        pass
    wait = ""
    if left > 0:
        h, m = divmod((left + 59) // 60, 60)
        wait = f" It resets in about {h} h {m} min." if h else f" It resets in about {m} min."
    return (_ERRORS[-17] + wait + " Without a MEGA account, MEGA allows each connection a few GB "
            "every few hours. Press retry later: the download resumes where it stopped.")


# --------------------------------------------------------------------------- downloader
def _downloader_class():
    from yt_dlp.downloader.common import FileDownloader
    from yt_dlp.utils import DownloadCancelled, DownloadError

    class MegaFD(FileDownloader):
        """Parallel, resumable, decrypting download of one MEGA file."""

        def real_download(self, filename, info_dict):
            key, nonce = file_key(bytes.fromhex(info_dict["mega_key"]))
            url = fresh_url(info_dict)
            size = int(info_dict.get("filesize") or 0)
            if not size:
                raise DownloadError("MEGA didn't report the file size")
            tmp = self.temp_name(filename)
            state_path = tmp + ".mega"
            pieces = [(o, min(o + PIECE, size)) for o in range(0, size, PIECE)]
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
            received = [sum(pieces[i][1] - pieces[i][0] for i in done)]
            failure: list = []
            stop = threading.Event()
            link = [url]

            def save_state():
                tmp_state = state_path + ".new"
                with open(tmp_state, "w") as f:
                    json.dump({"size": size, "piece": PIECE, "done": sorted(done)}, f)
                os.replace(tmp_state, state_path)

            def fetch(i):
                start, end = pieces[i]
                for attempt in range(8):
                    if stop.is_set():
                        return
                    got = 0
                    try:
                        dec = cipher_at(key, nonce, start)
                        with open_range(f"{link[0]}/{start}-{end - 1}") as r, open(tmp, "r+b") as out:
                            out.seek(start)
                            while not stop.is_set():
                                block = r.read(64 * 1024)
                                if not block:
                                    break
                                out.write(dec.decrypt(block))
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
                    except urllib.error.HTTPError as e:
                        with lock:
                            received[0] -= got
                        if e.code == 509:
                            failure.append(quota_message(e.headers))
                            stop.set()
                            return
                        if e.code in (403, 404, 410) and attempt < 7:
                            try:                      # the link expired: ask for a new one
                                link[0] = fresh_url(info_dict)
                            except Exception:
                                pass
                        elif attempt == 7:
                            failure.append(f"MEGA download failed (HTTP {e.code})")
                            stop.set()
                            return
                    except (OSError, urllib.error.URLError) as e:
                        with lock:
                            received[0] -= got
                        if attempt == 7:
                            failure.append(f"MEGA download failed: {e}")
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
                       for _ in range(min(CONNECTIONS, len(todo)) or 0)]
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
                # workers notice `stop` after their current read; don't hold up a cancel for them
                deadline = time.monotonic() + 3
                for t in threads:
                    t.join(max(0.0, deadline - time.monotonic()))
            if failure:
                raise DownloadError(failure[0])
            if len(done) != len(pieces):
                raise DownloadError("MEGA download stopped before the end. Retry to resume it.")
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

    return MegaFD


_registered = False


def register_downloader():
    """Teach yt-dlp the "mega" protocol (the extractor marks MEGA files with it)."""
    global _registered
    if _registered:
        return
    from yt_dlp.downloader import PROTOCOL_MAP
    PROTOCOL_MAP["mega"] = _downloader_class()
    _registered = True
