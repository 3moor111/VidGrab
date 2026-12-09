"""Guards for the UI/UX round: each one pins the code shape of a defect that was fixed.

They cannot prove what the window looks like (there is no display here, and no tkinter in
this build environment); they prove the mechanism cannot come back by accident.
"""
import pathlib
import re

UI = pathlib.Path(__file__).resolve().parents[1] / "vidgrab" / "ui.py"
THEME = pathlib.Path(__file__).resolve().parents[1] / "vidgrab" / "theme.py"


def src(path):
    return path.read_text(encoding="utf-8")


def test_settle_never_pumps_input_events():
    t = src(THEME)
    body = t.split("def settle(")[1].split("\ndef ")[0]
    flags = [l for l in body.splitlines() if l.strip().startswith("flags =")]
    assert flags and "IDLE_EVENTS" in flags[0]
    assert "WINDOW_EVENTS" not in flags[0], "settle must not dispatch the user's queued clicks"


def test_board_keeps_insertion_order():
    u = src(UI)
    assert "sorted(self.rows, key=lambda r: r.seq)" in u
    assert "_ORDER" not in u, "the board must not re-sort itself by status"


def test_board_add_can_defer_the_repack():
    u = src(UI)
    assert "def add(self, job, badge, defer=False):" in u
    assert "def commit(self):" in u
    restore = u.split("def _restore_history(")[1].split("\n    def ")[0]
    assert "defer=True" in restore and "board.commit()" in restore


def test_scrollbar_column_is_constant():
    u = src(UI)
    sync = u.split("def _sync_scrollbar(")[1].split("\n    def ")[0]
    assert "grid_remove()" not in sync


def test_no_native_message_boxes():
    u = src(UI)
    assert "messagebox" not in u, "the system's white message box is not used"
    assert "AskCard" in u


def test_filedialog_gets_a_parent():
    u = src(UI)
    for call in re.findall(r"filedialog\.askdirectory\((?:[^()]|\([^()]*\))*\)", u):
        assert "parent=" in call, call


def test_appearance_switch_hides_the_window_first():
    u = src(UI)
    body = u.split("def _set_appearance(")[1].split("\n    def ")[0]
    assert '"-alpha", 0.0' in body and '"-alpha", 1.0' in body
    assert "after=self._set_appearance" in u


def test_no_probe_while_typing():
    u = src(UI)
    typed = u.split("def _on_link_typed(")[1].split("\n    def ")[0]
    assert "_auto_preview" not in typed, "typing must not start a network read"
    assert 'bind("<FocusOut>"' in u


def test_drawn_controls_are_rescaled():
    u = src(UI)
    for cls in ("_CanvasControl", "Mark", "Hairline"):
        assert "def rescale(self, sc):" in u.split("class " + cls)[1].split("\nclass ")[0]
    assert "_rescale_drawn(sc)" in u


def test_name_field_keeps_what_was_typed():
    u = src(UI)
    sync = u.split("def _sync_name(")[1].split("\n    def ")[0]
    assert '_set_name("")' not in sync


def test_links_are_shape_checked_before_a_job():
    u = src(UI)
    assert "def _link_shape_ok(" in u
    body = u.split("def _start_downloads(")[1].split("\n    def ")[0]
    assert "_link_shape_ok(u)" in body
