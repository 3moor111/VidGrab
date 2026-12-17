"""Which reader a file-host link goes to: the mirrors change, the app has to keep up."""
from vidgrab import extractors


def test_lulustream_mirrors_are_lulustream():
    for host in ("lulustream.com", "luluvdo.com", "lplaygo.com", "luplaylu.com"):
        assert extractors.match(f"https://{host}/abcd1234efgh") == "LuluStream", host
        assert extractors.match(f"https://{host}/e/abcd1234efgh") == "LuluStream", host


def test_other_sites_are_not_lulustream():
    for url in ("https://example.com/abcd1234efgh", "https://lumen.com/abcd1234efgh",
                "https://www.youtube.com/watch?v=jNQXAC9IVRw"):
        assert extractors.match(url) != "LuluStream", url


def test_page_scanner_asks_plainly_first(monkeypatch):
    """A page found by the scanner is downloaded as a plain client, so its page is read that
    way too: stream links signed for a browser fingerprint fail the plain download (403)."""
    calls = []

    def fake_handle(self, url, video_id, note=None, *args, **kw):
        calls.append(kw.get("impersonate"))
        raise extractors.ExtractorError("stop here", expected=True)

    monkeypatch.setattr(extractors.PageScannerIE, "_download_webpage_handle", fake_handle)
    ie = extractors.PageScannerIE()
    try:
        ie._real_extract("https://example.com/watch/abc")
    except extractors.ExtractorError:
        pass
    assert calls == [None, True]


def test_phone_engine_finds_blocked_hosts_too():
    """vidara.to is blocked by name by an Egyptian provider: the phone's engine asks
    DNS-over-HTTPS when its own lookup fails, before anything opens a connection."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "android/app/src/main/python/vg_server.py").read_text("utf-8")
    assert "dnsfix.install()" in src
    assert src.index("dnsfix.install()") < src.index("from vidgrab import engine")


class _Resp:
    def __init__(self, url):
        self.url = url


def _lulu(monkeypatch, refuse_plain=False, refuse_all=False):
    """LuluStreamIE with its page requests answered here; returns (info, calls)."""
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import ExtractorError
    ie = extractors.LuluStreamIE(YoutubeDL({"quiet": True}))
    calls = []

    def page(url, video_id, note=None, headers=None, impersonate=None, **kw):
        calls.append(("page", url, impersonate))
        if refuse_all or (refuse_plain and not impersonate):
            raise ExtractorError("HTTP Error 403: Forbidden")
        return "<html>player</html>", _Resp(url)

    def info(webpage, page_url, video_id, impersonate=False):
        calls.append(("info", impersonate))
        return {"id": video_id, "title": "t", "formats": [{"url": "https://cdn.example/x.m3u8"}]}

    monkeypatch.setattr(ie, "_download_webpage_handle", page)
    monkeypatch.setattr(ie, "_info_from_page", info)
    monkeypatch.setattr(ie, "_download_webpage", lambda *a, **k: "")
    return ie, calls


def test_lulustream_asks_plainly_first(monkeypatch):
    # The stream is signed for the client that opened the page; plain first, so a LuluStream
    # player inside another page downloads and previews with plain requests (403 otherwise).
    ie, calls = _lulu(monkeypatch)
    info = ie._real_extract("https://lulustream.com/e/abcd1234efgh")
    assert "impersonate" not in info
    assert calls[0] == ("page", "https://lulustream.com/e/abcd1234efgh", None)
    assert ("info", False) in calls


def test_lulustream_opens_a_refused_page_as_a_browser(monkeypatch):
    ie, calls = _lulu(monkeypatch, refuse_plain=True)
    info = ie._real_extract("https://lulustream.com/e/abcd1234efgh")
    assert info["impersonate"] is True
    assert calls[:2] == [("page", "https://lulustream.com/e/abcd1234efgh", None),
                         ("page", "https://lulustream.com/e/abcd1234efgh", True)]
    assert ("info", True) in calls


def test_lulustream_reports_the_real_error(monkeypatch):
    import pytest
    from yt_dlp.utils import ExtractorError
    ie, calls = _lulu(monkeypatch, refuse_all=True)
    with pytest.raises(ExtractorError, match="403"):
        ie._real_extract("https://lulustream.com/e/abcd1234efgh")


def test_a_browser_opened_page_gets_its_playlist_as_a_browser(monkeypatch):
    from yt_dlp import YoutubeDL
    ie = extractors.LuluStreamIE(YoutubeDL({"quiet": True}))
    asked = []

    def get(url, video_id, note=None, headers=None, fatal=True, impersonate=None, **kw):
        asked.append(impersonate)
        return ("#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=800000,RESOLUTION=640x360\n"
                "index-v1.m3u8\n")

    monkeypatch.setattr(ie, "_download_webpage", get)
    page = '<script>sources:[{file:"https://cdn.example/hls/master.m3u8?t=1"}]</script>'
    info = ie._info_from_page(page, "https://lulustream.com/e/abcd1234efgh", "abcd1234efgh",
                              impersonate=True)
    assert asked == [True]
    assert info["formats"][0]["height"] == 360
