"""The extension's door: pairing, tokens, origins, and what a URL has to be before it is probed.

These run the real server over a real socket on an ephemeral port, with a stand-in for the app's
probe and queue, so what is checked is the HTTP surface itself rather than a mock of it.
"""
import http.client
import json
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from vidgrab import bridge as bridge_mod  # noqa: E402

PROBE = {
    "title": "عنوان الفيديو", "uploader": "قناة", "duration": 754.0,
    "thumbnail": "https://example.com/t.jpg", "is_playlist": False,
    "video_options": [{"res": 1080, "fps": 30, "label": "1080p", "size": 52_000_000},
                      {"res": 720, "fps": 30, "label": "720p", "size": 26_000_000}],
    "audio_options": [{"kbps": 320, "size": 9_000_000}],
}


class FakeApp:
    """What the window gives the bridge: probe, queue, info."""

    def __init__(self, probe_error=None):
        self.probed = []
        self.queued = []
        self.probe_error = probe_error

    def probe(self, url):
        self.probed.append(url)
        if self.probe_error:
            raise RuntimeError(self.probe_error)
        return dict(PROBE)

    def queue(self, spec):
        self.queued.append(dict(spec))
        return "job123"

    def info(self):
        return {"app": "VidGrabTest", "version": "0.1.12-test", "test": True, "language": "ar"}


@pytest.fixture()
def running():
    app = FakeApp()
    b = bridge_mod.Bridge({}, app.probe, app.queue, app.info, ports=[0])
    port = b.start()
    assert port
    yield b, app, port
    b.stop()


def req(port, method, path, body=None, token=None, origin=None, ctype="application/json", raw=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {}
    if ctype:
        headers["Content-Type"] = ctype
    if token:
        headers["X-VidGrab-Token"] = token
    if origin:
        headers["Origin"] = origin
    payload = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    if payload is not None:
        headers["Content-Length"] = str(len(payload))
    conn.request(method, path, body=payload, headers=headers)
    resp = conn.getresponse()
    text = resp.read().decode("utf-8")
    conn.close()
    try:
        data = json.loads(text) if text else None
    except ValueError:
        data = None
    return resp.status, data, {k.lower(): v for k, v in resp.getheaders()}


def pair(port, b):
    status, data, _ = req(port, "POST", "/v1/pair", {"code": b.code, "label": "Chrome"})
    assert status == 200, data
    return data["token"]


# --- the door is shut -----------------------------------------------------------------------

def test_status_without_a_token_says_who_is_here_but_nothing_else(running):
    _, _, port = running
    status, data, _ = req(port, "GET", "/v1/status")
    assert status == 401
    assert data["error"] == "no_token" and data["bridge"] == 1 and data["app"] == "VidGrabTest"
    assert data["paired"] is False


def test_status_with_a_token(running):
    b, _, port = running
    token = pair(port, b)
    status, data, _ = req(port, "GET", "/v1/status", token=token)
    assert status == 200 and data["paired"] is True and data["test"] is True


def test_a_wrong_code_is_refused_and_then_locks_pairing(running):
    b, _, port = running
    wrong = "000000" if b.code != "000000" else "111111"
    for _ in range(bridge_mod.PAIR_TRIES):
        status, data, _ = req(port, "POST", "/v1/pair", {"code": wrong})
        assert status == 401 and data["error"] == "wrong_code"
    # even the right code is refused while the lock holds
    status, data, _ = req(port, "POST", "/v1/pair", {"code": b.code})
    assert status == 429 and data["error"] == "locked"


def test_a_page_in_the_browser_is_refused_even_with_a_valid_token(running):
    b, app, port = running
    token = pair(port, b)
    status, data, _ = req(port, "POST", "/v1/download",
                          {"url": "https://example.com/v", "mode": "video", "quality": "best"},
                          token=token, origin="https://evil.example")
    assert status == 403 and data["error"] == "forbidden_origin"
    assert app.queued == []


def test_an_extension_origin_gets_cors_and_its_preflight_is_answered(running):
    _, _, port = running
    status, _, headers = req(port, "OPTIONS", "/v1/probe", origin="chrome-extension://abcdefghijklmnop",
                             ctype=None)
    assert status == 204
    assert headers["access-control-allow-origin"] == "chrome-extension://abcdefghijklmnop"
    assert "x-vidgrab-token" in headers["access-control-allow-headers"].lower()
    # a web page's preflight is not answered at all
    status, _, headers = req(port, "OPTIONS", "/v1/probe", origin="https://evil.example", ctype=None)
    assert status == 403 and "access-control-allow-origin" not in headers


# --- what a URL has to be -------------------------------------------------------------------

@pytest.mark.parametrize("url", [
    "file:///etc/passwd", "ftp://example.com/x", "javascript:alert(1)", "",
    "http://127.0.0.1:8731/v1/status", "http://localhost/x", "http://192.168.1.5/x",
    "http://10.1.2.3/x", "http://169.254.169.254/latest/meta-data", "http://[::1]/x",
    "http://user:pass@example.com/x", "http://printer.local/x", "https://" + "a" * 2100 + ".com/x",
])
def test_a_url_that_is_not_a_public_web_address_is_refused(running, url):
    b, app, port = running
    token = pair(port, b)
    status, data, _ = req(port, "POST", "/v1/probe", {"url": url}, token=token)
    assert status == 400 and data["error"] == "bad_url"
    assert app.probed == []


def test_private_names_are_refused_by_the_check_itself():
    assert bridge_mod.host_is_public("localhost") is False
    assert bridge_mod.host_is_public("127.0.0.1") is False
    assert bridge_mod.host_is_public("10.0.0.7") is False
    assert bridge_mod.host_is_public("::1") is False
    assert bridge_mod.host_is_public("nas.local") is False
    assert bridge_mod.host_is_public("8.8.8.8") is True
    assert bridge_mod.host_is_public("2606:4700:4700::1111") is True


# --- probe ----------------------------------------------------------------------------------

def test_probe_returns_the_apps_qualities(running):
    b, app, port = running
    token = pair(port, b)
    status, data, _ = req(port, "POST", "/v1/probe", {"url": "https://example.com/watch?v=1"}, token=token)
    assert status == 200
    assert data["title"] == "عنوان الفيديو"
    assert [o["res"] for o in data["video_options"]] == [1080, 720]
    assert app.probed == ["https://example.com/watch?v=1"]


def test_probe_needs_a_token(running):
    _, app, port = running
    status, data, _ = req(port, "POST", "/v1/probe", {"url": "https://example.com/watch?v=1"})
    assert status == 401 and app.probed == []


def test_a_page_the_app_cannot_read_comes_back_as_probe_failed():
    app = FakeApp(probe_error="Unsupported URL: https://example.com/x")
    b = bridge_mod.Bridge({}, app.probe, app.queue, app.info, ports=[0])
    port = b.start()
    try:
        token = pair(port, b)
        status, data, _ = req(port, "POST", "/v1/probe", {"url": "https://example.com/x"}, token=token)
        assert status == 502 and data["error"] == "probe_failed"
        assert "Unsupported URL" in data["message"]
    finally:
        b.stop()


def test_only_one_probe_at_a_time(running):
    b, _, port = running
    token = pair(port, b)
    assert b._probe_lock.acquire(blocking=False)
    try:
        status, data, _ = req(port, "POST", "/v1/probe", {"url": "https://example.com/x"}, token=token)
        assert status == 429 and data["error"] == "busy"
    finally:
        b._probe_lock.release()


# --- download -------------------------------------------------------------------------------

def test_download_queues_through_the_app(running):
    b, app, port = running
    token = pair(port, b)
    status, data, _ = req(port, "POST", "/v1/download",
                          {"url": "https://example.com/watch?v=1", "mode": "video", "quality": "1080"},
                          token=token)
    assert status == 200 and data["job_id"] == "job123"
    assert app.queued == [{"url": "https://example.com/watch?v=1", "mode": "video", "quality": "1080"}]


def test_audio_always_gets_a_bitrate(running):
    b, app, port = running
    token = pair(port, b)
    status, _, _ = req(port, "POST", "/v1/download",
                       {"url": "https://example.com/watch?v=1", "mode": "audio", "quality": "best"},
                       token=token)
    assert status == 200 and app.queued[0]["quality"] == "320"


@pytest.mark.parametrize("body", [
    {"url": "https://example.com/x", "mode": "playlist", "quality": "best"},
    {"url": "https://example.com/x", "mode": "video", "quality": "1080; rm -rf /"},
    {"url": "https://example.com/x", "mode": "video", "quality": "9" * 40},
    {"mode": "video", "quality": "best"},
])
def test_a_download_request_that_is_not_exactly_right_is_refused(running, body):
    b, app, port = running
    token = pair(port, b)
    status, data, _ = req(port, "POST", "/v1/download", body, token=token)
    assert status == 400 and app.queued == []


def test_downloads_are_capped_per_minute(running):
    b, app, port = running
    token = pair(port, b)
    for _ in range(bridge_mod.DOWNLOADS_PER_MINUTE):
        status, _, _ = req(port, "POST", "/v1/download",
                           {"url": "https://example.com/x", "mode": "video", "quality": "best"}, token=token)
        assert status == 200
    status, data, _ = req(port, "POST", "/v1/download",
                          {"url": "https://example.com/x", "mode": "video", "quality": "best"}, token=token)
    assert status == 429 and data["error"] == "too_many"
    assert len(app.queued) == bridge_mod.DOWNLOADS_PER_MINUTE


# --- the surface itself ---------------------------------------------------------------------

def test_a_big_body_is_refused(running):
    b, _, port = running
    token = pair(port, b)
    status, data, _ = req(port, "POST", "/v1/probe",
                          raw=b"{" + b" " * (bridge_mod.MAX_BODY + 10) + b"}", token=token)
    assert status == 413 and data["error"] == "too_large"


def test_a_body_that_is_not_json_is_refused(running):
    b, _, port = running
    token = pair(port, b)
    status, _, _ = req(port, "POST", "/v1/probe", raw=b"url=https://example.com/x", token=token,
                       ctype="application/x-www-form-urlencoded")
    assert status == 415
    status, data, _ = req(port, "POST", "/v1/probe", raw=b"not json", token=token)
    assert status == 400 and data["error"] == "bad_json"


def test_only_the_four_endpoints_exist(running):
    b, _, port = running
    token = pair(port, b)
    for method, path in [("GET", "/"), ("GET", "/v1/tokens"), ("POST", "/v1/quit"),
                         ("POST", "/v1/settings"), ("GET", "/v1/download")]:
        status, _, _ = req(port, method, path, {} if method == "POST" else None, token=token)
        assert status == 404, (method, path)


# --- pairing over time ----------------------------------------------------------------------

def test_a_paired_browser_keeps_working_after_a_restart(running):
    b, app, port = running
    token = pair(port, b)
    b.stop()
    again = bridge_mod.Bridge(b.settings, app.probe, app.queue, app.info, ports=[0])
    port2 = again.start()
    try:
        status, data, _ = req(port2, "GET", "/v1/status", token=token)
        assert status == 200 and data["paired"] is True
    finally:
        again.stop()


def test_unpairing_and_a_new_code_shut_the_old_way_in(running):
    b, _, port = running
    token = pair(port, b)
    old_code = b.code
    b.new_code()
    assert b.code != old_code
    status, data, _ = req(port, "POST", "/v1/pair", {"code": old_code})
    assert status == 401
    b.unpair_all()
    status, data, _ = req(port, "GET", "/v1/status", token=token)
    assert status == 401


def test_the_code_is_six_digits():
    b = bridge_mod.Bridge({}, lambda u: {}, lambda s: "id", lambda: {}, ports=[0])
    assert len(b.code) == 6 and b.code.isdigit()
