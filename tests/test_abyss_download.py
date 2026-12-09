"""The Abyss downloader end to end, against a local server that behaves like theirs.

The site splits a file into parts, answers byte ranges, and encrypts each file's first 64 KiB.
This test serves exactly that (two parts, real Range handling, an encrypted MP4 head) and runs
the app's own downloader over it, so the pieces that were fixed — the range check, the write
cap, and the "is this really an MP4" check — are exercised, not just the parser.
"""
import http.server
import os
import pathlib
import sys
import threading

import pytest
import yt_dlp

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from vidgrab import abyss  # noqa: E402

SIZE = 1 << 20                  # 1 MiB file
PART = 512 << 10                # in two parts
KEY = "key123"
REFERER = "http://player.example/"


def _plain_file() -> bytes:
    """A file that starts like an MP4: 4 bytes of size, then "ftyp"."""
    body = bytearray(os.urandom(SIZE))
    body[0:4] = (24).to_bytes(4, "big")
    body[4:8] = b"ftyp"
    return bytes(body)


def _served_file(plain: bytes) -> bytes:
    """The same file as the site stores it: the first 64 KiB encrypted."""
    head = abyss._cipher(KEY).decrypt(plain[:abyss.HEAD])
    return head + plain[abyss.HEAD:]


PLAIN = _plain_file()          # one file for the whole module: both tests compare against it


class _Server:
    def __init__(self, body: bytes):
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_GET(self):
                # /f/key123 -> part 0, /f/key1231 -> part 1
                name = self.path.split("?")[0].rsplit("/", 1)[-1]
                if not name.startswith(KEY):
                    self.send_error(404)
                    return
                index = int(name[len(KEY):] or 0)
                start = index * PART
                data = outer.body[start:start + PART]
                rng = self.headers.get("Range") or ""
                if rng.startswith("bytes="):
                    a, _, b = rng[6:].partition("-")
                    lo = int(a)
                    hi = min(int(b) if b else len(data) - 1, len(data) - 1)
                    piece = data[lo:hi + 1]
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {lo}-{hi}/{len(data)}")
                else:
                    piece = data
                    self.send_response(200)
                self.send_header("Content-Length", str(len(piece)))
                self.end_headers()
                self.wfile.write(piece)

        self.body = body
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}/f/{KEY}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()


def _download(tmp_path, server):
    info = {
        "id": "t", "title": "t", "ext": "mp4", "protocol": "abyss",
        "url": server.base, "filesize": SIZE, "abyss_base": server.base,
        "abyss_part": PART, "abyss_referer": REFERER, "abyss_fallbacks": [],
    }
    ydl = yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "noprogress": True})
    fd = abyss._downloader_class()(ydl, {"quiet": True, "noprogress": True})
    target = tmp_path / "video.mp4"
    return fd.download(str(target), info), target


def test_a_two_part_encrypted_file_downloads_intact(tmp_path):
    server = _Server(_served_file(PLAIN))
    try:
        ok, target = _download(tmp_path, server)
    finally:
        server.close()
    assert ok is not False
    assert target.is_file()
    assert target.stat().st_size == SIZE
    assert target.read_bytes() == PLAIN, "the downloaded file isn't the original"
    assert target.read_bytes()[4:8] == b"ftyp"


def test_a_scrambled_file_is_refused_not_handed_over(tmp_path):
    """If the site stops encrypting the way the app assumes, the file must not be handed over."""
    broken = os.urandom(abyss.HEAD) + PLAIN[abyss.HEAD:]     # a head nobody can decrypt
    server = _Server(broken)
    try:
        with pytest.raises(Exception):
            _download(tmp_path, server)
    finally:
        server.close()
    assert not (tmp_path / "video.mp4").exists(), "a scrambled file was handed over as the video"
