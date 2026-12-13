"""The player's control bar: every control says what it does, and pickers with nothing to
pick stay off the bar (VidGrab's own window, built under a display when one is there)."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

tk = pytest.importorskip("tkinter")


@pytest.fixture(scope="module")
def root():
    # one window for the module: the drawn icons are cached as images of the first window
    try:
        import customtkinter as ctk
        r = ctk.CTk()
    except Exception as e:          # no display here
        pytest.skip("no display: %s" % e)
    yield r
    r.destroy()


@pytest.fixture
def panel(root):
    from vidgrab import preview, ui
    p = preview.PlayerPanel(root, ui.Fonts())
    p.place(x=0, y=0, width=800, height=200)
    root.update()
    yield p
    p.destroy()


def test_every_control_has_a_tip(panel):
    names = {"play", "back", "fwd", "mute", "vol", "fs", "gear", "quality", "speed", "subs", "audio"}
    assert names == set(panel.tips)
    assert all(t.text.strip() for t in panel.tips.values())


def test_pickers_with_one_choice_stay_hidden(panel):
    assert not panel.quality.winfo_ismapped()
    assert not panel.subs.winfo_ismapped()
    assert not panel.audio.winfo_ismapped()
    assert panel.speed.winfo_ismapped() and panel.gear.winfo_ismapped()
    panel._show_right("quality", True)
    panel.update()
    assert panel.quality.winfo_ismapped()
    panel._show_right("quality", False)
    panel.update()
    assert not panel.quality.winfo_ismapped()


def test_no_question_mark_chip_and_speed_reads_1x(panel):
    from vidgrab import preview
    chips = [w for w in vars(panel).values() if isinstance(w, preview.Chip)]
    assert sorted(c.cget("text").strip() or "gear" for c in chips if c.winfo_ismapped()) == ["1×", "gear"]
    assert "1×" in panel.speed.cget("text")
    assert [v for _, v in preview.FITS] == ["-1", "16:9", "4:3"]


def test_gear_marks_the_shape_in_use(panel):
    from vidgrab import preview
    vals = panel.gear.menu._values
    assert vals[0].startswith(preview.MARK) and sum(v.startswith(preview.MARK) for v in vals) == 1


def test_skip_buttons_move_ten_seconds(panel):
    calls = []
    panel.nudge = calls.append
    panel.back_btn.invoke()
    panel.fwd_btn.invoke()
    assert calls == [-10, 10]
