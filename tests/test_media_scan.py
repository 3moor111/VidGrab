"""The media scan: every link on the page is tried, not only the first one.

The old code stopped at the first .m3u8 it found (`if formats: break` sat outside the else, so
the loop always broke after one turn). A decoy or dead playlist on a page then made a working
video look deleted. These tests pin the fixed behaviour without any network.
"""
import pathlib
import sys

import yt_dlp

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from vidgrab.extractors import DoodStreamIE  # noqa: E402

PAGE = """<html><head><title>clip</title></head><body><script>
var player = { sources: [
  {file: "https://cdn.example/decoy/master.m3u8"},
  {file: "https://cdn.example/real/master.m3u8"}
]};
</script></body></html>"""


def _ie():
    return DoodStreamIE(yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True}))


def test_second_playlist_is_used_when_the_first_is_a_decoy(monkeypatch):
    ie = _ie()
    seen = []

    def fake(url, *a, **k):
        seen.append(url)
        if "decoy" in url:
            return []                      # a playlist that doesn't parse (dead or not a video)
        return [{"url": url, "format_id": "hls-720", "ext": "mp4"}]

    monkeypatch.setattr(ie, "_extract_m3u8_formats", fake)
    info = ie._info_from_page(PAGE, "https://dood.example/e/abc123", "abc123")
    assert info is not None
    assert info["formats"][0]["url"] == "https://cdn.example/real/master.m3u8"
    assert len(seen) == 2, seen


def test_a_plain_mp4_is_found_after_dead_playlists(monkeypatch):
    ie = _ie()
    monkeypatch.setattr(ie, "_extract_m3u8_formats", lambda *a, **k: [])
    page = """<video><source src="https://cdn.example/file.mp4"></video>
              <script>var s = [{file: "https://cdn.example/dead/master.m3u8"}];</script>"""
    info = ie._info_from_page(page, "https://dood.example/e/abc123", "abc123")
    assert info is not None
    assert info["formats"][0]["url"] == "https://cdn.example/file.mp4"


def test_nothing_at_all_still_returns_none():
    ie = _ie()
    assert ie._info_from_page("<html>nothing here</html>", "https://dood.example/e/x", "x") is None
