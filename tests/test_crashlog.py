"""A run that ended without closing normally is reported at the next start."""
import logging
import os
import pathlib
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from vidgrab import config, crashlog  # noqa: E402


def _logs():
    return os.path.join(config.app_data_dir(), "logs")


def test_normal_run_leaves_no_marker():
    crashlog.start("9.9.9")
    mine = os.path.join(_logs(), f"running-{os.getpid()}.txt")
    assert os.path.isfile(mine)
    crashlog.stop()
    assert not os.path.isfile(mine)


def test_dead_run_is_reported(caplog, monkeypatch):
    os.makedirs(_logs(), exist_ok=True)
    stale = os.path.join(_logs(), "running-999999.txt")
    with open(stale, "w", encoding="utf-8") as f:
        f.write(f"pid=999999\nstarted={time.time() - 60:.0f}\nversion=0.2.3\n")
    monkeypatch.setattr(crashlog, "_alive", lambda pid: pid == os.getpid())
    with caplog.at_level(logging.ERROR, logger="vidgrab.crash"):
        crashlog.start("0.2.4")
        for t in list(__import__("threading").enumerate()):
            if t.name == "crash-report":
                t.join(30)
    crashlog.stop()
    assert "ended without closing normally" in caplog.text
    assert "0.2.3" in caplog.text
    assert not os.path.isfile(stale)
