"""Offline: read a saved Abyss player page, no network.

    python -m pytest tests -q

The fixture is a real player page saved on 2026-12-09 (its video is the open Blender test file
bbb_sunflower). When the site changes, save a new page here: the old fixture keeps guarding the
old shape, and the new one describes the new one, so a fix can't quietly break the other.
"""
import pathlib
import sys

import pytest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from vidgrab import abyss, i18n  # noqa: E402
from vidgrab.extractors import AbyssIE  # noqa: E402

PLAYER_URL = "https://abyssplayer.com/e/K8R6OOjS7"


def fixture(name="abyss-player.html"):
    return (HERE / "fixtures" / name).read_text(encoding="utf-8", errors="replace")


def test_player_page_still_parses():
    data = abyss.page_data(fixture())
    mp4 = data["media"]["mp4"]
    sources = [s for s in mp4["sources"] if s.get("url") and s.get("path") and s.get("size")]
    assert sources, "no downloadable quality in the player data"
    assert mp4.get("domains"), "the site no longer lists fallback video domains"


def test_player_page_is_recognised():
    assert AbyssIE.is_player(fixture())
    assert not AbyssIE.is_player("<html><title>Free Video Hosting | Abyss.to</title></html>")


def test_data_is_found_when_the_variable_is_renamed():
    """A renamed variable must not cost the whole site: the blob is found by its content."""
    html = fixture()
    blob = html.split('datas = "', 1)[1].split('"', 1)[0]
    assert abyss.page_data(f'<script>window.__x = {{"datas":"{blob}"}}</script>')["media"]
    assert abyss.page_data(f'<script>player(atob("{blob}"))</script>')["media"]


def test_data_missing_says_the_site_changed():
    with pytest.raises(abyss.AbyssError) as e:
        abyss.page_data("<html>a marketing page</html>")
    assert "update" in str(e.value)


def test_formats_and_fallback_domains(monkeypatch):
    class _IE:                     # the parts of InfoExtractor _info_from_player touches
        @staticmethod
        def _html_extract_title(webpage, default=None):
            return "bbb_sunflower_2160p_30fps_normal.mp4"

        @staticmethod
        def report_warning(*a, **k):
            pass

    monkeypatch.setattr(AbyssIE, "_duration", staticmethod(lambda *a: None))   # reads the network
    info = AbyssIE._info_from_player(_IE, fixture(), PLAYER_URL, "K8R6OOjS7", PLAYER_URL)
    assert len(info["formats"]) >= 2
    for f in info["formats"]:
        assert f["protocol"] == "abyss" and f["filesize"] > 0
        assert f["abyss_base"].startswith("http")
        assert f["abyss_fallbacks"], "the site's other video domains were dropped"
        assert f["abyss_referer"].endswith("/")


def test_error_names_the_reason_and_says_update(monkeypatch):
    monkeypatch.setattr(i18n, "_lang", "en")
    ie = AbyssIE.__new__(AbyssIE)
    logged = []
    ie.report_warning = lambda msg, *a, **k: logged.append(msg)
    msg = ie._why([("https://abysscdn.com/?v=x", 403, "<title>Just a moment...</title>"),
                   ("https://abyssplayer.com/e/x", 404, "")])
    assert "update" in msg and "Cloudflare" in msg, msg
    # the per-address reasons are what a fix needs: they must reach the log
    assert logged and "abysscdn.com" in logged[0] and "Cloudflare" in logged[0], logged
    assert "abyssplayer.com" in logged[0]


def test_a_missing_video_is_not_blamed_on_cloudflare(monkeypatch):
    """A 404 from the player that serves the site today means the video is gone, not that the
    site needs an update: the message must not send the user chasing a fix that can't help."""
    monkeypatch.setattr(i18n, "_lang", "en")
    ie = AbyssIE.__new__(AbyssIE)
    ie.report_warning = lambda msg, *a, **k: None
    msg = ie._why([("https://abyssplayer.com/e/x", 404, ""),
                   ("https://abysscdn.com/?v=x", 403, "Just a moment...")])
    assert "not found" in msg and "removed" in msg
    assert "Cloudflare check, so it can't read" not in msg
