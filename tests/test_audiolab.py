"""Audio lab, against the real ffmpeg (skipped where there is none)."""
import os
import subprocess
import threading

import pytest

from vidgrab import audiolab as lab
from vidgrab import engine

FF = engine.find_ffmpeg()
needs_ff = pytest.mark.skipif(not FF, reason="no ffmpeg on this machine")

SRC_FORMATS = ["mp3", "wav", "flac", "ogg", "opus", "m4a", "aac", "wma", "aiff", "mka"]


def _make(tmp_path, ext, secs=12, rate=44100):
    p = str(tmp_path / f"tone.{ext}")
    # noise for the lossless ones: a pure tone compresses to nothing and says nothing about sizes
    gen = (f"anoisesrc=duration={secs}:sample_rate={rate}:amplitude=0.3" if ext in ("wav", "flac", "aiff")
           else f"sine=frequency=440:duration={secs}:sample_rate={rate}")
    cmd = [FF, "-v", "error", "-y", "-f", "lavfi", "-i", gen]
    if ext in ("mp3", "m4a", "aac", "ogg", "opus", "wma"):
        cmd += ["-b:a", "192k"]
    subprocess.run(cmd + [p], check=True)
    return p


def _dur(p):
    return lab.info(FF, p)["duration"]


# ---------------------------------------------------------------- pure
def test_split_plan_is_equal_and_covers_everything():
    for n in (2, 3, 4):
        plan = lab.split_plan(10.0, n)
        assert len(plan) == n and plan[0][0] == 0
        assert plan[-1][0] + plan[-1][1] == pytest.approx(10.0, abs=1e-3)
        for (s1, l1), (s2, _) in zip(plan, plan[1:]):
            assert s1 + l1 == pytest.approx(s2, abs=2e-3)


def test_split_plan_refuses_unknown_length():
    with pytest.raises(lab.AudioLabError):
        lab.split_plan(0, 2)


def test_compress_target_keeps_lossy_format_and_never_raises_bitrate():
    assert lab.compress_target(".mp3", "small", 320) == ("mp3", 96)
    assert lab.compress_target(".mp3", "light", 128) == ("mp3", 128)     # already lower: not raised
    assert lab.compress_target(".flac", "medium", None) == ("m4a", 128)   # lossless -> AAC
    assert lab.compress_target(".xyz", "tiny", None) == ("m4a", 64)


def test_unique_path_never_overwrites(tmp_path):
    a = tmp_path / "x.mp3"
    a.write_bytes(b"1")
    b = lab.unique_path(str(a))
    assert b != str(a) and b.endswith("x (2).mp3")


def test_parse_info():
    t = "Duration: 00:01:02.50, start: 0, bitrate: 130 kb/s\n  Stream #0:0: Audio: mp3, 44100 Hz, stereo, fltp, 128 kb/s"
    assert lab.parse_info(t) == {"duration": 62.5, "has_audio": True, "bitrate": 128, "codec": "mp3",
                                 "sample_rate": 44100, "channels": "stereo", "has_video": False}
    assert lab.parse_info("Duration: N/A")["has_audio"] is False
    v = ("Duration: 00:00:10.00, start: 0, bitrate: 900 kb/s\n  Stream #0:0: Video: h264, yuv420p\n"
         "  Stream #0:1(und): Audio: aac (LC) (mp4a / 0x6134706D), 48000 Hz, mono, fltp\n")
    info = lab.parse_info(v)
    assert info["has_video"] and info["codec"] == "aac" and info["sample_rate"] == 48000
    assert info["channels"] == "mono" and info["bitrate"] is None     # a video's total is not the sound's


def test_split_plan_every_and_plan_for():
    assert lab.split_plan_every(62, 20) == [(0.0, 20), (20.0, 20), (40.0, 22.0)]   # a 2 s tail joins the last part
    assert lab.split_plan_every(70, 20)[-1] == (60.0, 10.0)
    assert len(lab.plan_for(600, every=60)) == 10
    assert len(lab.plan_for(600, parts=7)) == 7
    with pytest.raises(lab.AudioLabError):
        lab.plan_for(3 * 3600, every=300)            # 36 parts: too many
    with pytest.raises(lab.AudioLabError):
        lab.plan_for(600, parts=11)
    assert lab.estimate_size(60, 128) == 960000
    assert lab.fmt_time(65) == "1:05" and lab.fmt_time(3725) == "1:02:05"


@needs_ff
def test_split_one_part_only_and_every(tmp_path):
    src = _make(tmp_path, "mp3", secs=12)
    out = lab.split(FF, src, 4, only=[3])
    assert len(out) == 1 and out[0].endswith("(part 3 of 4).mp3")
    assert _dur(out[0]) == pytest.approx(3.0, abs=0.35)
    out = lab.split(FF, src, None, every=5)
    assert [os.path.basename(p) for p in out] == ["tone (part %d of 2).mp3" % i for i in (1, 2)] or len(out) == 2
    assert sum(_dur(p) for p in out) == pytest.approx(12.0, abs=0.4)
    with pytest.raises(lab.AudioLabError):
        lab.split(FF, src, 4, only=[5])


@needs_ff
def test_convert_takes_a_bitrate(tmp_path):
    src = _make(tmp_path, "wav", secs=6)
    hi = lab.convert(FF, src, "mp3", kbps=320)
    lo = lab.convert(FF, src, "mp3", kbps=128)
    assert os.path.getsize(hi) > os.path.getsize(lo) * 1.8


def test_sessions_round_trip_and_survive_a_broken_file(tmp_path):
    p = str(tmp_path / "audiolab.json")
    assert lab.load_sessions(p) == []
    items = [{"id": "a", "tool": "split"}, {"id": "b", "tool": "compress"}, {"nope": 1}]
    assert lab.save_sessions(p, items)
    assert [d["id"] for d in lab.load_sessions(p)] == ["a", "b"]
    open(p, "w").write("{broken")
    assert lab.load_sessions(p) == []


# ---------------------------------------------------------------- real ffmpeg
@needs_ff
@pytest.mark.parametrize("ext", SRC_FORMATS)
@pytest.mark.parametrize("parts", [2, 3, 4])
def test_split_every_format_into_2_3_4(tmp_path, ext, parts):
    src = _make(tmp_path, ext)
    seen = []
    out = lab.split(FF, src, parts, progress=seen.append)
    assert len(out) == parts
    assert all(os.path.isfile(p) and p.endswith("." + ("m4a" if ext == "mka" else ext)) for p in out)   # exotic -> m4a
    total = sum(_dur(p) for p in out)
    assert total == pytest.approx(_dur(src), abs=0.6 + 0.1 * parts)   # a few frames, never whole recordings
    assert seen and seen[-1] == 1.0 and all(0 <= x <= 1 for x in seen)
    assert os.path.isfile(src)                                          # the original is untouched


@needs_ff
@pytest.mark.parametrize("ext", SRC_FORMATS)
@pytest.mark.parametrize("level", lab.LEVEL_NAMES)
def test_compress_every_format_at_every_level(tmp_path, ext, level):
    src = _make(tmp_path, ext, rate=48000)
    r = lab.compress(FF, src, level)
    assert os.path.isfile(r["path"]) and os.path.isfile(src)
    assert _dur(r["path"]) == pytest.approx(_dur(src), abs=1.0)   # AAC adds ~0.5 s of priming
    if ext in ("wav", "flac", "aiff"):                 # lossless in -> lossy m4a out, far smaller
        assert r["format"] == "m4a"
        assert r["after"] < r["before"]


@needs_ff
def test_levels_get_smaller_on_a_big_lossless_file(tmp_path):
    src = _make(tmp_path, "wav", secs=20)
    sizes = [lab.compress(FF, src, lv)["after"] for lv in lab.LEVEL_NAMES]
    assert sizes == sorted(sizes, reverse=True) and sizes[0] > sizes[-1]


@needs_ff
def test_a_file_below_the_level_is_not_made_bigger(tmp_path):
    src = str(tmp_path / "low.mp3")
    subprocess.run([FF, "-v", "error", "-y", "-f", "lavfi", "-i", "sine=duration=10", "-b:a", "48k", src], check=True)
    r = lab.compress(FF, src, "light")
    assert r["kbps"] <= 64


@needs_ff
@pytest.mark.parametrize("fmt", lab.CONVERT_NAMES)
def test_convert_a_video_to_every_audio_format(tmp_path, fmt):
    if not lab.has_encoder(FF, lab.FORMATS[fmt][1]):
        pytest.skip("this ffmpeg cannot write " + fmt)
    video = str(tmp_path / "clip.mp4")
    subprocess.run([FF, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=duration=6:size=160x120:rate=10",
                    "-f", "lavfi", "-i", "sine=duration=6", "-shortest", "-pix_fmt", "yuv420p", video], check=True)
    out = lab.convert(FF, video, fmt)
    assert out.endswith("." + lab.FORMATS[fmt][0]) and os.path.getsize(out) > 0
    assert _dur(out) == pytest.approx(6, abs=0.6)
    assert not lab.info(FF, out)["duration"] is None


@needs_ff
def test_split_a_video_gives_audio_parts(tmp_path):
    video = str(tmp_path / "clip.mkv")
    subprocess.run([FF, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=duration=9:size=160x120:rate=10",
                    "-f", "lavfi", "-i", "sine=duration=9", "-shortest", "-pix_fmt", "yuv420p", video], check=True)
    out = lab.split(FF, video, 3)
    assert len(out) == 3 and all(p.endswith(".m4a") for p in out)


@needs_ff
def test_a_silent_video_is_refused_with_a_message(tmp_path):
    video = str(tmp_path / "mute.mp4")
    subprocess.run([FF, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=duration=3:size=160x120:rate=10",
                    "-pix_fmt", "yuv420p", video], check=True)
    with pytest.raises(lab.AudioLabError, match="no sound"):
        lab.split(FF, video, 2)


@needs_ff
def test_a_missing_or_garbage_file_fails_cleanly(tmp_path):
    with pytest.raises(lab.AudioLabError):
        lab.compress(FF, str(tmp_path / "nope.mp3"), "small")
    junk = tmp_path / "junk.mp3"
    junk.write_bytes(b"not audio at all" * 50)
    with pytest.raises(lab.AudioLabError):
        lab.convert(FF, str(junk), "mp3")


@needs_ff
def test_cancel_leaves_no_partial_files(tmp_path):
    src = _make(tmp_path, "wav", secs=60)
    ev = threading.Event()
    ev.set()
    before = set(os.listdir(tmp_path))
    with pytest.raises(lab.Cancelled):
        lab.compress(FF, src, "small", cancel=ev)
    assert set(os.listdir(tmp_path)) == before


@needs_ff
def test_outputs_never_overwrite_existing_files(tmp_path):
    src = _make(tmp_path, "mp3")
    a = lab.split(FF, src, 2)
    b = lab.split(FF, src, 2)
    assert not set(a) & set(b)


# ---------------------------------------------------------------- the window (read as source: no display here)
import re as _re

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(name):
    return open(os.path.join(_ROOT, "vidgrab", name), encoding="utf-8").read()


def _view_source():
    return _read("ui.py").split("class AudioLabView")[1]


def test_the_tab_is_registered_built_and_shown_in_the_header():
    ui = _read("ui.py")
    assert 'for name in ("Settings", "Audio lab", "Download")' in ui
    assert 'self._build_audiolab(self._view("Audio lab"))' in ui
    assert "def _build_audiolab" in ui


def test_ffmpeg_work_never_runs_on_the_window_thread():
    v = _view_source()
    # reading the file, the job, and copying finished files elsewhere ("Save a copy…")
    assert v.count("threading.Thread(target=work, daemon=True)") == 3
    assert "subprocess" not in v and "audiolab.split(" in v
    # the worker reaches the window only through App._call
    work = v.split("def work():")[2].split("threading.Thread(target=work")[0]
    assert "self.app._call(" in work
    assert not _re.search(r"^\s+self\.(bar|status|go_btn|open_btn)\.", work, _re.M)   # no widget touched directly


def test_audio_lab_follows_the_apps_ui_rules():
    v = _view_source()
    assert "messagebox" not in v
    assert "parent=self.app" in v                       # the file dialog has a parent (test_ui_guards)
    assert "AskCard" not in v                           # nothing here deletes a user's file


def test_every_word_the_tab_and_the_lab_say_has_arabic():
    from vidgrab import i18n
    v = _view_source()
    words = set(_re.findall(r'\b(?:tr|T)\(\s*"([^"{}]*(?:\{\w+\}[^"]*)*)"', v))
    words |= set(_re.findall(r'"((?:Split|Compress|Convert) into|Level|Convert to|Equal parts[^"]*|Smaller file[^"]*|The sound of[^"]*)"', v))
    words |= set(_re.findall(r'AudioLabError\(\s*"([^"]+)"', _read("audiolab.py")))
    words |= {"Audio lab", "Light", "Medium", "Small", "Tiny", "Split", "Compress", "Convert"}
    words = {w for w in words if w.strip()}
    missing = sorted(w for w in words if w not in i18n.AR)
    assert not missing, missing


def test_the_button_becomes_cancel_while_a_job_runs():
    v = _view_source()
    assert 'text=T("Cancel")' in v and "self.cancel.set()" in v
