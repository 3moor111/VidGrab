"""Find files: the videos were moved to another folder, and the library finds them again.

library.find_moved is driven with real files in a temporary folder, and the Api's
library_find_files / library_find_file with the folder picker replaced by the path a person
would pick. What is checked is what the person sees afterwards: the row says "On disk" again,
plays the new file, and still does after VidGrab restarts (history.json has the new place).
"""
import json
import os
import pathlib

import pytest

from vidgrab import library


def touch(path, size=10):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return str(path)


# ----------------------------------------------------------------------------- the search
def test_a_moved_folder_is_found_with_its_sub_folders(tmp_path):
    new = tmp_path / "D" / "Videos"
    a = touch(new / "a.mp4")
    c = touch(new / "My playlist" / "01 - song.mp3")
    old = str(tmp_path / "C" / "Downloads" / "VidGrab")
    got = library.find_moved([(1, os.path.join(old, "a.mp4"), 0),
                              (2, os.path.join(old, "My playlist", "01 - song.mp3"), 0),
                              (3, os.path.join(old, "never-here.mp4"), 0)], str(tmp_path / "D"))
    assert got == {1: a, 2: c}


def test_the_same_name_in_two_playlists_goes_to_the_right_one(tmp_path):
    a = touch(tmp_path / "new" / "Playlist A" / "01.mp3")
    b = touch(tmp_path / "new" / "Playlist B" / "01.mp3")
    old = tmp_path / "old"
    got = library.find_moved([("b", str(old / "Playlist B" / "01.mp3"), 0),
                              ("a", str(old / "Playlist A" / "01.mp3"), 0)], str(tmp_path / "new"))
    assert got == {"a": a, "b": b}


def test_size_decides_when_the_folders_say_nothing(tmp_path):
    touch(tmp_path / "new" / "x" / "clip.mp4", size=5)
    right = touch(tmp_path / "new" / "y" / "clip.mp4", size=99)
    got = library.find_moved([(1, str(tmp_path / "old" / "clip.mp4"), 99)], str(tmp_path / "new"))
    assert got == {1: right}


def test_a_file_another_row_shows_is_never_taken_and_none_is_given_twice(tmp_path):
    taken = touch(tmp_path / "new" / "clip.mp4")
    assert library.find_moved([(1, str(tmp_path / "old" / "clip.mp4"), 0)], str(tmp_path / "new"),
                              known_paths=[taken]) == {}
    got = library.find_moved([(1, str(tmp_path / "old1" / "clip.mp4"), 0),
                              (2, str(tmp_path / "old2" / "clip.mp4"), 0)], str(tmp_path / "new"))
    assert list(got.values()) == [taken]


def test_names_match_whatever_their_case_and_a_wrong_folder_finds_nothing(tmp_path):
    f = touch(tmp_path / "new" / "Clip.MP4")
    assert library.find_moved([(1, str(tmp_path / "old" / "clip.mp4"), 0)], str(tmp_path / "new")) == {1: f}
    assert library.find_moved([(1, str(tmp_path / "old" / "clip.mp4"), 0)], str(tmp_path / "nope")) == {}
    assert library.find_moved([], str(tmp_path / "new")) == {}


def test_a_windows_path_is_read_on_any_system():
    assert library._parts(r"C:\Users\Omar\Downloads\VidGrab\x.mp4")[-2:] == ["vidgrab", "x.mp4"]


# ----------------------------------------------------------------------------- the Api
@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.delenv("VIDGRAB_SMOKE", raising=False)
    from vidgrab import config, history, webapp
    data = tmp_path / "appdata" / "VidGrab"
    data.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(config, "_PATH", str(data / "settings.json"))
    monkeypatch.setattr(history, "_PATH", str(data / "history.json"))
    s = config.load()
    s["download_dir"] = str(tmp_path / "old")
    s["check_updates"] = False
    s["language"] = "en"
    config.save(s)
    old = tmp_path / "old"
    saved = []
    for i, name in enumerate(["a.mp4", os.path.join("Playlist", "b.mp3"), "c.mp4", "d.mp4"]):
        saved.append({"id": f"j{i}", "url": f"https://example.com/{i}", "mode": "video", "quality": "best",
                      "playlist": False, "out_dir": str(old), "title": name, "status": "done",
                      "percent": 100.0, "filepath": str(old / name), "size_text": "10 B",
                      "filename": "", "done_at": "2026-12-20 10:00", "thumb": "",
                      "badge": "MP4", "board": i % 2 == 0})
    (data / "history.json").write_text(json.dumps(saved), encoding="utf-8")
    # the folder was moved, and one file renamed on the way
    new = tmp_path / "D" / "Moved"
    for name in ["a.mp4", os.path.join("Playlist", "b.mp3"), "c.mp4"]:
        touch(new / name)
    touch(new / "d (renamed).mp4")
    touch(new / "already here.mp4")
    a = webapp.Api()
    a.pump.send = lambda batch: None
    a.new = new
    a.data = data
    yield a
    a._close_down()


def statuses(api):
    return {it["title"]: it["status"] for it in api.library_list("", "all", "all", "newest", 100)["items"]}


def test_find_files_brings_the_moved_rows_back_and_keeps_them(api, monkeypatch):
    assert set(statuses(api).values()) == {"missing"}
    picked = []
    monkeypatch.setattr(api, "_dialog", lambda kind, **kw: picked.append((kind, kw)) or str(api.new.parent))
    r = api.library_find_files()
    assert picked[0][0] == "folder"
    assert r["found"] == 3 and r["missing"] == 4 and r["left"] == 1
    st = statuses(api)
    assert st["a.mp4"] == st["c.mp4"] == st[os.path.join("Playlist", "b.mp3")] == "present"
    assert st["d.mp4"] == "missing"
    # saved at once: a restart reads the new places
    saved = {d["id"]: d["filepath"] for d in json.loads((api.data / "history.json").read_text(encoding="utf-8"))}
    assert saved["j0"] == str(api.new / "a.mp4")
    assert saved["j1"] == str(api.new / "Playlist" / "b.mp3")
    # the folder is remembered, so its other videos show in the library from now on
    assert api.settings["library_folders"] == [os.path.normpath(str(api.new.parent))]


def test_find_file_on_a_row_takes_a_renamed_file(api, monkeypatch):
    target = str(api.new / "d (renamed).mp4")
    monkeypatch.setattr(api, "_dialog", lambda kind, **kw: target if kind == "open" else None)
    r = api.library_find_file("j3")
    assert r["ok"] is True
    assert r["also"] == 3          # the others moved with it were found in the same folder
    st = statuses(api)
    assert set(st.values()) == {"present"}


def test_cancelling_the_picker_changes_nothing(api, monkeypatch):
    monkeypatch.setattr(api, "_dialog", lambda kind, **kw: None)
    assert api.library_find_files() is None
    assert api.library_find_file("j3") is None
    assert set(statuses(api).values()) == {"missing"}
    assert api.settings.get("library_folders") == []


def test_the_picker_opens_at_a_folder_that_exists(api, tmp_path):
    assert os.path.isdir(api._find_start_dir())
    assert api._find_start_dir() == str(tmp_path)        # the download folder is gone: its parent
