"""The pairing code copies the moment it is clicked, and a clipboard that says no is a word.

The widget itself needs tkinter, which this machine does not have, so the clipboard half is
exercised here through a stand-in with Tk's three methods, and the wiring is read out of ui.py.
"""
import pathlib

from vidgrab import clipboard

ROOT = pathlib.Path(__file__).resolve().parents[1]
UI = (ROOT / "vidgrab" / "ui.py").read_text(encoding="utf-8")
CLIP = (ROOT / "vidgrab" / "clipboard.py").read_text(encoding="utf-8")


class FakeTk:
    """The three clipboard methods Tk gives a widget, and a way to make any of them fail."""

    def __init__(self, fail=()):
        self.fail = set(fail)
        self.calls = []
        self.value = None

    def clipboard_clear(self):
        self.calls.append("clear")
        if "clear" in self.fail:
            raise RuntimeError("clipboard is locked by another program")

    def clipboard_append(self, text):
        self.calls.append("append")
        if "append" in self.fail:
            raise RuntimeError("clipboard is locked by another program")
        self.value = text

    def update_idletasks(self):
        self.calls.append("idle")
        if "idle" in self.fail:
            raise RuntimeError("no display")


def test_the_code_lands_on_the_clipboard():
    tk = FakeTk()
    assert clipboard.copy_text(tk, "481 920") is True
    assert tk.value == "481 920"
    assert tk.calls == ["clear", "append", "idle"]


def test_it_never_blocks_the_window():
    """update_idletasks drains idle work; update() would re-enter the event loop from a click."""
    assert "update_idletasks" in CLIP
    assert ".update()" not in CLIP


def test_a_locked_clipboard_is_an_answer_not_an_exception():
    for step in ("clear", "append"):
        tk = FakeTk(fail=[step])
        assert clipboard.copy_text(tk, "481 920") is False, step


def test_a_clipboard_that_cannot_be_published_still_counts():
    """update_idletasks failing means Tk could not drain idle work, not that nothing was copied."""
    tk = FakeTk(fail=["idle"])
    assert clipboard.copy_text(tk, "481 920") is True
    assert tk.value == "481 920"


def test_the_selection_fallback_runs_either_way():
    ran = []
    clipboard.copy_text(FakeTk(), "481 920", select=lambda: ran.append("ok"))
    clipboard.copy_text(FakeTk(fail=["clear"]), "481 920", select=lambda: ran.append("fail"))
    assert ran == ["ok", "fail"]


def test_nothing_to_copy_is_not_a_copy():
    tk = FakeTk()
    assert clipboard.copy_text(tk, "") is False
    assert clipboard.copy_text(tk, "   ") is False
    assert tk.calls == []


def test_the_two_words_it_shows():
    assert clipboard.confirmation(True) == "Copied"
    assert clipboard.confirmation(False) == "Couldn't copy"


def test_the_code_itself_is_the_thing_you_click():
    assert "class CodeChip" in UI
    assert 'self.entry.bind("<Button-1>", lambda e: self.copy())' in UI
    assert "CodeChip(line, self.app, self._code(), f)" in UI      # the first-run guide
    assert "CodeChip(self, app, code, f)" in UI                   # the settings card
    # the digits only: "123 456" pasted into the popup is not a code
    assert "clipboard.copy_text(self.app, digits, select=self._select)" in UI
    assert "state=\"readonly\"" in UI                  # and it can still be copied by hand
    assert "cursor=\"hand2\"" in UI


def test_the_confirmation_cannot_move_the_card():
    """It is placed over the code, not packed next to it: nothing reflows under the pointer."""
    chip = UI.split("class CodeChip")[1].split("class AskCard")[0]
    assert 'self.note.place(relx=0.5, rely=0.5, anchor="center", relwidth=1, relheight=1)' in chip
    assert "place_forget" in chip
    assert "self.note.pack(" not in chip
    assert "self.after(1200, self._hide)" in chip


def test_the_settings_card_carries_the_same_code_widget():
    assert 'def _confirm(self, title, body, ok_text, cancel_text, on_ok, code=""):' in UI
    assert "code=code)" in UI
    assert "self.chip = CodeChip(self, app, code, f)" in UI
    # the old sentence with the code typed into it is gone
    assert "    {code[:3]} {code[3:]}" not in UI


def test_the_copy_button_still_works():
    # the guide's code is copied by clicking it; the folder path and the page have Copy buttons
    assert "def _copy_btn(self, master, text, label=None):" in UI
    assert "clipboard.copy_text(" in UI.split("def _copy_btn")[1].split("\n    def ")[0]
