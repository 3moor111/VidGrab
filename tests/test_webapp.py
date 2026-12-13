"""The web window's Python side (vidgrab/webapp.py), with no window and no pywebview.

The page itself is driven in Chromium by tools/webui-check.mjs (see .github/workflows/
webui-check.yml); these tests hold the contract it relies on: what the Api returns and which
events the Pump sends, in which order.
"""
import json
import pathlib
import re
import threading
import time

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.delenv("VIDGRAB_SMOKE", raising=False)
    from vidgrab import config, webapp
    s = config.load()
    s["download_dir"] = str(tmp_path / "Downloads")
    s["check_updates"] = False
    s["language"] = "en"
    config.save(s)
    a = webapp.Api()
    sent = []
    a.pump.send = sent.append
    a.sent = sent
    yield a
    a._close_down()


def events(a, kind, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        found = [d for batch in a.sent for k, d in batch if k == kind]
        if found:
            return found
        time.sleep(0.02)
    return []


# ----------------------------------------------------------------------------- the pump
def test_pump_keeps_only_the_newest_state_of_a_row_and_batches():
    from vidgrab.webapp import Pump
    got, gate = [], threading.Event()

    def send(batch):
        got.append(batch)
        gate.set()
    p = Pump(send, hz=5)
    try:
        for pct in range(10):
            p.job("a", {"id": "a", "percent": pct})
        gate.wait(2)
        jobs = [d for b in got for k, d in b if k == "jobs"]
        assert jobs and jobs[0] == [{"id": "a", "percent": 9}]
    finally:
        p.stop()


def test_pump_drops_a_pending_state_of_a_removed_row():
    """A newer state sent after "row-removed" would draw the row again."""
    from vidgrab.webapp import Pump
    got, gate = [], threading.Event()
    p = Pump(lambda b: (got.append(b), gate.set()), hz=5)
    try:
        with p._lock:                       # both land in the same batch
            p._jobs["a"] = {"id": "a"}
        p.emit("row-removed", "a")
        gate.wait(2)
        flat = [k for b in got for k, _ in b]
        assert "row-removed" in flat and "jobs" not in flat
    finally:
        p.stop()


def test_pump_latest_kinds_keep_the_newest_only():
    from vidgrab.webapp import Pump
    got, gate = [], threading.Event()
    p = Pump(lambda b: (got.append(b), gate.set()), hz=5)
    try:
        with p._lock:
            p._latest["player"] = {"pos": 1}
            p._latest["player"] = {"pos": 2}
        p._wake.set()
        gate.wait(2)
        assert [d for b in got for k, d in b if k == "player"] == [{"pos": 2}]
    finally:
        p.stop()


# ----------------------------------------------------------------------------- the Api
def test_boot_gives_the_page_what_it_draws_from(api):
    b = api.boot()
    for key in ("version", "lang", "strings", "settings", "rows", "extension", "lab", "speeds", "fits",
                "browsers", "video_qualities", "audio_qualities", "player", "smoke"):
        assert key in b, key
    assert b["smoke"] is False
    assert set(b["lab"]) >= {"formats", "parts", "every", "kbps", "levels", "lossless", "out_dir"}
    json.dumps(b)                            # everything crosses to the page as JSON


def test_settings_only_take_the_keys_the_page_may_change(api):
    assert api.set_setting("animations", "off") is True
    assert api.settings["animations"] == "off"
    assert api.set_setting("download_dir", "/somewhere") is False
    assert api.set_setting("concurrent", 99) is True and api.settings["concurrent"] == 5


def test_download_flags_an_empty_box_and_a_bad_link(api):
    assert api.download("", "video", "best", False, "") == {"ok": False, "flash": True}
    r = api.download("not a link at all", "video", "best", False, "")
    assert r["ok"] is False


def test_qualities_are_label_value_pairs_with_best_first(api):
    q = api.qualities()
    assert q["video"][0][1] == 0 and q["real"] is False
    assert all(isinstance(v, int) for _, v in q["video"] + q["audio"])


def test_library_list_shape(api):
    r = api.library_list("", "all", "all", "newest", 40)
    assert set(r) >= {"items", "shown", "total", "all", "counts"}


def test_lab_plan_sizes_and_levels(api):
    r = api.lab_plan(600, "parts", 3, 10, 6_000_000, "MP3", 128)
    assert len(r["plan"]) == 3
    assert set(r["levels"]) == {"light", "medium", "small", "tiny"}


def test_page_errors_are_logged_and_counted(api, caplog):
    api.log_error("TypeError: boom")
    assert api._page_errors == ["TypeError: boom"]
    assert "boom" in caplog.text


def test_smoke_report_does_nothing_outside_a_smoke_run(api):
    assert api.smoke_report({"x": 1}) is False


# ----------------------------------------------------------------------------- the page
WEB = ROOT / "vidgrab" / "webui"


def test_every_id_the_script_looks_up_exists_or_is_built_by_it():
    js = (WEB / "app.js").read_text(encoding="utf-8")
    html = (WEB / "index.html").read_text(encoding="utf-8")
    ids = set(re.findall(r'id="([^"]+)"', html)) | set(re.findall(r'\.id = "([^"]+)"', js))
    used = set(re.findall(r'\$\("#([\w-]+)', js))
    assert used <= ids, used - ids


def test_every_api_call_in_the_page_exists_in_python():
    from vidgrab.webapp import Api
    js = (WEB / "app.js").read_text(encoding="utf-8")
    called = set(re.findall(r'\bcall\("(\w+)"', js))
    assert called, "no calls found"
    missing = {n for n in called if not callable(getattr(Api, n, None))}
    assert not missing, missing


def test_every_event_python_sends_has_a_handler_in_the_page():
    js = (WEB / "app.js").read_text(encoding="utf-8")
    py = (ROOT / "vidgrab" / "webapp.py").read_text(encoding="utf-8")
    sent = set(re.findall(r'pump\.(?:emit|latest)\("([\w-]+)"', py)) | {"jobs"}
    handled = set(re.findall(r'"?([\w-]+)"?: ', js[js.index("const handlers"):js.index("function recv")]))
    assert sent <= handled, sent - handled


def test_the_page_words_have_arabic():
    from vidgrab import i18n
    html = (WEB / "index.html").read_text(encoding="utf-8")
    keys = set(re.findall(r'data-(?:t|ph)="([^"]*)"', html))
    missing = sorted(k for k in keys if k not in i18n.AR)
    assert not missing, missing


def test_motion_is_transform_and_opacity_only():
    """Every transition in the page moves only what the compositor can move on its own."""
    css = (WEB / "style.css").read_text(encoding="utf-8")
    layout = re.compile(r"\b(width|height|top|left|right|bottom|margin[\w-]*|padding[\w-]*|max-height|max-width)\s+\d")
    lines = [ln for ln in css.splitlines() if "layout-ok" not in ln]      # the preview card, on purpose
    bad = [m.group(0) for t in re.findall(r"transition:\s*([^;]+);", "\n".join(lines)) for m in layout.finditer(t)]
    assert not bad, bad


def test_the_still_switch_stops_every_animation():
    css = (WEB / "style.css").read_text(encoding="utf-8")
    assert re.search(r"\.still \*[^{]*\{[^}]*animation: none !important", css)
    assert re.search(r"\.still \*[^{]*\{[^}]*transition: none !important", css)


def test_whats_new_cards_have_arabic_and_art():
    from vidgrab import i18n
    js = (WEB / "app.js").read_text(encoding="utf-8")
    block = js[js.index("const WHATS_NEW = ["):js.index("];", js.index("const WHATS_NEW = ["))]
    cards = re.findall(r'\["([\d.]+)", "(\w+)", "((?:[^"\\]|\\.)*)", "((?:[^"\\]|\\.)*)"\]', block)
    assert len(cards) >= 6
    assert cards[0][0] == __import__("vidgrab").APP_VERSION   # the newest version's cards come first
    art = js[js.index("const ART = {"):js.index("const WHATS_NEW")]
    for _version, key, title, text in cards:
        assert f"{key}:" in art, key
        assert title in i18n.AR and text in i18n.AR, title
    for k in ("WHAT'S NEW · VERSION {v}", "What's new in VidGrab", "Show",
              "What changed in this version, with a picture for each."):
        assert k in i18n.AR, k


def test_whats_new_seen_is_kept(api):
    assert "whats_new_seen" in api.boot()["settings"]
    assert api.set_setting("whats_new_seen", "0.1.14") is not False
    assert api.settings["whats_new_seen"] == "0.1.14"
