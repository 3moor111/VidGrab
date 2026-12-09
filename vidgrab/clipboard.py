"""Putting text on the clipboard from the window's own thread, and surviving when it says no.

Tk owns the clipboard while the app is running, so the call has to happen on the Tk thread: a
background thread doing it is the classic way to hang a Windows window. Nothing here blocks:
the three Tk calls are local, and `update_idletasks` only drains pending idle work (never
`update()`, which re-enters the event loop from inside a button callback).

A locked clipboard, another program holding it, or a session without one raises on some
Windows setups. That is a copy that did not happen, not a crash: every step is caught and the
answer comes back as True or False so the window can say so.
"""
from __future__ import annotations


def copy_text(target, text: str, select=None) -> bool:
    """Copy `text` using `target`'s clipboard methods. True when it landed.

    `select` is an optional callable that selects the text in its widget, so the person can
    still press Ctrl+C himself if the clipboard is busy."""
    value = (text or "").strip()
    if not value:
        return False
    ok = True
    try:
        target.clipboard_clear()
    except Exception:
        ok = False
    if ok:
        try:
            target.clipboard_append(value)
        except Exception:
            ok = False
    if ok:
        try:
            target.update_idletasks()      # let Tk publish it; not update(), which re-enters
        except Exception:
            pass
    if select is not None:
        try:
            select()                       # the fallback is there whether or not it worked
        except Exception:
            pass
    return ok


def confirmation(ok: bool) -> str:
    """The two words the window shows: the translation keys, for i18n.tr."""
    return "Copied" if ok else "Couldn't copy"
