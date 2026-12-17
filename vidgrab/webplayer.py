"""The preview player inside the web window.

The page draws everything around the video (the card, the control bar, the menus). The video
itself is drawn by libmpv, exactly as before (vidgrab.player): web pages cannot play most of
what the preview plays (separate video and audio streams, file hosts behind the relay, MEGA's
encrypted files, subtitles next to a file on disk), and mpv already does.

mpv needs a window handle to draw into. Here that is a plain black WinForms Panel laid over
the WebView2 control, in the same form, at the rectangle the page reports for its video area
(VG.player in app.js measures it and sends it whenever it moves or changes size). The panel is
a sibling of the web view, brought to the front, so it covers the page only inside that
rectangle.

A native window cannot take part in CSS animations, so while the card grows or shrinks the
page hides the panel and shows a still of the current frame (snapshot()) in its place; the
panel comes back at the end, at the new rectangle. Every call that touches the panel runs on
the form's own thread (Control.Invoke); every call into mpv goes through Player's command
thread, so neither the page nor the bridge waits on mpv.

Anywhere but Windows (tests, a Linux checkout) there is no panel: available() is False and the
page says the preview plays in the Windows app.
"""
from __future__ import annotations

import base64
import io
import logging
import sys
import threading

from . import player

log = logging.getLogger(__name__)


class NativeVideo:
    def __init__(self, window, on_event):
        """window: the pywebview Window. on_event(name, data) receives "playing", "error",
        "ended" from mpv and "click", "dblclick", "move" from the panel, on any thread."""
        self.window = window
        self.on_event = on_event
        self.panel = None
        self.hwnd = None
        self.player: player.Player | None = None
        self._lock = threading.Lock()
        # one player only: two page calls at once (a double click, Play while a preview opens)
        # each made their own libmpv on the same panel, and the loser kept running unseen
        self._player_lock = threading.Lock()
        self._rect = (0, 0, 1, 1)
        self._shown = False
        self._holes = ()
        self._failed = False

    # ------------------------------------------------------------------ the panel
    def available(self) -> bool:
        return sys.platform == "win32" and not self._failed and player.available()

    def _form(self):
        return getattr(self.window, "native", None)

    def _ui(self, fn, wait=True):
        """Run fn on the form's thread. wait=False returns at once (BeginInvoke)."""
        form = self._form()
        if form is None:
            raise RuntimeError("the window is not up yet")
        from System import Action
        if wait:
            form.Invoke(Action(fn))
        else:
            form.BeginInvoke(Action(fn))

    def _ensure_panel(self):
        if self.panel is not None:
            return True
        if not self.available():
            return False
        with self._lock:
            if self.panel is not None:
                return True
            try:
                import clr  # noqa: F401  (pythonnet: loaded by pywebview already)
                from System.Drawing import Color
                from System.Windows.Forms import Panel

                made = {}

                def make():
                    form = self._form()
                    p = Panel()
                    p.BackColor = Color.FromArgb(11, 12, 14)
                    p.Visible = False
                    p.TabStop = False
                    p.SetBounds(0, 0, 1, 1)
                    form.Controls.Add(p)
                    p.BringToFront()
                    # mpv lets the pointer through to this panel (input-cursor-passthrough):
                    # the page hears about clicks and movement over the picture from here
                    p.MouseClick += lambda s, e: self._pointer("click")
                    p.MouseDoubleClick += lambda s, e: self._pointer("dblclick")
                    p.MouseMove += lambda s, e: self._pointer("move")
                    made["panel"], made["hwnd"] = p, int(p.Handle.ToInt64())
                self._ui(make)
                self.panel, self.hwnd = made["panel"], made["hwnd"]
            except Exception:
                log.exception("the video panel could not be made; preview is off")
                self._failed = True
                return False
        return True

    def _pointer(self, name):
        self.on_event(name, None)
        if name == "click":
            # keep the keys (Space, arrows, F) with the page, not with the panel
            try:
                web = getattr(self._form(), "webview", None)
                if web is not None:
                    web.Focus()
            except Exception:
                pass

    def place(self, x, y, w, h, visible, holes=()):
        """The video area's rectangle in the form's client area, in physical pixels. holes:
        (x, y, w, h) boxes in the panel's own pixels where the page shows through (an open
        menu over the picture): the panel's region leaves them out, so the video plays on
        around the menu instead of stopping on a still frame."""
        if not self._ensure_panel():
            return
        rect = (int(x), int(y), max(1, int(w)), max(1, int(h)))
        visible = bool(visible) and rect[2] > 2 and rect[3] > 2
        holes = tuple(tuple(int(v) for v in b) for b in holes or () if b[2] > 0 and b[3] > 0)
        if rect == self._rect and visible == self._shown and holes == self._holes:
            return
        self._rect, self._shown, self._holes = rect, visible, holes

        def apply():
            from System.Drawing import Rectangle, Region
            p = self.panel
            p.SetBounds(*rect)
            if holes:
                region = Region(Rectangle(0, 0, rect[2], rect[3]))
                for b in holes:
                    region.Exclude(Rectangle(*b))
                old, p.Region = p.Region, region
            else:
                old, p.Region = p.Region, None
            if old is not None:
                old.Dispose()
            if visible:
                p.BringToFront()
            p.Visible = visible
        try:
            self._ui(apply, wait=False)
        except Exception:
            log.warning("moving the video panel failed", exc_info=True)

    # ------------------------------------------------------------------ mpv
    def ensure_player(self) -> player.Player | None:
        if self.player is not None:
            return self.player
        with self._player_lock:
            if self.player is not None:
                return self.player
            if not self._ensure_panel():
                return None
            try:
                self.player = player.Player(self.hwnd, lambda name: self.on_event(name, None))
            except Exception:
                log.exception("libmpv could not start; preview is off")
                self._failed = True
                return None
            return self.player

    def snapshot(self, width=960) -> str:
        """The current frame as a JPEG data URL (or "" when there is none), for the page to
        show in the panel's place while the card animates."""
        p = self.player
        if p is None:
            return ""
        try:
            img = p.m.screenshot_raw("video")
        except Exception:
            return ""
        if img is None:
            return ""
        try:
            img = img.convert("RGB")
            if img.width > width:
                img = img.resize((width, max(1, round(img.height * width / img.width))))
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=82)
            return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
        except Exception:
            log.info("the still frame could not be made", exc_info=True)
            return ""

    def close(self):
        p, self.player = self.player, None
        if p is not None:
            p.close()
        if self.panel is not None:
            try:
                self._ui(lambda: setattr(self.panel, "Visible", False), wait=False)
            except Exception:
                pass
