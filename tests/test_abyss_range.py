"""A file server that ignores Range must be refused, not written over finished pieces.

Runs against a real local HTTP server, so it also covers the request/response handling that
made a resumed Abyss download end up with a same-size file of mixed content.
"""
import pathlib
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from vidgrab import abyss  # noqa: E402

BODY = bytes(range(256)) * 64          # 16 KiB


class _Server:
    """Serves BODY. `ranges=False` ignores the Range header and answers 200 with everything."""

    def __init__(self, ranges):
        body, honour = BODY, ranges

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_GET(self):
                rng = self.headers.get("Range") or ""
                if honour and rng.startswith("bytes="):
                    a, _, b = rng[6:].partition("-")
                    start, end = int(a), min(int(b), len(body) - 1)
                    piece = body[start:end + 1]
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(body)}")
                else:
                    piece = body
                    self.send_response(200)
                self.send_header("Content-Length", str(len(piece)))
                self.end_headers()
                self.wfile.write(piece)

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/f"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()


def test_a_server_that_honours_range_is_used():
    srv = _Server(ranges=True)
    try:
        with abyss._request(srv.url, 100, 200, "http://ref/") as r:
            assert r.status == 206
            assert r.read() == BODY[100:200]
    finally:
        srv.close()


def test_a_server_that_ignores_range_is_refused():
    srv = _Server(ranges=False)
    try:
        with pytest.raises(abyss.RangeIgnored):
            abyss._request(srv.url, 100, 200, "http://ref/")
    finally:
        srv.close()


def test_reading_from_zero_still_works_on_such_a_server():
    """start == 0 is the one offset where a 200 with the whole file is correct."""
    srv = _Server(ranges=False)
    try:
        with abyss._request(srv.url, 0, 100, "http://ref/") as r:
            assert r.read() == BODY
    finally:
        srv.close()
