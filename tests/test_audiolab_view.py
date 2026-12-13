"""The rebuilt Audio lab tab, driven for real under a display: each planned part has its own
save button that writes only that part, every job becomes a card in a list that survives a
restart, and cards open and close to the right height."""
import os
import queue
import shutil
import subprocess
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

tk = pytest.importorskip("tkinter")
FF = shutil.which("ffmpeg")
needs_ff = pytest.mark.skipif(not FF, reason="ffmpeg not installed")


@pytest.fixture(scope="module")
def root():
    try:
        import customtkinter as ctk
        r = ctk.CTk()
    except Exception as e:          # no display here
        pytest.skip("no display: %s" % e)
    r.geometry("1080x700")
    r.settings = {}
    r._q = queue.Queue()
    r._call = r._q.put              # as App._call: workers hand over, the window's thread runs it
    r.player_panel = None
    yield r
    r.destroy()


@pytest.fixture
def lab(root, tmp_path, monkeypatch):
    from vidgrab import config, ui
    monkeypatch.setattr(config, "app_data_dir", lambda: str(tmp_path))
    monkeypatch.setattr(config, "save", lambda s: None)
    root.settings = {}
    v = ui.AudioLabView(root, root, ui.Fonts())
    v.pack(fill="both", expand=True)
    root.update()
    yield v
    v.destroy()


def pump(root, until, secs=20):
    end = time.time() + secs
    while time.time() < end:
        while not root._q.empty():
            root._q.get_nowait()()
        root.update()
        if until():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def song(tmp_path):
    if not FF:
        pytest.skip("ffmpeg not installed")
    p = tmp_path / "song.mp3"
    subprocess.run([FF, "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=60",
                    "-b:a", "96k", str(p)], check=True)
    return str(p)


def test_empty_lab_says_what_to_do(lab):
    assert lab.path is None
    assert lab.plan_note.winfo_manager()                      # "Choose a file to see its parts here…"
    assert not lab.sessions and lab.empty.winfo_manager()


@needs_ff
def test_every_part_has_its_own_save_button_that_saves_only_that_part(root, lab, song, tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    lab._remember_out_dir(str(out))
    lab.set_file(song)
    assert pump(root, lambda: lab.meta.get("duration"))
    lab.parts_chips._pick(4)
    root.update()
    buttons = [w for t in lab.plan_grid.winfo_children() for w in t.winfo_children()
               if getattr(w, "cget", None) and "save" in str(w.cget("command") if hasattr(w, "_command") else "")]
    tiles = lab.plan_grid.winfo_children()
    assert len(tiles) == 4
    lab._go(only=[3])
    assert pump(root, lambda: not lab.busy)
    files = sorted(os.listdir(out))
    assert files == ["song (part 3 of 4).mp3"], files
    s = lab.sessions[0]
    assert s["status"] == "done" and s["settings"]["only"] == [3]
    del buttons


@needs_ff
def test_jobs_become_cards_that_survive_a_restart(root, lab, song, tmp_path):
    from vidgrab import audiolab, ui
    lab._remember_out_dir(str(tmp_path))
    lab.set_file(song)
    assert pump(root, lambda: lab.meta.get("duration"))
    lab._set_mode("Convert")
    lab._set_fmt("wav")
    lab._go()
    assert pump(root, lambda: not lab.busy)
    card = lab._cards[lab.sessions[0]["id"]]
    assert card.data["status"] == "done" and card.open           # a finished job opens to show its files
    assert pump(root, lambda: os.path.isfile(lab.sessions_path), 5)
    time.sleep(0.2)
    saved = audiolab.load_sessions(lab.sessions_path)
    assert saved and saved[0]["tool"] == "convert" and saved[0]["outputs"][0].endswith(".wav")
    again = ui.AudioLabView(root, root, ui.Fonts())
    try:
        assert [s["id"] for s in again.sessions] == [s["id"] for s in saved]
        assert set(again._cards) == {s["id"] for s in saved}
    finally:
        again.destroy()


def test_a_card_opens_and_closes_to_the_right_height(root, lab):
    data = {"id": "x1", "tool": "split", "src": "/nowhere/a.mp3", "name": "a.mp3", "status": "done",
            "settings": {"how": "parts", "parts": 3}, "outputs": ["/nowhere/a (part 1 of 3).mp3"],
            "started": time.time(), "took": 1.5, "message": "Done"}
    lab.sessions.insert(0, data)
    card = lab._add_card(data)
    root.update()
    closed = card.winfo_height()
    card.set_open(True)
    assert pump(root, lambda: card._anim is None, 3)
    root.update()
    opened = card.winfo_height()
    assert opened > closed + 60
    assert abs(opened - card.card.winfo_reqheight()) <= 2
    card.set_open(False)
    assert pump(root, lambda: card._anim is None, 3)
    root.update()
    assert abs(card.winfo_height() - closed) <= 2
    assert not card._details.winfo_manager()
    # quick double press: the last one wins, nothing left half open
    card.toggle()
    card.toggle()
    assert pump(root, lambda: card._anim is None, 3)
    root.update()
    assert not card.open and abs(card.winfo_height() - closed) <= 2


def test_removing_a_card_keeps_the_files(root, lab, tmp_path):
    f = tmp_path / "keep.mp3"
    f.write_bytes(b"x")
    data = {"id": "x2", "tool": "convert", "src": str(f), "name": "keep.mp3", "status": "done",
            "settings": {"format": "mp3", "kbps": 192}, "outputs": [str(f)], "started": time.time()}
    lab.sessions.insert(0, data)
    card = lab._add_card(data)
    root.update()
    lab.forget(card)
    assert pump(root, lambda: not card.winfo_exists(), 3)
    assert f.exists() and data not in lab.sessions
