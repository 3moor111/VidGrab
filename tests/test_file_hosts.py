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
