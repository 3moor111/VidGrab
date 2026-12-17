"""A second download with a name already in the folder is saved as "name (2)", not skipped."""
import os
import pathlib
import sys

import yt_dlp

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from vidgrab import engine  # noqa: E402


def _name(tmp_path, job, info):
    opts = {"paths": {"home": str(tmp_path)},
            "outtmpl": {"default": "%(playlist_index&{} - |)s" + engine._name_template(job.filename)},
            "quiet": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        pp = engine._new_name_pp(job)
        pp.set_downloader(ydl)
        _, out = pp.run(dict(info))
        return os.path.basename(ydl.prepare_filename(out))


def _job(tmp_path, **kw):
    return engine.Job(url="http://x/v", mode="video", quality="best", playlist=False,
                      out_dir=str(tmp_path), **kw)


INFO = {"id": "v", "title": "Big", "ext": "mp4"}


def test_free_name_is_kept(tmp_path):
    assert _name(tmp_path, _job(tmp_path), INFO) == "Big.mp4"


def test_taken_name_gets_a_number(tmp_path):
    (tmp_path / "Big.mp4").write_bytes(b"old")
    assert _name(tmp_path, _job(tmp_path), INFO) == "Big (2).mp4"
    (tmp_path / "Big (2).mp4").write_bytes(b"old")
    assert _name(tmp_path, _job(tmp_path), INFO) == "Big (3).mp4"


def test_other_extension_counts_and_case_is_ignored(tmp_path):
    (tmp_path / "big.mp3").write_bytes(b"old")      # an audio download replaced the old MP3
    assert _name(tmp_path, _job(tmp_path), INFO) == "Big (2).mp4"


def test_typed_name_gets_a_number_too(tmp_path):
    (tmp_path / "Lecture 1.mp4").write_bytes(b"old")
    assert _name(tmp_path, _job(tmp_path, filename="Lecture 1"), INFO) == "Lecture 1 (2).mp4"


def test_own_file_is_not_renamed(tmp_path):
    own = tmp_path / "Big.mp4"
    own.write_bytes(b"mine")
    assert _name(tmp_path, _job(tmp_path, filepath=str(own)), INFO) == "Big.mp4"


def test_playlist_items_keep_their_names(tmp_path):
    (tmp_path / "1 - Big.mp4").write_bytes(b"done before a restart")
    assert _name(tmp_path, _job(tmp_path), {**INFO, "playlist_index": 1}) == "1 - Big.mp4"
