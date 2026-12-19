"""VidGrab 0.2.6 closed by itself while playing (Windows: heap corruption, 0xc0000374).

1. curl_cffi 0.11.4 freed the same memory twice whenever a browser-like request failed before
   the host answered. The stream relay asks that way for every piece of a file host's video, and
   yt-dlp's downloads do too. tools/relay-stress.py makes such requests by the thousand.
2. Closing the mpv player destroyed libmpv while its command thread could still be inside a
   call, and queued commands then ran on the destroyed handle.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_curl_cffi_is_a_version_without_the_double_free():
    curl_cffi = pytest.importorskip("curl_cffi")
    v = tuple(int(x) for x in curl_cffi.__version__.split(".")[:2])
    assert v >= (0, 17), curl_cffi.__version__


@pytest.mark.parametrize("modes", ["dead,drop", "ok,slow,cut,drop,dead"])
def test_the_relay_survives_failing_hosts_and_impatient_players(modes):
    pytest.importorskip("curl_cffi")
    r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "relay-stress.py"), "12", "16", modes],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, (r.returncode, r.stdout[-800:], r.stderr[-800:])
    assert "relay-stress: survived" in r.stdout


# --------------------------------------------------------------------------- mpv shutdown
class _FakeMPV:
    """Stands in for python-mpv's MPV: records calls; a call made after terminate() is the bug."""

    def __init__(self, **kw):
        self.alive = True
        self.calls = []
        self.slow = threading.Event()      # set: the next command takes 0.3 s (mpv's core busy)
        self.after_terminate = []

    def observe_property(self, name, fn):
        pass

    def event_callback(self, name):
        return lambda fn: fn

    def _call(self, what):
        if not self.alive:
            self.after_terminate.append(what)
            raise OSError("access violation reading 0x0000000000000040")
        if self.slow.is_set():
            time.sleep(0.3)
            if not self.alive:              # destroyed while this call was running
                self.after_terminate.append(what + " (cut off)")
        self.calls.append(what)

    def command(self, *a):
        self._call("command " + " ".join(map(str, a)))

    def seek(self, *a):
        self._call("seek")

    def loadfile(self, *a, **k):
        self._call("loadfile")

    def screenshot_raw(self, what):
        self._call("screenshot")
        return None

    def __setattr__(self, k, v):
        if k in ("alive", "calls", "slow", "after_terminate"):
            object.__setattr__(self, k, v)
        else:
            self._call("set " + k)

    def __setitem__(self, k, v):
        self._call("set " + k)

    def __getattr__(self, k):
        self._call("get " + k)
        return 1.0

    def terminate(self):
        object.__setattr__(self, "alive", False)


@pytest.fixture
def made(monkeypatch):
    from vidgrab import player
    fake = types.SimpleNamespace(MPV=_FakeMPV, MpvEventEndFile=types.SimpleNamespace(ERROR=4, EOF=0))
    monkeypatch.setattr(player, "load", lambda: fake)
    return player.Player(1, lambda name: None)


def _settle(p, secs=2.0):
    end = time.monotonic() + secs
    while time.monotonic() < end and p._jobs.qsize():
        time.sleep(0.02)
    time.sleep(0.4)


def test_close_waits_for_the_running_command_and_drops_the_rest(made):
    p = made
    p.m.slow.set()
    p.command("stop")                      # running when close() comes
    p.set("volume", 50.0)                  # queued behind it
    time.sleep(0.05)
    p.close()
    p.seek(10)                             # after close: never reaches mpv
    _settle(p)
    assert not p.m.alive
    assert p.m.after_terminate == []
    assert "command stop" in p.m.calls


def test_reads_after_close_answer_without_touching_mpv(made):
    p = made
    p.close()
    _settle(p)
    assert p.get("track_list", []) == []
    assert p.screenshot_raw("video") is None
    assert p.m.after_terminate == []


def test_close_waits_for_a_read_in_progress(made):
    p = made
    p.m.slow.set()
    t = threading.Thread(target=lambda: p.get("aid"))
    t.start()
    time.sleep(0.05)
    p.close()
    t.join()
    _settle(p)
    assert not p.m.alive
    assert p.m.after_terminate == []
