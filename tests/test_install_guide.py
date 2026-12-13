"""The first-run extension guide: which browsers are covered, and what they are told.

The window itself needs tkinter, which this machine does not have, so the layout is checked by
reading ui.py and everything else is checked by running it: the browser list, the steps, the
Arabic, the detection and the first-run flag are all plain functions in install_guide.py.
"""
import os
import pathlib
import re

import pytest

from vidgrab import config, i18n, install_guide as g

ROOT = pathlib.Path(__file__).resolve().parents[1]
UI = (ROOT / "vidgrab" / "ui.py").read_text(encoding="utf-8")


def test_only_browsers_whose_steps_work_are_listed():
    keys = [b["key"] for b in g.BROWSERS]
    assert keys == ["chrome", "edge", "brave", "opera", "opera_gx", "vivaldi", "yandex", "arc",
                    "chromium", "firefox"]
    for b in g.BROWSERS:
        if b["family"] == "chromium":
            assert b["page"].endswith("://extensions"), b
            assert b["dev"] == "Developer mode" and b["load"] == "Load unpacked", b
        else:
            assert b["page"].startswith("about:"), b


def test_every_chromium_browser_gets_its_own_address_and_the_same_flow():
    chrome = g.steps("chrome")
    assert len(chrome) == 4                                       # short: four steps
    assert [s["action"] for s in chrome] == ["path", "page", "", "code"]
    for key in g.chromium_keys():
        assert g.steps(key) == chrome, key                       # one flow, one place to fix it
        assert g.fields_for(key)["page"] == g.BY_KEY[key]["page"]
    assert g.fields_for("chrome")["page"] == "chrome://extensions"
    assert g.fields_for("edge")["page"] == "edge://extensions"


def test_firefox_is_told_the_truth_instead_of_being_given_steps():
    lines = " ".join(s["title"] + " " + s["body"] for s in g.steps("firefox")).lower()
    assert "not covered yet" in lines
    assert "load unpacked" not in lines and "developer mode" not in lines.lower()
    assert g.steps("firefox") != g.steps("chrome")


def test_the_steps_name_the_folder_the_code_and_the_browser_page():
    chrome = " ".join(s["title"] + " " + s["body"] for s in g.steps("chrome"))
    assert "{path}" in chrome and "{code}" in chrome and "{name}" in chrome
    text = " ".join(g.guide_lines("chrome", "123456", r"C:\Users\o\AppData\Roaming\VidGrab\extension"))
    assert r"C:\Users\o\AppData\Roaming\VidGrab\extension" in text     # the exact folder, to copy
    assert "Chrome" in text and "123 456" in text
    assert "zip" not in text.lower()          # the app's zip never had the folder it named


def test_every_step_has_arabic_behind_it():
    """An English string in the Arabic window is a bug: the keys must exist in the table."""
    i18n.set_language("ar")
    try:
        for key in [b["key"] for b in g.BROWSERS]:
            for step in g.steps(key):
                for text in (step["title"], step["body"]):
                    if re.fullmatch(r"\{[a-z]+\}", text):
                        continue                      # the body is the code or the address itself
                    assert text in i18n.AR, text
        for text in ("Install the browser extension", "Copied", "Copy", "Open folder", "Your browser",
                     "More browsers", "Got it", "Install guide", "Developer mode", "Load unpacked",
                     "No VidGrab icon? Click the puzzle piece in the toolbar and pin it.",
                     "Four steps, one time only. Then a download button appears on videos in your browser.",
                     "The code changes when VidGrab closes. A new one comes from Settings.",
                     "This copy of VidGrab doesn't carry the extension. Download it again from the "
                     "releases page."):
            assert text in i18n.AR, text
    finally:
        i18n.set_language("en")


def test_the_fields_always_fill_in():
    for key in [b["key"] for b in g.BROWSERS]:
        flds = g.fields_for(key, "123456")
        for step in g.steps(key):
            step["title"].format(**flds)          # raises KeyError if a field is missing
            step["body"].format(**flds)


def test_a_browser_found_on_this_computer_goes_first():
    # installed() expands %ProgramFiles% and friends before it checks, so the fake disk holds
    # the expanded paths (on Windows they differ from the raw ones).
    fake = {os.path.expandvars(g.BY_KEY["chrome"]["paths"][0]),
            os.path.expandvars(g.BY_KEY["vivaldi"]["paths"][0])}
    found = g.installed(exists=lambda p: p in fake, platform="win32")
    assert found == ["chrome", "vivaldi"]
    primary, rest = g.sections(found)
    assert primary == ["chrome", "vivaldi"]
    assert rest == ["edge", "brave", "opera", "opera_gx", "yandex", "arc", "chromium", "firefox"]


def test_nowhere_else_does_it_guess():
    assert g.installed(exists=lambda p: True, platform="linux") == []
    assert g.installed(exists=lambda p: True, platform="darwin") == []
    primary, rest = g.sections([])
    assert primary == ["chrome", "edge"] and "firefox" in rest


def test_a_path_that_raises_is_not_a_crash():
    def boom(path):
        raise OSError("no access")
    assert g.installed(exists=boom, platform="win32") == []


def test_the_code_is_shown_the_way_he_types_it():
    assert g.code_text("123456") == "123 456"
    assert g.code_text("123 456") == "123 456"
    assert g.code_text("") == ""
    assert g.code_text("12345") == "12345"


def test_the_guide_comes_once_and_a_setting_remembers_it():
    assert config.DEFAULTS[g.SEEN_KEY] is False
    assert g.is_first_run({}) is True
    assert g.is_first_run({g.SEEN_KEY: False}) is True
    assert g.is_first_run({g.SEEN_KEY: True}) is False


def test_the_window_shows_it_first_run_and_keeps_the_way_back():
    assert "class ExtensionGuideCard" in UI
    assert "install_guide.is_first_run(self.settings)" in UI
    assert "self.app._set(install_guide.SEEN_KEY, True)" in UI
    assert "text_button(f, T(\"Install guide\"), self._show_guide" in UI
    assert "self._guide_if_new" in UI
    # a sheet in the window, not a modal: nothing grabs the pointer
    assert "grab_set" not in UI
    assert "install_guide.ensure_copy(config.app_data_dir())" in UI


def test_it_touches_nothing_but_the_paths_it_is_asked_about():
    src = (ROOT / "vidgrab" / "install_guide.py").read_text(encoding="utf-8")
    for net in ("urllib", "requests", "socket", "http.client"):
        assert net not in src, net
    assert "os.path.exists" in src          # the only disk question, and it is injectable


def test_the_extension_is_copied_where_the_guide_says_and_kept_up_to_date(tmp_path):
    src = tmp_path / "src"
    (src / "icons").mkdir(parents=True)
    (src / "manifest.json").write_text('{"version": "1"}')
    (src / "icons" / "a.png").write_bytes(b"png")
    data = tmp_path / "data"
    out = g.ensure_copy(str(data), str(src))
    assert out == g.extension_dir(str(data)) == str(data / "extension")
    assert (data / "extension" / "icons" / "a.png").read_bytes() == b"png"
    # same files: left alone; a new version: the same folder gets the new files
    assert g.ensure_copy(str(data), str(src)) == out
    (src / "manifest.json").write_text('{"version": "2"}')
    assert g.ensure_copy(str(data), str(src)) == out
    assert "2" in (data / "extension" / "manifest.json").read_text()
    assert g.ensure_copy(str(data), "") == ""


def test_the_repo_carries_the_extension_and_the_build_ships_it():
    assert g.bundled_dir() == str(ROOT / "extension")
    build = (ROOT / "build.ps1").read_text(encoding="utf-8")
    assert '--add-data "$root\\extension;extension"' in build
