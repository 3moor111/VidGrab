"""The library shows every download, not only what is still on the board."""
import importlib
import os

import pytest


@pytest.fixture
def hist(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    from vidgrab import history
    history = importlib.reload(history)
    monkeypatch.setattr(history, "_PATH", str(tmp_path / "history.json"))
    return history


def _done(engine, path, title="clip"):
    j = engine.Job(url="https://example.com/v", mode="video", quality="best", playlist=False,
                   out_dir=os.path.dirname(path), title=title)
    j.status, j.filepath, j.percent = "done", path, 100.0
    return j


def test_archive_round_trip_keeps_board_and_library_apart(hist, tmp_path):
    from vidgrab import engine
    on_board = _done(engine, str(tmp_path / "a.mp4"), "on board")
    cleared = _done(engine, str(tmp_path / "b.mp4"), "cleared")
    hist.write(hist.snapshot([(on_board, "MP4")], [(cleared, "MP4")]))
    assert [(j.title, b) for j, b in hist.load()] == [("on board", "MP4")]
    everything = [(j.title, flag) for j, _, flag in hist.load_all()]
    assert everything == [("cleared", False), ("on board", True)]


def test_old_history_without_flag_is_all_board(hist, tmp_path):
    import json
    (tmp_path / "history.json").write_text(json.dumps([{"id": "x", "url": "u", "status": "done", "mode": "video", "quality": "best", "playlist": False, "out_dir": "o",
                                                        "filepath": "f", "percent": 100}]))
    assert [flag for *_, flag in hist.load_all()] == [True]


def test_board_overflow_goes_to_library_not_away(hist, tmp_path, monkeypatch):
    from vidgrab import engine
    monkeypatch.setattr(hist, "LIMIT", 2)
    jobs = [_done(engine, str(tmp_path / f"{i}.mp4"), str(i)) for i in range(4)]
    out = hist.snapshot([(j, "MP4") for j in jobs])
    assert len(out) == 4
    assert [d.get("board", True) for d in out] == [False, False, True, True]


def test_scan_finds_media_not_known(tmp_path):
    from vidgrab import library
    (tmp_path / "known.mp4").write_bytes(b"x" * 10)
    (tmp_path / "song.mp3").write_bytes(b"x" * 2048)
    (tmp_path / "notes.txt").write_text("no")
    sub = tmp_path / "playlist"
    sub.mkdir()
    (sub / "ep1.mkv").write_bytes(b"x")
    found = library.scan_folders([str(tmp_path), str(tmp_path)], [str(tmp_path / "known.mp4")])
    names = sorted(os.path.basename(j.filepath) for j, _ in found)
    assert names == ["ep1.mkv", "song.mp3"]
    song = next(j for j, _ in found if j.filepath.endswith("song.mp3"))
    assert song.mode == "audio" and song.size_text == "2.0 KB" and song.title == "song"
    item = library.item_of(song, "MP3")
    assert item.status == library.PRESENT and item.url == ""


def test_scan_missing_folder_is_empty():
    from vidgrab import library
    assert library.scan_folders(["/no/such/folder"]) == []
