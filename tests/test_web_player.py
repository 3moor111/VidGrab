"""The window's own player (the page's <video>) and what Python hands it.

The preview used to be drawn by mpv in a separate native window over the page: it stuttered,
froze after seeks and in full screen, and the page couldn't scroll under it. Now the page plays
the video itself and Python only gives it addresses on the local relay (which carries the site's
headers and lets hls.js read the answers), keeps the settings, and hands over to mpv when the
page says a video won't start.
"""
import os
import pathlib
import sys
import urllib.error
import urllib.request

import pytest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from vidgrab import player, streamrelay  # noqa: E402


# ----------------------------------------------------------------------------- the relay
def _get(url, headers=None, method="GET"):
    req = urllib.request.Request(url, headers=headers or {}, method=method)
    with urllib.request.urlopen(req, timeout=5) as r:
        return r.status, dict(r.headers), r.read()


def test_a_local_file_is_served_with_byte_ranges(tmp_path):
    f = tmp_path / "clip.mp4"
    f.write_bytes(bytes(range(256)) * 40)          # 10240 bytes
    url = streamrelay.wrap_file(str(f))
    status, h, body = _get(url)
    assert status == 200 and len(body) == 10240 and h["Content-Type"] == "video/mp4"
    assert h["Accept-Ranges"] == "bytes"
    status, h, body = _get(url, {"Range": "bytes=100-199"})
    assert status == 206 and h["Content-Range"] == "bytes 100-199/10240" and body == (bytes(range(256)) * 40)[100:200]
    status, h, body = _get(url, {"Range": "bytes=10000-"})
    assert status == 206 and len(body) == 240
    status, h, body = _get(url, {"Range": "bytes=-16"})
    assert status == 206 and body == (bytes(range(256)) * 40)[-16:]
    with pytest.raises(urllib.error.HTTPError) as e:
        _get(url, {"Range": "bytes=20000-"})
    assert e.value.code == 416


def test_every_answer_lets_the_page_read_it(tmp_path):
    """hls.js fetches from a page opened from disk: without CORS headers it gets nothing."""
    f = tmp_path / "a.webm"
    f.write_bytes(b"x" * 100)
    url = streamrelay.wrap_file(str(f))
    _, h, _ = _get(url)
    assert h["Access-Control-Allow-Origin"] == "*"
    assert "Content-Range" in h["Access-Control-Expose-Headers"]
    status, h, _ = _get(url, {"Origin": "null", "Access-Control-Request-Headers": "range"}, method="OPTIONS")
    assert status == 204 and "Range" in h["Access-Control-Allow-Headers"]
    with pytest.raises(urllib.error.HTTPError) as e:     # unknown key: still refused
        _get(url.rsplit("/", 1)[0] + "/nothing")
    assert e.value.code == 404
    assert e.value.headers["Access-Control-Allow-Origin"] == "*"


def test_a_missing_file_is_a_404(tmp_path):
    url = streamrelay.wrap_file(str(tmp_path / "gone.mp4"))
    with pytest.raises(urllib.error.HTTPError) as e:
        _get(url)
    assert e.value.code == 404


def test_a_plain_route_keeps_the_sites_own_headers():
    """An ordinary stream (YouTube...) is asked the way mpv asked it: every header the site gave,
    its User-Agent too, and none that would break the answer (compression, a fixed range)."""
    url = streamrelay.wrap("https://cdn.example/v.mp4", {"User-Agent": "UA/1", "Referer": "https://site/",
                                                         "Accept-Encoding": "gzip", "Range": "bytes=0-"}, plain=True)
    key = url.split("/r/")[1].split("?")[0]
    route = streamrelay._routes[key]
    assert route["plain"] is True
    assert route["headers"] == {"User-Agent": "UA/1", "Referer": "https://site/"}
    assert route["hosts"] == {"cdn.example"}


def test_a_browser_route_still_drops_the_page_visit_headers():
    url = streamrelay.wrap("https://cdn.example/v.m3u8", {"User-Agent": "UA/1", "Referer": "https://site/"})
    key = url.split("/r/")[1].split("?")[0]
    assert "plain" not in streamrelay._routes[key]
    assert streamrelay._routes[key]["headers"] == {"Referer": "https://site/"}


# ----------------------------------------------------------------------------- what the page gets
def _src(**video):
    v = {"url": "https://cdn.example/v.mp4", "vcodec": "avc1.64001f", "acodec": "mp4a.40.2", "height": 720, "ext": "mp4"}
    v.update(video)
    return {"label": "720p", "res": 720, "video": v, "audio": None, "headers": {"User-Agent": "UA"}}


def test_ordinary_codecs_play_in_the_window():
    assert player.web_ok(_src())
    assert player.web_ok(_src(vcodec="vp9", acodec="opus", ext="webm"))
    assert player.web_ok(_src(vcodec=None, acodec=None))          # a site that names no codec: try it


def test_codecs_chromium_cant_play_go_to_mpv():
    assert not player.web_ok(_src(vcodec="hev1.1.6.L93"))
    assert not player.web_ok(_src(acodec="ac-3"))
    assert not player.web_ok(_src(ext="flv"))


def test_the_plan_goes_through_the_relay():
    plan = player.web_plan(_src())
    assert plan["video"].startswith("http://127.0.0.1:") and "/r/" in plan["video"]
    assert plan["hls"] is False and plan["picture"] is True and plan["audio"] is None
    hls = player.web_plan(_src(url="https://cdn.example/master.m3u8?sig=1", protocol="m3u8_native"))
    assert hls["hls"] is True


def test_a_split_source_gets_its_sound_too():
    s = _src(acodec="none")
    s["audio"] = {"url": "https://cdn.example/a.m4a", "acodec": "mp4a.40.2", "vcodec": "none"}
    plan = player.web_plan(s)
    assert plan["audio"] and "/r/" in plan["audio"]


def test_a_file_host_goes_through_the_browser_relay():
    s = _src()
    s["relay"] = True
    plan = player.web_plan(s)
    key = plan["video"].split("/r/")[1].split("?")[0]
    assert not streamrelay._routes[key].get("plain") and plan["relay"] is True


def test_a_local_file_plan(tmp_path):
    f = tmp_path / "song.mp3"
    f.write_bytes(b"x")
    plan = player.web_plan(player.local_src(str(f)))
    assert "/f/" in plan["video"] and plan["local"] and plan["picture"] is False


_H264 = """  Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), yuv420p(progressive), 1280x720, 1200 kb/s, 30 fps
  Stream #0:1[0x2](und): Audio: aac (LC) (mp4a / 0x6134706D), 44100 Hz, stereo, fltp, 128 kb/s"""


def test_which_files_play_in_the_window():
    assert player.streams_web_ok(_H264)
    assert player.streams_web_ok("  Stream #0:0: Audio: mp3, 44100 Hz, stereo, fltp, 192 kb/s")
    assert player.streams_web_ok("  Stream #0:0: Video: vp9 (Profile 0), yuv420p(tv), 1920x1080\n  Stream #0:1: Audio: opus, 48000 Hz")
    assert player.streams_web_ok(_H264 + "\n  Stream #0:2: Video: mjpeg (Baseline), yuvj420p, 300x300, 90k tbr (attached pic)")


def test_which_files_go_to_mpv():
    assert not player.streams_web_ok(_H264.replace("h264 (High)", "hevc (Main)"))
    assert not player.streams_web_ok(_H264.replace("aac (LC)", "ac3"))
    assert not player.streams_web_ok(_H264.replace("yuv420p(progressive)", "yuv420p10le(progressive)").replace("(High)", "(High 10)"))
    # two sound tracks: the gear menu's choice of track is mpv's
    assert not player.streams_web_ok(_H264 + "\n  Stream #0:2[0x3](ara): Audio: aac (LC), 44100 Hz, stereo")
    assert not player.streams_web_ok("")


# ----------------------------------------------------------------------------- the Api
@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.delenv("VIDGRAB_SMOKE", raising=False)
    from vidgrab import config, webapp
    s = config.load()
    s["download_dir"] = str(tmp_path / "Downloads")
    s["check_updates"] = False
    s["language"] = "en"
    config.save(s)
    a = webapp.Api()
    a.pump.send = lambda batch: None
    yield a
    a._close_down()


def test_a_preview_opens_in_the_window(api):
    api._play_srcs = [_src(height=1080, url="https://cdn.example/1080.mp4"), _src()]
    api._play_srcs[0]["res"] = 1080
    d = api.player_open()
    assert d["engine"] == "web" and d["web"]["video"].startswith("http://127.0.0.1:")
    assert d["index"] == 1                                       # 720p first, as before
    assert api.playerctl.engine == "web" and api.playerctl.state == "web"


def test_quality_change_and_the_relay_retry(api):
    api._play_srcs = [_src(), _src(url="https://cdn.example/480.mp4")]
    api.player_open()
    plan = api.player_web_quality(1)
    assert plan and api.playerctl.idx == 1
    again = api.player_web_retry()
    key = again["video"].split("/r/")[1].split("?")[0]
    assert not streamrelay._routes[key].get("plain")             # asked as a browser this time
    assert api.player_web_retry() is None                        # once only: then mpv


def test_a_source_only_mpv_can_play_skips_the_window(api, monkeypatch):
    api._play_srcs = [_src(vcodec="hevc")]
    opened = []
    monkeypatch.setattr(api.playerctl, "open_sources", lambda srcs, local=None: opened.append(srcs) or False)
    assert api.player_open() is None and opened


def test_the_window_hands_over_to_mpv(api, monkeypatch):
    api._play_srcs = [_src()]
    api.player_open()
    started = []

    class FakeMpv:
        def set(self, k, v):
            pass

    monkeypatch.setattr(api.playerctl, "_player", lambda: FakeMpv())
    monkeypatch.setattr(api.playerctl, "_open", lambda src, start, paused=False: started.append((src["label"], start, paused)))
    d = api.player_fallback(42.5, True, "video: 4 MEDIA_ERR_SRC_NOT_SUPPORTED")
    assert d["engine"] == "mpv" and api.playerctl.engine == "mpv"
    assert started == [("720p", 42.5, True)]


def test_settings_from_the_window_are_kept(api):
    api.player_remember("volume", 37)
    api.player_remember("speed", 1.5)
    api.player_remember("fit", "4:3")
    api.player_remember("speed", 9)                               # not a speed the menu has
    assert api.settings["player_volume"] == 37 and api.settings["player_speed"] == 1.5
    assert api.settings["player_fit"] == "4:3"


def test_subtitles_reach_the_window_as_webvtt(api, tmp_path):
    video = tmp_path / "Talk.mp4"
    video.write_bytes(b"x")
    (tmp_path / "Talk.en.srt").write_text("1\n00:00:01,000 --> 00:00:02,500\nHello\n", encoding="utf-8")
    api.playerctl._refresh_subs(str(video))
    names = list(api.playerctl.sub_files)
    assert len(names) == 2
    vtt = api.player_web_sub(names[1])
    assert vtt.startswith("WEBVTT") and "00:00:01.000 --> 00:00:02.500" in vtt and "Hello" in vtt
    assert api.player_web_sub(names[0]) == ""                     # Off


def test_a_local_file_opens_in_the_window(api, tmp_path, monkeypatch):
    f = tmp_path / "clip.mp4"
    f.write_bytes(b"x")
    monkeypatch.setattr(player, "web_file_ok", lambda p: True)
    d = api.player_file(str(f))
    assert d["engine"] == "web" and "/f/" in d["web"]["video"] and d["title"] == "clip.mp4"


def test_the_page_has_the_player_it_needs():
    root = HERE.parent / "vidgrab" / "webui"
    html = (root / "index.html").read_text(encoding="utf-8")
    assert '<video id="vid"' in html and 'src="vendor/hls.min.js"' in html
    assert (root / "vendor" / "hls.min.js").stat().st_size > 100_000
    assert (root / "vendor" / "hls.LICENSE").is_file()
    assert html.index("vendor/hls.min.js") < html.index("app.js")
