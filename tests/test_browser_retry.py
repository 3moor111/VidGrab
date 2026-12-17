"""A video server that refuses plain downloads with "403 Forbidden" (LuluStream's, behind other
domains) is asked again as a browser, once, and the download finishes."""
import pathlib
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from vidgrab import engine  # noqa: E402

BODY = b""


class _Host(BaseHTTPRequestHandler):
    seen: list = []

    def log_message(self, *a):
        pass

    def _answer(self, body):
        browser = bool(self.headers.get("sec-ch-ua"))      # sent by a browser, not by a plain client
        self.seen.append(browser)
        if not browser:
            self.send_response(403)
            self.send_header("Content-Length", "9")
            self.end_headers()
            if body:
                self.wfile.write(b"Forbidden")
            return
        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Length", str(len(BODY)))
        self.end_headers()
        if body:
            self.wfile.write(BODY)

    def do_HEAD(self):
        self._answer(False)

    def do_GET(self):
        self._answer(True)


@pytest.fixture()
def host(tmp_path_factory):
    global BODY
    ff = engine.find_ffmpeg()
    if not ff:
        pytest.skip("needs ffmpeg")
    if not BODY:
        out = tmp_path_factory.mktemp("clip") / "c.mp4"
        subprocess.run([ff, "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=160x120:rate=10", "-f", "lavfi",
                        "-i", "sine", "-t", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
                        str(out)], check=True)
        BODY = out.read_bytes()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Host)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    _Host.seen = []
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_refused_plain_reads_the_message():
    assert engine.refused_plain("ERROR: unable to download video data: HTTP Error 403: Forbidden")
    assert not engine.refused_plain("HTTP Error 404: Not Found")


@pytest.mark.skipif(not engine._can_impersonate(), reason="needs curl_cffi")
def test_403_download_is_asked_again_as_a_browser(host, tmp_path):
    seen = []
    mgr = engine.DownloadManager({"concurrent": 1, "prefer_h264": False}, lambda j: seen.append((j.status, j.detail)))
    job = engine.Job(url=host + "/clip.mp4", mode="video", quality="best", playlist=False, out_dir=str(tmp_path))
    mgr.submit(job)
    t0 = time.time()
    while job.status not in ("done", "error", "cancelled") and time.time() - t0 < 60:
        time.sleep(0.2)
    assert job.browser
    assert job.status == "done", job.detail
    assert pathlib.Path(job.filepath).stat().st_size > 1000
    assert _Host.seen[0] is False and _Host.seen[-1] is True   # refused plain, then served the browser
    assert any("browser" in d for _, d in seen)


def test_known_failure_without_403_is_not_retried_as_browser(tmp_path):
    job = engine.Job(url="http://127.0.0.1:9/none.mp4", mode="video", quality="best", playlist=False, out_dir=str(tmp_path))
    mgr = engine.DownloadManager({"concurrent": 1}, lambda j: None)
    mgr.submit(job)
    t0 = time.time()
    while job.status not in ("done", "error", "cancelled") and time.time() - t0 < 90:
        time.sleep(0.2)
    assert job.status == "error" and not job.browser
