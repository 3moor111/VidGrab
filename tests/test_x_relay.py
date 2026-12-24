"""X posts without a sign-in: the relay is asked again while it can't see a post, a post that is
gone fails at once, and a sign-in X refuses is set aside."""
import http.cookiejar

import pytest
import yt_dlp
from yt_dlp.extractor.twitter import TwitterIE
from yt_dlp.utils import ExtractorError

from vidgrab import extractors

URL = "https://x.com/someone/status/123/video/1"
HIDDEN = {"status": {"type": "tombstone", "reason": "unavailable"}, "code": 404}
GONE = {"status": None, "code": 404}
POST = {"code": 200, "status": {
    "type": "status", "text": "hello", "reposts": 7, "author": {"name": "Someone", "screen_name": "someone"},
    "media": {"all": [{"type": "video", "duration": 5, "formats": [
        {"url": "https://video.twimg.com/a/vid/avc1/720x1272/v.mp4", "bitrate": 2176000,
         "container": "mp4", "codec": "h264"}]}]}}}


@pytest.fixture
def ie(monkeypatch):
    with yt_dlp.YoutubeDL({"quiet": True, "noplaylist": True}) as ydl:
        x = extractors.TwitterRelayIE(ydl)
        x.clock, x.asked = 0.0, 0
        monkeypatch.setattr(extractors.time, "monotonic", lambda: x.clock)
        monkeypatch.setattr(extractors.time, "sleep", lambda s: setattr(x, "clock", x.clock + s))

        def refuse(self, url):
            raise ExtractorError("Video #1 is unavailable", expected=True)
        monkeypatch.setattr(TwitterIE, "_real_extract", refuse)

        def answers(*seq):
            def ask(*a, **k):
                x.asked += 1
                return seq[min(x.asked, len(seq)) - 1]
            monkeypatch.setattr(x, "_download_json", ask)
        x.answers = answers
        yield x


def test_asks_again_until_the_relay_sees_the_post(ie):
    ie.answers(HIDDEN, False, HIDDEN, POST)      # False: no answer at all
    info = ie._real_extract(URL)
    assert ie.asked == 4
    assert info["formats"][0]["height"] == 1272 and info["repost_count"] == 7


def test_another_route_answers_without_waiting(ie):
    ie.answers(HIDDEN, POST)
    assert ie._real_extract(URL)["formats"]
    assert ie.asked == 2 and ie.clock == 0


def test_gives_up_in_time_and_says_busy(ie):
    ie.answers(HIDDEN)
    with pytest.raises(ExtractorError, match=extractors.RELAY_BUSY):
        ie._real_extract(URL)
    assert 30 < ie.clock <= ie._RELAY_WAIT


@pytest.mark.parametrize("answer", [
    GONE, {"status": {"type": "tombstone", "reason": "private"}}, {"status": {"type": "status", "text": "no video"}}])
def test_no_waiting_when_it_would_not_help(ie, answer):
    ie.answers(answer)
    with pytest.raises(ExtractorError, match="unavailable"):
        ie._real_extract(URL)
    assert ie.asked <= len(ie._RELAYS) and ie.clock == 0


def test_a_refused_sign_in_is_set_aside_and_kept(ie, monkeypatch):
    jar = ie._downloader.cookiejar
    for dom in (".x.com", ".twitter.com"):
        for name in ("auth_token", "ct0"):
            jar.set_cookie(http.cookiejar.Cookie(0, name, "v", None, False, dom, True, True, "/", True,
                                                 True, 4102444800, False, None, None, {}))

    def x(self, url):
        if self.is_logged_in:
            raise ExtractorError("Error(s) while querying API: This request requires a matching csrf cookie and header.")
        return {"id": "123", "title": "from X itself"}
    monkeypatch.setattr(TwitterIE, "_real_extract", x)
    assert ie._real_extract(URL)["title"] == "from X itself"
    assert len(list(jar)) == 4       # the user's cookies are back
