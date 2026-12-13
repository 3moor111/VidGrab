"""The stability round: saving off the window's thread, saving atomically, and the guards that
keep a failing step from leaving the window stuck.

The persistence tests need no display. The few that need a real Tk window skip themselves
where there is none (CI); tools/ui_stress.py drives the whole window.
"""
import json
import logging
import os
import pathlib
import threading
import time

import pytest

from vidgrab import config, history

UI = pathlib.Path(__file__).resolve().parents[1] / "vidgrab" / "ui.py"


def src():
    return UI.read_text(encoding="utf-8")


# ----------------------------------------------------------------------------- persistence
def test_writer_writes_only_the_newest_snapshot_and_flush_waits():
    written, gate = [], threading.Event()

    def slow_write(out):
        gate.wait(2)
        written.append(out)
    w = history.Writer(slow_write)
    w.submit(["a"])              # picked up at once, blocked in slow_write
    time.sleep(0.05)
    w.submit(["b"])              # waiting...
    w.submit(["c"])              # ...replaced before it was written
    gate.set()
    assert w.flush(2)
    assert written == [["a"], ["c"]]


def test_writer_survives_a_failing_write(caplog):
    calls = []

    def boom(out):
        calls.append(out)
        if out == ["bad"]:
            raise RuntimeError("disk on fire")
    w = history.Writer(boom)
    with caplog.at_level(logging.ERROR, logger="vidgrab.history"):
        w.submit(["bad"])
        assert w.flush(2)
        w.submit(["good"])
        assert w.flush(2)
    assert calls == [["bad"], ["good"]]
    assert any("saving the board failed" in r.getMessage() for r in caplog.records)


def test_history_write_is_atomic_and_reports_failure(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(history, "_PATH", str(tmp_path / "history.json"))
    assert history.write([{"url": "u"}])
    assert json.loads((tmp_path / "history.json").read_text(encoding="utf-8")) == [{"url": "u"}]
    assert not (tmp_path / "history.json.tmp").exists()
    monkeypatch.setattr(history, "_PATH", str(tmp_path / "missing-dir" / "history.json"))
    with caplog.at_level(logging.WARNING, logger="vidgrab.history"):
        assert history.write([]) is False
    assert any("could not save the board" in r.getMessage() for r in caplog.records)


def test_history_save_still_writes_now(tmp_path, monkeypatch):
    from vidgrab import engine
    monkeypatch.setattr(history, "_PATH", str(tmp_path / "history.json"))
    job = engine.Job(url="https://example.com/a", mode="video", quality="best", playlist=False,
                     out_dir=str(tmp_path), title="A")
    history.save([(job, "MP4")])
    saved = json.loads((tmp_path / "history.json").read_text(encoding="utf-8"))
    assert saved[0]["url"] == "https://example.com/a" and saved[0]["badge"] == "MP4"


def test_config_save_is_atomic_and_logs_failure(tmp_path, monkeypatch, caplog):
    path = tmp_path / "settings.json"
    monkeypatch.setattr(config, "_PATH", str(path))
    config.save({"a": 1})
    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 1}
    assert not (tmp_path / "settings.json.tmp").exists()
    with caplog.at_level(logging.WARNING, logger="vidgrab.config"):
        config.save({"bad": object()})          # not JSON: the old file must survive whole
    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 1}
    assert any("could not save settings" in r.getMessage() for r in caplog.records)


# ----------------------------------------------------------------------------- code guards
def test_poster_url_exists_before_any_check():
    u = src()
    init = u.split("class App(ctk.CTk):")[1].split("\n    def _build_step(")[0]
    assert 'self._poster_url = ""' in init
    probe = u.split("def _auto_preview(")[1].split("\n    def ")[0]
    # never written from the worker thread directly
    assert "self._poster_url = info" not in probe
    assert 'setattr(self, "_poster_url"' in probe


def test_callback_exceptions_are_logged():
    u = src()
    assert "def report_callback_exception(self" in u
    assert "def _setup_logging(" in u and "_setup_logging()" in u.split("def run(")[1]


def test_board_scrollbar_check_is_coalesced():
    u = src()
    board = u.split("class Board(ctk.CTkFrame):")[1].split("\nclass ")[0]
    assert "self.after_idle(self._sync_scrollbar)" not in board
    assert "def _sync_idle(self):" in board


def test_intro_and_build_cannot_hang():
    u = src()
    frame = u.split("    def _frame(self):")[1].split("\n    def ")[0]
    assert "except Exception:" in frame and "self.finish()" in frame
    step = u.split("    def _build_step(self, steps, i):")[1].split("\n    def ")[0]
    assert "except Exception:" in step


def test_library_tile_never_configured_with_image_none():
    u = src()
    row = u.split("class LibraryRow(ctk.CTkFrame):")[1].split("\nclass ")[0]
    assert "configure(image=None" not in row


# ----------------------------------------------------------------------------- live Tk
def _root():
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    root.withdraw()
    return root


def test_animator_failing_step_still_calls_done():
    import importlib
    import sys
    root = _root()
    theme = sys.modules.get("vidgrab.theme")
    if theme is None or not isinstance(getattr(theme.tk, "TclError", None), type):
        # test_motion imports theme over a mocked tkinter; use the real one here
        sys.modules.pop("vidgrab.theme", None)
        theme = importlib.import_module("vidgrab.theme")
    try:
        done = []

        def step(p):
            if p > 0:
                raise ValueError("bad frame")
        theme.Animator(root, 200, step, done=lambda: done.append(True), name="t")
        end = time.time() + 1
        while not done and time.time() < end:
            root.update()
            time.sleep(0.01)
        assert done == [True]
    finally:
        root.destroy()


def test_blank_tile_replaces_a_thumbnail():
    pytest.importorskip("customtkinter")
    from PIL import Image
    import customtkinter as ctk
    from vidgrab import ui
    root = _root()
    try:
        lbl = ctk.CTkLabel(root, text="")
        pic = ctk.CTkImage(Image.new("RGB", (8, 8), "red"), size=(104, 58))
        lbl.configure(image=pic)
        first = str(lbl._label.cget("image"))
        lbl.configure(image=ui._blank_tile(), text="MP4")
        assert str(lbl._label.cget("image")) not in ("", first)
    finally:
        root.destroy()
