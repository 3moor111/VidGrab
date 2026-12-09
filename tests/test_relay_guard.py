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
