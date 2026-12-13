"""The preview relay must not fetch an address it was not handed.

`/r/<key>?u=<url>` takes the address from the query string. If the key ever leaked (it is
printed in mpv's log), an unchecked `u` made the relay an open proxy carrying the user's cookies.
"""
import pathlib
import sys
import urllib.error
import urllib.parse
import urllib.request

import pytest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from vidgrab import streamrelay  # noqa: E402


def _key(relay_url: str) -> str:
    return relay_url.split("/r/")[1].split("?")[0]


def test_another_address_is_refused():
    relay = streamrelay.wrap("https://cdn.example/master.m3u8", {"Referer": "https://site/"})
    evil = relay.split("?u=")[0] + "?u=" + urllib.parse.quote(
        "http://169.254.169.254/latest/meta-data/", safe="")
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(evil, timeout=5)
    assert e.value.code == 403


def test_hosts_from_the_playlist_are_allowed():
    relay = streamrelay.wrap("https://cdn.example/master.m3u8", {})
    key = _key(relay)
    streamrelay._allow(key, "https://seg2.example/piece.ts")
    with streamrelay._lock:
        hosts = set(streamrelay._routes[key]["hosts"])
    assert hosts == {"cdn.example", "seg2.example"}


def test_routes_are_bounded():
    for _ in range(streamrelay._ROUTE_CAP + 20):
        streamrelay.wrap("https://cdn.example/x.m3u8", {})
    assert len(streamrelay._routes) <= streamrelay._ROUTE_CAP


def test_signed_pieces_get_the_playlists_signature():
    """Loom signs only the playlist's address; every piece needs the same parameters (yt-dlp's
    extra_param_to_segment_url). Without them each piece answered 403 and the preview failed."""
    sig = "Policy=abc&Signature=x%2By&Key-Pair-Id=K1"
    relay = streamrelay.wrap("https://luna.example/hls/v.m3u8?" + sig, {}, sig)
    key = _key(relay)
    text = "#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI=\"key.bin\"\nseg-0.ts\nhttps://luna.example/hls/seg-1.ts?n=1\n"
    out = streamrelay._rewrite_playlist(text, "https://luna.example/hls/v.m3u8?" + sig, key)
    pieces = [urllib.parse.unquote(ln.split("?u=")[1].split('"')[0])
              for ln in out.splitlines() if "?u=" in ln]
    assert len(pieces) == 3
    for p in pieces:
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(p).query))
        assert q["Policy"] == "abc" and q["Signature"] == "x+y" and q["Key-Pair-Id"] == "K1", p
    assert "n=1" in pieces[2]                      # the piece's own parameters are kept


def test_an_unsigned_stream_is_left_as_it_was():
    relay = streamrelay.wrap("https://cdn.example/v.m3u8", {})
    out = streamrelay._rewrite_playlist("#EXTM3U\nseg-0.ts\n", "https://cdn.example/v.m3u8", _key(relay))
    piece = urllib.parse.unquote(out.splitlines()[1].split("?u=")[1])
    assert piece == "https://cdn.example/seg-0.ts"


def test_the_relay_asks_as_the_same_browser_as_the_download():
    """LuluStream refused curl_cffi's own newer Chrome on every stream request while yt-dlp's
    pick (the probe's and the download's browser) got through: the relay uses yt-dlp's pick."""
    target = streamrelay.browser_target()
    assert isinstance(target, str) and target
    try:
        from yt_dlp.networking._curlcffi import CurlCFFIRH
    except ImportError:                  # no curl_cffi here: the fallback
        assert target == "chrome"
    else:
        assert target == next(iter(CurlCFFIRH._SUPPORTED_IMPERSONATE_TARGET_MAP.values()))


def test_the_language_header_reaches_the_file_host():
    url = streamrelay.wrap("https://cdn.example.com/hls/index.m3u8",
                           {"Referer": "https://host.example/e/x", "Accept-Language": "en-US,en;q=0.9",
                            "Accept": "text/html", "Sec-Fetch-Mode": "navigate"})
    key = url.split("/r/")[1].split("?")[0]
    sent = streamrelay._routes[key]["headers"]
    assert sent == {"Referer": "https://host.example/e/x", "Accept-Language": "en-US,en;q=0.9"}


def test_without_curl_cffi_the_relay_still_carries_signed_pieces(monkeypatch):
    """The phone's Python has no curl_cffi. Loom's preview there goes through the relay too (to
    add the playlist's signature to every piece), so the relay falls back to plain HTTPS."""
    import http.server
    import threading

    seen = []

    class Upstream(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            seen.append(self.path)
            q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
            if q.get("Signature") != "s1":
                self.send_error(403)
                return
            body = b"#EXTM3U\n#EXTINF:2,\nseg-0.ts\n" if self.path.startswith("/v.m3u8") else b"PIECE"
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.apple.mpegurl" if b"EXTM3U" in body else "video/mp2t")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setitem(sys.modules, "curl_cffi", None)          # import fails, as on the phone
    monkeypatch.setattr(streamrelay, "_idle", [])
    try:
        sig = "Policy=p&Signature=s1"
        base = f"http://127.0.0.1:{srv.server_address[1]}/v.m3u8?{sig}"
        relay = streamrelay.wrap(base, {"Referer": "https://www.loom.example/"}, sig)
        playlist = urllib.request.urlopen(relay, timeout=5).read().decode()
        piece_url = [ln for ln in playlist.splitlines() if ln.startswith("http://127.0.0.1")][0]
        assert urllib.request.urlopen(piece_url, timeout=5).read() == b"PIECE"
        assert any(p.startswith("/seg-0.ts?") and "Signature=s1" in p for p in seen)
    finally:
        srv.shutdown()
