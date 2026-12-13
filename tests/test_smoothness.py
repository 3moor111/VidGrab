"""The one cause behind the flicker and stutter: making Windows repaint dozens or hundreds of
widgets while the user watches. These pin the fixes in place: changes happen under a still
picture, the guide no longer rebuilds itself to switch browsers, and the toolkit's background
watchers can't redraw the whole window on a passing reading."""
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

tk = pytest.importorskip("tkinter")
ROOT = os.path.join(os.path.dirname(__file__), "..")
UI = open(os.path.join(ROOT, "vidgrab", "ui.py"), encoding="utf-8").read()


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    home = tmp_path_factory.mktemp("home")
    old = {k: os.environ.get(k) for k in ("HOME", "APPDATA")}
    os.environ["HOME"] = os.environ["APPDATA"] = str(home)
    try:
        from vidgrab import ui, config
        s = config.load()
        s.update(welcomed=True, check_updates=False, extension_guide_seen=True)
        config.save(s)
        a = ui.App()
    except Exception as e:          # no display here
        for k, v in old.items():
            if v is not None:
                os.environ[k] = v
        pytest.skip("no display: %s" % e)
    end = time.time() + 20
    while (getattr(a, "intro", None) is not None or not hasattr(a, "url_entry")) and time.time() < end:
        a.update()
        time.sleep(0.005)
    yield a
    a._quit()
    for k, v in old.items():
        if v is not None:
            os.environ[k] = v


def pump(app, secs):
    end = time.time() + secs
    while time.time() < end:
        app.update()
        time.sleep(0.005)


def test_switching_tabs_swaps_pages_at_once_under_a_picture(app):
    src = UI.split("    def show(self, name):")[1].split("    def _focus_link")[0]
    # the page itself is never moved frame by frame any more
    assert "Animator(" not in src and "self.fader.run(self.slot, swap" in src
    for name in ("Audio lab", "Settings", "Download", "Audio lab"):
        app.show(name)
        app.update()
        assert app.views[name].place_info().get("y") == "0"        # in place straight away
        others = [v for n, v in app.views.items() if n != name]
        assert all(v.place_info().get("x") == "-20000" for v in others)


def test_crossfade_without_a_picture_just_makes_the_change():
    from vidgrab import theme
    calls = []

    class W:
        def winfo_ismapped(self):
            return True
    fade = theme.Crossfade(type("R", (), {"state": lambda self: "normal"})())
    if sys.platform != "win32":
        assert fade.run(W(), lambda: calls.append(1)) is False
        assert calls == [1]


def test_switching_browsers_in_the_guide_keeps_the_chips(app):
    from vidgrab import ui
    card = ui.ExtensionGuideCard(app)
    try:
        pump(app, 0.6)
        chips = dict(card._chips)
        steps = card.body_box.winfo_children()
        other = next(k for k in chips if k != card.selected)
        card._select(other)
        app.update()
        assert card._chips == chips and all(c.winfo_exists() for c in chips.values())   # recoloured, not rebuilt
        assert chips[other].cget("fg_color") == ui.INK
        assert card.body_box.winfo_children() != steps                                 # the steps did change
        card._select(other)                                                            # same one again: nothing
        assert card._chips == chips
    finally:
        card.destroy()


def test_a_passing_screen_scale_reading_redraws_nothing(app, monkeypatch):
    import customtkinter as ctk
    from vidgrab import theme
    st = ctk.ScalingTracker
    assert getattr(st, "_vidgrab_steady", False)
    monkeypatch.setattr(theme, "DPI_STEADY_S", 0.2)
    real = st.window_dpi_scaling_dict[app]
    redrawn = []
    monkeypatch.setattr(st, "update_scaling_callbacks_for_window", classmethod(lambda cls, w: redrawn.append(w)))
    readings = iter([real * 1.5, real])          # a blip, then back
    monkeypatch.setattr(st, "get_window_dpi_scaling", classmethod(lambda cls, w: next(readings, real)))
    st.check_dpi_scaling()
    st.check_dpi_scaling()
    time.sleep(0.25)
    st.check_dpi_scaling()
    assert redrawn == [] and st.window_dpi_scaling_dict[app] == real
    # a real change holds, and is applied once
    monkeypatch.setattr(st, "get_window_dpi_scaling", classmethod(lambda cls, w: real * 1.5))
    st.check_dpi_scaling()
    assert redrawn == []
    time.sleep(0.25)
    st.check_dpi_scaling()
    assert redrawn == [app]
    st.window_dpi_scaling_dict[app] = real


def test_system_theme_ignores_a_reading_that_failed(app, monkeypatch):
    from vidgrab import ui
    monkeypatch.setattr(ui, "system_theme", lambda: "Dark")
    assert app._resolve_appearance("System") == "Dark"
    monkeypatch.setattr(ui, "system_theme", lambda: None)            # locked, waking: no answer
    assert app._resolve_appearance("System") == "Dark"               # not Light, as customtkinter did
    assert app._resolve_appearance("Light") == "Light"


def test_the_main_window_is_not_left_layered_after_a_fade():
    assert "unlayer(self)" in UI.split("    def _present(self):")[1].split("    def _titlebar")[0]
    assert "unlayer(self)" in UI.split("    def _set_appearance(self, mode):")[1].split("    def _start_following")[0]
