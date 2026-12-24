"""The X sign-in: kept in the app's own folder, X's cookies only, loaded into every yt-dlp run."""
import importlib

import pytest


@pytest.fixture
def xl(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    from vidgrab import xlogin
    return importlib.reload(xlogin)


def cookies():
    return [{"name": "auth_token", "value": "a1", "domain": ".x.com", "httponly": True,
             "expires": "Mon, 13 Dec 2027 20:00:00 GMT"},
            {"name": "ct0", "value": "c2", "domain": "x.com"},
            {"name": "sid", "value": "nope", "domain": ".google.com"}]


def test_keeps_x_cookies_only_and_signs_out(xl):
    assert not xl.signed_in()
    assert xl.save(cookies())
    text = open(xl.path(), encoding="utf-8").read()
    assert "google" not in text and "nope" not in text
    assert xl.signed_in() and {"auth_token", "ct0"} <= xl.read_names()
    xl.sign_out()
    assert not xl.signed_in()


def test_no_session_no_file(xl):
    assert not xl.save([{"name": "ct0", "value": "c2", "domain": ".x.com"}])
    assert not xl.signed_in()


def test_yt_dlp_sees_the_session_on_x_only(xl):
    import yt_dlp
    from vidgrab import extractors
    xl.save(cookies())
    with yt_dlp.YoutubeDL({"quiet": True}) as y:
        extractors.register(y)
        assert y.get_info_extractor("Twitter").is_logged_in
        assert {c.domain for c in y.cookiejar} == {".x.com", ".twitter.com"}
    # never written back into the saved file by yt-dlp
    assert xl.signed_in()


def test_messages_never_send_the_user_to_sign_in(xl):
    from vidgrab import engine, extractors
    for m in ("Video #1 is unavailable", extractors.RELAY_BUSY):
        msg = engine.clean_error(f"ERROR: [twitter] 123: {m}")
        assert "Sign in" not in msg and m not in msg
    assert "try again" in engine.clean_error(f"ERROR: [twitter] 123: {extractors.RELAY_BUSY}")


def test_the_pair_is_there_only_with_both_cookies(xl):
    assert xl.session_pair(cookies()) == ("a1", "c2")
    assert xl.session_pair(cookies()[:1]) is None
