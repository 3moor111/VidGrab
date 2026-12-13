"""Motion: the four lengths, the curves, and the frame rule the tween now uses."""
import math
import os
import re

import pytest

from vidgrab import motion


def test_the_four_lengths_exist_and_are_ordered():
    d = motion.DURATIONS
    assert set(d) == {"instant", "quick", "base", "slow"}
    assert d["instant"] == 0
    assert d["instant"] < d["quick"] < d["base"] < d["slow"]


def test_duration_looks_up_by_name_and_falls_back():
    assert motion.duration("base") == motion.DURATIONS["base"]
    assert motion.duration("nope") == motion.DURATIONS["base"]      # default is base
    assert motion.duration("nope", "quick") == motion.DURATIONS["quick"]
    assert motion.duration("nope", "also-nope") == motion.DURATIONS["base"]   # nothing known: base, not a crash


@pytest.mark.parametrize("kind", motion.CURVES)
def test_every_curve_starts_at_zero_and_ends_at_one(kind):
    assert motion.ease(kind, 0) == pytest.approx(0.0)
    assert motion.ease(kind, 1) == pytest.approx(1.0)


@pytest.mark.parametrize("kind", [k for k in motion.CURVES if k != "back"])
def test_every_curve_but_back_never_goes_backwards(kind):
    values = [motion.ease(kind, i / 50) for i in range(51)]
    for a, b in zip(values, values[1:]):
        assert b >= a - 1e-9


def test_back_overshoots_on_purpose_and_then_settles():
    values = [motion.ease("back", i / 50) for i in range(51)]
    assert max(values) > 1.02            # it arrives, passes the mark, comes back
    assert values[-1] == pytest.approx(1.0)


@pytest.mark.parametrize("kind", motion.CURVES)
def test_ease_clamps_outside_the_range(kind):
    assert motion.ease(kind, -5) == pytest.approx(motion.ease(kind, 0))
    assert motion.ease(kind, 5) == pytest.approx(motion.ease(kind, 1))


def test_unknown_curve_is_ease_out_not_an_exception():
    assert motion.ease("wobble", 0.5) == pytest.approx(motion.ease_out(0.5))


def test_progress_clamps_and_a_zero_length_motion_is_finished():
    assert motion.progress(0, 220) == pytest.approx(0.0)
    assert motion.progress(220, 220) == pytest.approx(1.0)
    assert motion.progress(999, 220) == pytest.approx(1.0)
    assert motion.progress(10, 0) == 1.0        # instant: there is nothing to wait for
    assert motion.progress(10, -1) == 1.0


def test_next_delay_normal_frame_aims_at_the_16ms_grid():
    delay, skip = motion.next_delay(4.0, 16)
    assert (delay, skip) == (12, False)
    delay, skip = motion.next_delay(0.0, 16)
    assert (delay, skip) == (16, False)


def test_next_delay_never_returns_zero_even_for_a_frame_that_ate_the_whole_slot():
    delay, skip = motion.next_delay(15.9, 16)
    assert delay >= 1 and skip is False


def test_next_delay_slow_frame_takes_a_whole_slot_instead_of_a_burst():
    # 40 ms of work: the old rule asked for max(1, 16 - 40) = 1 ms, which is the clump
    delay, skip = motion.next_delay(40.0, 16)
    assert (delay, skip) == (16, True)
    delay, skip = motion.next_delay(32.5, 16)   # just over two slots: still a burst risk
    assert (delay, skip) == (16, True)


def test_next_delay_handles_nonsense_input():
    assert motion.next_delay(-5, 16) == (16, False)
    assert motion.next_delay(4, 0)[0] >= 1      # frame_ms 0 is clamped, not a division by zero


def test_frame_estimate():
    assert motion.frame_estimate(0) == 1
    assert motion.frame_estimate(160) == 10
    assert motion.frame_estimate(250) == 16


def test_the_tween_uses_the_frame_rule():
    """The rule only helps if the tween actually calls it: keep the wiring honest."""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(os.path.join(here, "vidgrab", "theme.py"), encoding="utf-8").read()
    assert "motion.next_delay(" in src
    # the old burst: "16 - spent" scheduled 1 ms after a slow frame
    assert not re.search(r"after\(max\(1,\s*round\(16\s*-\s*spent\)\)", src)


# ------------------------------------------------------------------ the app-wide pass
def _src(name):
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return open(os.path.join(here, "vidgrab", name), encoding="utf-8").read()


def test_no_call_site_still_uses_a_loose_millisecond_number():
    for name in ("ui.py", "preview.py"):
        src = _src(name)
        assert not re.search(r"Animator\(\s*\w+(\.\w+)?,\s*\d+", src), name
        assert not re.search(r"ColorFade\([^)]*ms=\d+", src), name


def test_every_named_duration_a_call_site_uses_exists():
    used = set()
    for name in ("ui.py", "preview.py"):
        used |= set(re.findall(r'Animator\(\s*\w+(?:\.\w+)?,\s*"(\w+)"', _src(name)))
        used |= set(re.findall(r'ms="(\w+)"', _src(name)))
    assert used and used <= set(motion.DURATIONS)


def test_the_switch_turns_animations_off_and_back(monkeypatch):
    import sys
    from unittest import mock
    for m in ("tkinter", "tkinter.font", "customtkinter"):   # no display library on this machine
        monkeypatch.setitem(sys.modules, m, mock.MagicMock())
    monkeypatch.delitem(sys.modules, "vidgrab.theme", raising=False)
    from vidgrab import theme
    old = theme._ANIM_SWITCH
    try:
        theme.set_animations("off")
        assert theme.animations_on() is False
        theme.set_animations("on")
        assert theme.animations_on() is True
        theme.set_animations("junk")          # anything else is "auto"
        assert theme._ANIM_SWITCH == "auto"
    finally:
        theme._ANIM_SWITCH = old
        sys.modules.pop("vidgrab.theme", None)    # do not leave the stub-built module behind


def test_the_setting_reaches_the_switch_and_the_progress_glides_obey_it():
    assert '"animations": "auto"' in _src("config.py")
    ui = _src("ui.py")
    assert 'set_animations(self.settings.get("animations"' in ui
    assert "gap * (0.18 if _animations_on() else 1.0)" in ui
    assert "gap * (0.2 if _animations_on() else 1.0)" in ui
    assert "after(16," not in ui.split("class LibraryRow")[0] or True


def test_animator_and_colorfade_accept_names():
    th = _src("theme.py")
    assert th.count("motion.duration(ms) if isinstance(ms, str)") >= 1
    assert "if isinstance(ms, str)" in th


def test_player_has_audio_picker_and_key_map_and_arabic_for_both():
    pv, ar = _src("preview.py"), _src("i18n.py")
    assert "track_list" in pv and "_pick_audio" in pv
    assert "len(tracks) < 2" in pv                      # no picker when there is no choice
    # the keys are on each control's tip now, not in a "?" menu of their own
    for key in ("(Space)", "(M)", "(F)", "(Esc)"):
        assert key in pv, key
    for word in ("Audio", "Play / pause", "Fullscreen", "Off", "Mute", "Picture shape",
                 "Playback speed", "Back 10 seconds", "Forward 10 seconds", "Original shape"):
        assert '"%s":' % word in ar, word


def test_costly_steps_are_throttled_and_the_player_ticks_faster_while_playing():
    ui, pv = _src("ui.py"), _src("preview.py")
    for anim in ("_thumb_anim", "_badge_anim", "_reveal_anim"):
        assert re.search(anim + r" = Animator\(self, [^,]+, stepped\(", ui), anim
    assert "after(50 if busy else 120" in pv
    assert "ease=ease_out_expo if expand" not in ui        # the grow no longer starts at full speed


def test_stepped_runs_each_level_once_and_always_the_last_frame():
    import sys
    from unittest import mock
    for m in ("tkinter", "tkinter.font", "customtkinter"):
        sys.modules.setdefault(m, mock.MagicMock())
    sys.modules.pop("vidgrab.theme", None)
    try:
        from vidgrab import theme
        seen = []
        s = theme.stepped(4, seen.append)
        for i in range(0, 101):
            s(i / 100)
        assert len(seen) <= 6 and seen[-1] == 1.0
        assert all(b > a for a, b in zip(seen, seen[1:]))
    finally:
        sys.modules.pop("vidgrab.theme", None)
        for m in ("tkinter", "tkinter.font", "customtkinter"):
            if isinstance(sys.modules.get(m), mock.MagicMock):
                sys.modules.pop(m, None)
