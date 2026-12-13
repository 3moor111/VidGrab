"""VidGrab window: the link box is a boarding pass, the queue is a departures board."""
from __future__ import annotations

import ctypes
import glob
import io
import logging
import math
import os
import queue
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font
import urllib.request
import urllib.parse
import weakref
import webbrowser
from tkinter import filedialog

import customtkinter as ctk
from customtkinter.windows.widgets.core_widget_classes import DropdownMenu

from . import audiolab
from . import (APP_NAME, APP_TITLE, APP_VERSION, TEST_BUILD, bridge, clipboard, config,
                engine, extractors,
                history, install_guide, library,
               i18n, player, updater)
from .i18n import tr
from .preview import PlayerPanel, poster_parts
from .theme import (BOARD, BOARD_HOVER, CHROME, BOARD_LINE, BOARD_MUTED, BOARD_TEXT, CHROME_HOVER, ERROR_TEXT, FIELD, FIELD_HOVER,
                    FOCUS, GREEN, HEADER, HOVER_PAPER, INK, LINE, LINE_STRONG, LIT, ON_YELLOW, PAPER, PASS,
                    R_CARD, R_CTL, R_SMALL, RED, SELECT, STAGE, STEEL, YELLOW, YELLOW_HOVER, Animator, ColorFade,
                    ctk_icon, ease_out_expo, fine_timer, play_badge, rounded_image, round_corners, settle,
                    snapshot)
from .theme import animations_on as _animations_on
from .theme import set_animations, stepped
from .theme import Crossfade, steady_dpi_watch, system_theme, unlayer
from . import motion
from .theme import ease_back as _ease_back
from .theme import ease_in_out as _ease_in_out
from .theme import ease_out as _ease_out
from .theme import lerp as _lerp
from .theme import mix as _mix
from .theme import mode_pick as _mode_pick
from .theme import scale as _scale
from .theme import span as _span

log = logging.getLogger("vidgrab.ui")

VIDEO_QUALITIES = ["Best", "2160p", "1440p", "1080p", "720p", "480p", "360p"]
AUDIO_QUALITIES = ["320 kbps", "256 kbps", "192 kbps", "128 kbps"]
FORMATS = ["MP4 video", "MP3 audio"]
BROWSERS = ["None", "Firefox", "Edge", "Chrome", "Brave", "Opera", "Vivaldi"]
# a link ends at whitespace or where the next one starts (two links pasted with no space between)
URL_RE = re.compile(r"https?://\S+?(?=https?://|\s|$)")
_FLAP_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"

# Controls drawn on a bare tk.Canvas (Toggle, Switch, Mark, Hairline) work out their pixel size
# once, at creation, from the widget scaling. CTk calls _set_scaling on its own widgets when the
# display scale changes (the window dragged to a monitor at another scale, or a change in
# Windows' display settings); a plain tk.Canvas is not a CTk widget, so it kept its old size
# while every CTk widget around it grew. They register here and _poll rescales them.
_DRAWN: list = []


def _rescale_drawn(sc):
    alive = []
    for ref in _DRAWN:
        w = ref()
        if w is None:
            continue
        alive.append(ref)
        try:
            w.rescale(sc)
        except tk.TclError:
            pass
    _DRAWN[:] = alive


def _resource_dir():
    base = getattr(sys, "_MEIPASS", None)
    return os.path.join(base, "vidgrab") if base else os.path.dirname(__file__)


def _load_fonts():
    """Register the bundled Barlow files for this process only."""
    if sys.platform != "win32":
        return
    for path in glob.glob(os.path.join(_resource_dir(), "assets", "fonts", "*.ttf")):
        try:
            ctypes.windll.gdi32.AddFontResourceExW(os.path.abspath(path), 0x10, 0)
        except Exception:
            pass


class Fonts:
    def __init__(self):
        fams = set(tk.font.families())

        def fam(name):
            return name if name in fams else "Segoe UI"

        body, medium, semi = fam("Barlow"), fam("Barlow Medium"), fam("Barlow SemiBold")
        cond = fam("Barlow Condensed SemiBold")
        lab, lab_px, stat_px = cond, 13, 18
        if RTL:   # Barlow has no Arabic letters; Segoe UI has them and sits well beside it
            body, medium, semi = fam("Segoe UI"), fam("Segoe UI Semibold"), fam("Segoe UI Semibold")
            lab, lab_px, stat_px = semi, 12, 15
        self.body = ctk.CTkFont(body, 15)
        self.entry = ctk.CTkFont(body, 17)
        self.small = ctk.CTkFont(body, 13)
        self.medium = ctk.CTkFont(medium, 15)
        self.row_title = ctk.CTkFont(medium, 16)
        self.link = ctk.CTkFont(medium, 14, underline=True)
        self.button = ctk.CTkFont(semi, 17)
        self.label = ctk.CTkFont(lab, lab_px)
        self.status = ctk.CTkFont(lab, stat_px)
        self.number = ctk.CTkFont(cond, 22)
        self.wordmark = ctk.CTkFont(cond, 28)
        self.tab = ctk.CTkFont(medium, 16)
        self.heading = ctk.CTkFont(semi, 18)


def _reveal(path, fallback_dir):
    if path and os.path.exists(path):
        subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')
    elif fallback_dir and os.path.isdir(fallback_dir):
        os.startfile(fallback_dir)


def _short(text, limit):
    return text if len(text) <= limit else text[:limit - 1] + "…"


# Right-to-left text: every Arabic line Tk shows goes through _visual, which makes Tk lay it out
# right to left (see i18n.visual). Native dialogs take plain text.
_RTL = i18n._RTL
_is_rtl = i18n.starts_rtl
_visual = i18n.visual
_wrap_visual = i18n.wrap_visual

# Layout direction, set once from the chosen language before the window is built (App.__init__).
# In Arabic the window is mirrored: what sits on the left in English sits on the right.
RTL = False
_L, _R, _W, _E, _JL = "left", "right", "w", "e", "left"


def _apply_direction():
    global RTL, _L, _R, _W, _E, _JL
    RTL = i18n.is_rtl()
    _L, _R = ("right", "left") if RTL else ("left", "right")
    _W, _E = ("e", "w") if RTL else ("w", "e")
    _JL = "right" if RTL else "left"


def _px(a, b):
    """(left, right) padding, mirrored in Arabic."""
    return (b, a) if RTL else (a, b)


def _gc(col):
    """Grid column, mirrored in Arabic (Tk skips the empty columns in between)."""
    return 40 - col if RTL else col


def _st(sticky):
    return sticky.translate(str.maketrans("we", "ew")) if RTL else sticky


def T(text, **fields):
    """Translated text, ready for a single line Tk draws."""
    return _visual(tr(text, **fields))


def _wrapped(text, font, px):
    """Text for a label that wraps at px: Arabic is wrapped here (Tk would order its lines
    wrongly), anything else is left to the label's own wraplength."""
    return _wrap_visual(text, font, px) if _RTL.search(text or "") else text


def _fit(text, font, px, scale):
    """Longest prefix of text (plus '…') whose rendered width fits px, in display order."""
    if font.measure(text) * scale <= px:
        return _visual(text)
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if font.measure(text[:mid] + "…") * scale <= px:
            lo = mid
        else:
            hi = mid - 1
    return _visual(text[:lo].rstrip() + "…")


_nice_date = i18n.nice_date       # "20261130" -> "30 Nov 2026"
_count = i18n.count               # 12345 -> "12K views"


def _set_text(label, text, font=None):
    """Configure only on change: every CTkLabel configure redraws it. font: the label's own font
    (the one it shows when the text has no Arabic in it), when it may need its Arabic twin."""
    changes = {}
    if font is not None:
        want = _font_for(font, text)
        if label.cget("font") is not want:
            changes["font"] = want
    if label.cget("text") != text:
        changes["text"] = text
    if changes:
        label.configure(**changes)


# Barlow has no Arabic letters. Tk then draws them in a borrowed font, and the borrowed stretch
# loses its right-to-left layout: the words come out in reverse order. So in the English
# interface a line with Arabic in it is drawn in Segoe UI, at the same size, instead.
_ARABIC_FAMILY = {"Barlow": "Segoe UI", "Barlow Medium": "Segoe UI",
                  "Barlow SemiBold": "Segoe UI Semibold", "Barlow Condensed SemiBold": "Segoe UI Semibold"}
_twins = {}


def _font_for(font, text):
    """font, or its Arabic-capable twin when text has Arabic letters that font lacks."""
    if not isinstance(font, ctk.CTkFont) or not _RTL.search(text or ""):
        return font
    family = _ARABIC_FAMILY.get(font.cget("family"))
    if not family:
        return font
    key = (family, font.cget("size"), font.cget("underline"))
    if key not in _twins:
        _twins[key] = ctk.CTkFont(family, key[1], underline=key[2])
    return _twins[key]


def _short_path(path, limit=60):
    return path if len(path) <= limit else "…" + path[-(limit - 1):]


# --------------------------------------------------------------------------- widgets
class Hairline(tk.Frame):
    """1px divider in the soft line colour (between pass segments and settings rows)."""

    def __init__(self, master, vertical=True, color=LINE):
        px = max(1, round(_scale(master)))
        super().__init__(master, bd=0, highlightthickness=0, width=px if vertical else 1,
                         height=1 if vertical else px, bg=_mode_pick(color))
        ctk.AppearanceModeTracker.add(lambda m: self.configure(bg=_mode_pick(color)), self)
        self.vertical = vertical
        _DRAWN.append(weakref.ref(self))

    def rescale(self, sc):
        px = max(1, round(sc))
        self.configure(width=px if self.vertical else 1, height=1 if self.vertical else px)


class FlapLabel(ctk.CTkLabel):
    """A status word that settles letter by letter, like a split-flap board."""

    def __init__(self, master, **kw):
        super().__init__(master, **kw)
        self._target = ""
        self._after = None

    def flap_to(self, text, color):
        if self.cget("text_color") != color:
            self.configure(text_color=color)
        if text == self._target:
            return
        animate = bool(self._target) and text.isalpha() and text.isascii() and _animations_on()
        self._target = text
        if self._after:
            self.after_cancel(self._after)
            self._after = None
        if not animate:
            self.configure(text=text)
            return
        self._frame(0)

    def destroy(self):
        if self._after:
            try:
                self.after_cancel(self._after)
            except tk.TclError:
                pass
            self._after = None
        super().destroy()

    def _frame(self, k, frames=7):
        if not self.winfo_exists():
            self._after = None
            return
        text = self._target
        settled = int(len(text) * k / frames)
        shown = text[:settled] + "".join(random.choice(_FLAP_CHARS) for _ in text[settled:])
        self.configure(text=shown)
        if k < frames:
            self._after = self.after(32, lambda: self._frame(k + 1))
        else:
            self.configure(text=text)
            self._after = None


class _CanvasControl(tk.Canvas):
    """Base for drawn controls: anti-aliased shapes, keyboard focus ring, appearance tracking."""

    def __init__(self, master, w, h, bg):
        self.sc = _scale(master)
        self._w0, self._h0 = w, h
        self.W, self.H = round(w * self.sc), round(h * self.sc)
        self.bg_pair = bg
        super().__init__(master, width=self.W, height=self.H, highlightthickness=0, bd=0,
                         cursor="hand2", takefocus=1, bg=_mode_pick(bg))
        self._imgs = {}
        self._ring = None
        _FocusRing.install(self)
        self.bind("<FocusIn>", self._focus_in, add="+")
        self.bind("<<FocusRing>>", self._focus_in, add="+")
        self.bind("<FocusOut>", self._focus_out, add="+")
        ctk.AppearanceModeTracker.add(lambda m: self._redraw(), self)
        _DRAWN.append(weakref.ref(self))

    def rescale(self, sc):
        self.sc = sc
        self.W, self.H = round(self._w0 * sc), round(self._h0 * sc)
        self.configure(width=self.W, height=self.H)
        self._redraw()

    def _photo(self, key, img):
        from PIL import ImageTk
        self._imgs[key] = ImageTk.PhotoImage(img)
        return self._imgs[key]

    def _focus_in(self, _=None):
        if not _FocusRing.keyboard:
            return
        img = rounded_image(self.W, self.H, round(R_CTL * self.sc), None,
                            outline=_mode_pick(FOCUS), width=max(2, round(2 * self.sc)))
        if self._ring is None:
            self._ring = self.create_image(0, 0, anchor="nw")
        self.itemconfigure(self._ring, image=self._photo("ring", img), state="normal")
        self.tag_raise(self._ring)
        _FocusRing.shown = (self, self._focus_out)

    def _focus_out(self, _=None):
        if _FocusRing.shown and _FocusRing.shown[0] is self:
            _FocusRing.shown = None
        if self._ring is not None:
            try:
                self.itemconfigure(self._ring, state="hidden")
            except tk.TclError:
                pass

    def _redraw(self):
        self.configure(bg=_mode_pick(self.bg_pair))


class Toggle(_CanvasControl):
    """Segmented control: a dark thumb slides to the chosen option."""

    def __init__(self, master, values, fonts, command=None, width=96, bg=PASS):
        self.values, self.command, self.fonts = list(values), command, fonts
        self.value = values[0]
        self.pad = 3
        super().__init__(master, width * len(values) + 2 * self.pad, 34, bg)
        self.seg = (self.W - 2 * round(self.pad * self.sc)) / len(values)
        self._x = None            # thumb's left edge (px), animated
        self._anim = None
        self.track = self.create_image(0, 0, anchor="nw")
        self.thumb = self.create_image(0, 0, anchor="nw")
        # canvas text isn't DPI-scaled like CTk widgets: size the font in real pixels
        self._font = tkinter.font.Font(family=fonts.medium.cget("family"), size=-round(15 * self.sc))
        self.texts = [self.create_text(0, 0, text=T(v), font=self._font) for v in values]
        self.bind("<Button-1>", self._click)
        for key, d in (("<Left>", -1), ("<Right>", 1)):
            self.bind(key, lambda e, d=d: self._step(d))
        for key in ("<Return>", "<space>"):
            self.bind(key, lambda e: (self._step(1, wrap=True), "break")[1])
        self._redraw()

    def rescale(self, sc):
        self.sc = sc
        self.W, self.H = round(self._w0 * sc), round(self._h0 * sc)
        self.configure(width=self.W, height=self.H)
        self.seg = (self.W - 2 * round(self.pad * sc)) / len(self.values)
        try:
            self._font.configure(size=-round(15 * sc))
        except tk.TclError:
            pass
        self._redraw()

    def _redraw(self):
        super()._redraw()
        p = round(self.pad * self.sc)
        self.itemconfigure(self.track, image=self._photo(
            "track", rounded_image(self.W, self.H, round(R_CTL * self.sc), _mode_pick(FIELD))))
        self.itemconfigure(self.thumb, image=self._photo(
            "thumb", rounded_image(round(self.seg), self.H - 2 * p, round((R_CTL - 3) * self.sc),
                                   _mode_pick(INK))))
        for i, t in enumerate(self.texts):
            self.coords(t, p + self.seg * (i + 0.5), self.H / 2)
        self._place(self._x if self._x is not None else self._target_x())

    def _target_x(self):
        return round(self.pad * self.sc) + self.seg * self.values.index(self.value)

    def _place(self, x):
        self._x = x
        p = round(self.pad * self.sc)
        self.coords(self.thumb, x, p)
        on, off = _mode_pick(PASS), _mode_pick(INK)
        for i, t in enumerate(self.texts):
            cx = p + self.seg * i
            cover = max(0.0, 1 - abs(cx - x) / self.seg)      # how much of the thumb sits on it
            self.itemconfigure(t, fill=_mix(off, on, cover))

    def _click(self, e):
        p = round(self.pad * self.sc)
        i = min(len(self.values) - 1, max(0, int((e.x - p) // self.seg)))
        self._choose(self.values[i])

    def _step(self, d, wrap=False):
        i = self.values.index(self.value) + d
        if wrap:
            i %= len(self.values)
        if 0 <= i < len(self.values):
            self._choose(self.values[i])

    def _choose(self, val):
        if val == self.value:
            return
        self.set(val, animate=True)
        if self.command:
            self.command(val)

    def get(self):
        return self.value

    def set(self, val, animate=False):
        self.value = val
        if self._anim:
            self._anim.cancel()
            self._anim = None
        start, end = self._x, self._target_x()
        if not animate or start is None:
            self._place(end)
            return
        self._anim = Animator(self, "base", lambda q: self._place(_lerp(start, end, q)))


class Switch(_CanvasControl):
    """On/off switch: the knob slides and the track fills (ink in light mode, yellow in dark)."""

    def __init__(self, master, value, command=None, bg=PASS):
        self.value, self.command = bool(value), command
        super().__init__(master, 46, 26, bg)
        self._p = 1.0 if self.value else 0.0
        self._anim = None
        self.track = self.create_image(0, 0, anchor="nw")
        self.knob = self.create_image(0, 0, anchor="center")
        self.bind("<Button-1>", lambda e: self.toggle())
        for key in ("<Return>", "<space>"):
            self.bind(key, lambda e: (self.toggle(), "break")[1])
        self._redraw()

    def _on_color(self):
        return "#101214" if ctk.get_appearance_mode() == "Light" else YELLOW

    def _redraw(self):
        super()._redraw()
        d = self.H - round(6 * self.sc)
        self.itemconfigure(self.knob, image=self._photo("knob", rounded_image(d, d, d // 2, "#FFFFFF")))
        self._draw(self._p)

    def _draw(self, p):
        self._p = p
        color = _mix(_mode_pick(LINE_STRONG), self._on_color(), p)
        key = ("track", color)
        if key not in self._imgs:
            if len(self._imgs) > 40:
                self._imgs = {k: v for k, v in self._imgs.items() if not isinstance(k, tuple)}
            from PIL import ImageTk
            self._imgs[key] = ImageTk.PhotoImage(rounded_image(self.W, self.H, self.H // 2, color))
        self.itemconfigure(self.track, image=self._imgs[key])
        r = self.H / 2
        self.coords(self.knob, _lerp(r, self.W - r, p), r)

    def toggle(self):
        self.set(not self.value, animate=True)
        if self.command:
            self.command(self.value)

    def get(self):
        return self.value

    def set(self, value, animate=False):
        self.value = bool(value)
        if self._anim:
            self._anim.cancel()
        start, end = self._p, 1.0 if self.value else 0.0
        if not animate:
            self._draw(end)
            return
        self._anim = Animator(self, "base", lambda q: self._draw(_lerp(start, end, q)))


class _FocusRing:
    """Like the web's :focus-visible: rings show only while the keyboard is in use.

    Widgets get focus from code too (the welcome card focuses its button so Enter works);
    without this the ring popped in after every click and vanished when the window lost focus.
    """
    keyboard = False
    shown = None            # (widget, hide) of the ring on screen
    bound = False

    @classmethod
    def install(cls, widget):
        if cls.bound:
            return
        cls.bound = True
        widget.bind_all("<KeyPress>", cls._on_key, add="+")
        widget.bind_all("<ButtonPress>", cls._on_mouse, add="+")

    @classmethod
    def _on_key(cls, event):
        if event.keysym.startswith(("Shift", "Control", "Alt", "Win")):
            return
        if not cls.keyboard:
            cls.keyboard = True
            try:   # the focused widget may be ringable: show its ring now
                w = event.widget.focus_get()
                if w is not None:
                    w.event_generate("<<FocusRing>>")
            except Exception:
                pass

    @classmethod
    def _on_mouse(cls, _event):
        cls.keyboard = False
        if cls.shown:
            cls.shown[1]()


def _focusable(widget, activate, ring=None):
    """Tab reaches the widget; it shows a palette ring while focused from the keyboard;
    Enter/Space activate it."""
    canvas = widget._canvas
    canvas.configure(takefocus=1)
    width0 = widget.cget("border_width")
    color0 = widget.cget("border_color")
    _FocusRing.install(canvas)

    def show(_=None):
        if not _FocusRing.keyboard:
            return
        color = ring() if callable(ring) else (ring or FOCUS)
        widget.configure(border_width=width0 + 2 if width0 else 2, border_color=color)
        _FocusRing.shown = (widget, hide)

    def hide(_=None):
        if _FocusRing.shown and _FocusRing.shown[0] is widget:
            _FocusRing.shown = None
        try:
            widget.configure(border_width=width0, border_color=color0)
        except tk.TclError:   # already destroyed
            pass

    canvas.bind("<FocusIn>", show, add="+")
    canvas.bind("<<FocusRing>>", show, add="+")
    canvas.bind("<FocusOut>", hide, add="+")
    for key in ("<Return>", "<space>"):
        canvas.bind(key, lambda e: (activate(), "break")[1], add="+")
    return widget

class ProgressBar(ctk.CTkProgressBar):
    """CTk's bar always fills from the left. In Arabic it should fill from the right: there the
    colours swap and the value turns round (a yellow track with 1-p of it dark reads exactly as
    a yellow bar growing from the right)."""

    def __init__(self, master, track, fill, **kw):
        if RTL:
            track, fill = fill, track
        super().__init__(master, fg_color=track, progress_color=fill, **kw)

    def set(self, value):
        super().set(1 - value if RTL else value)


def text_button(master, text, command, fonts, on_board=False):
    btn = ctk.CTkButton(
        master, text=text, command=command, width=20, height=30, corner_radius=R_SMALL,
        fg_color="transparent", font=fonts.link,
        text_color=BOARD_TEXT if on_board else INK,
        hover_color=BOARD_HOVER if on_board else HOVER_PAPER, border_width=0, border_color=PASS)
    return _focusable(btn, btn.invoke, YELLOW if on_board else FOCUS)


class Mark(tk.Canvas):
    """The VidGrab mark: a play triangle turned down into a tray (play + save in one shape)."""

    TRIANGLE = ((0.24, 0.17), (0.76, 0.17), (0.50, 0.62))
    TRAY = (0.24, 0.72, 0.76, 0.82)

    def __init__(self, master, size=30, bg=HEADER):
        s = int(size * _scale(master))
        super().__init__(master, width=s, height=s, highlightthickness=0, bd=0)
        self.s, self.bg_pair, self._size0 = s, bg, size
        ctk.AppearanceModeTracker.add(lambda m: self._draw(), self)
        _DRAWN.append(weakref.ref(self))
        self._draw()

    def rescale(self, sc):
        self.s = int(self._size0 * sc)
        self.configure(width=self.s, height=self.s)
        self._draw()

    def _draw(self):
        s = self.s
        self.configure(bg=_mode_pick(self.bg_pair))
        self.delete("all")
        from PIL import ImageTk
        self._tile = ImageTk.PhotoImage(rounded_image(s, s, round(s * 0.22), YELLOW))
        self.create_image(0, 0, image=self._tile, anchor="nw")
        self.create_polygon(*[c * s for xy in self.TRIANGLE for c in xy], fill="#101214", width=0)
        x0, y0, x1, y1 = self.TRAY
        self.create_rectangle(x0 * s, y0 * s, x1 * s, y1 * s, fill="#101214", width=0)


class Select(ctk.CTkFrame):
    """Dropdown: a soft field with the current value and a drawn chevron."""

    def __init__(self, master, values, fonts, command=None, width=130, labels=None):
        super().__init__(master, fg_color=FIELD, corner_radius=R_CTL, width=width, height=36,
                         border_width=0)
        self.pack_propagate(False)
        self.values, self.command, self.enabled = list(values), command, True
        self.labels = labels or {}       # value -> what the menu shows (translated names)
        self.value = self.values[0]
        self.label = ctk.CTkLabel(self, text=self._shown(self.value), font=fonts.medium, text_color=INK,
                                  anchor=_W, cursor="hand2")
        self.label.pack(side=_L, fill="both", expand=True, padx=_px(12, 0))
        self._chev_on = ctk_icon("chevron-down", 16, INK)
        self._chev_off = ctk_icon("chevron-down", 16, STEEL)
        self.chev = ctk.CTkLabel(self, text="", image=self._chev_on, width=16, cursor="hand2")
        self.chev.pack(side=_R, padx=_px(6, 10))
        self.menu = DropdownMenu(self, values=[self._shown(v) for v in self.values], command=self._pick,
                                 fg_color=PASS,
                                 hover_color=SELECT, text_color=INK, font=fonts.body)
        for w in (self, self.label, self.chev):
            w.bind("<Button-1>", self._open, add="+")
            w.bind("<Enter>", lambda e: self.enabled and self.configure(fg_color=FIELD_HOVER), add="+")
            w.bind("<Leave>", self._leave, add="+")
        _focusable(self, self._open)
        self._canvas.bind("<Down>", self._open, add="+")

    def _leave(self, e):
        x, y = self.winfo_pointerxy()
        if not (self.winfo_rootx() <= x < self.winfo_rootx() + self.winfo_width()
                and self.winfo_rooty() <= y < self.winfo_rooty() + self.winfo_height()):
            self.configure(fg_color=FIELD)

    def _open(self, _=None):
        if not self.enabled:
            return
        x = self.winfo_rootx()
        y = self.winfo_rooty() + self.winfo_height() + 4
        try:                                   # a list posted past the bottom edge gets clipped
            h = (len(self.values) * 26 + 10) * _scale(self)
            if y + h > self.winfo_screenheight():
                y = max(0, self.winfo_rooty() - h - 4)
        except tk.TclError:
            pass
        self.menu.open(x, y)
        # A native menu takes the pointer, so the <Leave> that resets the field's hover colour
        # never arrives and the control stayed lit after the list closed.
        self.after(120, self._watch_menu)

    def _watch_menu(self):
        try:
            if self.menu.winfo_ismapped():
                self.after(120, self._watch_menu)
            else:
                self.configure(fg_color=FIELD)
        except tk.TclError:
            pass

    def _shown(self, value):
        return _visual(self.labels.get(value, value))

    def _pick(self, shown):
        value = next((v for v in self.values if self._shown(v) == shown), shown)
        self.set(value)
        if self.command:
            self.command(value)

    def get(self):
        return self.value

    def set(self, value):
        self.value = value
        self.label.configure(text=self._shown(value))

    def set_values(self, values):
        self.values = list(values)
        self.menu.configure(values=[self._shown(v) for v in self.values])

    def set_enabled(self, on):
        self.enabled = on
        self.label.configure(text_color=INK if on else STEEL)
        self.chev.configure(image=self._chev_on if on else self._chev_off)


def option_menu(master, values, fonts, command=None, width=130, labels=None):
    return Select(master, values, fonts, command=command, width=width, labels=labels)


# Board columns: one spec for heads and rows (logical px, scaled like every CTk size).
_COLS = {0: 80, 2: 140, 3: 90, 4: 250}


def _board_columns(frame):
    sc = _scale(frame)
    frame.grid_columnconfigure(_gc(1), weight=1)
    for col, w in _COLS.items():
        frame.grid_columnconfigure(_gc(col), minsize=int(w * sc))


def checkbox(master, text, variable, fonts, command=None):
    box = ctk.CTkCheckBox(
        master, text=text, variable=variable, command=command, corner_radius=6, border_width=2,
        checkbox_width=22, checkbox_height=22, fg_color=INK, hover_color=STEEL, border_color=LINE_STRONG,
        checkmark_color=PASS, text_color=INK, font=fonts.body)
    return _focusable(box, box.toggle, ("#F5C400", "#F5C400"))


class Pass(ctk.CTkFrame):
    """The link card: labelled segments split by hairlines, the yellow action at the end."""

    def __init__(self, master, fonts):
        super().__init__(master, fg_color=PASS, border_width=1, border_color=LINE, corner_radius=R_CARD)
        self.fonts = fonts
        self._col = 0

    def segment(self, label, weight=0, minsize=0):
        if self._col:
            Hairline(self).grid(row=0, column=_gc(self._col), sticky="ns", pady=16)
            self._col += 1
        seg = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        seg.grid(row=0, column=_gc(self._col), sticky="nsew", padx=_px(18 if self._col == 0 else 16, 16),
                 pady=(12, 14))
        self.grid_columnconfigure(_gc(self._col), weight=weight, minsize=minsize)
        ctk.CTkLabel(seg, text=T(label).upper(), font=self.fonts.label, text_color=STEEL,
                     height=16, anchor=_W).pack(anchor=_W, pady=(0, 4))
        self._col += 1
        return seg

    def action(self, text, command):
        btn = ctk.CTkButton(self, text=T(text), command=command, corner_radius=R_CTL, width=160,
                            fg_color=YELLOW, hover_color=YELLOW_HOVER, text_color=ON_YELLOW,
                            font=self.fonts.button, border_color=YELLOW)
        _focusable(btn, btn.invoke, ON_YELLOW)
        btn.grid(row=0, column=_gc(self._col), sticky="nsew", padx=_px(4, 10), pady=10)
        return btn


# --------------------------------------------------------------------------- board
# The board is a list of what you asked for, in the order you asked for it. It used to be
# grouped by state (errors first, then running, waiting, paused, done), so every finished
# download jumped to the bottom and moved every row under it: the row you were watching, and
# the button you were about to press, moved under your cursor.


def _status(job):
    s = job.status
    if s == "queued":
        return T("WAITING"), BOARD_MUTED, "wait"
    if s == "running":
        if job.percent >= 99.95:      # every byte is in; the file is being put together
            return T("FINISHING"), YELLOW, "active"
        return (f"{job.percent:.0f}%" if job.percent > 0 else T("BOARDING")), YELLOW, "active"
    if s == "processing":
        return T("FINISHING"), YELLOW, "active"
    if s == "done":
        return T("READY"), GREEN, "done"
    if s == "error":
        return T("FAILED"), RED, "error"
    if s == "paused":            # left unfinished when VidGrab last closed
        return T("PAUSED"), BOARD_TEXT, "paused"
    return T("CANCELLED"), BOARD_MUTED, "cancelled"


class BoardRow(ctk.CTkFrame):
    def __init__(self, master, board, job, seq, badge):
        super().__init__(master, fg_color=BOARD, corner_radius=0)
        self.board, self.job, self.seq, self.badge = board, job, seq, badge
        f = board.fonts
        self.category = None
        self.lit = False
        self.hovered = False
        self._bar_now, self._bar_target, self._bar_job = 0.0, 0.0, None
        self._fill = ColorFade(self, lambda c: self.configure(fg_color=c), ms="quick")
        _board_columns(self)

        self.num = ctk.CTkLabel(self, text=f"{seq:02d}", font=f.number, text_color=BOARD_MUTED,
                                width=46, height=34, corner_radius=R_SMALL, fg_color="transparent",
                                anchor="center")
        self.num.grid(row=0, column=_gc(0), sticky=_st("nw"), padx=_px(16, 0), pady=(10, 0))
        self.mid = mid = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        mid.grid(row=0, column=_gc(1), sticky="ew", pady=(12, 12))
        self._texts = ("", "")
        self._fitted = None
        mid.bind("<Configure>", lambda e: self._fit_texts(), add="+")
        self.title = ctk.CTkLabel(mid, text="", font=f.row_title, text_color=BOARD_TEXT, anchor=_W, height=22)
        self.title.pack(fill="x")
        self.meta = ctk.CTkLabel(mid, text="", font=f.small, text_color=BOARD_MUTED, anchor=_W, height=18)
        self.meta.pack(fill="x")
        self.bar = ProgressBar(mid, "#2C3036", YELLOW, height=4, corner_radius=2, border_width=0)
        self.bar.set(0)
        self.status = FlapLabel(self, text="", font=f.status, anchor=_W)
        self.status.grid(row=0, column=_gc(2), sticky=_st("nw"), padx=_px(16, 0), pady=(14, 0))
        self.size = ctk.CTkLabel(self, text="—", font=f.body, text_color=BOARD_MUTED, anchor=_E)
        self.size.grid(row=0, column=_gc(3), sticky=_st("ne"), pady=(14, 0))
        self.acts = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0, width=1, height=1)
        self.acts.grid(row=0, column=_gc(4), sticky=_st("ne"), padx=_px(0, 14), pady=(10, 0))
        ctk.CTkFrame(self, height=1, fg_color=BOARD_LINE, corner_radius=0).grid(
            row=1, column=min(_gc(0), _gc(4)), columnspan=5, sticky="ew", padx=16)

        for w in (self, mid, self.num, self.title, self.meta, self.status, self.size, self.acts):
            w.bind("<Enter>", self._enter, add="+")
            w.bind("<Leave>", self._leave, add="+")
        # a new row arrives lit and settles into the board
        self._fill.current = _mode_pick(LIT)
        self.configure(fg_color=self._fill.current)
        self.refresh()
        self._settle_job = self.after(60, self._settle)

    def _settle(self):
        self._settle_job = None
        self._fill.to(self._base())

    def destroy(self):
        # a row removed within 60 ms of arriving (Clear finished, a failed link) still had its
        # settle-in fade queued: it ran on the destroyed row and raised
        if getattr(self, "_settle_job", None):
            try:
                self.after_cancel(self._settle_job)
            except tk.TclError:
                pass
            self._settle_job = None
        if self._bar_job:
            try:
                self.after_cancel(self._bar_job)
            except tk.TclError:
                pass
            self._bar_job = None
        super().destroy()

    def _fit_texts(self):
        """Cut title and meta to the column's real width, ending in an ellipsis."""
        width = self.mid.winfo_width()
        if width <= 1:
            # Not laid out yet: wait for the <Configure> that gives the real width. Putting the
            # whole title in now (it used to fit it to 10,000 px) made the column ask for the
            # title's full width, the next pass cut it and the column shrank again: a few rows
            # of that ping-pong re-laid out the whole window ~25 times, a long freeze at startup.
            return
        width -= int(8 * _scale(self))
        if (self._texts, width) == self._fitted:      # progress ticks often change nothing here
            return
        self._fitted = (self._texts, width)
        f = self.board.fonts
        for label, text, font in ((self.title, self._texts[0], f.row_title), (self.meta, self._texts[1], f.small)):
            font = _font_for(font, text)
            _set_text(label, _fit(text, font, width, _scale(self)), font)

    def _base(self):
        if self.hovered:
            return _mode_pick(BOARD_HOVER)
        return _mode_pick(LIT if self.lit else BOARD)

    def _enter(self, _=None):
        if self.lit:
            self.set_lit(False)
        if not self.hovered:
            self.hovered = True
            self._fill.to(self._base())

    def _leave(self, _=None):
        x, y = self.winfo_pointerxy()
        inside = (self.winfo_rootx() <= x < self.winfo_rootx() + self.winfo_width()
                  and self.winfo_rooty() <= y < self.winfo_rooty() + self.winfo_height())
        if not inside and self.hovered:
            self.hovered = False
            self._fill.to(self._base())

    def set_lit(self, on):
        self.lit = on
        self._fill.ms = 600 if not on else 160
        self._fill.to(self._base())
        self._fill.ms = motion.duration("quick")
        # the board's own "changed" mark: the number printed in reverse
        self.num.configure(fg_color=YELLOW if on else "transparent", text_color=ON_YELLOW if on else BOARD_MUTED)

    def _ease_bar(self):
        """Progress glides toward the latest value instead of jumping at each update."""
        self._bar_job = None
        if not self.winfo_exists():
            return
        gap = self._bar_target - self._bar_now
        if abs(gap) < 0.002:
            self._bar_now = self._bar_target
        else:
            self._bar_now += gap * (0.18 if _animations_on() else 1.0)
            self._bar_job = self.after(motion.FRAME_MS, self._ease_bar)
        try:
            self.bar.set(self._bar_now)
        except tk.TclError:
            pass

    def refresh(self):
        job = self.job
        text, color, cat = _status(job)
        title = job.title or job.url
        if job.item and not job.finished:
            title += f"   {job.item}"
        self._texts = (title, f"{self.badge}  ·  {job.detail}" if job.detail else self.badge)
        self._fit_texts()
        meta_color = RED if cat == "error" else BOARD_MUTED
        if self.meta.cget("text_color") != meta_color:
            self.meta.configure(text_color=meta_color)
        self.status.flap_to(text, color)
        _set_text(self.size, job.size_text or "—")

        if cat == "active":
            target = job.percent / 100
            if abs(self._bar_target - target) >= 0.002:
                self._bar_target = target
                if target < self._bar_now or not _animations_on():
                    self._bar_now = target
                    self.bar.set(target)
                elif not self._bar_job:
                    self._ease_bar()
            if not self.bar.winfo_manager():
                self.bar.pack(fill="x", pady=(8, 0))
                self.board.version += 1
        elif self.bar.winfo_manager():
            self.bar.pack_forget()
            self.board.version += 1

        if cat != self.category:
            self.board.version += 1
            changed_late = self.category is not None
            self.category = cat
            self._build_actions(cat)
            if changed_late and cat in ("done", "error"):
                self.set_lit(True)

    def _build_actions(self, cat):
        for w in self.acts.winfo_children():
            w.destroy()
        f, job, b = self.board.fonts, self.job, self.board

        def add(text, cmd):
            text_button(self.acts, T(text), cmd, f, on_board=True).pack(side=_L, padx=1)

        if cat in ("active", "wait"):
            add("Cancel", lambda: b.on_cancel(self))
        elif cat == "paused":
            add("Resume", lambda: b.on_resume(self))
            add("Remove", lambda: b.remove(self))
        elif cat == "done":
            if job.filepath and os.path.isfile(job.filepath):
                add("Play", lambda: os.startfile(job.filepath))
                add("Show in folder", lambda: _reveal(job.filepath, job.out_dir))
            elif job.filepath:
                # history from an earlier run whose file has since been moved or deleted
                add("Download again", lambda: b.on_retry(self))
                add("Remove", lambda: b.remove(self))
            else:
                add("Show in folder", lambda: _reveal(job.filepath, job.out_dir))
        else:
            add("Retry", lambda: b.on_retry(self))
            add("Remove", lambda: b.remove(self))


class Board(ctk.CTkFrame):
    """Header line on paper + the dark board with its column heads and rows."""

    def __init__(self, master, fonts, title, empty_title, empty_body, on_cancel, on_retry, on_remove=None,
                 on_resume=None, on_library=None):
        super().__init__(master, fg_color="transparent", corner_radius=0)
        self.fonts = fonts
        self.on_cancel, self.on_retry, self.on_remove_cb = on_cancel, on_retry, on_remove
        self.on_resume = on_resume or on_retry
        self.rows: list[BoardRow] = []
        self._order: list[BoardRow] = []
        self._seq = 0
        self.version = 0              # changes whenever the board looks different (not progress)

        top = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        top.pack(fill="x", pady=(0, 8))
        ctk.CTkLabel(top, text=_visual(title).upper(), font=fonts.label, text_color=INK, height=18).pack(side=_L)
        self.counts = ctk.CTkLabel(top, text="", font=fonts.small, text_color=STEEL, height=18)
        self.counts.pack(side=_L, padx=14)
        text_button(top, T("Clear finished"), self.clear_finished, fonts).pack(side=_R)
        if on_library:
            text_button(top, T("Library"), on_library, fonts).pack(side=_R, padx=_px(0, 10))

        panel = ctk.CTkFrame(self, fg_color=BOARD, corner_radius=R_CARD)
        panel.pack(fill="both", expand=True)
        self.heads = heads = ctk.CTkFrame(panel, fg_color=BOARD, corner_radius=0)
        heads.pack(fill="x", padx=6, pady=(6, 0))
        _board_columns(heads)
        for col, txt, sticky, padx, w in [(0, "NO.", "w", (16, 0), 46), (1, "TITLE", "w", 0, 0),
                                          (2, "STATUS", "w", (16, 0), 0), (3, "SIZE", "e", 0, 0),
                                          (4, "ACTIONS", "e", (0, 14), 0)]:
            ctk.CTkLabel(heads, text=T(txt), font=fonts.label, text_color=BOARD_MUTED, height=34, width=w,
                         anchor="center" if col == 0 else _st(sticky)).grid(
                row=0, column=_gc(col), sticky=_st(sticky), padx=_px(*padx) if isinstance(padx, tuple) else padx)
        ctk.CTkFrame(panel, height=1, fg_color=BOARD_LINE, corner_radius=0).pack(fill="x", padx=22)
        self.list = ctk.CTkScrollableFrame(panel, fg_color=BOARD, corner_radius=0,
                                           scrollbar_button_color="#3A3F46",
                                           scrollbar_button_hover_color="#50565E")
        self.list.pack(fill="both", expand=True, padx=6, pady=(4, 10))
        # while the board is being resized (the preview opening above it) wait until it settles:
        # checking on every frame costs ~18 ms and stutters the animation
        self._sync_job = None
        self.list._parent_canvas.bind("<Configure>", lambda e: self._sync_soon(), add="+")
        self.empty = ctk.CTkFrame(self.list, fg_color="transparent", corner_radius=0)
        ctk.CTkLabel(self.empty, text=_visual(empty_title), font=fonts.heading,
                     text_color=BOARD_TEXT).pack(anchor=_W)
        ctk.CTkLabel(self.empty, text=_wrapped(empty_body, fonts.body, 640), font=fonts.body, text_color=BOARD_MUTED,
                     justify=_JL, anchor=_W).pack(anchor=_W, pady=(4, 0))
        self.empty.pack(fill="x", padx=20, pady=26)
        self._update_counts()

    def add(self, job, badge, defer=False):
        """defer=True: append without re-packing the board (see commit()). Restoring the saved
        history used to re-pack every row once per row: 200 rows meant ~20,000 pack calls
        before the window was usable, all of them on the UI thread."""
        self.version += 1
        self._seq += 1
        row = BoardRow(self.list, self, job, self._seq, badge)
        self.rows.append(row)
        self.empty.pack_forget()
        if not defer:
            if self._order and self._order[-1].seq < row.seq and len(self._order) == len(self.rows) - 1:
                # the newest row always sorts last (seq only grows): pack it under the others
                # instead of unpacking and re-packing every row on the board for each new link
                row.pack(fill="x")
                self._order.append(row)
                self._sync_idle()
                self._update_counts()
            else:
                self.resort(force=True)
        return row

    def commit(self):
        """One re-pack after a batch of add(..., defer=True)."""
        self.resort(force=True)

    def remove(self, row):
        self.version += 1
        if row in self.rows:
            self.rows.remove(row)
        if self.on_remove_cb:
            self.on_remove_cb(row)
        row.destroy()
        self._order = [r for r in self._order if r is not row]
        if not self.rows:
            self.empty.pack(fill="x", padx=20, pady=26)
        self._update_counts()
        self._sync_idle()

    def _sync_idle(self):
        """The scrollbar check once the current burst of changes is done. It lays out the
        whole list (two update_idletasks, ~18 ms with a full board): "Clear finished" on 50
        rows queued it 50 times, almost a second with the window frozen."""
        if getattr(self, "_sync_idle_job", None) is None:
            self._sync_idle_job = self.after_idle(self._sync_idle_run)

    def _sync_idle_run(self):
        self._sync_idle_job = None
        self._sync_scrollbar()

    def _sync_soon(self):
        if self._sync_job:
            self.after_cancel(self._sync_job)
        self._sync_job = self.after(90, self._sync_scrollbar)

    def freeze(self, on):
        """While a card animates above the board, hold the scrollbar check (it lays out the
        whole window, ~50 ms: a visible hitch mid-animation) and run it once afterwards."""
        self.frozen = on
        if not on and getattr(self, "_sync_owed", False):
            self._sync_owed = False
            self._sync_soon()

    def _sync_scrollbar(self):
        """Show the scrollbar only when rows overflow, and keep the heads over their columns."""
        self._sync_job = None
        if getattr(self, "frozen", False):
            self._sync_owed = True
            return
        canvas, bar = self.list._parent_canvas, self.list._scrollbar
        self.list.update_idletasks()
        # The bar keeps its column whether or not there is anything to scroll. Showing and
        # hiding it changed the list's width, so every row re-wrapped its title and the column
        # heads shifted sideways the moment the first download appeared.
        if not bar.winfo_ismapped():
            bar.grid()
        self.list.update_idletasks()
        right = max(0, self.list._parent_frame.winfo_width() - canvas.winfo_x() - canvas.winfo_width())
        self.heads.pack(fill="x", padx=(6, 6 + right / _scale(self)), pady=(6, 0))

    def clear_finished(self):
        for row in [r for r in self.rows if r.job.finished]:
            self.remove(row)

    def resort(self, force=False):
        order = sorted(self.rows, key=lambda r: r.seq)
        if force or order != self._order:
            self.version += 1
            for r in self._order:
                r.pack_forget()
            for r in order:
                r.pack(fill="x")
            self._order = order
            self._sync_idle()
        self._update_counts()

    def _update_counts(self):
        cats = [r.category for r in self.rows]
        parts = []
        for cat, word in (("active", "in progress"), ("wait", "waiting"), ("paused", "paused"), ("done", "ready"),
                          ("error", "failed")):
            n = cats.count(cat)
            if n:
                parts.append(tr("{n} " + word, n=n))
        text = _visual("  ·  ".join(parts))
        # called on every poll tick that brought news (up to 60 a second while downloading):
        # re-configuring a CTkLabel redraws it even when the text is the same
        if text != getattr(self, "_counts_text", None):
            self._counts_text = text
            self.counts.configure(text=text)


class _Curtain:
    """A still picture of everything under the preview card (the save line and the board),
    shown in front of them while the card opens, closes, grows or shrinks.

    Tk on Windows repaints every widget it moves: sliding the board's dozens of widgets down
    a few pixels each frame cost ~50 ms a frame and showed torn, doubled edges. The picture
    slides instead (one canvas item), and the real widgets move once, out of sight. Its top
    follows the card's bottom edge; the board's rounded bottom stays at the window's bottom
    (stretching or shortening the board's body in between), as the real board does."""

    def __init__(self, view, anchor, card, board_view, board):
        self.view, self.anchor, self.card, self.board_view, self.board = view, anchor, card, board_view, board
        self.stamp = 0
        self._failed = None
        self.canvas = None
        self.active = False
        self.morphing = False         # the canvas draws the card itself too (player grow/shrink)
        self._lower = None            # the last picture of what's under the card, for reuse

    def _ensure_canvas(self):
        if self.canvas is None:
            self.canvas = tk.Canvas(self.view, highlightthickness=0, bd=0)
            ctk.AppearanceModeTracker.add(lambda m: self.canvas.configure(bg=_mode_pick(PAPER)), self.canvas)
        return self.canvas

    def cover(self, reuse=False):
        """Show the picture of what's under the card. The picture is kept and used again while
        the board stays the same (taking it costs ~5-60 ms). reuse=True: that part is out of
        sight (the player fills the window), so an older picture is better than none."""
        self.release()
        v = self.view
        if not _animations_on() or not v.winfo_ismapped():
            return
        try:
            v.update_idletasks()         # lay out, do not pump input events (see theme.settle)
            sc = _scale(v)
            vw, vh = v.winfo_width(), v.winfo_height()
            card_on = bool(self.card.winfo_manager()) and self.card.winfo_ismapped()
            top = self.anchor.winfo_y()
            key = self._key()
            lower = self._lower
            if lower is not None and lower["key"] != key and not (reuse and lower["key"][1] == vw):
                lower = None
            if lower is None:
                lower = self._take(key, card_on)
                if lower is None:
                    return
            self.gap = lower["gap"]
            if card_on:
                bottom = self.card.winfo_y() + self.card.winfo_height()
                if top < bottom:
                    # no room under a tall card (the player open): Tk stacks the save line
                    # inside it. Its place is under the card's edge, as the card shrinks back.
                    self.gap = round(12 * sc)
                    top = bottom + self.gap
                elif self.gap is None:
                    self.gap = top - bottom
            cy0 = min(top, self.card.winfo_y()) if card_on else top
            self.top0, self.cy0, self.vh, self.H, self.B = top, cy0, vh, lower["H"], lower["B"]
            self.board_off = lower["board_off"]
            self.hmin = round(46 * sc)
            c = self._ensure_canvas()
            c.configure(bg=_mode_pick(PAPER))
            c.delete("all")
            self.i_fill = c.create_rectangle(0, 0, vw, vh, fill=lower["fill"], width=0)
            self.i_body = c.create_image(0, 0, image=lower["body"], anchor="nw")
            self.i_strip = c.create_image(0, 0, image=lower["strip"], anchor="nw")
            self.active = True
            self.follow(first=True)
            c.place(x=0, y=cy0, relwidth=1, height=vh - cy0)
            tk.Misc.lift(c)
            if card_on:
                tk.Misc.lift(self.card)
            v.update_idletasks()
        except tk.TclError:
            self.release()

    def _key(self):
        return (self.board.version, self.view.winfo_width(), ctk.get_appearance_mode(), self.stamp)

    def _take(self, key, card_on):
        v = self.view
        sc = _scale(v)
        vw, vh = v.winfo_width(), v.winfo_height()
        top = self.anchor.winfo_y()
        if vh - top < 4 or vw < 4:
            return None
        img = snapshot(v, (0, top, vw, vh - top))
        if img is None or img.width < vw - 2 or img.height < 4:
            return None
        from PIL import ImageTk
        H = img.height
        B = min(H - 1, round((R_CARD + 12) * sc))        # the board's rounded bottom edge
        r, g, b = img.getpixel((vw // 2, H - B - 1))[:3]
        self._lower = {"key": key, "H": H, "B": B, "fill": f"#{r:02x}{g:02x}{b:02x}",
                       "body": ImageTk.PhotoImage(img.crop((0, 0, vw, H - B))),
                       "strip": ImageTk.PhotoImage(img.crop((0, H - B, vw, H))),
                       "board_off": self.board_view.winfo_y() - top,
                       "gap": top - (self.card.winfo_y() + self.card.winfo_height()) if card_on else None}
        return self._lower

    def prewarm(self):
        """While nothing moves: take the picture now if it is out of date, so a paste
        doesn't wait for it. Only with the card closed (the whole board in view)."""
        if self.active or self.card.winfo_manager() or not self.view.winfo_ismapped():
            return
        key = self._key()
        if (self._lower is None or self._lower["key"] != key) and key != self._failed:
            if self._take(key, False) is None:
                self._failed = key       # don't keep trying for the same board

    def forget(self):
        """What's under the card changed in a way the board can't tell (the save line)."""
        self.stamp += 1

    def follow(self, first=False, card_bottom=None):
        if not self.active:
            return
        if card_bottom is not None:
            top = card_bottom + (self.gap or 0)
        elif first or self.gap is None or not self.card.winfo_manager():
            top = self.top0
        else:
            top = self.card.winfo_y() + self.card.winfo_height() + self.gap
        if self.gap is None and self.card.winfo_manager() and card_bottom is None:
            # the card wasn't showing when the picture was taken: it opens above it now
            self.gap = self.top0 - (self.card.winfo_y() + self.card.winfo_height())
        y = top - self.cy0
        strip_y = max(self.vh - self.B, top + self.board_off + self.hmin) - self.cy0
        c = self.canvas
        c.coords(self.i_body, 0, y)
        c.coords(self.i_fill, 0, y + self.H - self.B, c.winfo_width() or 10000, self.vh * 2)
        c.coords(self.i_strip, 0, strip_y)
        if self.card.winfo_manager() and not self.morphing:
            tk.Misc.lift(self.card)

    # ------------------------------------------------------------------ the card, drawn
    def morph_begin(self, card_y, card_h):
        """Draw the card on the canvas from here on (in front of the real one, which can then
        change layout once, out of sight). Returns False when there's no canvas to draw on."""
        if not self.active:
            return False
        v, c = self.view, self.canvas
        sc = _scale(v)
        vw = v.winfo_width()
        r = round(R_CARD * sc)
        bw = max(1, round(sc))
        fill, line, paper = _mode_pick(PASS), _mode_pick(LINE), _mode_pick(PAPER)
        if card_y < self.cy0:          # the canvas has to reach up to the card's top
            self.cy0 = card_y
            c.place_configure(y=card_y, height=self.vh - card_y)
        from PIL import ImageTk
        corner = rounded_image(2 * r, 2 * r, r, fill, outline=line, width=bw, bg=paper)
        quads = [corner.crop(b) for b in ((0, 0, r, r), (r, 0, 2 * r, r), (0, r, r, 2 * r), (r, r, 2 * r, 2 * r))]
        self._corners = [ImageTk.PhotoImage(q) for q in quads]
        self.card_items = {
            "a": c.create_rectangle(0, 0, 0, 0, fill=fill, width=0),
            "b": c.create_rectangle(0, 0, 0, 0, fill=fill, width=0),
            "top": c.create_rectangle(0, 0, 0, 0, fill=line, width=0),
            "bottom": c.create_rectangle(0, 0, 0, 0, fill=line, width=0),
            "left": c.create_rectangle(0, 0, 0, 0, fill=line, width=0),
            "right": c.create_rectangle(0, 0, 0, 0, fill=line, width=0),
        }
        for i, img in enumerate(self._corners):
            self.card_items[f"c{i}"] = c.create_image(0, 0, image=img, anchor="nw")
        self.card_geom = (card_y - self.cy0, vw, r, bw)
        self.morphing = True
        tk.Misc.lift(c)                # in front of the real card now
        self.morph_draw(card_h)
        return True

    def morph_draw(self, card_h):
        y0, vw, r, bw = self.card_geom
        c, it = self.canvas, self.card_items
        y1 = y0 + max(2 * r, card_h)
        c.coords(it["a"], r, y0, vw - r, y1)
        c.coords(it["b"], 0, y0 + r, vw, y1 - r)
        c.coords(it["top"], r, y0, vw - r, y0 + bw)
        c.coords(it["bottom"], r, y1 - bw, vw - r, y1)
        c.coords(it["left"], 0, y0 + r, bw, y1 - r)
        c.coords(it["right"], vw - bw, y0 + r, vw, y1 - r)
        c.coords(it["c0"], 0, y0)
        c.coords(it["c1"], vw - r, y0)
        c.coords(it["c2"], 0, y1 - r)
        c.coords(it["c3"], vw - r, y1 - r)
        self.follow(card_bottom=self.cy0 + y1)

    def release(self):
        if self.canvas is not None and self.canvas.winfo_manager():
            self.view.update_idletasks()  # the real widgets are laid out underneath
            # Covered widgets can't paint: everything under the canvas repaints when it goes.
            # The card first, alone (a few widgets, one frame), then the board, which shows the
            # same as its picture: all at once, the card's words came in last, a frame or two
            # after the rest (an empty card flashed at the end of the shrink).
            if self.card.winfo_manager():
                tk.Misc.lift(self.card)
                self.view.update_idletasks()
            self.canvas.place_forget()
            self.view.update_idletasks()
        if self.canvas is not None:
            self.canvas.delete("all")
        self.active = self.morphing = False


# --------------------------------------------------------------------------- first run
_TIPS = [
    ("Paste, then Download",
     "Copy a video link in your browser, come back here, and press Ctrl+V then Enter. "
     "You can paste several links at once.",
     "A moment after you paste, VidGrab reads the link: the Quality list then shows the sizes "
     "that video really has, with how big each file will be."),
    ("Watch the board",
     "Every download gets its own row on the board below, with its progress.",
     "When it says READY, use Play or Show in folder. If it says FAILED, the reason is written "
     "under the title and Retry tries again."),
    ("Two more things",
     "For music, pick MP3 audio next to the link before you press Download: you get just the sound.",
     "If a video only plays when you're signed in, open Settings and pick your browser under "
     "“Use cookies from browser”."),
]


class ExtensionGuideCard(ctk.CTkFrame):
    """How the button gets into the browser: four numbered steps for the browser picked.

    A sheet in the window, not a system dialog: the close button or Got it puts it away. The
    browsers found on this computer are listed first, the rest wait behind one button.

    Everything a step asks for is right under it with a button: the extension's exact folder
    (Copy, Open folder), the browser page to paste in the address bar (Copy), the pairing code
    (Copy). Nothing has to be found by hand.

    The card sits centred on a sheet of the page's own colour that rises over the window and
    goes back down. Placed straight over the board (as it was), its rounded corners showed the
    page colour as square patches over the board's dark rows; on the sheet they match."""

    WIDTH = 520

    def __init__(self, app, on_close=None):
        self.sheet = tk.Frame(app.body, bg=_mode_pick(PAPER), bd=0, highlightthickness=0)
        ctk.AppearanceModeTracker.add(lambda m: self.sheet.configure(bg=_mode_pick(PAPER)), self.sheet)
        super().__init__(self.sheet, fg_color=PASS, border_width=1, border_color=LINE_STRONG,
                         corner_radius=R_CARD, width=self.WIDTH, bg_color=PAPER)
        self.app, self.f, self.on_close = app, app.f, on_close
        f = self.f
        self.primary, self.rest = install_guide.sections()
        self.selected = self.primary[0] if self.primary else "chrome"
        self.all_shown = False
        self._anim = None
        self._closing = False
        self._notes = {}
        self.ext_path = install_guide.ensure_copy(config.app_data_dir())

        head = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        head.pack(fill="x", padx=20, pady=(18, 0))
        ctk.CTkLabel(head, text="", image=ctk_icon("arrow-down", 18, ON_YELLOW), width=36, height=36,
                     fg_color=YELLOW, corner_radius=R_SMALL + 1).pack(side=_L, anchor="n")
        words = ctk.CTkFrame(head, fg_color="transparent", corner_radius=0)
        words.pack(side=_L, fill="x", expand=True, padx=_px(12, 0))
        ctk.CTkLabel(words, text=T("Install the browser extension"), font=f.heading, text_color=INK,
                     anchor=_W, height=22).pack(fill="x")
        ctk.CTkLabel(words, text=_wrapped(T("Four steps, one time only. Then a download button "
                                            "appears on videos in your browser."), f.small, 380),
                     font=f.small, text_color=STEEL, anchor=_W, justify=_JL,
                     wraplength=380).pack(fill="x")
        ctk.CTkButton(head, text="", image=ctk_icon("close", 16, STEEL), width=28, height=28,
                      corner_radius=R_SMALL, fg_color="transparent", hover_color=HOVER_PAPER,
                      command=self._dismiss).pack(side=_R, anchor="n")

        self.tabs = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        self.tabs.pack(fill="x", padx=20, pady=(14, 0))
        tk.Frame(self, height=1, bg=_mode_pick(LINE), bd=0, highlightthickness=0).pack(fill="x", padx=20,
                                                                                       pady=(12, 0))
        self.body_box = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        self.body_box.pack(fill="x", padx=20, pady=(4, 0))

        bar = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        bar.pack(fill="x", padx=20, pady=(14, 18))
        go = ctk.CTkButton(bar, text=T("Got it"), command=self._dismiss, height=38, width=130,
                           corner_radius=R_CTL, fg_color=YELLOW, hover_color=YELLOW_HOVER,
                           text_color=ON_YELLOW, font=f.button, border_color=YELLOW)
        go.pack(side=_R)
        ctk.CTkLabel(bar, text=_wrapped(T("The code changes when VidGrab closes. A new one comes "
                                          "from Settings."), f.small, 280),
                     font=f.small, text_color=STEEL, anchor=_W, justify=_JL,
                     wraplength=280).pack(side=_L, fill="x", expand=True)

        self._render_tabs()
        self._render_body()
        self.place(relx=0.5, rely=0.5, anchor="center")
        self.sheet.place(x=0, y=0, relwidth=1, relheight=1)
        self.sheet.lift()
        self._slide(True)

    # ------------------------------------------------------------------ motion
    def _slide(self, show, done=None):
        """The sheet rises over the window (and goes back down): one window move per frame,
        nothing re-laid out."""
        if self._anim:
            self._anim.cancel()
            self._anim = None
        away = max(1, self.app.body.winfo_height())
        try:
            now = float(self.sheet.place_info().get("y", 0))
        except (tk.TclError, ValueError):
            now = 0.0
        start = away if show and now == 0 else now
        end = 0 if show else away

        def step(p):
            self.sheet.place_configure(y=round(start + (end - start) * p))

        def finish():
            self._anim = None
            self.sheet.place_configure(y=round(end))
            if done:
                done()
        self.sheet.place_configure(y=round(start))
        self.app.update_idletasks()
        self._anim = Animator(self.app, "slow" if show else "base", step,
                              ease=_ease_out if show else _ease_in_out, done=finish, flush=True,
                              name="guide-in" if show else "guide-out")

    # ------------------------------------------------------------------ pieces
    def _code(self) -> str:
        return getattr(getattr(self.app, "bridge", None), "code", "") or ""

    def _copy_btn(self, master, text, label=None):
        """A Copy button that says Copied for a moment (or that the clipboard was busy)."""
        label = label or T("Copy")

        def press():
            ok = clipboard.copy_text(self.app, text)
            btn.configure(text=T(clipboard.confirmation(ok)))
            job = self._notes.pop(btn, None)
            if job:
                self.after_cancel(job)
            self._notes[btn] = self.after(1600, lambda: btn.winfo_exists() and btn.configure(text=label))
        btn = text_button(master, label, press, self.f)
        return btn

    def _field_box(self, master, text, font):
        box = ctk.CTkFrame(master, fg_color=FIELD, corner_radius=R_CTL)
        ctk.CTkLabel(box, text=text, font=font, text_color=INK, anchor=_W, justify=_JL,
                     wraplength=self.WIDTH - 210).pack(side=_L, fill="x", expand=True, padx=12, pady=7)
        return box

    def _open_folder(self):
        try:
            if sys.platform == "win32":
                os.startfile(self.ext_path)
            else:
                subprocess.Popen(["xdg-open", self.ext_path])
        except OSError as e:
            log.warning("could not open the extension folder %s: %s", self.ext_path, e)

    def _render_tabs(self):
        for w in self.tabs.winfo_children():
            w.destroy()
        self._chips = {}
        keys = self.primary + (self.rest if self.all_shown else [])
        ctk.CTkLabel(self.tabs, text=T("Your browser"), font=self.f.small, text_color=STEEL,
                     height=30).pack(side=_L, padx=_px(0, 10))
        holder = ctk.CTkFrame(self.tabs, fg_color="transparent", corner_radius=0)
        holder.pack(side=_L, fill="x", expand=True)
        row = None
        for i, key in enumerate(keys):
            if i % 5 == 0:                  # five chips a line: nine browsers wrap, not overflow
                row = ctk.CTkFrame(holder, fg_color="transparent", corner_radius=0)
                row.pack(fill="x", pady=(0 if i == 0 else 6, 0))
            name = install_guide.BY_KEY[key]["name"]
            chip = ctk.CTkButton(row, text=name, width=20, height=30, corner_radius=15, font=self.f.small,
                                 command=lambda k=key: self._select(k))
            chip.pack(side=_L, padx=_px(0, 6))
            self._chips[key] = chip
        self._paint_chips()
        if self.rest and not self.all_shown:
            text_button(row, T("More browsers"), self._more, self.f).pack(side=_L, padx=_px(4, 0))

    def _render_body(self):
        for w in self.body_box.winfo_children():
            w.destroy()
        b = install_guide.BY_KEY.get(self.selected)
        if not b:
            return
        f = self.f
        flds = install_guide.fields_for(self.selected, self._code(), self.ext_path)
        flds = {k: (v if k in ("path", "page", "code") else tr(v) if isinstance(v, str) else v)
                for k, v in flds.items()}
        text_w = self.WIDTH - 100
        for n, step in enumerate(install_guide.steps(self.selected), 1):
            try:
                title = tr(step["title"], **flds)
                body = tr(step["body"], **flds)
            except (KeyError, IndexError):
                title, body = step["title"], step["body"]
            row = ctk.CTkFrame(self.body_box, fg_color="transparent", corner_radius=0)
            row.pack(fill="x", pady=(12, 0))
            row.grid_columnconfigure(_gc(1), weight=1)
            ctk.CTkLabel(row, text=str(n), width=26, height=26, corner_radius=R_SMALL, fg_color=YELLOW,
                         text_color=ON_YELLOW, font=f.button).grid(row=0, column=_gc(0), sticky="n",
                                                                     padx=_px(0, 12))
            col = ctk.CTkFrame(row, fg_color="transparent", corner_radius=0)
            col.grid(row=0, column=_gc(1), sticky="ew")
            ctk.CTkLabel(col, text=_wrapped(title, f.body, text_w), font=f.body, text_color=INK,
                         anchor=_W, justify=_JL, wraplength=text_w).pack(fill="x")
            action = step.get("action", "")
            if action == "path":
                if self.ext_path:
                    box = self._field_box(col, self.ext_path, f.small)
                    self._copy_btn(box, self.ext_path).pack(side=_R, padx=_px(0, 6))
                    text_button(box, T("Open folder"), self._open_folder, f).pack(side=_R)
                    box.pack(fill="x", pady=(6, 0))
                else:
                    ctk.CTkLabel(col, text=_wrapped(T("This copy of VidGrab doesn't carry the extension. "
                                                      "Download it again from the releases page."),
                                                    f.small, text_w),
                                 font=f.small, text_color=ERROR_TEXT, anchor=_W, justify=_JL,
                                 wraplength=text_w).pack(fill="x", pady=(4, 0))
            elif action == "page":
                box = self._field_box(col, b["page"], f.medium)
                self._copy_btn(box, b["page"]).pack(side=_R, padx=_px(0, 6))
                box.pack(fill="x", pady=(6, 0))
                ctk.CTkLabel(col, text=_wrapped(body, f.small, text_w), font=f.small, text_color=STEEL,
                             anchor=_W, justify=_JL, wraplength=text_w).pack(fill="x", pady=(4, 0))
            elif action == "code":
                line = ctk.CTkFrame(col, fg_color="transparent", corner_radius=0)
                line.pack(fill="x", pady=(6, 0))
                self.chip = CodeChip(line, self.app, self._code(), f)
                self.chip.pack(side=_L)
                ctk.CTkLabel(col, text=_wrapped(T("No VidGrab icon? Click the puzzle piece in the toolbar "
                                                  "and pin it."), f.small, text_w),
                             font=f.small, text_color=STEEL, anchor=_W, justify=_JL,
                             wraplength=text_w).pack(fill="x", pady=(4, 0))
            else:
                ctk.CTkLabel(col, text=_wrapped(body, f.small, text_w), font=f.small, text_color=STEEL,
                             anchor=_W, justify=_JL, wraplength=text_w).pack(fill="x", pady=(2, 0))

    def _paint_chips(self):
        for key, chip in self._chips.items():
            on = key == self.selected
            chip.configure(fg_color=INK if on else FIELD, hover_color=INK if on else FIELD_HOVER,
                           text_color=PASS if on else INK)

    def _select(self, key):
        """Another browser: the chips change colour in place, and the steps change under a
        picture of the old ones that fades out. It used to destroy and rebuild every chip and
        every step with the card showing, so the card was seen emptying, refilling piece by
        piece and jumping as its height changed at each new line."""
        if key == self.selected:
            return
        self.selected = key
        self._paint_chips()
        self.app.fader.run(self, self._render_body, ms=170)

    def _more(self):
        self.all_shown = True
        self.app.fader.run(self, self._render_tabs, ms=170)

    def _dismiss(self):
        if self._closing:
            return
        self._closing = True
        try:
            self.app._set(install_guide.SEEN_KEY, True)
        except Exception:
            log.exception("could not remember that the extension guide was seen")

        def gone():
            if self.winfo_exists():
                self.destroy()
            elif self.sheet.winfo_exists():
                self.sheet.destroy()
            if self.on_close:
                self.on_close()
        if self.winfo_exists():
            self._slide(False, gone)
        else:
            gone()

    def destroy(self):
        if self._anim:
            self._anim.cancel()
            self._anim = None
        for job in self._notes.values():
            try:
                self.after_cancel(job)
            except tk.TclError:
                pass
        self._notes = {}
        sheet = getattr(self, "sheet", None)
        super().destroy()
        if sheet is not None:
            try:
                sheet.destroy()
            except tk.TclError:
                pass


class Welcome(ctk.CTkFrame):
    """First launch only: choose the download folder, then three short tips."""

    def __init__(self, app):
        super().__init__(app.body, fg_color=PAPER, corner_radius=0)
        self.app, self.f, self.step = app, app.f, 0
        self.folder = app.settings["download_dir"]
        self.card = ctk.CTkFrame(self, fg_color=PASS, border_width=1, border_color=LINE, corner_radius=18)
        self.card.place(relx=0.5, rely=0.46, anchor="center")
        self.place(x=0, y=0, relwidth=1, relheight=1)
        self.lift()
        app.bind("<Return>", lambda e: self._next(), add="+")
        app.bind("<Escape>", lambda e: self.step and self._finish(), add="+")
        self._render()

    # one screen = step label, title, body, (folder row), buttons
    def _render(self):
        for w in self.card.winfo_children():
            w.destroy()
        f, total = self.f, len(_TIPS) + 1
        inner = ctk.CTkFrame(self.card, fg_color="transparent", corner_radius=0)
        inner.pack(padx=40, pady=(32, 28))
        tk.Frame(inner, width=int(552 * _scale(inner)), height=1, bg=_mode_pick(PASS)).pack()  # same width every step
        top = ctk.CTkFrame(inner, fg_color="transparent", corner_radius=0)
        top.pack(fill="x")
        if self.step == 0:
            Mark(top, size=30, bg=PASS).pack(side=_L, padx=_px(0, 12))
        ctk.CTkLabel(top, text=T("STEP {n} OF {total}", n=self.step + 1, total=total) if self.step
                     else T("WELCOME TO VIDGRAB"), font=f.label, text_color=STEEL, height=18).pack(side=_L)
        self._dots(top, total)

        def text(t, font, color, pady):
            t = tr(t)
            ctk.CTkLabel(inner, text=_wrapped(t, font, 530), font=font, text_color=color, anchor=_W, justify=_JL,
                         wraplength=int(540)).pack(fill="x", pady=pady)

        if self.step == 0:
            text("Where should your downloads go?", f.heading, INK, (22, 6))
            text("Pick a folder once. You can change it any time in Settings.", f.body, STEEL, (0, 18))
            row = ctk.CTkFrame(inner, fg_color=FIELD, corner_radius=R_CTL)
            row.pack(fill="x")
            self.path_lbl = ctk.CTkLabel(row, text=_short_path(self.folder, 58), font=f.medium,
                                         text_color=INK, anchor=_W)
            self.path_lbl.pack(side=_L, fill="x", expand=True, padx=14, pady=10)
            text_button(row, T("Choose another folder"), self._choose, f).pack(side=_R, padx=8)
            primary = "Use this folder"
        else:
            title, line1, line2 = _TIPS[self.step - 1]
            text(title, f.heading, INK, (22, 6))
            text(line1, f.body, INK, (0, 10))
            text(line2, f.body, STEEL, (0, 4))
            primary = "Start downloading" if self.step == len(_TIPS) else "Next"

        bar = ctk.CTkFrame(inner, fg_color="transparent", corner_radius=0)
        bar.pack(fill="x", pady=(28, 0))
        go = ctk.CTkButton(bar, text=T(primary), command=self._next, corner_radius=R_CTL, height=44, width=190,
                           fg_color=YELLOW, hover_color=YELLOW_HOVER, text_color="#101214",
                           font=f.button, border_color=YELLOW)
        _focusable(go, go.invoke, "#101214")
        go.pack(side=_R)
        if self.step:
            text_button(bar, T("Back"), self._back, f).pack(side=_L)
            if self.step < len(_TIPS):
                text_button(bar, T("Skip tips"), self._finish, f).pack(side=_L, padx=_px(12, 0))
        # after the app's own focus on the link box; the step may be gone by then (quick Enter presses)
        self.after(300, lambda: go.winfo_exists() and go._canvas.focus_set())

    def _dots(self, parent, total):
        holder = ctk.CTkFrame(parent, fg_color="transparent", corner_radius=0)
        holder.pack(side=_R)
        for i in range(total):
            ctk.CTkFrame(holder, width=20 if i == self.step else 8, height=8, corner_radius=4,
                         fg_color=INK if i == self.step else SELECT).pack(side=_L, padx=2)

    def _choose(self):
        d = filedialog.askdirectory(initialdir=self.folder if os.path.isdir(self.folder) else os.path.expanduser("~"),
                                    title=tr("Choose where downloads go"), parent=self.app)
        if d:
            self.folder = os.path.normpath(d)
            self.path_lbl.configure(text=_short_path(self.folder, 58))

    def _next(self):
        if not self.winfo_exists():
            return
        if self.step == 0:
            self.app._apply_download_dir(self.folder)
        if self.step >= len(_TIPS):
            return self._finish()
        self.step += 1
        self._render()

    def _back(self):
        self.step = max(0, self.step - 1)
        self._render()

    def _finish(self):
        if self.step == 0:
            self.app._apply_download_dir(self.folder)
        self.app._set("welcomed", True)
        self.app.after(250, self.app._guide_if_new)
        self.app.unbind("<Return>")
        self.app.unbind("<Escape>")
        self.destroy()
        self.app.url_entry.focus_set()


# --------------------------------------------------------------------------- update card
def _release_points(notes, limit=5):
    """Release notes as a few short bullet lines (headings and markdown dropped)."""
    out = []
    for line in (notes or "").splitlines():
        line = line.strip()
        if not line or line.lower().startswith(("what's new", "what’s new", "#")):
            continue
        line = re.sub(r"^[-*•]\s*", "", line)
        line = re.sub(r"[*_`]", "", line)
        out.append("•  " + _short(line, 110))
        if len(out) == limit:
            break
    return out


class CodeChip(ctk.CTkFrame):
    """The pairing code itself: click it and it is on the clipboard.

    A readonly tk.Entry inside the card's own colours, so the code can still be selected and
    copied by hand when the clipboard is busy. The confirmation is *placed* over the code
    instead of packed beside it: the card must not change size when it appears, and nothing
    moves under the pointer that just clicked. The clipboard call runs on the Tk thread, here,
    and clipboard.py turns a locked clipboard into a word instead of an exception.
    """

    def __init__(self, master, app, code, fonts, chars=8):
        super().__init__(master, fg_color=FIELD, corner_radius=R_CTL)
        self.app, self.f = app, fonts
        self.text = install_guide.code_text(code)
        family = fonts.medium.cget("family")
        size = fonts.medium.cget("size")
        # A plain tk.Entry takes one colour, not CTk's (light, dark) pair: resolve the pair for the
        # current mode here, and again when the mode changes (_set_appearance_mode below).
        self.entry = tk.Entry(self, bd=0, highlightthickness=0, relief="flat", justify="center",
                              font=(family, size), width=chars, cursor="hand2")
        self._entry_colours()
        self.entry.insert(0, self.text)
        self.entry.configure(state="readonly")
        self.entry.pack(padx=10, pady=5)
        self.entry.bind("<Button-1>", lambda e: self.copy())
        self.entry.bind("<Return>", lambda e: self.copy())
        self.note = ctk.CTkLabel(self, text="", font=fonts.small, text_color=STEEL, fg_color=FIELD,
                                 corner_radius=R_SMALL)
        self._after = None

    def _entry_colours(self):
        bg, ink = self._apply_appearance_mode(FIELD), self._apply_appearance_mode(INK)
        self.entry.configure(readonlybackground=bg, background=bg, fg=ink, insertbackground=ink)

    def _set_appearance_mode(self, mode_string):
        super()._set_appearance_mode(mode_string)
        if getattr(self, "entry", None) is not None and self.entry.winfo_exists():
            self._entry_colours()

    def copy(self) -> bool:
        # the digits only: the space is for reading. Pasted with it ("123 456", 7 characters)
        # into the popup's 6-character box, the browser cut the last digit before it was cleaned
        digits = "".join(ch for ch in self.text if ch.isdigit()) or self.text
        ok = clipboard.copy_text(self.app, digits, select=self._select)
        self._flash(T(clipboard.confirmation(ok)), ok)
        return ok

    def _select(self):
        if self.entry.winfo_exists():
            self.entry.selection_range(0, "end")

    def _flash(self, text, ok=True):
        if not self.note.winfo_exists():
            return
        self.note.configure(text=text, text_color=STEEL if ok else ERROR_TEXT)
        self.note.place(relx=0.5, rely=0.5, anchor="center", relwidth=1, relheight=1)   # covers the whole code
        self.note.lift()
        if self._after:
            try:
                self.after_cancel(self._after)
            except Exception:
                pass
        self._after = self.after(1200, self._hide)

    def _hide(self):
        self._after = None
        if self.note.winfo_exists():
            self.note.place_forget()


class AskCard(ctk.CTkFrame):
    """Yes/no inside the window.

    Windows' own message box is drawn by the system in the light theme, whatever the app looks
    like: over this window it arrived as a bright white rectangle, and without a parent it can
    open behind the window or on another monitor. Same question, same two buttons, drawn by the
    app, in the app's own colours."""

    def __init__(self, app, title, body, ok_text, cancel_text, on_ok, code=""):
        super().__init__(app, fg_color=PASS, border_width=1, border_color=LINE_STRONG,
                         corner_radius=R_CARD, width=460)
        self.on_ok = on_ok
        f = app.f
        ctk.CTkLabel(self, text=_visual(title), font=f.heading, text_color=INK, anchor=_W,
                     justify=_JL, wraplength=410).pack(fill="x", padx=22, pady=(18, 6))
        if code:
            self.chip = CodeChip(self, app, code, f)
            self.chip.pack(anchor=_W, padx=22, pady=(4, 2))
            ctk.CTkLabel(self, text=T("Click the code to copy it"), font=f.small,
                         text_color=STEEL, anchor=_W).pack(fill="x", padx=22)
        ctk.CTkLabel(self, text=_wrapped(body, f.body, 410), font=f.body, text_color=STEEL,
                     anchor=_W, justify=_JL, wraplength=410).pack(fill="x", padx=22)
        bar = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        bar.pack(fill="x", padx=22, pady=(16, 18))
        go = ctk.CTkButton(bar, text=T(ok_text), command=self._ok, height=38, width=150,
                           corner_radius=R_CTL, fg_color=YELLOW, hover_color=YELLOW_HOVER,
                           text_color=ON_YELLOW, font=f.button, border_color=YELLOW)
        _focusable(go, go.invoke, ON_YELLOW)
        go.pack(side=_R)
        if cancel_text:      # a notice ("OK" only) has no second button, not an empty one
            text_button(bar, T(cancel_text), self._cancel, f).pack(side=_R, padx=_px(10, 0))
        self.place(relx=0.5, rely=0.42, anchor="center")
        self.lift()
        # focus sits on the button's canvas, and Tk does not walk up the widget tree for
        # bindings: the keys have to be on the widget that actually has the focus
        for w in (go._canvas, self):
            w.bind("<Escape>", lambda e: self._cancel())
            w.bind("<Return>", lambda e: self._ok())
        self.after(30, lambda: go._canvas.focus_set() if go.winfo_exists() else None)

    def _ok(self):
        if not self.winfo_exists():
            return
        self.destroy()
        if self.on_ok is not None:   # a notice's OK only closes it (it raised TypeError here)
            self.on_ok()

    def _cancel(self):
        if self.winfo_exists():
            self.destroy()


class UpdateCard(ctk.CTkFrame):
    """Small card in the window's bottom-right: offer, confirm, live progress, failure."""

    WIDTH = 380

    def __init__(self, app, rel, on_update, on_later):
        # The card sits in a frame of its own whose height is what the layout sees: the frame
        # grows and shrinks, the card slides inside it, and the card is never squeezed (which
        # would re-lay out its words every frame).
        self.holder = tk.Frame(app.body, bg=_mode_pick(PAPER), bd=0, highlightthickness=0, height=1)
        self.holder.pack_propagate(False)
        ctk.AppearanceModeTracker.add(lambda m: self.holder.configure(bg=_mode_pick(PAPER)), self.holder)
        super().__init__(self.holder, fg_color=PASS, border_width=1, border_color=LINE_STRONG,
                         corner_radius=R_CARD)
        self.app, self.f, self.rel = app, app.f, rel
        self.on_update, self.on_later = on_update, on_later
        self.confirmed = False
        self._anim = None
        self._shown_frac = 0.0
        self._waiting = False      # the downloader is between retries: bar stays, no failure
        f = self.f

        top = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        top.pack(fill="x", padx=16, pady=(16, 0))
        ctk.CTkLabel(top, text="", image=ctk_icon("arrow-down", 18, ON_YELLOW), width=36, height=36,
                     fg_color=YELLOW, corner_radius=R_SMALL + 1).pack(side=_L, anchor="n")
        words = ctk.CTkFrame(top, fg_color="transparent", corner_radius=0)
        words.pack(side=_L, fill="x", expand=True, padx=_px(12, 0))
        self.title = ctk.CTkLabel(words, text=T("VidGrab {v} is ready", v=rel.version), font=f.heading,
                                  text_color=INK, anchor=_W, height=22)
        self.title.pack(fill="x")
        self.sub = ctk.CTkLabel(words, text="", font=f.small,
                                text_color=STEEL, anchor=_W, justify=_JL, wraplength=250)
        self._set_sub(tr("You have {v}. It takes a few seconds.", v=APP_VERSION))
        self.sub.pack(fill="x")
        close = ctk.CTkButton(top, text="", image=ctk_icon("close", 16, STEEL), width=28, height=28,
                              corner_radius=R_SMALL, fg_color="transparent", hover_color=HOVER_PAPER,
                              command=self._later)
        close.pack(side=_R, anchor="n")

        self.notes = ctk.CTkFrame(self, fg_color=FIELD, corner_radius=R_CTL)
        points = _release_points(rel.notes)
        for line in points:
            ctk.CTkLabel(self.notes, text=line, font=f.small, text_color=INK, anchor="w", justify="left",
                         wraplength=self.WIDTH - 70).pack(fill="x", padx=12, pady=(0, 2))
        self._has_notes = bool(points)

        self.body = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        self.body.pack(fill="x", padx=16, pady=(14, 16))
        self._offer()
        self._slide_in()

    # ------------------------------------------------------------------ states
    def _set_sub(self, text, color=STEEL):
        self.sub.configure(text=_wrapped(text, self.f.small, 240), text_color=color)

    def _clear(self):
        for w in self.body.winfo_children():
            w.destroy()

    def _buttons(self, primary, secondary, on_primary, on_secondary):
        row = ctk.CTkFrame(self.body, fg_color="transparent", corner_radius=0)
        row.pack(fill="x", pady=(12, 0))
        go = ctk.CTkButton(row, text=T(primary), command=on_primary, height=38, corner_radius=R_CTL,
                           fg_color=YELLOW, hover_color=YELLOW_HOVER, text_color=ON_YELLOW, font=f_button(self),
                           border_color=YELLOW)
        _focusable(go, go.invoke, ON_YELLOW)
        go.pack(side=_R)
        text_button(row, T(secondary), on_secondary, self.f).pack(side=_R, padx=_px(0, 10))
        if self._has_notes and not self.notes.winfo_manager():
            text_button(row, T("What's new"), self._show_notes, self.f).pack(side=_L)

    def _offer(self):
        self._clear()
        self._buttons("Update now", "Later", self._go, self._later)

    def _show_notes(self):
        self.notes.pack(fill="x", padx=16, pady=(12, 0), before=self.body)
        for w in self.notes.winfo_children():
            w.pack_configure(pady=2)
        self.notes.winfo_children()[0].pack_configure(pady=(10, 2))
        self.notes.winfo_children()[-1].pack_configure(pady=(2, 10))
        self._offer()

    def confirm(self, running):
        self.title.configure(text=T("Stop downloads and update?"))
        self._set_sub(tr("{n} download is still running." if running == 1 else "{n} downloads are still running.",
                         n=running) + " " + tr("They stop when VidGrab restarts and pick up where they left off "
                                                "if you download the same link again."))
        self._clear()
        self._buttons("Update anyway", "Not now", self._go_anyway, self._later)

    def progress(self, frac, waiting=False):
        """Download progress. waiting=True is a transient wait (the downloader is between
        retries): the bar stays where it is and the card does NOT fail — only a final
        failure (an exception from the download) calls failed()."""
        if not getattr(self, "_bar", None):
            self.title.configure(text=T("Updating to {v}", v=self.rel.version))
            self._set_sub(tr("Downloading… keep VidGrab open."))
            self.notes.pack_forget()
            self._clear()
            self._bar = ProgressBar(self.body, FIELD_HOVER, YELLOW, height=6, corner_radius=3, border_width=0)
            self._bar.set(self._shown_frac)
            self._bar.pack(fill="x", pady=(6, 0))
            self._pct = ctk.CTkLabel(self.body, text=f"{self._shown_frac:.0%}", font=f_status(self),
                                     text_color=INK, anchor=_W)
            self._pct.pack(fill="x", pady=(6, 0))
        if waiting:
            self._waiting = True
            self._set_sub(tr("Connection lost — retrying…"))
            return
        if self._waiting:
            self._waiting = False
            self.title.configure(text=T("Updating to {v}", v=self.rel.version))
            self._set_sub(tr("Downloading… keep VidGrab open."))
        self._target = frac
        if not getattr(self, "_ease_job", None):
            self._ease()

    def _ease(self):
        self._ease_job = None
        if getattr(self, "_bar", None) is None:   # failed() took the bar away mid-glide
            return
        gap = self._target - self._shown_frac
        self._shown_frac = self._target if abs(gap) < 0.002 else self._shown_frac + gap * (0.2 if _animations_on() else 1.0)
        try:
            self._bar.set(self._shown_frac)
            self._pct.configure(text=f"{self._shown_frac:.0%}")
        except tk.TclError:
            return
        if self._shown_frac != self._target:
            self._ease_job = self.after(motion.FRAME_MS, self._ease)

    def _stop_ease(self):
        job, self._ease_job = getattr(self, "_ease_job", None), None
        if job:
            try:
                self.after_cancel(job)
            except tk.TclError:
                pass

    def installing(self):
        self._waiting = False
        self._target = 1.0
        self._stop_ease()            # one glide at a time (a second loop ran at double speed)
        self._ease()
        self.title.configure(text=T("Installing"))
        self._set_sub(tr("VidGrab restarts in a moment."))

    def failed(self, msg):
        self._waiting = False
        self._stop_ease()            # its next frame read the bar this sets to None and raised
        self._bar = None
        self.title.configure(text=T("The update didn't finish"))
        self._set_sub(msg, ERROR_TEXT)
        self._clear()
        self._buttons("Try again", "Close", self._go, self._later)

    # ------------------------------------------------------------------ actions
    def _go(self):
        self.on_update()

    def _go_anyway(self):
        self.confirmed = True
        self.on_update()

    def _later(self):
        if self.app._updating:
            return
        self.on_later()
        self._slide_out()

    # ------------------------------------------------------------------ motion
    def _slide_in(self):
        """Take its place in the layout, above the views, instead of floating over them.

        As a floating card in the corner it covered the last rows of the board and their
        Play / Show in folder buttons, and it could land while the user was pasting a link.
        In the layout the board simply gets less height, and nothing is hidden.

        It used to appear in one frame, pushing everything under it down at once. Now its
        frame opens and the card slides down into it, bottom edge first, the way the
        preview card opens; while it is open the frame follows the card (notes, progress)."""
        if self._anim:
            self._anim.cancel()
            self._anim = None
        app = self.app
        sc = _scale(app)
        self._gap = round(16 * sc)
        self.place(x=0, y=0, relwidth=1)
        self.holder.pack(fill="x", padx=round(28 * sc), pady=(0, 0), before=app.slot)
        app.update_idletasks()
        target = max(1, self.winfo_reqheight())
        self._move(0.0, target)

        def done():
            self._anim = None
            self._fit()
        self._anim = Animator(app, "slow", lambda p: self._move(p, target), ease=_ease_out, done=done,
                              flush=True, name="update-in")
        self.bind("<Configure>", lambda e: self._fit(), add=True)

    def _move(self, p, full):
        """p 0..1 of the card showing: the frame's height and gap, the card's place in it."""
        h = max(1, round(full * p))
        self.holder.configure(height=h)
        self.holder.pack_configure(pady=(round(self._gap * p), 0))
        self.place_configure(y=h - full)

    def _fit(self):
        """Outside its own motion the frame is exactly the card's height (its words change)."""
        if self._anim is not None or not self.winfo_exists():
            return
        h = self.winfo_reqheight()
        if h > 1 and self.holder.winfo_reqheight() != h:
            self.holder.configure(height=h)

    def _slide_out(self):
        if self._anim:
            self._anim.cancel()
            self._anim = None
        if not self.holder.winfo_manager():
            self.destroy()
            return
        full = max(1, self.winfo_height(), self.winfo_reqheight())
        start = max(1, self.holder.winfo_height()) / full

        def done():
            self._anim = None
            self.destroy()
        self._anim = Animator(self.app, "base", lambda p: self._move(start * (1 - p), full),
                              ease=_ease_in_out, done=done, flush=True, name="update-out")

    def destroy(self):
        if self._anim:
            self._anim.cancel()
            self._anim = None
        holder = getattr(self, "holder", None)
        super().destroy()
        if holder is not None:
            try:
                holder.destroy()
            except tk.TclError:
                pass


def f_button(w):
    return w.f.button


def f_status(w):
    return w.f.status


# --------------------------------------------------------------------------- intro
class Intro(tk.Canvas):
    """Launch intro on the header's ink: the mark assembles (play triangle drops into the
    tray), the name settles letter by letter, a yellow line under it fills while the app
    builds behind it, then the sheet rolls up into the header, the logo landing exactly
    where the header's sits.

    Time is virtual: it stops at HOLD until the app says it is ready, and a frame that
    arrives late (the app was building) never makes the animation jump."""

    TAGLINE = "PASTE A LINK  ·  GET THE FILE"
    HOLD = 1.25                      # logo complete; waits here for the app
    COLLAPSE = (1.40, 1.90)          # seconds: rise into the header
    END = COLLAPSE[1]

    def __init__(self, app):
        self.app = app
        self.bg = _mode_pick(HEADER)
        super().__init__(app, bg=self.bg, highlightthickness=0, bd=0)
        self.place(x=0, y=0, relwidth=1, relheight=1)
        self.sc = _scale(app)
        self.family = app.f.wordmark.cget("family")
        self.label_family = app.f.label.cget("family")
        self._fonts = {}
        self._job = None
        self._done = None
        self._finished = False
        self._on_hold = None
        self.t0 = None
        self.vt = 0.0               # virtual time
        self._last = None
        self.loaded = 0.0           # app build progress 0..1 (set by the app)
        self.shown = 0.0            # the line's drawn fill, easing toward loaded
        self.released = False
        self._target = None
        self.bind("<Button-1>", lambda e: self.skip())
        self._key = app.bind("<KeyPress>", lambda e: self.skip(), add="+")
        # first use of a font mid-animation costs a frame: make the logo's fonts up front
        self.font(self.family, 78 * self.sc).measure("VidGrab" + _FLAP_CHARS)
        self.tagline = T(self.TAGLINE)
        self.font(self.label_family, 15 * self.sc).measure(self.tagline)

    def font(self, family, px):
        key = (family, max(1, round(px)))
        if key not in self._fonts:
            self._fonts[key] = tkinter.font.Font(root=self, family=family, size=-key[1])
        return self._fonts[key]

    def play(self, done, on_hold=None):
        import gc
        self._done, self._on_hold = done, on_hold
        gc.collect()
        gc.disable()
        self.t0 = self._last = time.perf_counter()
        self._frame()

    def release(self):
        """The app is built: roll up as soon as the loading line is full."""
        self.loaded = 1.0
        self.released = True

    def warm_fonts(self):
        """The roll-up draws the name at every size from 78 to 28 px; making a Tk font is
        slow, so make them all now (while the app builds) instead of one per frame."""
        sc = self.sc
        for px in range(round(26 * sc), round(80 * sc) + 2):
            self.font(self.family, px).measure("VidGrab")
        self.font(self.app.f.tab.cget("family"), round(16 * sc)).measure("Download")

    def skip(self):
        """Click or key: finish the logo now (the roll-up still waits for the app)."""
        self.vt = max(self.vt, self.HOLD - 0.05)

    # where the header draws its mark and wordmark, in this canvas's pixels
    def _header_spots(self):
        app = self.app
        ox, oy = app.winfo_rootx(), app.winfo_rooty()
        m, w = app.header_mark, app.header_word
        word_px = round(28 * self.sc)
        tw = self.font(self.family, word_px).measure("VidGrab")
        return {
            "mx": m.winfo_rootx() - ox, "my": m.winfo_rooty() - oy, "ms": m.s,
            "tx": w.winfo_rootx() - ox + (w.winfo_width() - tw) / 2,
            "ty": w.winfo_rooty() - oy + w.winfo_height() / 2,
            "tpx": word_px, "h": app.header_bar.winfo_height(), "tabs": self._header_tabs(ox, oy),
        }

    def _header_tabs(self, ox, oy):
        """Tab names and the yellow underline, so the sheet already looks like the header
        when it hands over (otherwise the tabs pop in a frame after it is gone)."""
        app = self.app
        app._move_indicator(animate=False)
        items = []
        tab_px = round(16 * self.sc)
        for name, (btn, _holder) in app.tabs.items():
            items.append(("text", btn.winfo_rootx() - ox + btn.winfo_width() / 2,
                          btn.winfo_rooty() - oy + btn.winfo_height() / 2, btn.cget("text"), tab_px,
                          "#F2F2F0" if name == app._current else "#A4A9AE"))
        ind = app.indicator
        if ind.winfo_ismapped():
            x, y = ind.winfo_rootx() - ox, ind.winfo_rooty() - oy
            items.append(("bar", x, y, x + ind.winfo_width(), y + ind.winfo_height()))
        return items

    def _frame(self):
        now = time.perf_counter()
        dt = min(now - self._last, 1 / 30)       # a late frame continues, it doesn't skip
        self._last = now
        self.shown += (self.loaded - self.shown) * min(1.0, dt * 14)
        if self.loaded - self.shown < 0.004:
            self.shown = self.loaded
        if self.vt < self.HOLD:
            self.vt = min(self.HOLD, self.vt + dt)
            if self.vt >= self.HOLD and self._on_hold:
                hook, self._on_hold = self._on_hold, None
                self.after(1, hook)
        elif self.released and self.shown >= 1.0:
            self.vt += dt
        try:
            self._draw(self.vt)
        except tk.TclError:
            # the window is closing: nothing left to draw on, but the collector must not stay off
            import gc
            gc.enable()
            return
        except Exception:
            # A failed frame used to stop the intro where it was: the sheet covered the window
            # for good and Python's garbage collector stayed switched off. Log it and hand the
            # app over without the rest of the animation.
            log.exception("launch intro failed; skipping to the app")
            self.finish()
            return
        if self.vt < self.END:
            self._job = self.after(16, self._frame)
        else:
            self.finish()

    def _draw(self, t):
        sc, W, H = self.sc, self.winfo_width(), self.app.winfo_height()
        self.delete("all")
        # centre composition: mark + wordmark side by side
        S, gap, px = 88 * sc, 26 * sc, 78 * sc
        tw = self.font(self.family, px).measure("VidGrab")
        gx = (W - (S + gap + tw)) / 2
        cy = H * 0.45
        mx, my, ms = gx, cy - S / 2, S
        tx, ty, tpx = gx + S + gap, cy, px

        # roll-up: mark and name glide into the header while the sheet shrinks to it
        c = _ease_in_out(_span(t, *self.COLLAPSE))
        if c > 0:
            if self._target is None:
                self._target = self._header_spots()
            h = self._target
            mx, my, ms = _lerp(mx, h["mx"], c), _lerp(my, h["my"], c), _lerp(ms, h["ms"], c)
            tx, ty, tpx = _lerp(tx, h["tx"], c), _lerp(ty, h["ty"], c), _lerp(tpx, h["tpx"], c)
            self.place_configure(relheight=0, height=max(h["h"], round(_lerp(H, h["h"], c))))

        self._draw_mark(mx, my, ms, t)
        self._draw_name(tx, ty, tpx, t)
        tabs = _span(t, 1.60, self.END - 0.05)
        if tabs > 0 and self._target:
            tab_family = self.app.f.tab.cget("family")
            for item in self._target["tabs"]:
                if item[0] == "text":
                    _, x, y, text, px, color = item
                    self.create_text(x, y, text=text, anchor="center", font=self.font(tab_family, px),
                                     fill=_mix(self.bg, color, tabs))
                else:
                    _, x0, y0, x1, y1 = item
                    mid, half = (x0 + x1) / 2, (x1 - x0) / 2 * _ease_out(tabs)
                    self.create_rectangle(mid - half, y0, mid + half, y1, fill=YELLOW, width=0)

        # loading line and tagline: in after the name, out before the roll-up
        fade_out = 1 - _span(t, self.HOLD, 1.40)
        rule = _ease_out(_span(t, 0.85, 1.20))
        if rule > 0 and fade_out > 0:
            ry = cy + S / 2 + 22 * sc
            full = S + gap + tw
            lh = max(3, round(3 * sc))
            self._rrect(gx, ry, gx + full * rule, ry + lh, lh / 2, _mix(self.bg, "#2A2E33", fade_out))
            if self.shown > 0:
                self._rrect(gx, ry, gx + full * rule * self.shown, ry + lh, lh / 2, _mix(self.bg, YELLOW, fade_out))
        tag = _span(t, 0.95, self.HOLD) * fade_out
        if tag > 0:
            self.create_text(W / 2, cy + S / 2 + 52 * sc, text=self.tagline, anchor="center",
                             font=self.font(self.label_family, 15 * sc), fill=_mix(self.bg, "#A4A9AE", tag))

    def _draw_mark(self, x, y, s, t):
        grow = _ease_back(_span(t, 0.05, 0.45))
        if grow <= 0:
            return
        half = s * grow / 2
        cx, cy = x + s / 2, y + s / 2
        self._rrect(cx - half, cy - half, cx + half, cy + half, half * 0.44, YELLOW)
        drop = _span(t, 0.38, 0.75)
        if 0 < drop:      # the triangle falls in from above; outside the square it is ink on ink
            dy = -(1 - _ease_back(drop, 1.1)) * s * 0.75
            pts = [v for px_, py_ in Mark.TRIANGLE for v in (x + px_ * s, y + py_ * s + dy)]
            self.create_polygon(*pts, fill="#101214", width=0)
            if drop < 1:   # hide the part still above the square
                self.create_rectangle(x - 2, y - s, x + s + 2, y, fill=self.bg, width=0)
        tray = _ease_out(_span(t, 0.55, 0.85))
        if tray > 0:
            x0, y0, x1, y1 = Mark.TRAY
            mid, hw = (x0 + x1) / 2, (x1 - x0) / 2 * tray
            self.create_rectangle(x + (mid - hw) * s, y + y0 * s, x + (mid + hw) * s, y + y1 * s,
                                  fill="#101214", width=0)

    def _rrect(self, x0, y0, x1, y1, r, fill):
        r = max(0.0, min(r, (x1 - x0) / 2, (y1 - y0) / 2))
        pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1,
               x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
        self.create_polygon(pts, smooth=True, fill=fill, width=0)

    def _draw_name(self, x, y, px, t):
        p = _span(t, 0.45, 1.05)
        if p <= 0:
            return
        word = "VidGrab"
        font = self.font(self.family, px)
        settled = int(len(word) * p)
        rnd = random.Random(int(t * 28))            # new flap letters ~28 times a second
        rest = "".join(rnd.choice(_FLAP_CHARS) for _ in word[settled:])
        fade = _span(t, 0.45, 0.60)
        if settled:
            self.create_text(x, y, text=word[:settled], anchor="w", font=font,
                             fill=_mix(self.bg, "#F2F2F0", fade))
        if rest:
            self.create_text(x + font.measure(word[:settled]), y, text=rest, anchor="w", font=font,
                             fill=_mix(self.bg, "#5C6166", fade))

    def finish(self):
        if self._job:
            self.after_cancel(self._job)
            self._job = None
        try:
            self.app.unbind("<KeyPress>", self._key)
        except tk.TclError:
            pass
        import gc
        gc.enable()
        done, self._done = self._done, None
        if self._finished:
            return
        self._finished = True
        try:
            self.destroy()
            self.app.update_idletasks()
        except tk.TclError:
            return                      # the window went first
        if done:
            done()


# --------------------------------------------------------------------------- app
class App(ctk.CTk):
    def __init__(self):
        self.settings = config.load()
        set_animations(self.settings.get("animations", "auto"))
        i18n.set_language(self.settings.get("language"))
        _apply_direction()
        steady_dpi_watch()                 # see theme.steady_dpi_watch: no redraw on a passing reading
        self._system_theme = None
        ctk.set_appearance_mode(self._resolve_appearance(self.settings["appearance"]))
        _load_fonts()
        # CustomTkinter colours the title bar by hiding and re-showing the window, at start
        # and again when mainloop begins: the "refresh" flash on every launch. We set the
        # colour ourselves (_titlebar) while the window is still hidden instead.
        ctk.CTk._deactivate_windows_window_header_manipulation = True
        super().__init__(fg_color=PAPER)
        self.withdraw()                    # build everything off-screen, show it once
        try:
            self.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        icon = os.path.join(_resource_dir(), "assets", "icon.ico")
        if os.path.isfile(icon):
            try:                           # also stops CTk swapping in its own icon 200 ms later
                self.iconbitmap(default=icon)
            except tk.TclError:
                pass
        self.f = Fonts()
        self.title(APP_TITLE)
        self._place_window(1080, 700)
        self.minsize(900, 600)
        # Background threads (engine load, link checks, downloads) run Python too; a short
        # switch interval hands the GIL back to the window quickly so it never stalls.
        sys.setswitchinterval(0.001)
        fine_timer(True)
        self.intro = None

        self._events: queue.Queue = queue.Queue()
        self.rows: dict[str, BoardRow] = {}
        self.manager = engine.DownloadManager(self.settings, lambda j: self._events.put(("job", j)))
        # The browser extension's door. Started here so a popup click works as soon as the window
        # is up; it answers on 127.0.0.1 only and needs a token from the code shown in Settings.
        self.bridge = bridge.Bridge(
            self.settings,
            probe=lambda url: engine.probe(url, self.settings),
            queue=self._bridge_queue,
            info=self._bridge_info,
            save=lambda: config.save(self.settings),
        )
        if self.settings.get("bridge_enabled", True):
            self.bridge.start()
        self._video_opts: list[dict] = []   # real qualities of the checked link
        self._audio_opts: list[dict] = []
        self._probed_url = None
        # the checked link's thumbnail address, kept with its download row in the library;
        # "" until the check finds one (pressing Download before it did raised AttributeError
        # here, so the button seemed to do nothing)
        self._poster_url = ""
        self._typing_after = None
        self._preview_img = None
        self._preview_token = 0
        self._drawn_scale = None       # last widget scaling the drawn controls were sized for
        self._update: updater.Release | None = None
        self._updating = False

        self._expanded = False
        self._play_srcs: list[dict] = []
        self._panel_url = None
        self._poster = None
        self._hero = self._hero_tk = self._hero_from = self._hero_key = None
        self._hero_p = 0.0
        self._stage_token = 0
        self._badge_anim = self._badge_frame = None
        self._thumb_anim = self._thumb_frame = self._reveal_anim = None
        self._stub_loading = False
        self._stub_anim = None
        self._stub_pending = False    # _preview_ok landed mid-slide: ease to the new height once it ends
        self._opening_stub = False    # between pack and Animator: _sync_wrap must not snap the card
        self._frame_fallback_job = None   # _collapse_preview's after(350) fallback, if one is pending
        self._prewarm_iconic_until = 0.0  # don't prewarm until a beat after a restore
        self._ind_pending = False     # a _move_indicator resync is already queued
        self._fit_stage_pending = False   # a _fit_stage resync is already queued
        self._last_urls = []          # links in the box at the last look (to spot a new paste)
        self._stub_closing = False
        self._blank_thumb = None
        self._stage_anim = None
        self._morph_state = None      # (card y, card height, player rect, p) while it grows/shrinks
        self._expanded_geom = None    # (card height, player rect, words, key) of the open player
        self._collapsed_geom = None   # (card height, thumbnail rect, words, view width) when the player opened
        self._layout_side = False     # the real card is in the player layout
        self._probe_settings = None
        self.update_card = None

        self.views: dict[str, ctk.CTkFrame] = {}
        self._current = None
        self._slide = None
        self.fader = Crossfade(self)      # tab switches and other swaps (theme.Crossfade)
        self.player_panel = None
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        # The window opens at once showing only the intro (the first and, for now, only thing
        # in it). The rest is built behind the intro in short steps while its loading line
        # fills, so the main screen is never seen early and the window never stops responding.
        if _animations_on():
            self.intro = Intro(self)
            self._present()
        self._build_header()
        self.body = ctk.CTkFrame(self, fg_color=PAPER, corner_radius=0)
        self.body.pack(fill="both", expand=True)
        # Views stay mapped and are swapped by moving them, not packing: re-packing a view
        # re-maps hundreds of native widgets, which is what made tab switches stutter.
        sc = _scale(self)
        self.slot = tk.Frame(self.body, bg=_mode_pick(PAPER), bd=0, highlightthickness=0)
        self.slot.pack(fill="both", expand=True, padx=round(28 * sc), pady=round(24 * sc))
        ctk.AppearanceModeTracker.add(lambda m: self.slot.configure(bg=_mode_pick(PAPER)), self.slot)
        steps = [lambda: self._build_download(self._view("Download")),
                 lambda: self._build_audiolab(self._view("Audio lab")),
                 lambda: self._build_settings(self._view("Settings")),
                 self._build_finish]
        if self.intro:
            tk.Misc.lift(self.intro)
            self.intro.play(self._ready, on_hold=lambda: self._build_step(steps, 0))
        else:
            for step in steps:
                step()
            self._present()
            self._ready()

    def _build_step(self, steps, i):
        try:
            steps[i]()
        except Exception:
            # A step that raised used to stop the build here: the intro's loading line waited
            # for the rest forever and covered a window that never appeared. Log it and go on,
            # so the window opens (with that part missing) and the failure is on record.
            log.exception("building the window failed at step %d", i)
        try:
            if self.intro:
                tk.Misc.lift(self.intro)   # new top-level children (player, cards) stay under it
            self.update()                  # draw this part now, hidden under the intro
        except tk.TclError:
            return                         # the window was closed while it was being built
        if not self.intro:
            return
        if i == 0:
            self.intro.warm_fonts()
        if i + 1 < len(steps):
            self.intro.loaded = (i + 1) / len(steps)
            self.after(40, lambda: self._build_step(steps, i + 1))   # let the line move between steps
        else:
            self.intro.release()

    def _build_finish(self):
        self.show("Download")
        if not self.settings.get("welcomed"):
            self.welcome = Welcome(self)
        self.player_panel = PlayerPanel(self, self.f,
                                        on_close_fullscreen=self._player_fs_exited)
        self.bind_all("<KeyPress>", self._player_keys, add="+")
        self.after(100, self._poll)

    def _ready(self):
        """The window is fully on screen: start the work that would compete with it."""
        self.intro = None
        if os.environ.get("VIDGRAB_PROFILE"):
            self._lag_last = time.perf_counter()
            self.after(100, self._lag_watch)
        self._move_indicator(animate=False)
        if not getattr(self, "welcome", None) or not self.welcome.winfo_exists():
            self.url_entry.focus_set()
        # load the download engine in the background, so the first link check is quick
        self.after(150, lambda: threading.Thread(target=self._warm_up, daemon=True).start())
        if self.settings.get("check_updates", True):
            self.after(4000, lambda: self._check_updates(quiet=True))
        # the first-run extension guide only once the window is up: built under the intro, its
        # dozens of widgets made the last loading step several seconds longer
        if install_guide.is_first_run(self.settings):
            self.after(1200, self._guide_if_new)

    def _lag_watch(self):
        """VIDGRAB_PROFILE only: a heartbeat every 100 ms that reports when the window's thread
        was blocked (the heartbeat came late). A late beat of 50 ms or more is a visible
        hitch; this is how the freezes are found and measured, not guessed."""
        now = time.perf_counter()
        late = (now - self._lag_last) * 1000 - 100
        if late >= 50:
            print(f"[lag] window thread blocked ~{late:.0f} ms (view {self._current})", flush=True)
            log.warning("window thread blocked ~%.0f ms (view %s)", late, self._current)
        self._lag_last = time.perf_counter()
        self.after(100, self._lag_watch)

    def _place_window(self, w, h):
        """Centre on the screen's work area. Tk takes the position in real pixels, while
        winfo_screenwidth reports scaled ones, which pushed the window to the top edge."""
        sc = ctk.ScalingTracker.get_window_scaling(self)
        left, top, aw, ah = 0, 0, self.winfo_screenwidth() * sc, self.winfo_screenheight() * sc
        if sys.platform == "win32":
            try:
                rect = (ctypes.c_long * 4)()
                if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, rect, 0):   # SPI_GETWORKAREA
                    left, top, aw, ah = rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1]
            except Exception:
                pass
        h = min(h, int((ah - 48 * sc) / sc))       # leave room for the title bar
        x = left + max(0, int((aw - w * sc) / 2))
        y = top + max(0, int((ah - h * sc - 32 * sc) / 2.2))
        self.geometry(f"{w}x{h}+{x}+{y}")

    def _present(self):
        """First appearance: lay out and draw while invisible, then show the finished window."""
        self.deiconify()
        self._titlebar()
        self.update()                      # every widget draws itself now, still at alpha 0
        try:
            self.attributes("-alpha", 1.0)
        except tk.TclError:
            pass
        unlayer(self)                      # the fade is over: no layered window (theme.unlayer)
        self.lift()
        self.focus_force()
        if self.settings.get("appearance") == "System":
            self._start_following()

    def _titlebar(self):
        """Dark or light Windows title bar to match the app, without hiding the window."""
        if sys.platform != "win32":
            return
        try:
            dark_mode = ctk.get_appearance_mode() == "Dark"
            if getattr(self, "_titlebar_dark", None) == dark_mode:
                return      # same mode: no DwmSetWindowAttribute, no FRAMECHANGED taskbar flash
            self._titlebar_dark = dark_mode
            dark = ctypes.c_int(1 if dark_mode else 0)
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
            for attr in (20, 19):          # DWMWA_USE_IMMERSIVE_DARK_MODE (and its pre-20H1 id)
                if ctypes.windll.dwmapi.DwmSetWindowAttribute(
                        hwnd, attr, ctypes.byref(dark), ctypes.sizeof(dark)) == 0:
                    break
            # SWP_NOSIZE|NOMOVE|NOZORDER|NOACTIVATE|FRAMECHANGED: repaint just the frame
            ctypes.windll.user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)
        except Exception:
            pass

    def _set_appearance_mode(self, mode_string):
        super()._set_appearance_mode(mode_string)
        self._titlebar()

    # ------------------------------------------------------------------ shell
    def _build_header(self):
        # bg_color too: CTk draws the shape a pixel short of the frame, which showed paper.
        bar = ctk.CTkFrame(self, fg_color=HEADER, bg_color=HEADER, corner_radius=0, height=62)
        bar.pack(fill="x")
        bar.pack_propagate(False)
        self.header_bar = bar
        mark = ctk.CTkFrame(bar, fg_color="transparent", corner_radius=0)
        mark.pack(side=_L, padx=_px(28, 0))
        self.header_mark = Mark(mark, size=30)
        self.header_mark.pack(side="left", padx=(0, 12))
        self.header_word = ctk.CTkLabel(mark, text="VidGrab", font=self.f.wordmark, text_color="#F2F2F0")
        self.header_word.pack(side="left")
        self.tabs = {}
        for name in ("Settings", "Audio lab", "Download"):
            holder = ctk.CTkFrame(bar, fg_color="transparent", corner_radius=0, width=1, height=1)
            holder.pack(side=_R, padx=_px(0, 6 if name != "Settings" else 22), fill="y")
            btn = ctk.CTkButton(holder, text=T(name), width=20, height=38, corner_radius=R_SMALL + 1,
                                font=self.f.tab, fg_color="transparent", hover_color="#1E2226",
                                text_color="#A4A9AE", command=lambda n=name: self.show(n), border_color=HEADER)
            _focusable(btn, btn.invoke, YELLOW)
            btn.pack(fill="x", padx=4, pady=(10, 0))
            line = ctk.CTkFrame(holder, height=4, width=1, corner_radius=0, fg_color=HEADER)
            line.pack(fill="x", side="bottom")
            self.tabs[name] = (btn, holder)
        # one yellow bar that slides to the chosen tab
        self.indicator = tk.Frame(bar, bg=YELLOW, bd=0, highlightthickness=0)
        self._ind_pos = None
        self._ind_anim = None
        bar.bind("<Configure>", lambda e: self._move_indicator_soon(), add="+")

    def _move_indicator_soon(self):
        """One resync per <Configure> storm: after_idle would queue one callback per event."""
        if self._ind_pending:
            return
        self._ind_pending = True
        self.after_idle(self._move_indicator_idle)

    def _move_indicator_idle(self):
        self._ind_pending = False
        if not self.winfo_ismapped() or self.winfo_width() <= 1:
            return
        self._move_indicator(False)

    def _tab_spot(self, name):
        holder = self.tabs[name][1]
        sc = _scale(self)
        h, inset = max(2, round(3 * sc)), round(16 * sc)
        return (holder.winfo_x() + inset, holder.winfo_y() + holder.winfo_height() - h,
                max(4, holder.winfo_width() - 2 * inset), h)

    def _move_indicator(self, animate=True):
        if not self._current or self.tabs[self._current][1].winfo_width() <= 1:
            return
        x1, y, w1, h = self._tab_spot(self._current)
        if self._ind_anim:
            self._ind_anim.cancel()
            self._ind_anim = None
        start = self._ind_pos
        if not animate or not start or not _animations_on() or start == (x1, w1):
            self._ind_pos = (x1, w1)
            self.indicator.place(x=x1, y=y, width=w1, height=h)
            return
        x0, w0 = start

        def step(p):
            # the bar stretches toward the new tab first, then its tail catches up
            lead, tail = _ease_out(min(1, p * 1.35)), _ease_in_out(p)
            right0, right1 = x0 + w0, x1 + w1
            if x1 >= x0:
                left, right = _lerp(x0, x1, tail), _lerp(right0, right1, lead)
            else:
                left, right = _lerp(x0, x1, lead), _lerp(right0, right1, tail)
            self._ind_pos = (left, right - left)
            self.indicator.place(x=round(left), y=y, width=max(1, round(right - left)), height=h)

        self._ind_anim = Animator(self, "slow", step, ease=lambda p: p)

    def _view(self, name):
        frame = ctk.CTkFrame(self.slot, fg_color=PAPER, corner_radius=0)
        frame.place(x=-20000, y=0, relwidth=1, relheight=1)
        self.views[name] = frame
        return frame

    def show(self, name):
        prev, self._current = self._current, name
        view = self.views[name]
        if self._slide:
            self._slide.cancel()
            self._slide = None

        def swap():
            for n, v in self.views.items():
                if n != name:
                    v.place(x=-20000, y=0, relwidth=1, relheight=1)    # parked, still mapped
            view.place(x=0, y=0, relwidth=1, relheight=1)
            view.lift()
        if prev and prev != name and not self.intro:
            # The old page fades out over the new one. It used to be the new page sliding up
            # 14 px: a whole page of widgets moved every frame, and Windows repainted each of
            # them each frame (the stutter and torn edges seen on every tab switch). Now the
            # pages swap at once under a still picture and only the picture's opacity moves.
            self.fader.run(self.slot, swap, ms=motion.duration("base") * 0.8)
        else:
            swap()
        for n, (btn, _holder) in self.tabs.items():
            btn.configure(text_color="#F2F2F0" if n == name else "#A4A9AE")
        if name != "Download" and self._expanded:
            # Leaving the Download tab while fullscreen would leave the panel
            # covering a tab it no longer belongs to: exit first, then pause.
            if self.player_panel.fullscreen:
                self.player_panel.exit_fullscreen()
            self.player_panel.pause()
        self._move_indicator(animate=prev is not None)
        # The other pages are parked off-screen, still mapped: a field on the page just left
        # (the link box, a settings field) kept the keyboard, and typing went into it unseen
        try:
            focus = self.focus_get()
        except (tk.TclError, KeyError):
            focus = None
        def inside(w, page):
            return str(w) == str(page) or str(w).startswith(str(page) + ".")
        if focus is not None and not inside(focus, view) and any(
                n != name and inside(focus, v) for n, v in self.views.items()):
            view.focus_set()
        if getattr(self, "_focus_job", None):
            self.after_cancel(self._focus_job)
            self._focus_job = None
        if name == "Download":
            self._focus_job = self.after(50, self._focus_link)

    def _focus_link(self):
        """The link box takes the keyboard after a switch to Download, if that is still where
        the user is. Unconditional, a quick switch on to another tab within 50 ms sent the
        typing to the hidden link box, and an open question card lost its Enter/Esc keys."""
        self._focus_job = None
        if self._current != "Download" or getattr(self, "intro", None):
            return
        ask = getattr(self, "_ask", None)
        if ask is not None and ask.winfo_exists():
            return
        panel = getattr(self, "player_panel", None)
        if panel is not None and panel.fullscreen:
            return
        try:
            self.url_entry.focus_set()
        except tk.TclError:
            pass

    # ------------------------------------------------------------------ download view
    def _build_download(self, v):
        p = Pass(v, self.f)
        p.pack(fill="x")

        link = p.segment("Link", weight=1)
        row = ctk.CTkFrame(link, fg_color="transparent", corner_radius=0)
        row.pack(fill="x")
        self.url_entry = ctk.CTkEntry(row, height=38, border_width=2, corner_radius=R_CTL, fg_color=FIELD,
                                      border_color=FIELD, text_color=INK, font=self.f.entry,
                                      placeholder_text_color=STEEL,
                                      placeholder_text=T("Paste a video link, or several"))
        self.url_entry.pack(side=_L, fill="x", expand=True)
        # × inside the field's right end: takes the link back out, as if it was never pasted
        self.clear_btn = ctk.CTkButton(self.url_entry, text="", image=ctk_icon("close", 14, STEEL),
                                       width=26, height=26, corner_radius=R_SMALL, border_width=0,
                                       fg_color=FIELD, bg_color=FIELD, hover_color=FIELD_HOVER,
                                       command=self._clear_link)
        self._clear_shown = False
        text_button(row, T("Paste"), self._paste, self.f).pack(side=_L, padx=_px(8, 0))
        # the field's edge glows in on focus; _poll keeps it in step with real focus
        self._link_fade = ColorFade(self, lambda c: self.url_entry.configure(border_color=c), ms="quick")
        ctk.AppearanceModeTracker.add(lambda m: setattr(self, "_link_focused", None), row)
        self._link_focused = None
        self._link_flash = False
        self.url_entry.bind("<Return>", lambda e: self._start_downloads())
        self.url_entry.bind("<<Paste>>", lambda e: self.after(60, self._auto_preview))
        self.url_entry.bind("<KeyRelease>", self._on_link_typed, add="+")
        self.url_entry.bind("<Escape>", lambda e: (self._clear_link(), "break")[1] if self.url_entry.get() else None)
        # typed by hand rather than pasted: read it when they leave the field
        self.url_entry.bind("<FocusOut>", lambda e: self.after(80, self._auto_preview), add="+")

        fmt = p.segment("Format")
        # in Arabic the first choice sits on the right, where reading starts
        self.format_btn = Toggle(fmt, FORMATS[::-1] if RTL else FORMATS, self.f, command=self._on_format, width=88)
        self.format_btn.set(FORMATS[0] if self.settings["mode"].startswith("Video") else FORMATS[1])
        self.format_btn.pack(anchor=_W, pady=(2, 0))

        qual = p.segment("Quality")
        self.quality_menu = option_menu(qual, VIDEO_QUALITIES, self.f, command=self._on_quality, width=176)
        self.quality_menu.pack(anchor=_W, pady=(2, 0))

        opts = p.segment("Playlist")
        self.playlist_var = ctk.BooleanVar(value=self.settings["playlist"])
        checkbox(opts, T("Whole playlist"), self.playlist_var, self.f,
                 command=lambda: self._set("playlist", self.playlist_var.get())).pack(anchor=_W, pady=(8, 0))
        self.download_btn = p.action("Download", self._start_downloads)
        self._download_note_job = None
        self._on_format(self.format_btn.get(), save=False)

        # preview card: opens under the pass after a paste, grows into the player on Play
        self.stub_wrap = tk.Frame(v, bg=_mode_pick(PAPER), bd=0, highlightthickness=0, height=1)
        self.stub_wrap.pack_propagate(False)
        ctk.AppearanceModeTracker.add(lambda m: self.stub_wrap.configure(bg=_mode_pick(PAPER)), self.stub_wrap)
        self.stub = ctk.CTkFrame(self.stub_wrap, fg_color=PASS, border_width=1, border_color=LINE,
                                 corner_radius=R_CARD)
        # placed, not packed: while the card opens or closes the frame around it clips it, and the
        # card itself keeps its size (squeezing it re-laid out all its contents every frame)
        self.stub.place(x=0, y=0, relwidth=1)
        self.stub.bind("<Configure>", lambda e: self._sync_wrap(), add=True)
        head = ctk.CTkFrame(self.stub, fg_color="transparent", corner_radius=0)
        head.pack(fill="x", padx=14, pady=14)
        head.grid_columnconfigure(_gc(1), weight=1)
        self.stub_head = head
        self._pv_wrap = 560
        self.thumb = ctk.CTkLabel(head, text="", width=192, height=108, fg_color=FIELD, corner_radius=R_CTL,
                                  cursor="hand2")
        self.thumb.grid(row=0, column=_gc(0), rowspan=3, padx=_px(0, 18))
        self.thumb.bind("<Button-1>", lambda e: self._expand_preview())
        self.pv_title = ctk.CTkLabel(head, text="", font=self.f.heading, text_color=INK, anchor=_W,
                                     justify=_JL, wraplength=560)
        self.pv_title.grid(row=0, column=_gc(1), sticky=_st("sw"), pady=(0, 2))
        self.pv_meta = ctk.CTkLabel(head, text="", font=self.f.body, text_color=STEEL, anchor=_W,
                                    justify=_JL, wraplength=560)
        self.pv_meta.grid(row=1, column=_gc(1), sticky=_st("nw"))
        # the video itself: resolution, frame rate, codec, size, audio
        self.pv_details = ctk.CTkLabel(head, text="", font=self.f.small, text_color=STEEL, anchor=_W,
                                       justify=_JL, wraplength=560, height=18)
        self.pv_details.grid(row=2, column=_gc(1), sticky=_st("nw"), pady=(2, 0))
        head.grid_rowconfigure((0, 2), weight=1)
        # an empty row that soaks up height in the side-by-side layout (Tk ignores empty rows)
        self._stub_spacer = tk.Frame(head, width=1, height=1, bd=0, highlightthickness=0, bg=_mode_pick(PASS))
        ctk.AppearanceModeTracker.add(lambda m: self._stub_spacer.configure(bg=_mode_pick(PASS)), self._stub_spacer)
        self.watch_btn = ctk.CTkButton(head, text=T("Watch preview"), image=ctk_icon("play", 14, INK),
                                       compound=_L, height=40, width=150, corner_radius=R_CTL,
                                       fg_color=FIELD, hover_color=FIELD_HOVER, text_color=INK,
                                       font=self.f.medium, command=self._toggle_preview, border_color=FIELD)
        _focusable(self.watch_btn, self.watch_btn.invoke, FOCUS)
        self.stage = tk.Frame(self.stub, bg=_mode_pick(PASS), bd=0, highlightthickness=0, height=1)
        self.stage.pack_propagate(False)
        ctk.AppearanceModeTracker.add(lambda m: self.stage.configure(bg=_mode_pick(PASS)), self.stage)
        v.bind("<Configure>", lambda e: self._fit_stage_soon(), add="+")

        save = ctk.CTkFrame(v, fg_color="transparent", corner_radius=0)
        save.pack(fill="x", pady=(12, 16))
        self.save_anchor = save
        ctk.CTkLabel(save, text=T("Saving to"), font=self.f.small, text_color=STEEL).pack(side=_L)
        self.dir_lbl = ctk.CTkLabel(save, text=_short_path(self.settings["download_dir"]),
                                    font=self.f.small, text_color=INK)
        self.dir_lbl.pack(side=_L, padx=8)
        text_button(save, T("Change"), self._choose_dir, self.f).pack(side=_L)
        text_button(save, T("Open folder"), self._open_download_dir, self.f).pack(side=_L, padx=4)
        # The file's name: shown while the box holds one link. It fills in with the video's title
        # once the link is read; whatever the user makes of it is the name the file is saved under.
        self.name_box = ctk.CTkFrame(save, fg_color="transparent", corner_radius=0)
        ctk.CTkLabel(self.name_box, text=T("File name"), font=self.f.small, text_color=STEEL).pack(side=_L)
        self.name_entry = ctk.CTkEntry(self.name_box, width=300, height=30, border_width=1, corner_radius=R_SMALL,
                                       fg_color=FIELD, border_color=FIELD, text_color=INK, font=self.f.small,
                                       placeholder_text_color=STEEL, placeholder_text=T("Named after the video"))
        self.name_entry.pack(side=_L, padx=_px(8, 0))
        self.name_entry.bind("<Return>", lambda e: self._start_downloads())
        self.name_entry.bind("<KeyRelease>", lambda e: self._sync_name_dir(), add="+")
        self._name_auto = ""          # the title put in the field for the user (not typed by them)

        # The board sits in a plain frame. While the preview card animates above it, the board
        # is pinned at its size and slides down (clipped by the window) instead of being resized
        # every frame: resizing it redraws all its rounded parts and stutters the animation.
        self.board_view = tk.Frame(v, bg=_mode_pick(PAPER), bd=0, highlightthickness=0)
        ctk.AppearanceModeTracker.add(lambda m: self.board_view.configure(bg=_mode_pick(PAPER)), self.board_view)
        self.board_view.pack(fill="both", expand=True)
        self._board_pins = set()
        self.board = Board(v, self.f, tr("Departures"), tr("Nothing on the board yet"),
                           tr("Paste a link above and press Download. Ctrl+V then Enter is the fastest way."),
                           on_cancel=lambda r: self.manager.cancel(r.job),
                           on_retry=self._retry_download,
                           on_remove=self._board_row_removed,
                           on_resume=self._resume_download,
                           on_library=self._open_library)
        self.board.pack(in_=self.board_view, fill="both", expand=True)
        self.library_view = None          # built on the first visit, then kept
        self._library_open = False
        # finished downloads that left the board (Clear finished, Remove, an old history) stay
        # in the library: they are kept here and saved in history.json beside the board's rows
        self._archive: list = []
        self._archive_version = 0
        self._forget_removed = False      # True while the library deletes a row's file
        self._disk_items: list = []       # media files found in the download folders
        self._scan_token = 0
        self._restore_history()
        self.curtain = _Curtain(v, save, self.stub_wrap, self.board_view, self.board)

    def _pin_board(self, who, on, reuse=False):
        """Hold the board's size while the named card animation ("stub" or "stage") runs, with
        the curtain (a still picture of everything under the card) in front of it."""
        if getattr(self, "_library_open", False):
            return                              # the library covers the board; it must not move
        (self._board_pins.add if on else self._board_pins.discard)(who)
        pinned = self.board.winfo_manager() == "place"
        self.board.freeze(bool(self._board_pins))
        if self._board_pins and not pinned:
            self.curtain.cover(reuse=reuse)
            if not self.curtain.active:
                # No picture to stand in front of the board (the grab failed, or animations
                # are off). Leave the board where it is and let it move itself: reparenting
                # it here hid the real widgets behind nothing, which is what flashed.
                return
            h = max(1, self.board.winfo_height())
            self.board.pack_forget()
            self.board.configure(height=h / _scale(self))    # CTk takes sizes on the widget, in logical px
            self.board.place(in_=self.board_view, x=0, y=0, relwidth=1)
        elif not self._board_pins and pinned:
            self.board.place_forget()
            self.board.pack(in_=self.board_view, fill="both", expand=True)
            self.curtain.release()

    def _sync_wrap(self):
        """Outside its own open/close animation the card's frame is exactly the card's height."""
        if self._stub_anim is None and not self._opening_stub and self.stub_wrap.winfo_manager():
            h = self.stub.winfo_reqheight()
            if h > 1 and abs(self.stub_wrap.winfo_reqheight() - h) > 0:
                self.stub_wrap.configure(height=h)

    def _card_moved(self):
        """A card animation frame changed the layout: let the curtain follow the card's edge."""
        if self.curtain.active:
            self.update_idletasks()
            self._sync_wrap()
            self.update_idletasks()
            self.curtain.follow()

    def _quality_items(self, video):
        """(menu label, value) pairs: this link's real qualities once checked, else generic caps."""
        if video and self._video_opts:
            return [(o["label"] + (f"  ·  {engine.fmt_bytes(o['size'])}" if o["size"] else ""), o["res"])
                    for o in self._video_opts]
        if not video and self._audio_opts:
            return [(f"{o['kbps']} kbps" + (f"  ·  {engine.fmt_bytes(o['size'])}" if o["size"] else ""), o["kbps"])
                    for o in self._audio_opts]
        if video:
            return [(T(q) if q == "Best" else q, 0 if q == "Best" else int(q.rstrip("p"))) for q in VIDEO_QUALITIES]
        return [(q, int(q.split()[0])) for q in AUDIO_QUALITIES]

    def _on_format(self, value, save=True):
        video = value == FORMATS[0]
        if save:
            self._set("mode", "Video (MP4)" if video else "Audio (MP3)")
        items = self._quality_items(video)
        pref = str(self.settings["video_quality" if video else "audio_bitrate"])
        m = re.match(r"\d+", pref)
        cap = int(m.group()) if m else 0
        # the saved choice is a ceiling: pick the best real quality at or under it
        label = items[0][0]
        if cap:
            fits = [lbl for lbl, val in items if val and val <= cap]
            label = fits[0] if fits else items[-1][0]
        self.quality_menu.set_values([lbl for lbl, _ in items])
        self.quality_menu.set(label)

    def _on_quality(self, label):
        video = self.format_btn.get() == FORMATS[0]
        items = self._quality_items(video)
        val = dict(items).get(label, 0)
        if video:
            # the top of this link's list means "best", not "cap every video at this height"
            self._set("video_quality", "Best" if not val or label == items[0][0] else f"{val}p")
        else:
            self._set("audio_bitrate", f"{val} kbps")

    def _selected_quality(self, video):
        label = self.quality_menu.get()
        items = self._quality_items(video)
        val = dict(items).get(label, 0)
        if video:
            return "best" if not val or label == items[0][0] else str(val)
        return str(val or 320)

    def _paste(self):
        try:
            text = self.clipboard_get()
        except Exception:
            return
        urls = URL_RE.findall(text)
        if urls:
            self.url_entry.delete(0, "end")
            self.url_entry.insert(0, " ".join(urls))
            self._auto_preview()
        self.url_entry.focus_set()

    def _clear_link(self):
        """Empty the link box and put everything back as if nothing had been pasted."""
        if self._typing_after:
            self.after_cancel(self._typing_after)
            self._typing_after = None
        self.url_entry.delete(0, "end")
        self._hide_stub()           # stops the preview, resets qualities and the card
        self._last_urls = []
        self._sync_clear()
        self.url_entry.focus_set()

    def _sync_name(self):
        """The file name field is there for one link at a time. It goes away with several, but
        what the user typed stays in it: pasting a second link used to wipe the name they had
        just written, with no word about it."""
        one = len(dict.fromkeys(URL_RE.findall(self.url_entry.get()))) == 1
        if one and not self.name_box.winfo_manager():
            self.name_box.pack(side=_R)
        elif not one and self.name_box.winfo_manager():
            self.name_box.pack_forget()

    def _set_name(self, text, auto=True):
        self.name_entry.delete(0, "end")
        if text:
            self.name_entry.insert(0, text)
        # The text cursor kept its old position (where it was in the previous name, or wherever
        # the user last clicked), so a new title showed it in the middle of a word. Put it at the
        # start, and show the start of a long name.
        self.name_entry.icursor(0)
        self.name_entry.xview_moveto(0)
        self._name_auto = text if auto else ""
        self._sync_name_dir()

    def _sync_name_dir(self):
        """An Arabic name sits at the field's right edge, where it starts."""
        text = self.name_entry.get()
        justify = "right" if _is_rtl(text) or (RTL and not text) else "left"
        if self.name_entry._entry.cget("justify") != justify:
            self.name_entry._entry.configure(justify=justify)
        font = _font_for(self.f.small, text)
        if self.name_entry.cget("font") is not font:
            self.name_entry.configure(font=font)

    def _chosen_name(self):
        """What the user chose to call the file, or "" to name it after the video."""
        name = self.name_entry.get().strip()
        return "" if name == self._name_auto.strip() else engine.clean_filename(name)

    def _sync_clear(self):
        """Show the × only while the link box holds something."""
        self._sync_name()
        want = bool(self.url_entry.get())
        if RTL:
            # empty, the field reads right to left (its hint is Arabic); a link reads left to right
            justify = "left" if want else "right"
            if self.url_entry._entry.cget("justify") != justify:
                self.url_entry._entry.configure(justify=justify)
        if want == self._clear_shown:
            return
        self._clear_shown = want
        sc = _scale(self)
        inner = self.url_entry._entry
        if want:
            self.clear_btn.place(relx=1, rely=0.5, x=-round(6 * sc), anchor="e")
            info = inner.grid_info()
            left = info.get("padx", 0)
            left = int(left[0] if isinstance(left, tuple) else str(left).split()[0])
            inner.grid_configure(padx=(left, round(34 * sc)))
        else:
            self.clear_btn.place_forget()
            self.url_entry._create_grid()      # CTk's own padding back

    # ------------------------------------------------------------------ preview
    def _on_link_typed(self, event=None):
        self._sync_clear()
        # No probe while the box is being typed in. Every 500 ms pause used to start a full
        # yt-dlp read of whatever was in the field (network, CPU, and the window waiting on
        # it): that is what made typing feel heavy. The link is read on paste, when the field
        # loses focus, and on Enter.
        if self._typing_after:
            self.after_cancel(self._typing_after)
            self._typing_after = None

    def _auto_preview(self):
        self._typing_after = None
        self._sync_clear()
        urls = URL_RE.findall(self.url_entry.get())
        # preview the link that just arrived, not always the first one in the box
        fresh = [u for u in urls if u not in self._last_urls]
        self._last_urls = urls
        if not urls:
            if self._probed_url:
                self._hide_stub()
            return
        if fresh:
            target = fresh[0]
        elif self._probed_url in urls:
            return
        else:                       # the previewed link was removed: show one that's left
            target = urls[-1]
        if target == self._probed_url:
            return
        self._collapse_preview(stop=True)
        self._probed_url = target
        url = target
        self._preview_token += 1
        token = self._preview_token
        self._play_srcs, self._poster = [], None
        self._poster_url = ""          # never the previous link's thumbnail
        self._show_stub(tr("Checking the link…"), "", None, error=False, loading=True)
        settings = dict(self.settings, playlist=self.playlist_var.get())
        self._probe_settings = settings

        opening = self._stub_anim is not None

        def work():
            if opening:
                # yt-dlp holds Python's lock in long stretches: starting it under the card's
                # slide-open made the slide stutter, and the check takes seconds anyway
                time.sleep(0.3)
            try:
                info = engine.probe(url, settings)
            except Exception as e:
                msg = engine.clean_error(e)
                self._call(lambda: token == self._preview_token and self._preview_failed())
                self._call(lambda: token == self._preview_token and self._show_stub(
                    tr("This link can't be read"), msg + " " + tr("You can still press Download to try."), None,
                    error=True))
                return
            srcs = []
            if not info.get("is_playlist") and player.available():
                full = engine.cached_info(url, settings)
                srcs = player.sources(full) if full else []
                # file hosts check the browser's TLS fingerprint on every piece, as for
                # downloads: stream them through the local relay that can pass that check.
                # MEGA and Abyss files are encrypted and only the relay decrypts them, also
                # when the link was a page that embeds their player.
                if extractors.match(url) or any(
                        s["video"].get("protocol") in ("mega", "abyss") for s in srcs):
                    for s in srcs:
                        s["relay"] = True
                if srcs and player.drm_locked(srcs[player.default_source(srcs)]):
                    srcs = []
                    info["preview_note"] = tr("copy-protected, no preview")
            # show title and qualities now; the thumbnail follows when it arrives
            self._call(lambda: token == self._preview_token and self._preview_ok(info, None, srcs))
            if info.get("thumbnail"):
                thumb_url = info["thumbnail"]
                # the library caches it with the row; set on the window's thread and only for
                # the link still being previewed (a slow check used to tag the next link)
                self._call(lambda: token == self._preview_token and setattr(self, "_poster_url", thumb_url))
                try:
                    from PIL import Image
                    req = urllib.request.Request(info["thumbnail"], headers={
                        "User-Agent": "Mozilla/5.0", **(info.get("thumbnail_headers") or {})})
                    img = Image.open(io.BytesIO(urllib.request.urlopen(req, timeout=10).read())).convert("RGB")
                    img.thumbnail((1280, 720))
                    parts = poster_parts(img)      # the player's dimmed copies, made here
                    self._call(lambda: token == self._preview_token and self._set_thumb(img, parts))
                except Exception as e:      # the card keeps its placeholder; say why in the log
                    log.info("thumbnail not loaded for %s: %s", url, e)

        threading.Thread(target=work, daemon=True).start()

    def _preview_ok(self, info, img, srcs=()):
        site = info.get("domain") or info.get("site")
        uploader = info.get("uploader")
        meta = [site, uploader if uploader and uploader != info.get("site") else ""]
        if info.get("is_live"):
            meta.append(tr("LIVE"))
        elif info.get("duration"):
            meta.append(engine.fmt_eta(info["duration"]))
        meta.append(_nice_date(info.get("upload_date")))
        meta.append(_count(info.get("view_count"), "view"))
        meta.append(_count(info.get("like_count"), "like"))
        if info.get("is_playlist"):
            meta.append(tr("playlist of {n}", n=info.get('count') or '?'))

        details = []
        if info.get("width") and info.get("height"):
            details.append(f"{info['width']}×{info['height']}")
        elif info.get("video_options"):
            details.append(tr("up to {q}", q=info['video_options'][0]['label']))
        if info.get("fps"):
            details.append(tr("{n} fps", n=info['fps']))
        details.append(info.get("vcodec"))
        if info.get("best_size"):
            details.append(f"~{engine.fmt_bytes(info['best_size'])}")
        if info.get("audio_source_kbps"):
            details.append(tr("audio {n} kbps", n=info['audio_source_kbps']))
        if info.get("preview_note"):
            details.append(info["preview_note"])
        self._video_opts = info.get("video_options") or []
        self._audio_opts = info.get("audio_options") or []
        self._play_srcs = list(srcs)
        self._on_format(self.format_btn.get(), save=False)
        self._show_stub(info["title"], "  ·  ".join(p for p in meta if p), img, error=False,
                        details="  ·  ".join(p for p in details if p))
        # offer the title as the name, unless the user already typed one of their own
        if self.name_box.winfo_manager() and self.name_entry.get().strip() in ("", self._name_auto.strip()):
            self._set_name(engine.clean_filename(info.get("title") or ""))
        if srcs:
            # get the player ready once the words have faded in, so Watch preview starts at once
            token = self._preview_token
            self.after(420, lambda: token == self._preview_token and not self._expanded
                       and self.player_panel and self.player_panel.prepare(self._play_srcs, self._poster))

    def _preview_failed(self):
        self._video_opts, self._audio_opts, self._play_srcs = [], [], []
        self._on_format(self.format_btn.get(), save=False)

    def _thumb_image(self, img, badge=None):
        """Rounded thumbnail, with the play button stamped on when the video can be watched."""
        from PIL import ImageOps
        sc = max(2, round(_scale(self) * 2))
        w, h = 192 * sc, 108 * sc
        t = ImageOps.fit(img, (w, h)).convert("RGBA")
        if self._play_srcs if badge is None else badge:
            badge = play_badge(round(46 * sc))
            t.alpha_composite(badge, ((w - badge.width) // 2, (h - badge.height) // 2))
        t = round_corners(t, R_CTL * sc)
        return ctk.CTkImage(light_image=t, dark_image=t, size=(192, 108))

    def _set_thumb(self, img, parts=None):
        first = self._preview_img is None
        self._poster = img
        self._preview_img = self._thumb_image(img)
        self._stop_pulse()
        self.player_panel.set_poster(img, parts)
        if self._thumb_anim:
            self._thumb_anim.cancel()
            self._thumb_anim = None
        if self._badge_anim:
            self._badge_anim.cancel()
            self._badge_anim = None
        if not first or not _animations_on() or not self.stub_wrap.winfo_manager():
            self.thumb.configure(image=self._preview_img, fg_color="transparent")
            return
        # the picture fades in over the placeholder (its alpha rises), then the placeholder goes
        final = self._preview_img
        full = final.cget("light_image")
        alpha = full.getchannel("A")
        self.thumb.configure(fg_color=FIELD)

        def step(p):
            if p >= 1:
                return
            frame = full.copy()
            frame.putalpha(alpha.point(lambda a: round(a * p)))
            self._thumb_frame = ctk.CTkImage(light_image=frame, dark_image=frame, size=final.cget("size"))
            self.thumb.configure(image=self._thumb_frame)

        def done():
            self._thumb_anim = self._thumb_frame = None
            self.thumb.configure(image=final, fg_color="transparent")
        self._thumb_anim = Animator(self, "base", stepped(12, step), ease=_ease_out, done=done, name="thumb-in")

    def _pulse(self):
        """Loading shimmer on the empty thumbnail."""
        self._stop_pulse()
        a, b = _mode_pick(FIELD), _mode_pick(FIELD_HOVER)
        t0 = time.perf_counter()

        def tick():
            p = (1 - math.cos((time.perf_counter() - t0) * 3.2)) / 2
            try:
                self.thumb.configure(fg_color=_mix(a, b, p))
            except tk.TclError:
                return
            self._pulse_job = self.after(33, tick)
        if _animations_on():
            tick()

    def _stop_pulse(self):
        job = getattr(self, "_pulse_job", None)
        if job:
            self.after_cancel(job)
            self._pulse_job = None

    def _show_stub(self, title, meta, img, error, details="", loading=False):
        self._collapsed_geom = self._expanded_geom = None   # new words: cached card layouts are stale
        title = _short(title, 120)
        self._pv_set(self.pv_title, title)
        self._pv_set(self.pv_meta, meta)
        self.pv_meta.configure(text_color=ERROR_TEXT if error else STEEL)
        self._pv_set(self.pv_details, details)
        if img:
            self._set_thumb(img)
        elif self._poster is None:
            # CTkLabel can't drop an image (image=None leaves Tk pointing at the freed one and
            # every later preview fails): swap in a blank one instead
            if self._blank_thumb is None:
                from PIL import Image
                self._blank_thumb = ctk.CTkImage(Image.new("RGBA", (4, 4), (0, 0, 0, 0)), size=(192, 108))
            if self._thumb_anim:          # the last link's picture was still fading in
                self._thumb_anim.cancel()
                self._thumb_anim = self._thumb_frame = None
            if self._badge_anim:
                self._badge_anim.cancel()
                self._badge_anim = None
            self.thumb.configure(image=self._blank_thumb, fg_color=FIELD)
            self._preview_img = None
            if loading:
                self._pulse()
            else:
                self._stop_pulse()
        elif self._play_srcs:      # thumbnail came first: stamp the play button on now
            self._set_thumb(self._poster)
        if self._play_srcs:
            self.watch_btn.grid(row=0, column=_gc(2), rowspan=3, padx=_px(12, 0))
        else:
            self.watch_btn.grid_remove()
        if self._stub_loading and not loading:
            self._reveal_stub(error)
        self._stub_loading = loading
        self._open_stub()

    def _pv_set(self, lbl, text, width=None):
        """A card line, wrapped at the card's current width. Arabic is wrapped here, in display
        order; the text is kept so a new width (the player opening beside it) can rewrap it."""
        lbl._vg_text = text = text or ""
        width = width or self._pv_wrap
        if not hasattr(lbl, "_vg_font"):
            lbl._vg_font = lbl.cget("font")
        font = _font_for(lbl._vg_font, text)
        if lbl.cget("font") is not font:
            lbl.configure(font=font)
        if _RTL.search(text):
            lbl.configure(text=_wrap_visual(text, font, width - 10),
                          justify="right" if RTL or _is_rtl(text) else "left")
        else:
            lbl.configure(text=text, justify=_JL)

    def _reveal_stub(self, error):
        """The answer arrived: the words and the Watch button fade in rather than pop."""
        self._fade_words(True, 260, error=error)

    def _fade_badge(self, show, ms):
        """Fade the play button on the thumbnail in or out (it goes while the thumbnail turns
        into the player, and comes back after)."""
        if self._badge_anim:
            self._badge_anim.cancel()
            self._badge_anim = None
        if self._poster is None or not self._play_srcs or self._preview_img is None:
            return
        from PIL import Image
        final = self._preview_img
        plain = self._thumb_image(self._poster, badge=False).cget("light_image")
        stamped = final.cget("light_image")
        size = final.cget("size")

        def step(p):
            v = p if show else 1 - p
            frame = Image.blend(plain, stamped, v)
            self._badge_frame = ctk.CTkImage(light_image=frame, dark_image=frame, size=size)
            self.thumb.configure(image=self._badge_frame)

        def done():
            self._badge_anim = None
            if show:
                self._badge_frame = None
                self.thumb.configure(image=final)
        self._badge_anim = Animator(self, ms, stepped(12, step), ease=_ease_out if show else _ease_in_out, done=done, name="badge")

    def _fade_words(self, show, ms, done=None, error=False, parts="all"):
        """Fade the card's words and its Watch/Hide button in (show) or out, by mixing their
        colours with the card's (Tk has no opacity). parts="button": the button alone."""
        if self._reveal_anim:
            self._reveal_anim.cancel()
            self._reveal_anim = None
        meta_c = ERROR_TEXT if error else STEEL
        watch = bool(self.watch_btn.winfo_manager())
        icon = ("chevron-up", 16) if self.watch_btn.cget("text") == T("Hide preview") else ("play", 14)
        shade = [None]

        def pair(c, v):
            return _mix(PASS[0], c[0], v), _mix(PASS[1], c[1], v)

        def step(p):
            v = p if show else 1 - p
            if parts == "all":
                self.pv_title.configure(text_color=pair(INK, v))
                self.pv_meta.configure(text_color=pair(meta_c, v))
                self.pv_details.configure(text_color=pair(STEEL, v))
            if watch:
                self.watch_btn.configure(fg_color=pair(FIELD, v), border_color=pair(FIELD, v),
                                         text_color=pair(INK, v))
                k = 0 if v < 0.35 else 1 if v < 0.7 else 2      # the icon steps in three shades
                if k != shade[0]:
                    shade[0] = k
                    self.watch_btn.configure(image=ctk_icon(icon[0], icon[1], pair(INK, (0.0, 0.6, 1.0)[k])))

        def finish():
            self._reveal_anim = None
            if done:
                done()
        self._reveal_anim = Animator(self, ms, stepped(16, step), ease=_ease_out if show else _ease_in_out, done=finish,
                                     name=("words-in" if show else "words-out") if parts == "all"
                                     else ("button-in" if show else "button-out"))

    def _open_stub(self):
        """Slide the card open (its height grows from nothing) if it isn't showing yet; when it
        is, ease it to its new height (a long title wrapping, an error) instead of jumping."""
        wrap = self.stub_wrap
        closing = self._stub_anim is not None and self._stub_closing
        shown = wrap.winfo_manager() and not closing
        if shown and self._stub_anim:
            # Already on its way: the slide aims at a frozen target now, so a height
            # change landing mid-slide waits and eases once, at the end, instead of
            # jumping the endpoint under the running animation.
            self._stub_pending = True
            return
        start = 1
        if shown:
            start = wrap.winfo_height()
        elif self._stub_anim:
            # a new link arrived while the card was closing: turn around from where it is,
            # otherwise the close would finish and take the new preview with it
            self._stub_anim.cancel()
            self._stub_anim = None
            self._stub_pending = False
            start = max(1, wrap.winfo_height())
        self._stub_closing = False
        # Set before any pack/configure below: the pack fires a <Configure> which used to
        # reach _sync_wrap (via update_idletasks) and snap the card to full height before
        # the Animator existed, then the animator snapped it back to 1 px.
        self._opening_stub = True
        gap = round(12 * _scale(self))
        fresh = not wrap.winfo_manager()
        if fresh:
            self._pin_board("stub", True)      # picture the board before anything moves
        wrap.configure(height=start)
        if fresh:
            wrap.pack(fill="x", pady=(0, 0), before=self.save_anchor)
        pad0 = wrap.pack_info().get("pady", 0)
        pad0 = int(pad0[0] if isinstance(pad0, tuple) else str(pad0).split()[0])
        self.update_idletasks()
        # Freeze the slide's target once: re-reading reqheight every frame let a preview
        # landing mid-slide move the endpoint under the animation.
        target = self.stub.winfo_reqheight()
        if shown and abs(target - start) <= 2:
            self._opening_stub = False
            self._sync_wrap()
            return
        # Opening from nothing, the card slides down out from under the pass with its bottom
        # edge leading, as one piece with the board it pushes down. It used to stay still while
        # its frame grew over it, so it was uncovered from the top like a shutter. Easing from
        # one height to another (a title wrapping) keeps the card where it is.
        slide = not shown

        def step(p):
            h = max(1, round(start + (target - start) * p))
            wrap.configure(height=h)
            if slide:
                self.stub.place_configure(y=h - target)
            if pad0 != gap:          # the gap above the card opens with it
                wrap.pack_configure(pady=(round(_lerp(pad0, gap, p)), 0))
            self._card_moved()

        def done():
            self._stub_anim = None
            self._opening_stub = False
            self.stub.place_configure(y=0)
            self._sync_wrap()
            settle(self)             # the slide's only settle (no per-frame flush: _card_moved
            self._pin_board("stub", False)   # already settles geometry each frame for the curtain)
            if self._stub_pending:
                self._stub_pending = False
                self._open_stub()
        self._pin_board("stub", True)
        self._stub_anim = Animator(self, "slow" if not shown else "base", step, ease=_ease_out, done=done,
                                   name="stub-open")

    def _hide_stub(self):
        self._preview_token += 1
        self._stub_pending = False
        self._opening_stub = False
        self._collapse_preview(stop=True)
        self._stop_pulse()
        self._video_opts, self._audio_opts, self._play_srcs = [], [], []
        self._probed_url, self._poster = None, None
        self._poster_url = ""
        self._last_urls = URL_RE.findall(self.url_entry.get())
        self._on_format(self.format_btn.get(), save=False)
        if not self.stub_wrap.winfo_manager():
            return
        if self._stub_anim:
            self._stub_anim.cancel()
        self._pin_board("stub", True)
        wrap = self.stub_wrap
        start = wrap.winfo_height()
        # the card slides back up under the pass, bottom edge leading (the way it came)
        full = max(start, self.stub.winfo_height())
        y0 = start - full
        self._stub_closing = True
        pad0 = wrap.pack_info().get("pady", 0)
        pad0 = int(pad0[0] if isinstance(pad0, tuple) else str(pad0).split()[0])

        def step(p):
            h = max(1, round(start * (1 - p)))
            wrap.configure(height=h)
            self.stub.place_configure(y=y0 + h - start)
            wrap.pack_configure(pady=(round(pad0 * (1 - p)), 0))
            self._card_moved()

        def done():
            self._stub_anim = None
            self._stub_closing = False
            wrap.pack_forget()
            self.stub.place_configure(y=0)
            self._pin_board("stub", False)
        self._stub_anim = Animator(self, "base", step, ease=_ease_in_out, done=done, name="stub-close", flush=True)

    # ------------------------------------------------------------------ in-window player
    def _toggle_preview(self):
        if self._stage_anim or self._reveal_anim:
            return          # a morph or the 110 ms button fade owns the card right now
        if self.player_panel.fullscreen:
            # First click exits fullscreen; a second click then collapses.
            # Starting a morph while the panel covers the whole window would
            # undock it mid-fullscreen and strand the curtain/board state.
            self.player_panel.exit_fullscreen()
            return
        if self._expanded:
            self._collapse_preview()
        else:
            self._expand_preview()

    def _stage_size(self):
        """Player size (px): true 16:9 video plus its control bar, as tall as the view allows
        under the pass (the save line and board slide out of sight below it while watching),
        and at most ~2/3 of the card's width so the words keep a column beside it."""
        sc = _scale(self)
        bar = round(84 * sc)
        view = self.views["Download"]
        avail_h = view.winfo_height() - self.stub_wrap.winfo_y() - round(30 * sc)
        max_w = self.stub.winfo_width() * 0.66 - round(28 * sc)
        h = max(round(230 * sc), avail_h)
        w = (h - bar) * 16 / 9
        if w > max_w:
            w = max_w
            h = w * 9 / 16 + bar
        return round(w), round(h)

    def _thumb_size(self):
        sc = _scale(self)
        return round(192 * sc), round(108 * sc)

    def _layout_preview(self, side, stage_w=None):
        """side=True: player on the left, words and the button in a column beside it.
        stage_w: the player is about to grow to this width; until then the words keep their
        final size and only slide along (rewrapping them every frame is what's slow)."""
        head = self.stub_head
        head.pack_forget()
        self._layout_side = side
        if side:
            self.thumb.grid_remove()
            self.stage.pack(side=_L, anchor="n", padx=14, pady=14)
            if stage_w:
                head.pack(side=_L, anchor="n", padx=_px(6, 18), pady=18)
            else:
                head.pack(side=_L, fill="both", expand=True, padx=_px(6, 18), pady=18)
            head.grid_rowconfigure((0, 2), weight=0)
            head.grid_rowconfigure(4, weight=1)
            self._stub_spacer.grid(row=4, column=_gc(1))
            # rowspan=1: Tk keeps the collapsed layout's rowspan=3 otherwise and centres it in the spacer
            self.watch_btn.grid(row=3, column=_gc(1), rowspan=1, sticky=_st("nw"), padx=0, pady=(16, 0))
        else:
            self.stage.pack_forget()
            head.pack(fill="x", padx=14, pady=14)
            head.grid_rowconfigure((0, 2), weight=1)
            head.grid_rowconfigure(4, weight=0)
            self._stub_spacer.grid_remove()
            self.thumb.grid(row=0, column=_gc(0), rowspan=3, padx=_px(0, 18))
            if self._play_srcs:
                self.watch_btn.grid(row=0, column=_gc(2), rowspan=3, padx=_px(12, 0), pady=0, sticky="")
        # Settle the packs above first: stub/stage widths are only real after this, and the
        # wraplength below must be computed from the laid-out widths, not stale ones.
        settle(self)
        if side:
            width = max(200, int((self.stub.winfo_width() - (stage_w or self.stage.winfo_reqwidth()) - 70)
                                 / _scale(self)))
        else:
            width = 560
        self._pv_wrap = width
        for lbl in (self.pv_title, self.pv_meta, self.pv_details):
            lbl.configure(wraplength=width)
            if _RTL.search(getattr(lbl, "_vg_text", "")):
                self._pv_set(lbl, lbl._vg_text, width)

    def _size_stage(self, w, h):
        self.stage.configure(width=max(1, round(w)), height=max(1, round(h)))

    def _fit_stage_soon(self):
        """One resync per <Configure> storm, while the player is open and not morphing."""
        if self.player_panel is not None and self.player_panel.fullscreen:
            return
        if not self._expanded or self._stage_anim or self._fit_stage_pending:
            return
        self._fit_stage_pending = True
        self.after_idle(self._fit_stage_idle)

    def _fit_stage_idle(self):
        self._fit_stage_pending = False
        self._fit_stage()

    def _fit_stage(self):
        view = self.views["Download"]
        # Never resize the stage while fullscreen: the panel is covering the
        # whole window, not the stage, and _stage_size() (based on the view
        # height) would be wrong for it.
        if self.player_panel is not None and self.player_panel.fullscreen:
            return
        if (self._expanded and not self._stage_anim and view.winfo_ismapped()
                and view.winfo_width() > 1):
            self._size_stage(*self._stage_size())

    def _player_fs_exited(self):
        """PlayerPanel's on_close_fullscreen callback: the window is back to
        its saved size, so re-fit the stage to that size."""
        if getattr(self, "_library_open", False):
            # A file the library played is over: take the panel down and leave the library
            # where it was, rather than parking a stopped player over the board.
            self.player_panel.place_forget()
            self.player_panel.pause()
            return
        if self._expanded and not self._stage_anim:
            self._fit_stage()

    def _expand_preview(self):
        """The words fade out where they are, the thumbnail grows into the player, and the
        words fade back in beside it: nothing jumps from one layout to the other."""
        if self._stage_anim or self._reveal_anim:
            return          # a morph or the 110 ms button fade owns the card right now
        if self._expanded or not self._play_srcs:
            return
        self._expanded = True
        self._stage_token += 1
        token = self._stage_token
        if self._frame_fallback_job:     # a collapse's shrink fallback is still pending
            try:
                self.after_cancel(self._frame_fallback_job)
            except tk.TclError:
                pass
            self._frame_fallback_job = None
        if self._stub_anim:          # still opening: finish it now
            self._stub_anim.cancel()
            self._stub_anim = None
            self._opening_stub = False
            self._pin_board("stub", False)
        self._sync_wrap()
        w1, h1 = self._stage_size()
        panel = self.player_panel
        # the player waits at its final size, hidden underneath, and starts loading now; a light
        # stand-in (poster + growing bar) does the growing, and the player takes over at the end
        panel.dock(self.stage, size=(w1, h1))
        if self._panel_url == self._probed_url and panel.state != "idle":
            panel.player.set("pause", False)
        else:
            self._panel_url = self._probed_url
            panel.load(self._play_srcs, self._poster)
        self._hero_from = None
        if self._morph_state is not None:       # turning round mid-shrink: on from where it is
            self._morph(True, token)
            return
        # the words stay: the morph carries them to their new place (fading them all out first
        # left the card a big blank white panel while the player grew)
        self._fade_badge(False, 110)
        self._fade_words(False, 110, parts="button",
                         done=lambda: token == self._stage_token and self._morph(True, token))

    def _collapse_preview(self, stop=False):
        """The words fade out, the player (from the frame it was showing) shrinks back into the
        thumbnail, and the words fade in at their row again. stop=True: at once, no animation
        (a new link, or the card closing)."""
        panel = self.player_panel
        if panel and panel.fullscreen and not stop:
            # Exit fullscreen first (which re-docks the panel); a second Hide
            # click then collapses. panel.stop() below already exits for stop=True.
            panel.exit_fullscreen()
            return
        if stop and panel:
            panel.stop()
            self._panel_url = None
        if self._frame_fallback_job:
            try:
                self.after_cancel(self._frame_fallback_job)
            except tk.TclError:
                pass
            self._frame_fallback_job = None
        if not self._expanded:
            return
        self._expanded = False
        self._stage_token += 1
        token = self._stage_token
        panel.pause()
        if stop:
            if self._stage_anim:
                self._stage_anim.cancel()
                self._stage_anim = None
            if self._reveal_anim:
                self._reveal_anim.cancel()
                self._reveal_anim = None
            self._morph_state = None
            self._hide_hero()
            panel.undock()
            self._layout_preview(side=False)
            self._pin_board("stage", False)
            self.watch_btn.configure(text=T("Watch preview"), image=ctk_icon("play", 14, INK), fg_color=FIELD,
                                     border_color=FIELD, text_color=INK)
            self.pv_title.configure(text_color=INK)
            self.pv_meta.configure(text_color=STEEL)
            self.pv_details.configure(text_color=STEEL)
            return
        self._hero_from = None
        if self._morph_state is not None:       # turning round mid-grow
            self._morph(False, token)
            return
        if not self.stage.winfo_manager():
            # still fading the words out to expand: the player never opened, fade them back
            panel.undock()
            self._panel_url = None      # it never played: the next expand loads it fresh
            self._fade_words(True, 200, parts="button")
            self._fade_badge(True, 200)
            return
        # the shrink starts from the frame the player shows: fetched off the window's thread
        # while the button fades, and the shrink starts once both are done
        ready = {"frame": False, "faded": False, "go": False}

        def go(key):
            ready[key] = True
            if ready["frame"] and ready["faded"] and not ready["go"] and token == self._stage_token:
                ready["go"] = True
                self._morph(False, token)

        def got(img):
            if not ready["frame"] and token == self._stage_token:
                self._hero_from = img
            go("frame")
        panel.capture_frame_async(got)

        def _fallback():
            self._frame_fallback_job = None
            go("frame")
        self._frame_fallback_job = self.after(350, _fallback)   # mpv busy: shrink from the poster instead
        self._fade_words(False, 110, parts="button", done=lambda: go("faded"))

    def _rect_in_card(self, w):
        """Where widget w sits inside the card, in pixels: (x, y, width, height)."""
        return (w.winfo_rootx() - self.stub.winfo_rootx(), w.winfo_rooty() - self.stub.winfo_rooty(),
                w.winfo_width(), w.winfo_height())

    def _morph(self, expand, token):
        """Grow the thumbnail into the player (expand) or shrink it back, on the curtain.

        The real card changes to its new layout once, at the start, hidden behind the curtain
        (that costs a few ms now the player isn't inside it), so where everything lands is
        measured, not guessed. The curtain draws the card, the player's stand-in and the words:
        they fade out where they were and in where they'll be, so the card is never an empty
        white panel while it moves."""
        if token != self._stage_token:
            return
        panel = self.player_panel
        stub = self.stub
        if self._stage_anim:
            self._stage_anim.cancel()
            self._stage_anim = None
        state = self._morph_state
        self._clear_word_items()
        if state is None:
            settle(self)
            card_y, h0 = self.stub_wrap.winfo_y(), stub.winfo_height()
            r0 = self._rect_in_card(self.thumb if expand else self.stage)
            p0 = 0.0 if expand else 1.0
            words0 = self._word_marks()
            self._pin_board("stage", True, reuse=not expand)
            drawn = self.curtain.morph_begin(card_y, h0)
        else:
            card_y, h0, r0, p0 = state
            words0 = []
            drawn = self.curtain.morphing
        old_items = []
        if drawn:
            self._place_hero(card_y, r0, p0)
            old_items = self._draw_words(card_y, words0, shown=True)    # before anything paints
            if not expand:
                settle(self)             # the stand-in is on screen before the video window goes
        if not expand:
            panel.undock()
            # paint the stand-in now: until Tk does, Windows shows what was last drawn under
            # the video window (the loading picture, from before the video started)
            settle(self)

        def relayout():
            """The real card, straight to its new layout (out of sight behind the curtain)."""
            if expand:
                self.watch_btn.configure(text=T("Hide preview"))
                w1, h1 = self._stage_size()
                self._size_stage(w1, h1)
                self._layout_preview(side=True, stage_w=w1)
            else:
                self._layout_preview(side=False)
                self.watch_btn.configure(text=T("Watch preview"))
            self._word_colours()
            self._sync_wrap()
            settle(self)

        vw = self.views["Download"].winfo_width()
        geom = self._collapsed_geom
        if expand and state is None:
            self._collapsed_geom = (h0, r0, words0, vw)     # where the shrink will land later
        big_key = (vw, self._stage_size(), self._probed_url)
        big = self._expanded_geom
        if not expand and geom is not None and geom[3] == vw and state is None:
            # the small card as measured when the player opened: laying it out again costs
            # ~70 ms (the thumbnail, the button, the words rewrapping), done at the end instead
            hc1, r1, words1, _ = geom
            late = True
        elif expand and big is not None and big[3] == big_key and state is None:
            hc1, r1, words1, _ = big     # this video was open at this size before: same layout
            late = True
        else:
            # a turn-around (state is not None) never trusts the cache: relayout and measure
            # once, after the settle, before the Animator, and freeze that target
            relayout()
            hc1 = stub.winfo_height()
            r1 = self._rect_in_card(self.stage if expand else self.thumb)
            words1 = self._word_marks()
            late = False
            if expand:
                self._expanded_geom = (hc1, r1, words1, big_key)
        p1 = 1.0 if expand else 0.0
        if drawn:
            self._word_items = ([(it, c, 0) for it, c in old_items]
                                + [(it, c, 1) for it, c in self._draw_words(card_y, words1)])
            if expand and not late:
                # the video window waits, hidden, exactly where it will show: at the end it only
                # comes to the front (moving it then flashed old pixels for a frame)
                panel.dock(self.stage, hidden=True)

        def step(p):
            h = _lerp(h0, hc1, p)
            rect = tuple(_lerp(a, b, p) for a, b in zip(r0, r1))
            hp = _lerp(p0, p1, p)
            self._morph_state = (card_y, h, rect, hp)
            if drawn:
                self.curtain.morph_draw(h)
                self._place_hero(card_y, rect, hp)
                # the old words go quickly (the player grows over them); the new ones come in
                # over the second half, so they're fully there when the curtain lifts
                out_v, in_v = 1 - _span(p, 0.0, 0.3), _span(p, 0.4, 1.0)
                for item, color, phase in self._word_items:
                    v = in_v if phase else out_v
                    self.curtain.canvas.itemconfigure(item, fill=_mix(_mode_pick(PASS), color, v))

        def done():
            self._stage_anim = None
            self._morph_state = None
            if late:
                relayout()
                if expand:
                    panel.dock(self.stage, hidden=True)
                    settle(self)
            if expand:
                panel.dock(self.stage)
            settle(self)
            if not drawn:
                finish()
                return
            # Paint-synced lift (was: a fixed 40 ms beat, which either cut the first frame
            # short or waited past it). The poster is drawn at its final size now, and the
            # curtain lifts only once the event loop has painted it; the video window gets
            # the same beat to repaint in place. No true "first playing frame" hook reaches
            # ui.py — preview.py owns the playing event — so poster-drawn-at-final-size
            # plus an after_idle paint flush is the condition used here.
            if expand and panel.poster.winfo_ismapped():
                try:
                    panel._draw_poster()
                except Exception:
                    pass
            self.after_idle(finish)

        def finish():
            if token != self._stage_token:
                return                   # turned round meanwhile: the new morph owns the curtain
            # the curtain goes first, drawn words and all: clearing them before it went showed
            # the card without its words for a frame or two
            self._pin_board("stage", False)          # the real card and board come back
            self._fit_stage()            # the stage is exactly its final size before the words return
            self._clear_word_items()
            self._hide_hero()
            self._fade_words(True, 200, parts="button")
            if not expand:
                self._fade_badge(True, 240)
        if not drawn:
            step(1.0)
            done()
            return
        self._stage_anim = Animator(self, "slow", step,
                                    ease=_ease_out if expand else _ease_in_out, done=done,
                                    name="stage-grow" if expand else "stage-shrink", flush=True)

    def _word_colours(self):
        """The card's words at full colour (they may have been faded by an earlier step)."""
        meta = ERROR_TEXT if self.pv_meta.cget("text_color") == ERROR_TEXT else STEEL
        self.pv_title.configure(text_color=INK)
        self.pv_meta.configure(text_color=meta)
        self.pv_details.configure(text_color=STEEL)

    def _word_marks(self):
        """The card's visible words as the curtain should draw them: text, font, colour, and
        where (inside the card), with the same wrap width so lines break the same way."""
        marks = []
        sx, sy = self.stub.winfo_rootx(), self.stub.winfo_rooty()
        meta = self.pv_meta.cget("text_color")
        meta = ERROR_TEXT if meta == ERROR_TEXT else STEEL
        for lbl, color in ((self.pv_title, INK), (self.pv_meta, meta), (self.pv_details, STEEL)):
            inner = lbl._label
            text = inner.cget("text")
            if not text or not inner.winfo_ismapped():
                continue
            try:
                inset = int(inner.cget("borderwidth")) + int(inner.cget("highlightthickness")) + int(inner.cget("padx"))
                wrap = int(float(str(inner.cget("wraplength")) or 0))
            except (ValueError, tk.TclError):
                inset, wrap = 0, 0
            color = color if isinstance(color, str) else _mode_pick(color)
            x = inner.winfo_rootx() - sx + (inner.winfo_width() - inset if RTL else inset)
            marks.append((text, inner.cget("font"), color, x,
                          inner.winfo_rooty() - sy + inner.winfo_height() / 2, wrap, str(inner.cget("justify"))))
        return marks

    def _draw_words(self, card_y, marks, shown=False):
        c = self.curtain.canvas
        out = []
        for text, font, color, x, y, wrap, justify in marks:
            item = c.create_text(round(x), round(card_y - self.curtain.cy0 + y), text=text, font=font,
                                 anchor=_W, justify=justify, width=wrap or 0,
                                 fill=color if shown else _mode_pick(PASS))
            out.append((item, color))
        return out

    def _clear_word_items(self):
        items = getattr(self, "_word_items", None) or []
        c = self.curtain.canvas
        if c is not None:
            for item, _c, _p in items:
                try:
                    c.delete(item)
                except tk.TclError:
                    pass
        self._word_items = []

    def _place_hero(self, card_y, rect, p):
        """Put the player's stand-in at rect (inside the card) on the curtain and draw it."""
        x, y, w, h = rect
        w, h = max(1, round(w)), max(1, round(h))
        hero = self._hero
        if hero is None or hero.master is not self.curtain.canvas:
            hero = self._hero = tk.Canvas(self.curtain.canvas, bg=STAGE, highlightthickness=0, bd=0)
            self._hero_img = hero.create_image(0, 0, anchor="center")
            self._hero_bar = hero.create_rectangle(0, 0, 0, 0, fill=CHROME, width=0)
            self._hero_key = None
        hero.place(x=round(x), y=round(card_y - self.curtain.cy0 + y), width=w, height=h)
        tk.Misc.lift(hero)
        self._draw_hero(w, h, p)

    def _draw_hero(self, w, h, p):
        """The player's stand-in while it grows or shrinks: the poster above a control bar
        that slides in with p. Scaling the poster is the costly part, so it's drawn a little
        large and kept, centred and cropped, until the stand-in outgrows it or shrinks well
        inside it: at most every third frame pays for a new picture."""
        from PIL import ImageTk
        hero = self._hero
        panel = self.player_panel
        bar = panel.bar_height(p)
        vh = max(1, h - bar)
        key = self._hero_key
        if key is None or not (w <= key[0] <= w * 1.14 and vh <= key[1] <= vh * 1.14) or abs(key[2] - p) > 0.25:
            img = panel.poster_still(round(w * 1.08), round(vh * 1.08), p, top=self._hero_from)
            self._hero_tk = ImageTk.PhotoImage(img) if img is not None else None
            hero.itemconfigure(self._hero_img, image=self._hero_tk or "")
            key = self._hero_key = (img.width, img.height, p) if img is not None else (w * 2, vh * 2, p)
        hero.coords(self._hero_img, w / 2, vh / 2)
        hero.coords(self._hero_bar, 0, vh, w, h)
        self._hero_p = p

    def _hide_hero(self):
        if self._hero is not None:
            self._hero.place_forget()
        self._hero_tk = None
        self._hero_key = None

    def _player_keys(self, event):
        panel_up = self._expanded or (self.player_panel is not None and self.player_panel.fullscreen)
        if not panel_up or self._current != "Download" or self.intro:
            return None   # (a library file plays fullscreen with no preview card: keys still work)
        try:
            if isinstance(event.widget, (tk.Entry, tk.Text)) and event.keysym not in ("Escape",):
                return None
        except Exception:
            pass
        if event.keysym == "space" and isinstance(event.widget, tk.Canvas) and event.widget is not self.player_panel.seek:
            # a focused control (switch, toggle) uses space itself
            if getattr(event.widget, "takefocus", None) and str(event.widget.cget("takefocus")) == "1":
                return None
        if self.player_panel.handle_key(event):
            return "break"
        return None

    # ------------------------------------------------------------------ downloads
    def _flash_link(self):
        """The field's edge turns red for a moment: nothing to download, or not a link."""
        self._link_flash = True
        self._link_fade.to(_mode_pick(ERROR_TEXT), instant=True)
        self.url_entry.focus_set()

        def unflash():
            self._link_flash, self._link_focused = False, None
        self.after(900, unflash)

    @staticmethod
    def _link_shape_ok(url):
        """False for something that cannot be a video page: no host, a bare word, a file
        path. Anything else is left to the probe, which knows the sites better than we do."""
        try:
            parts = urllib.parse.urlsplit(url)
        except ValueError:
            return False
        host = parts.hostname or ""
        return bool(host) and "." in host and not host.startswith(".") and not host.endswith(".")

    def _start_downloads(self):
        urls = URL_RE.findall(self.url_entry.get())
        if not urls:
            self._flash_link()
            return
        bad = [u for u in urls if not self._link_shape_ok(u)]
        if bad:
            # say it now, in the card, instead of adding a row that fails after a full probe
            log.warning("refused link(s), not a video address: %s", bad)
            self._flash_link()
            self._show_stub(T("That doesn't look like a video link"), _short(bad[0], 70), None,
                            error=True)
            return
        video = self.format_btn.get() == FORMATS[0]
        quality = self._selected_quality(video)
        mode = "video" if video else "audio"
        urls = list(dict.fromkeys(urls))
        # the link (and its preview) now stays after Download, so a second press or Enter must
        # not queue the same download twice while the first is still going
        busy = {(r.job.url, r.job.mode, r.job.quality) for r in self.board.rows if not r.job.finished}
        todo = [u for u in urls if (u, mode, quality) not in busy]
        if not todo:
            self._download_note(T("Already downloading"))
            return
        name = self._chosen_name() if len(urls) == 1 else ""
        for url in todo:
            self._add_job(engine.Job(url=url, mode=mode, quality=quality,
                                     playlist=self.playlist_var.get(), out_dir=self.settings["download_dir"],
                                     filename=name, title=name,
                                     thumb=self._poster_url if url == self._probed_url else ""))
        if len(urls) == 1:
            # one link: its preview card stays where it is (it goes only when the link is
            # deleted or replaced); the button says the download was added
            self._download_note(T("Added ✓"))
            return
        # several links at once: the box is cleared for the next batch, as before
        self.url_entry.delete(0, "end")
        self._set_name("")
        self._hide_stub()
        self._sync_clear()

    def _download_note(self, text):
        """Say on the Download button, for a moment, what pressing it did."""
        btn = getattr(self, "download_btn", None)
        if btn is None:
            return
        if self._download_note_job is not None:
            self.after_cancel(self._download_note_job)
        btn.configure(text=text)

        def back():
            self._download_note_job = None
            try:
                btn.configure(text=T("Download"))
            except tk.TclError:
                pass

        self._download_note_job = self.after(1600, back)

    def _add_job(self, job):
        badge = ("MP4" if job.mode == "video" else "MP3")
        if job.mode == "video" and job.quality != "best":
            badge += f" {job.quality}p"
        row = self.board.add(job, badge)
        self.rows[job.id] = row
        self.manager.submit(job)

    def _restore_history(self):
        """Put the board back as the last run left it: finished downloads as history, unfinished
        ones paused (Resume continues their partial file). Downloads kept only for the library
        go to the archive."""
        for job, badge, on_board in history.load_all():
            if not on_board:
                self._archive.append((job, badge))
                continue
            row = self.board.add(job, badge, defer=True)
            row.set_lit(False)
            self.rows[job.id] = row
        self.board.commit()
        self._history_shape = self._board_shape()
        self._history_saved = time.monotonic()

    def _board_shape(self):
        return (self._archive_version,) + tuple((r.job.id, r.job.status) for r in self.board.rows)

    def _board_row_removed(self, row):
        """A row left the board. A finished download whose file was kept moves to the library's
        archive, so the library still shows it; one whose file the library just deleted doesn't."""
        job = row.job
        self.rows.pop(getattr(job, "id", ""), None)
        if self._forget_removed or not job.finished or not getattr(job, "filepath", ""):
            return
        self._archive.append((job, row.badge))
        del self._archive[:-history.ARCHIVE_LIMIT]
        self._archive_version += 1

    def _save_history(self, force=False):
        """Write the board when a row starts, stops, finishes or goes away; progress every 15 s.

        The rows are read here, on the UI thread (a cheap copy); the file is written by
        history.Writer on its own thread, so a slow disk no longer stalls the window. force
        (quitting, restarting) writes now and waits for any write already under way."""
        if not hasattr(self, "_history_shape"):
            return
        shape = self._board_shape()
        now = time.monotonic()
        busy = any(not r.job.finished and r.job.status != "paused" for r in self.board.rows)
        if force or shape != self._history_shape or (busy and now - self._history_saved > 15):
            self._history_shape, self._history_saved = shape, now
            out = history.snapshot(((r.job, r.badge) for r in self.board.rows), self._archive)
            writer = getattr(self, "_history_writer", None)
            if writer is None:
                writer = self._history_writer = history.Writer()
            if force:
                writer.flush()          # an older snapshot must not land after this one
                history.write(out)
            else:
                writer.submit(out)

    # ------------------------------------------------------------------ library
    def _open_library(self):
        """The library takes the board's place in the same window; the link box stays above it,
        so coming back to downloading is one click away."""
        if self.library_view is None:
            # a sibling of the board, not a child of board_view: the board is packed into
            # board_view but is its sibling, created later, so anything inside board_view is
            # drawn under the board (the library opened invisibly behind it)
            self.library_view = LibraryView(self.board.master, self.f, on_back=self._close_library,
                                            on_play=self._library_play, on_reveal=self._library_reveal,
                                            on_redownload=self._library_redownload,
                                            on_delete=self._library_delete)
        self._library_open = True
        self.library_view.open(self._library_rows())
        self._slide_library(True)
        self._scan_downloads()

    def _slide_library(self, show):
        """The library slides in over the board from the side, and back out the same way.
        Only its position changes each frame (its rows are laid out once, before it moves),
        so the slide costs a window move per frame and nothing is re-laid out."""
        view = self.library_view
        anim = getattr(self, "_library_anim", None)
        if anim is not None:
            anim.cancel()
            self._library_anim = None
        width = max(1, self.board_view.winfo_width())
        sign = -1 if RTL else 1             # it comes from the side the reading ends on
        try:
            now = int(view.place_info().get("x", 0)) if view.winfo_manager() == "place" else None
        except (tk.TclError, ValueError):
            now = None
        if show:
            start = now if now is not None else sign * width
            end = 0
        else:
            if now is None:
                view.stop()
                return
            start, end = now, sign * width
        view.place(in_=self.board_view, x=start, y=0, relwidth=1, relheight=1)
        tk.Misc.lift(view)

        def step(p):
            view.place_configure(x=round(start + (end - start) * p))

        def done():
            self._library_anim = None
            if show:
                view.place_configure(x=0)
            else:
                view.stop()
                view.place_forget()
        if start == end:
            done()
            return
        # lay it out where it starts, off to the side, before the clock starts: the first open
        # builds its rows, and that used to eat the whole slide so it simply appeared
        self.update_idletasks()
        self._library_anim = Animator(self, "base", step, ease=_ease_out if show else _ease_in_out,
                                      done=done, flush=True, name="library-in" if show else "library-out")

    def _library_rows(self):
        """Everything the library shows: what the board holds, what left the board, and media
        files found in the download folders that neither describes. A file is shown once: the
        board's row wins over the archive's, and both over the folder scan's."""
        out, seen = [], set()

        def key(job):
            path = getattr(job, "filepath", "") or ""
            return os.path.normcase(os.path.abspath(path)) if path else ("id", job.id)

        for job, badge in [(r.job, r.badge) for r in self.board.rows] + list(reversed(self._archive)):
            k = key(job)
            if k in seen:
                continue
            seen.add(k)
            out.append((job, badge))
        for job, badge in self._disk_items:
            if key(job) not in seen:
                out.append((job, badge))
        return out

    def _scan_folders(self):
        folders = [self.settings.get("download_dir") or ""]
        if TEST_BUILD:      # a test copy also shows what the installed VidGrab downloaded
            folders.append(os.path.join(os.path.expanduser("~"), "Downloads", APP_NAME))
        for job, _ in [(r.job, r.badge) for r in self.board.rows] + self._archive:
            path = getattr(job, "filepath", "") or ""
            if path:
                folders.append(os.path.dirname(path))
        return list(dict.fromkeys(f for f in folders if f))[:40]

    def _scan_downloads(self):
        """Look through the download folders on a worker thread, then refresh the library with
        any video or audio file that no row describes. A newer scan (or closing the library)
        makes an older one's result count for nothing."""
        self._scan_token += 1
        token = self._scan_token
        folders = self._scan_folders()
        known = [getattr(job, "filepath", "") for job, _ in
                 [(r.job, r.badge) for r in self.board.rows] + self._archive]

        def work():
            try:
                found = library.scan_folders(folders, known)
            except Exception:
                log.exception("scanning the download folders failed")
                return
            self._call(lambda: self._scan_done(token, found))

        threading.Thread(target=work, name="library-scan", daemon=True).start()

    def _scan_done(self, token, found):
        if token != self._scan_token:
            return
        before = {j.id for j, _ in self._disk_items}
        self._disk_items = found
        if {j.id for j, _ in found} != before:
            self._library_refresh()

    def _close_library(self, animate=True):
        self._library_open = False
        self._scan_token += 1
        if self.library_view is not None:
            if animate:
                self._slide_library(False)
            else:
                anim = getattr(self, "_library_anim", None)
                if anim is not None:
                    anim.cancel()
                    self._library_anim = None
                self.library_view.stop()
                self.library_view.place_forget()

    def _library_play(self, item):
        """Play in VidGrab's own player; the system player is the fallback, not the plan."""
        if not item.path or not os.path.isfile(item.path):
            self._library_refresh()
            return
        play = getattr(self.player_panel, "play_file", None) if self.player_panel is not None else None
        try:
            if play is not None and play(item.path):
                return
        except Exception:
            log.exception("the player refused a library file")
        try:
            os.startfile(item.path)
        except OSError:
            _reveal(item.path, os.path.dirname(item.path))

    def _library_reveal(self, item):
        _reveal(item.path, os.path.dirname(item.path) or item.path)

    def _library_redownload(self, item):
        row = self.rows.get(item.id)
        if row is not None:
            self._retry_download(row)
        elif not item.url:          # a file found on disk: there is no link to download again
            return
        else:
            self._add_job(engine.Job(url=item.url, mode=item.mode, quality="best",
                                     playlist=False, out_dir=self.settings["download_dir"]))
        self._close_library()

    def _library_delete(self, item):
        """Deleting removes the user's file. It asks first, in the app's own card, says exactly
        what will go, and never touches a file that is still being written."""
        if not library.deletable(item):
            return
        ok_text = "Remove row" if item.status == library.MISSING else "Delete"
        self._confirm(tr(ok_text), library.confirm_text(item, tr), ok_text, "Cancel",
                      lambda: self._library_delete_now(item))

    def _library_delete_now(self, item):
        ok, reason = library.delete(item)
        if not ok:
            log.warning("could not delete %s: %s", item.path, reason)
            if self.library_view is not None:
                self.library_view.say(tr("VidGrab could not delete this file: {reason}", reason=reason))
            return
        row = self.rows.get(item.id)
        if row is not None:
            self._forget_removed = True     # the file is gone: don't keep the row in the archive
            try:
                self.board.remove(row)      # the row and history.json follow the file
            finally:
                self._forget_removed = False
        kept = [(j, b) for j, b in self._archive if j.id != item.id]
        if len(kept) != len(self._archive):
            self._archive = kept
            self._archive_version += 1
        self._disk_items = [(j, b) for j, b in self._disk_items if j.id != item.id]
        self._save_history(force=True)
        self._library_refresh()

    def _library_refresh(self):
        if self.library_view is not None and self._library_open:
            self.library_view.open(self._library_rows())

    def _resume_download(self, row):
        """Hand a paused download back to the engine under its own id: yt-dlp continues the
        partial file in the work folder (or starts over if it was cleaned away)."""
        old = row.job
        job = engine.Job(url=old.url, mode=old.mode, quality=old.quality, playlist=old.playlist,
                         out_dir=old.out_dir, id=old.id, title=old.title, percent=old.percent,
                         filename=old.filename,
                         size_text=old.size_text, detail=tr("Resuming…"))
        row.job = job
        self.rows[job.id] = row
        row.refresh()
        self.board.resort()
        self.manager.submit(job)

    def _retry_download(self, row):
        old = row.job
        self.board.remove(row)
        self._add_job(engine.Job(url=old.url, mode=old.mode, quality=old.quality,
                                 playlist=old.playlist, out_dir=old.out_dir, filename=old.filename))

    def _choose_dir(self):
        d = filedialog.askdirectory(initialdir=self.settings["download_dir"],
                                    title=tr("Choose where downloads go"), parent=self)
        if d:
            self._apply_download_dir(d)

    def _apply_download_dir(self, d):
        self._set("download_dir", os.path.normpath(d))
        self.dir_lbl.configure(text=_short_path(self.settings["download_dir"]))
        self.curtain.forget()
        self.set_dir_lbl.configure(text=_short_path(self.settings["download_dir"], 48))

    def _open_download_dir(self):
        os.makedirs(self.settings["download_dir"], exist_ok=True)
        os.startfile(self.settings["download_dir"])

    # ------------------------------------------------------------------ settings view
    def _build_audiolab(self, v):
        self.audiolab_view = AudioLabView(v, self, self.f)
        self.audiolab_view.pack(fill="both", expand=True)

    def _build_settings(self, v):
        # scrolls only when the rows outgrow the window (a small window, longer Arabic hints)
        outer = ctk.CTkScrollableFrame(v, fg_color=PAPER, corner_radius=0,
                                       scrollbar_button_color=LINE_STRONG, scrollbar_button_hover_color=STEEL)
        outer.pack(fill="both", expand=True)
        canvas, bar = outer._parent_canvas, outer._scrollbar

        # The bar keeps its column and is only painted out when nothing scrolls. Showing and
        # hiding it (grid / grid_remove) changed the canvas width, the hints re-wrapped, the
        # height crossed the line again and the bar flipped back: a layout ping-pong that froze
        # the window for seconds at startup. Changing its colour moves nothing.
        shown = {"on": True}

        def sync(_=None):
            need = outer.winfo_reqheight() > canvas.winfo_height() + 2
            if need != shown["on"]:
                shown["on"] = need
                bar.configure(button_color=LINE_STRONG if need else PAPER,
                              button_hover_color=STEEL if need else PAPER)
        canvas.bind("<Configure>", lambda e: self.after_idle(sync), add="+")
        outer.bind("<Configure>", lambda e: self.after_idle(sync), add="+")
        v = outer
        panel = ctk.CTkFrame(v, fg_color=PASS, border_width=1, border_color=LINE, corner_radius=R_CARD)
        panel.pack(fill="x")
        panel.grid_columnconfigure(_gc(0), weight=1)
        self._srow = 0

        def row(title, hint, make):
            title, hint = tr(title), hint and tr(hint)
            if self._srow:
                Hairline(panel, vertical=False).grid(row=self._srow, column=min(_gc(0), _gc(1)), columnspan=2,
                                                      sticky="ew", padx=24)
                self._srow += 1
            left = ctk.CTkFrame(panel, fg_color="transparent", corner_radius=0)
            left.grid(row=self._srow, column=_gc(0), sticky=_W, padx=24, pady=11)
            ctk.CTkLabel(left, text=_visual(title), font=self.f.medium, text_color=INK, anchor=_W).pack(anchor=_W)
            if hint:
                ctk.CTkLabel(left, text=_wrapped(hint, self.f.small, 550), font=self.f.small, text_color=STEEL,
                             anchor=_W, justify=_JL, wraplength=560).pack(anchor=_W)
            ctl = make(panel)
            ctl.grid(row=self._srow, column=_gc(1), sticky=_E, padx=24)
            self._srow += 1

        def folder(parent):
            f = ctk.CTkFrame(parent, fg_color="transparent", corner_radius=0)
            self.set_dir_lbl = ctk.CTkLabel(f, text=_short_path(self.settings["download_dir"], 48),
                                            font=self.f.small, text_color=INK)
            self.set_dir_lbl.pack(side=_L, padx=_px(0, 8))
            text_button(f, T("Change"), self._choose_dir, self.f).pack(side=_L)
            return f

        def menu(values, key, cast=str, after=None, labels=None):
            def make(parent):
                m = option_menu(parent, values, self.f, width=150, labels=labels,
                                command=lambda val: (self._set(key, cast(val)), after and after(val)))
                m.set(str(self.settings[key]))
                return m
            return make

        def switch(key):
            def make(parent):
                return Switch(parent, self.settings[key], command=lambda val: self._set(key, val))
            return make

        row("Download folder", "Where new videos and MP3s are saved.", folder)
        row("Downloads at the same time", "More is faster on a quick connection.",
            menu(["1", "2", "3", "4", "5"], "concurrent", int, lambda _: self.manager.concurrency_changed()))
        row("Prefer H.264 video", "Plays everywhere: Windows player, phones, editors. Turn off to get "
                                  "4K and other high resolutions where only newer formats exist.", switch("prefer_h264"))
        row("Add cover art to MP3s", "Uses the video thumbnail, plus title and artist tags.", switch("embed_thumbnail"))
        row("Use cookies from browser", "For videos that need you to be signed in. Firefox works best; "
                                        "close the browser first if it fails.",
            menu(BROWSERS, "cookies_browser", labels={"None": tr("None")}))
        row("Appearance", None, menu(["Light", "Dark", "System"], "appearance",
                                     after=self._set_appearance,
                                     labels={v: tr(v) for v in ("Light", "Dark", "System")}))
        languages = {"auto": tr("Automatic"), "en": "English", "ar": "العربية"}
        row("Language / اللغة", None,
            menu(list(languages), "language", after=self._language_changed, labels=languages))

        def updates(parent):
            f = ctk.CTkFrame(parent, fg_color="transparent", corner_radius=0)
            self.update_lbl = ctk.CTkLabel(f, text=T("You have {v}", v=APP_VERSION), font=self.f.small,
                                           text_color=STEEL)
            self.update_lbl.pack(side=_L, padx=_px(0, 8))
            self.update_btn = text_button(f, T("Check now"), self._update_clicked, self.f)
            self.update_btn.pack(side=_L)
            return f

        def extension(parent):
            f = ctk.CTkFrame(parent, fg_color="transparent", corner_radius=0)
            self.ext_lbl = ctk.CTkLabel(f, text=self._extension_state(), font=self.f.small, text_color=INK)
            self.ext_lbl.pack(side=_L, padx=_px(0, 8))
            text_button(f, T("Install guide"), self._show_guide, self.f).pack(side=_L, padx=_px(0, 6))
            text_button(f, T("Pair…"), self._extension_clicked, self.f).pack(side=_L)
            text_button(f, T("Disconnect"), self._extension_unpair, self.f).pack(side=_L, padx=_px(6, 0))
            return f

        row("Browser extension", "Download the video you are watching in Chrome or Edge. It pairs with a "
                                 "code shown here, and only this computer can reach it.", extension)
        row("Updates", "VidGrab looks for a new version when it starts and asks before installing it.", updates)
        row("Check for updates on start", None, switch("check_updates"))

        self.about_lbl = ctk.CTkLabel(v, text=f"{APP_NAME} {APP_VERSION}", font=self.f.small, text_color=STEEL,
                                      anchor=_W, justify=_JL, wraplength=900)
        self.about_lbl.pack(anchor=_W, pady=(16, 0))

    def _language_changed(self, value):
        """A new language takes a restart (the whole window is laid out for one direction)."""
        new = value if value in ("en", "ar") else i18n.system_language()
        if new == i18n.language():
            return

        def said(text):        # asked in the language being switched to: that's the one they read
            return i18n.AR.get(text, text) if new == "ar" else text
        self._confirm(APP_NAME,
                      said("Restart VidGrab now to switch the language?") + "\n\n"
                      + said("Downloads in progress pause and wait on the board: Resume continues them."),
                      said("Restart"), said("Cancel"), self._restart)

    def _warm_up(self):
        """Background: load the download engine, then fill in the Settings status line."""
        engine.warm_up()
        player.load()                 # the preview player's DLL, off the window's thread
        engine.clean_work_dir(self.settings["download_dir"])
        js = next((n for n in ("deno", "node", "bun") if shutil.which(n)), None)
        ff = engine.find_ffmpeg()
        about = "  ·  ".join((
            f"{APP_NAME} {APP_VERSION}", tr("download engine {v}", v=engine.ytdlp_version()),
            tr("MP3 and MP4 converter ready" if ff else "Converter missing: MP3 and merging will fail"),
            tr("YouTube support ready" if js else "For YouTube, install Node.js from nodejs.org")))
        self._call(lambda: self.about_lbl.configure(text=_wrapped(about, self.f.small, 890)))

    # ------------------------------------------------------------------ updates
    def _check_updates(self, quiet=False):
        """Background check; quiet=True is the start-up check, which asks once per new version."""
        if self._updating:
            return
        if not quiet:
            self.update_lbl.configure(text=T("Checking…"), text_color=STEEL)

        def work():
            try:
                rel = updater.check()
            except Exception:
                if not quiet:
                    self._call(lambda: self.update_lbl.configure(
                        text=T("Couldn't reach GitHub. Check your connection."), text_color=ERROR_TEXT))
                return
            self._call(lambda: self._update_found(rel, quiet))
        threading.Thread(target=work, daemon=True).start()

    def _update_found(self, rel, quiet):
        self._update = rel
        if not rel:
            self.update_lbl.configure(text=T("{v} is the latest version", v=APP_VERSION), text_color=STEEL)
            self.update_btn.configure(text=T("Check now"))
            return
        self.update_lbl.configure(text=T("Version {v} is available", v=rel.version), text_color=INK)
        self.update_btn.configure(text=T("Install {v}", v=rel.version))
        if quiet and self.settings.get("skipped_version") == rel.version:
            return
        self._show_update_card(rel)

    def _show_update_card(self, rel):
        if self.update_card and self.update_card.winfo_exists():
            self.update_card.lift()
            return
        self.update_card = UpdateCard(self, rel, on_update=self._install_update,
                                      on_later=lambda: self._set("skipped_version", rel.version))

    def _update_clicked(self):
        if self._update:
            self._show_update_card(self._update)
        else:
            self._check_updates()

    def _install_update(self):
        rel = self._update
        if self._updating or not rel:
            return
        if not rel.asset_url or not updater.can_self_update():
            # running from source, or from a folder Windows won't let us write to
            webbrowser.open(rel.page)
            return
        card = self.update_card if self.update_card and self.update_card.winfo_exists() else None
        if card is None:
            self._show_update_card(rel)
            card = self.update_card
        active = [r for r in self.rows.values() if not r.job.finished]
        if active and not card.confirmed:
            card.confirm(len(active))
            return
        self._updating = True
        self.update_btn.configure(state="disabled")
        # Try again resumes from the .part file (updater.download's job): keep the bar where
        # the last attempt left it instead of easing it back to zero first.
        card.progress(getattr(card, "_shown_frac", 0.0))

        def progress(frac, *args, **kwargs):
            # Tolerates both the current updater (progress(frac)) and a resumable one
            # (progress(frac, waiting=True) or progress(frac, waiting=...)).
            waiting = bool(kwargs.get("waiting", args[0] if args else False))

            def show():
                if waiting:
                    self.update_lbl.configure(text=T("Waiting to retry {v}…", v=rel.version), text_color=INK)
                else:
                    self.update_lbl.configure(text=T("Downloading {v}… {p}", v=rel.version, p=f"{frac:.0%}"),
                                              text_color=INK)
                card.progress(frac, waiting=waiting)
            self._call(show)

        def work():
            try:
                new_dir = updater.download(rel, progress)
                self._call(lambda: self._restart_into(new_dir))
            except Exception as e:
                def failed(msg=str(e)):
                    self._updating = False
                    self.update_btn.configure(state="normal")
                    self.update_lbl.configure(text=T("Update failed: {msg}", msg=_short(msg, 60)),
                                              text_color=ERROR_TEXT)
                    card.failed(_short(msg, 90))
                self._call(failed)
        threading.Thread(target=work, daemon=True).start()

    def _restart_into(self, new_dir):
        self.update_lbl.configure(text=T("Restarting…"), text_color=INK)
        card = self.update_card if self.update_card and self.update_card.winfo_exists() else None
        if card:
            card.installing()
        self.update_idletasks()
        try:
            updater.apply(new_dir)
        except Exception as e:
            self._updating = False
            self.update_btn.configure(state="normal")
            self.update_lbl.configure(text=T("Update failed: {msg}", msg=_short(str(e), 60)), text_color=ERROR_TEXT)
            if card:
                card.failed(_short(str(e), 90))
            return
        config.save(self.settings)
        self.player_panel.close()
        fine_timer(False)
        self.destroy()

    # ------------------------------------------------------------------ plumbing
    def _set(self, key, value):
        self.settings[key] = value
        config.save(self.settings)

    def _set_appearance(self, mode):
        """Switch the theme with the window hidden for one frame.

        customtkinter redraws every registered widget on this thread, one at a time, and this
        window registers a redraw of its own for every drawn control (each of which rebuilds
        its pictures). Left visible, the window is seen half light and half dark while that
        runs: a white flash across a dark window."""
        follow = mode == "System"
        mode = self._resolve_appearance(mode)
        if mode != ctk.get_appearance_mode():
            try:
                self.attributes("-alpha", 0.0)
                self.update_idletasks()
            except tk.TclError:
                pass
            ctk.set_appearance_mode(mode)
            self.update_idletasks()
            self._titlebar()
            try:
                self.attributes("-alpha", 1.0)
            except tk.TclError:
                pass
            unlayer(self)
        if follow:
            self._start_following()

    def _start_following(self):
        if not getattr(self, "_following", False):
            self._following = True
            self.after(1000, self._follow_system)

    def _resolve_appearance(self, mode):
        """"System" becomes Light or Dark here, and VidGrab follows Windows itself (below).

        Left to customtkinter, "System" re-read Windows' theme every 30 ms and, on any other
        answer, recoloured every widget in turn with the window showing. Windows can't always
        be read (it answers nothing while locked or waking), and customtkinter took that for
        Light: a dark window flashed light and back after the app sat in the background."""
        if mode != "System":
            return mode if mode in ("Light", "Dark") else "Light"
        t = system_theme()
        if t is None:
            t = self._system_theme or "Light"
        self._system_theme = t
        return t

    def _follow_system(self):
        """Once a second while the setting is System: switch only when Windows gives the same
        new answer twice in a row, and switch the way the menu does (window hidden one frame)."""
        if self.settings.get("appearance") != "System":
            self._following = False
            return
        t = system_theme()
        if t is not None and t != ctk.get_appearance_mode():
            if getattr(self, "_theme_seen", None) == t:
                log.info("Windows switched to %s; following", t)
                self._theme_seen = None
                self._set_appearance("System")
            else:
                self._theme_seen = t
        else:
            self._theme_seen = None
        self.after(1000, self._follow_system)

    def _call(self, fn):
        self._events.put(("call", fn))

    def report_callback_exception(self, exc, val, tb):
        """A button, binding or timer that raised: Tk prints the traceback to stderr, which the
        windowed build doesn't have, so the failure vanished. Log it (logs/app.log)."""
        log.error("window callback failed", exc_info=(exc, val, tb))
        if sys.stderr is not None:
            super().report_callback_exception(exc, val, tb)

    def _poll(self):
        """Apply what the download threads reported. Never lets one failing update stop the
        loop: if it did, every row would freeze where it was (a finished file still 'downloading')."""
        try:
            seen = {}
            deadline = time.perf_counter() + 0.025
            while time.perf_counter() < deadline:
                try:
                    kind, payload = self._events.get_nowait()
                except queue.Empty:
                    break
                if kind == "job":
                    seen[payload.id] = payload        # only the latest state of each job matters
                else:
                    try:
                        payload()
                    except Exception:
                        log.exception("UI callback failed")
            for jid in seen:
                row = self.rows.get(jid)
                if row is None:
                    continue
                try:
                    row.refresh()
                    if row.job.finished and not row.job.done_at:
                        row.job.done_at = time.strftime("%Y-%m-%d %H:%M")
                except Exception:
                    log.exception("refreshing row %s failed", jid)
            if seen:
                try:
                    self.board.resort()
                except Exception:
                    log.exception("board resort failed")
            try:
                focused = self.focus_get() is self.url_entry._entry
            except Exception:     # focus_get raises while a dropdown menu is open
                focused = False
            if focused != self._link_focused and not self._link_flash:
                self._link_focused = focused
                self._draw_link_line(focused)
            self._sync_clear()
            try:      # a window dragged to a monitor at another scale re-sizes the drawn controls
                sc = round(_scale(self), 3)
                if sc != self._drawn_scale:
                    self._drawn_scale = sc
                    _rescale_drawn(sc)
            except tk.TclError:
                pass
            try:
                self._save_history()
            except Exception:
                log.exception("saving the board failed")
        except Exception:
            log.exception("poll tick failed")
        finally:
            # come back sooner while events are still waiting
            self.after(16 if not self._events.empty() else 150, self._poll)

    def _maybe_prewarm(self):
        """Not called: the picture is a screen grab (5 to 60 ms) and it ran on this thread.

        The grab itself is still needed once per card animation (see _Curtain.cover); the
        speculative copy taken while the board sat still was pure hitch on the UI thread.
        Left here for a threaded version, which needs the grab off this thread first."""
        v = getattr(self.board, "version", None)
        now = time.monotonic()
        if v != getattr(self, "_seen_version", None):
            self._seen_version, self._seen_at = v, now
            return
        if (now - self._seen_at > 0.8 and self._current == "Download" and not self._board_pins
                and not self._stub_anim and not self.intro and self.focus_displayof() is not None
                and not (self.update_card and getattr(self.update_card, "_anim", None))):
            if sys.platform == "win32":
                # snapshot() takes the slow PrintWindow path when we aren't the foreground
                # window (theme.snapshot's own test), so only prewarm while foreground and
                # not iconic; after a restore, give the window a beat to repaint first
                try:
                    user32 = ctypes.windll.user32
                    user32.GetParent.restype = ctypes.c_void_p
                    user32.GetForegroundWindow.restype = ctypes.c_void_p
                    user32.IsIconic.argtypes = [ctypes.c_void_p]
                    hwnd = user32.GetParent(self.winfo_id())
                    if user32.IsIconic(hwnd):
                        self._prewarm_iconic_until = now + 1.0
                        return
                    if now < self._prewarm_iconic_until:
                        return
                    if user32.GetForegroundWindow() != hwnd:
                        return
                except Exception:
                    pass
            self.curtain.prewarm()

    def _draw_link_line(self, focused):
        """The link field's edge: ink (yellow in dark mode) while it has focus."""
        self._link_fade.to(_mode_pick(FOCUS if focused else FIELD), instant=self._link_fade.current is None)

    # --- browser extension (bridge.py) -------------------------------------------------------
    def _bridge_queue(self, spec: dict) -> str:
        """A download the extension asked for: the same path as a link pasted in the box."""
        job = engine.Job(url=spec["url"], mode=spec["mode"], quality=spec["quality"], playlist=False,
                         out_dir=self.settings["download_dir"])
        self._call(lambda: self._add_job(job))     # _call: the board belongs to the Tk thread
        return job.id

    def _bridge_info(self) -> dict:
        return {"app": APP_NAME, "version": APP_VERSION, "test": TEST_BUILD, "language": i18n.language()}

    def _extension_state(self) -> str:
        if not getattr(self, "bridge", None) or not self.bridge.running:
            return T("Couldn't start on this computer")
        n = len(self.bridge._tokens)
        if not n:
            return T("No browser connected")
        return T("One browser connected") if n == 1 else T("{n} browsers connected", n=n)

    def _refresh_extension(self):
        lbl = getattr(self, "ext_lbl", None)
        if lbl is not None and lbl.winfo_exists():
            lbl.configure(text=self._extension_state())

    def _guide_if_new(self):
        """Once, on the first window that has nothing over it and has not seen the guide."""
        if getattr(self, "welcome", None) is not None and self.welcome.winfo_exists():
            return
        if not install_guide.is_first_run(self.settings):
            return
        self._show_guide()

    def _show_guide(self):
        card = getattr(self, "_guide", None)
        if card is not None and card.winfo_exists():
            card.sheet.lift()
            return
        if not getattr(self, "bridge", None) or not self.bridge.running:
            self._confirm(T("Browser extension"),
                          T("VidGrab couldn't open its local door: another program is using the ports it "
                            "needs. Close what's using them and try again."),
                          T("OK"), "", None)
            return
        self._guide = ExtensionGuideCard(self, on_close=self._guide_closed)

    def _guide_closed(self):
        if getattr(self, "url_entry", None) is not None and self.url_entry.winfo_exists():
            self.url_entry.focus_set()

    def _extension_clicked(self):
        self._refresh_extension()
        if not self.bridge or not self.bridge.running:
            self._confirm(T("Browser extension"),
                          T("VidGrab couldn't open its local door: another program is using the ports it "
                            "needs. Close what's using them and try again."),
                          T("OK"), "", None)
            return
        code = self.bridge.code
        body = (T("In Chrome or Edge, open the VidGrab popup and type this code:") + "\n"
                + T("The code changes when VidGrab closes. A new one costs nothing: press «New code»."))
        self._confirm(T("Browser extension"), body, T("New code"), T("Done"), self._extension_new_code,
                      code=code)

    def _extension_new_code(self):
        if self.bridge:
            self.bridge.new_code()
        self.after(140, self._extension_clicked)

    def _extension_unpair(self):
        if not self.bridge or not self.bridge.paired:
            return
        self.bridge.unpair_all()
        self._refresh_extension()

    def _confirm(self, title, body, ok_text, cancel_text, on_ok, code=""):
        """One in-window question at a time (see AskCard)."""
        if getattr(self, "_ask", None) is not None and self._ask.winfo_exists():
            return
        self._ask = AskCard(self, title, body, ok_text, cancel_text, on_ok, code=code)

    def _on_close(self):
        # getattr: the window can be closed while it is still being built, before the board exists
        active = [r for r in getattr(self, "rows", {}).values()
                  if not r.job.finished and r.job.status != "paused"]
        if active:
            self._confirm(
                APP_NAME,
                tr("{n} download is still running. Quit anyway?" if len(active) == 1
                   else "{n} downloads are still running. Quit anyway?", n=len(active)) + "\n\n"
                + tr("They wait on the board, paused, for next time: Resume continues where they stopped."),
                "Quit", "Cancel", self._quit)
            return
        self._quit()

    def _quit(self):
        if getattr(self, "bridge", None):
            self.bridge.stop()
        config.save(self.settings)
        try:
            self._save_history(force=True)
        except Exception:
            log.exception("saving the board failed")
        if self.player_panel:
            self.player_panel.close()
        fine_timer(False)
        self.destroy()


    def _restart(self):
        """Open a fresh VidGrab and close this one, as Quit does (running downloads wait on the
        board, paused)."""
        cmd = [sys.executable] + (sys.argv[1:] if getattr(sys, "frozen", False) else sys.argv)
        config.save(self.settings)
        try:
            self._save_history(force=True)
        except Exception:
            log.exception("saving the board failed")
        try:
            subprocess.Popen(cmd, cwd=os.getcwd(), close_fds=True)
        except OSError:
            log.exception("restart failed")
            return
        if self.player_panel:
            self.player_panel.close()
        fine_timer(False)
        self.destroy()


def _setup_logging():
    """Send the app's own log (warnings and failures, and every exception a window callback
    raises) to %APPDATA%\\VidGrab\\logs\\app.log. Nothing was configured before: in the
    windowed build there is no console, so those messages and tracebacks went nowhere and a
    button that "did nothing" left no trace. VIDGRAB_DEBUG=1 adds the info-level lines."""
    import logging.handlers
    root = logging.getLogger("vidgrab")
    if root.handlers:
        return
    root.setLevel(logging.INFO if os.environ.get("VIDGRAB_DEBUG") else logging.WARNING)
    try:
        folder = os.path.join(config.app_data_dir(), "logs")
        os.makedirs(folder, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(os.path.join(folder, "app.log"), maxBytes=1 << 20,
                                                       backupCount=2, encoding="utf-8", delay=True)
    except OSError:
        return                        # no log file: messages still reach a console if there is one
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(handler)


def run():
    _setup_logging()
    App().mainloop()


# --------------------------------------------------------------------------- library view
# The library is a view of the board: vidgrab/library.py decides what each row says, what the
# filters leave visible and what delete is allowed to touch. The widgets here are built once and
# re-bound to the visible items, so narrowing the list never lays the list out again.

PAGE = 40                      # rows built at a time; "show more" adds another page


_BLANK_TILE = None


def _blank_tile():
    global _BLANK_TILE
    if _BLANK_TILE is None:
        from PIL import Image
        _BLANK_TILE = ctk.CTkImage(Image.new("RGBA", (4, 4), (0, 0, 0, 0)), size=(104, 58))
    return _BLANK_TILE


class LibraryRow(ctk.CTkFrame):
    """One downloaded thing: picture, title, site · kind · size · date, state, actions."""

    def __init__(self, master, view, fonts):
        super().__init__(master, fg_color=BOARD, corner_radius=0)
        self.view, self.f, self.item, self._actions_for = view, fonts, None, None
        # its own columns, not the board's: the board's fixed widths (an empty 230 px one among
        # them) left the title column, the only one that shrinks, at zero width
        self.tile = ctk.CTkLabel(self, text="", width=104, height=58, corner_radius=R_SMALL,
                                 fg_color=BOARD_HOVER, text_color=BOARD_MUTED, font=fonts.small)
        self.tile.grid(row=0, column=_gc(0), padx=_px(12, 6), pady=10, sticky=_st("w"))
        mid = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        mid.grid(row=0, column=_gc(1), sticky="ew", pady=(10, 10))
        self.title = ctk.CTkLabel(mid, text="", font=fonts.row_title, text_color=BOARD_TEXT, anchor=_W, height=22)
        self.title.pack(fill="x")
        self.meta = ctk.CTkLabel(mid, text="", font=fonts.small, text_color=BOARD_MUTED, anchor=_W, height=18)
        self.meta.pack(fill="x")
        self.state = ctk.CTkLabel(self, text="", font=fonts.small, text_color=BOARD_MUTED, anchor=_E, height=18)
        self.state.grid(row=0, column=_gc(2), padx=_px(10, 0), sticky=_st("e"))
        self.acts = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0, width=1, height=1)
        self.acts.grid(row=0, column=_gc(3), sticky=_st("e"), padx=_px(0, 12))
        # spans the four mirrored columns: column 0 in Arabic is an empty spot left of them all
        ctk.CTkFrame(self, height=1, fg_color=BOARD_LINE, corner_radius=0).grid(
            row=1, column=min(_gc(0), _gc(3)), columnspan=4, sticky="ew", padx=14)
        self.grid_columnconfigure(_gc(1), weight=1)

    def bind_item(self, item):
        """Point this row at an item, or at nothing (it goes away without being destroyed)."""
        self.item = item
        if item is None:
            self.pack_forget()
            return
        self.title.configure(text=_fit(item.title or item.url, self.f.row_title, 430, _scale(self)))
        bits = [b for b in (item.site, item.badge, item.size_text, item.done_at) if b]
        self.meta.configure(text="  ·  ".join(bits))
        word, color = self._state_word(item)
        self.state.configure(text=word, text_color=color)
        self.paint()
        key = (item.status, item.mode)
        if key != self._actions_for:            # only rebuild the buttons when they change
            self._actions_for = key
            self._build_actions()
        if not self.winfo_manager():
            self.pack(fill="x")

    def paint(self):
        item = self.item
        img = self.view.image_for(item.thumb) if item is not None else None
        if img is not None:
            self.tile.configure(image=img, text="")
        else:
            # CTkLabel ignores image=None: a row re-bound to an item without a picture kept the
            # previous item's thumbnail (and Tk kept pointing at it after the cache let it go).
            # A clear picture the tile's size takes its place; the badge text sits over it.
            self.tile.configure(image=_blank_tile(), text=(item.badge if item is not None else ""))

    @staticmethod
    def _state_word(item):
        if item.status == library.PRESENT:
            return T("On disk"), GREEN
        if item.status == library.MISSING:
            return T("File is gone"), RED
        if item.status == library.RUNNING:
            return f"{item.percent:.0f}%", YELLOW
        if item.status == library.PAUSED:
            return T("Paused"), BOARD_TEXT
        return T("Failed"), RED

    def _build_actions(self):
        for w in self.acts.winfo_children():
            w.destroy()
        item, f, view = self.item, self.f, self.view

        def add(text, cmd):
            text_button(self.acts, T(text), cmd, f, on_board=True).pack(side=_L, padx=1)

        if item.status == library.PRESENT:
            add("Play", lambda: view.on_play(item))
            add("Show in folder", lambda: view.on_reveal(item))
            add("Delete", lambda: view.on_delete(item))
        elif item.status == library.MISSING:
            add("Download again", lambda: view.on_redownload(item))
            add("Find file", lambda: view.on_reveal(item))
            add("Remove row", lambda: view.on_delete(item))
        elif item.status in (library.RUNNING, library.PAUSED):
            add("Show in folder", lambda: view.on_reveal(item))
        else:
            add("Download again", lambda: view.on_redownload(item))
            add("Remove row", lambda: view.on_delete(item))


class LibraryView(ctk.CTkFrame):
    """Everything downloaded, in the same window, over the board."""

    def __init__(self, master, fonts, on_back, on_play, on_reveal, on_redownload, on_delete):
        super().__init__(master, fg_color=PAPER, corner_radius=0)
        self.f = fonts
        self.on_play, self.on_reveal = on_play, on_reveal
        self.on_redownload, self.on_delete = on_redownload, on_delete
        self.library = library.Library()
        self.pool = library.Pool(PAGE)
        self.rows: list[LibraryRow] = []
        self._images: dict = {}
        self._thumbs = library.Thumbs()
        self._queue = library.ThumbQueue(self._thumbs)
        self._poll_job = None
        self._search_job = None

        top = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        top.pack(fill="x", padx=_px(18, 18), pady=(14, 8))
        text_button(top, T("Back"), on_back, fonts).pack(side=_L)
        ctk.CTkLabel(top, text=T("Library"), font=fonts.heading, text_color=INK, height=22).pack(side=_L, padx=12)
        self.counts = ctk.CTkLabel(top, text="", font=fonts.small, text_color=STEEL, height=18)
        self.counts.pack(side=_L, padx=6)

        bar = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        bar.pack(fill="x", padx=_px(18, 18), pady=(0, 8))
        self.search = ctk.CTkEntry(bar, width=260, height=34, border_width=1, corner_radius=R_SMALL,
                                   fg_color=FIELD, border_color=FIELD, text_color=INK, font=fonts.small,
                                   placeholder_text=T("Search by name or site"), placeholder_text_color=STEEL)
        self.search.pack(side=_L)
        self.search.bind("<KeyRelease>", lambda e: self._search_soon())
        self.kind = Select(bar, ["all", "video", "audio"], fonts, width=110,
                           command=lambda v: self._set("kind", v),
                           labels={"all": T("Everything"), "video": T("Video"), "audio": T("Audio")})
        self.kind.pack(side=_L, padx=_px(8, 0))
        self.state_sel = Select(bar, ["all"] + list(library.STATES), fonts, width=140,
                                command=lambda v: self._set("state", v),
                                labels={"all": T("Any state"), library.PRESENT: T("On disk"),
                                        library.MISSING: T("File is gone"), library.RUNNING: T("Downloading"),
                                        library.PAUSED: T("Paused"), library.FAILED: T("Failed")})
        self.state_sel.pack(side=_L, padx=_px(8, 0))
        self.sort_sel = Select(bar, ["newest", "oldest", "largest", "name"], fonts, width=130,
                               command=lambda v: self._set("sort", v),
                               labels={"newest": T("Newest first"), "oldest": T("Oldest first"),
                                       "largest": T("Largest first"), "name": T("Name")})
        self.sort_sel.pack(side=_L, padx=_px(8, 0))

        self.panel = ctk.CTkFrame(self, fg_color=BOARD, corner_radius=R_CARD)
        self.panel.pack(fill="both", expand=True, padx=_px(18, 18), pady=(0, 14))
        self.list = ctk.CTkScrollableFrame(self.panel, fg_color=BOARD, corner_radius=0,
                                           scrollbar_button_color="#3A3F46",
                                           scrollbar_button_hover_color="#50565E")
        self.list.pack(fill="both", expand=True, padx=6, pady=(8, 10))
        self.empty = ctk.CTkLabel(self.list, font=fonts.body, text_color=BOARD_MUTED,
                                  text=T("Nothing here yet. Download something and it will show up here."))
        self.empty.pack(fill="x", padx=20, pady=26)
        self.more = text_button(self.list, T("Show more"), self._more, fonts, on_board=True)
        self._make_rows()

    # ---------------------------------------------------------------- rows
    def _new_row(self, _index):
        row = LibraryRow(self.list, self, self.f)
        self.rows.append(row)
        return row

    def _make_rows(self):
        self.pool.ensure(self._new_row)

    def say(self, text):
        """One line where the counts sit: the answer to something that did not work."""
        self.counts.configure(text=text, text_color=RED)

    def image_for(self, url):
        return self._images.get(url) if url else None

    def _image_ready(self, url, path):
        if url in self._images:
            return
        try:
            from PIL import Image
            img = Image.open(path).convert("RGB")
            self._images[url] = ctk.CTkImage(light_image=img, dark_image=img, size=(104, 58))
        except Exception:
            self._images[url] = None
            return
        for row in self.rows:                    # only the rows showing this picture
            if row.item is not None and row.item.thumb == url:
                row.paint()

    # ---------------------------------------------------------------- lifecycle
    def open(self, rows):
        """Reload from the board's rows and lay the visible ones out over the fixed slots."""
        self.library.reload(rows)
        self._apply()
        self._queue.start()
        if self._poll_job is None:
            self._poll_job = self.after(250, self._poll)

    def stop(self):
        if self._poll_job is not None:
            try:
                self.after_cancel(self._poll_job)
            except tk.TclError:
                pass
            self._poll_job = None
        if self._search_job is not None:
            try:
                self.after_cancel(self._search_job)
            except tk.TclError:
                pass
            self._search_job = None

    def _poll(self):
        self._poll_job = None
        for url, path in self._queue.poll():
            if path:
                self._image_ready(url, path)
        if self.winfo_exists():
            self._poll_job = self.after(400, self._poll)

    # ---------------------------------------------------------------- filters
    def _search_soon(self):
        if self._search_job is not None:
            try:
                self.after_cancel(self._search_job)
            except tk.TclError:
                pass
        self._search_job = self.after(180, self._search_now)

    def _search_now(self):
        self._search_job = None
        self._apply()

    def _set(self, field, value):
        setattr(self.library, field, value)
        self._apply()

    def _more(self):
        self.pool.grow(PAGE)
        self._make_rows()
        self._apply()

    def _apply(self):
        self.library.text = self.search.get() if hasattr(self, "search") else ""
        items = self.library.visible()
        changed, freed = self.pool.assign(items)
        for i in freed:
            self.rows[i].bind_item(None)
        for i, item in changed:
            self.rows[i].bind_item(item)
        for it in items:
            if it.thumb:
                self._queue.ask(it.thumb)
        if items:
            self.empty.pack_forget()
        else:
            self.empty.pack(fill="x", padx=20, pady=26)
        if len(items) >= self.pool.size and len(self.library.items) > self.pool.size:
            self.more.pack_forget()
            self.more.pack(fill="x", pady=8)      # always the last thing in the list
        else:
            self.more.pack_forget()
        self._update_counts(items)

    def _update_counts(self, items):
        counts = self.library.counts()
        parts = [tr("{n} items", n=len(items))]
        for state, word in ((library.MISSING, "gone"), (library.RUNNING, "downloading"),
                            (library.PAUSED, "paused")):
            if counts.get(state):
                parts.append(tr("{n} " + word, n=counts[state]))
        self.counts.configure(text=_visual("  ·  ".join(parts)))


# --------------------------------------------------------------------------- audio lab
def _disc(master, icon, size, icon_size, bg=None):
    """A yellow circle with a dark icon in it (the app's mark for a tool or a file)."""
    disc = ctk.CTkFrame(master, width=size, height=size, corner_radius=size // 2, fg_color=YELLOW,
                        **({"bg_color": bg} if bg else {}))
    disc.pack_propagate(False)
    lbl = ctk.CTkLabel(disc, text="", image=ctk_icon(icon, icon_size, ON_YELLOW), width=icon_size,
                       height=icon_size, fg_color="transparent")
    lbl.place(relx=0.5, rely=0.5, anchor="center")
    disc.inner = lbl
    return disc


class _Tile(ctk.CTkFrame):
    """A choice drawn as a card: an icon, a title, a line under it. One of a row is selected
    (yellow edge); a disabled one says why on its own line. Click, Enter or Space picks it."""

    ON_FILL = ("#FFF8DA", "#2E2A10")

    def __init__(self, master, fonts, title, body="", icon=None, extra="", command=None, height=None, wrap=200):
        super().__init__(master, fg_color=FIELD, corner_radius=R_CTL, border_width=2, border_color=FIELD,
                         height=height or 0)
        self.command, self.selected, self.enabled = command, False, True
        inner = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        inner.pack(fill="both", expand=True, padx=14, pady=12)
        top = ctk.CTkFrame(inner, fg_color="transparent", corner_radius=0)
        top.pack(fill="x")
        self.icon_lbl, self.icon_name = None, icon
        if icon:
            self.icon_lbl = ctk.CTkLabel(top, text="", image=ctk_icon(icon, 20, INK), width=22)
            self.icon_lbl.pack(side=_L, padx=_px(0, 8))
        self.title_lbl = ctk.CTkLabel(top, text=T(title) if title else "", font=fonts.heading, text_color=INK,
                                      anchor=_W, height=24)
        self.title_lbl.pack(side=_L)
        self.extra_lbl = ctk.CTkLabel(top, text=_visual(extra), font=fonts.small, text_color=STEEL, anchor=_E,
                                      height=20)
        if extra:
            self.extra_lbl.pack(side=_R)
        self.body_lbl = ctk.CTkLabel(inner, text=_wrapped(tr(body), fonts.small, wrap) if body else "",
                                     font=fonts.small, text_color=STEEL, anchor=_W, justify=_JL,
                                     wraplength=round(wrap * _scale(master)))
        if body:
            self.body_lbl.pack(anchor=_W, pady=(4, 0))
        self.note_lbl = ctk.CTkLabel(inner, text="", font=fonts.small, text_color=INK, anchor=_W, height=18)
        for w in self._all():
            w.bind("<Button-1>", lambda e: self._press(), add="+")
            w.bind("<Enter>", lambda e: self._hover(True), add="+")
            w.bind("<Leave>", lambda e: self._hover(False), add="+")
            try:
                w.configure(cursor="hand2")
            except (tk.TclError, ValueError):
                pass
        _focusable(self, self._press, YELLOW)

    def _all(self):
        out, todo = [], [self]
        while todo:
            w = todo.pop()
            out.append(w)
            todo.extend(w.winfo_children())
        return out

    def _inside(self):
        try:
            x, y = self.winfo_pointerxy()
            return (self.winfo_rootx() <= x < self.winfo_rootx() + self.winfo_width()
                    and self.winfo_rooty() <= y < self.winfo_rooty() + self.winfo_height())
        except tk.TclError:
            return False

    def _hover(self, on):
        if not self.enabled or self.selected:
            return
        if not on and self._inside():
            return
        self.configure(fg_color=FIELD_HOVER if on else FIELD, border_color=FIELD_HOVER if on else FIELD)

    def _press(self):
        if self.enabled and self.command:
            self.command()

    def set_selected(self, on):
        self.selected = on
        if not self.enabled:
            return
        self.configure(fg_color=self.ON_FILL if on else FIELD, border_color=YELLOW if on else FIELD)

    def set_enabled(self, on, why=""):
        self.enabled = on
        color = INK if on else STEEL
        self.title_lbl.configure(text_color=color)
        if self.icon_lbl is not None:
            self.icon_lbl.configure(image=ctk_icon(self.icon_name, 20, color))
        if on:
            self.set_selected(self.selected)
        else:
            self.configure(fg_color=FIELD, border_color=FIELD)
        self.set_note("" if on else why)

    def set_note(self, text, color=None):
        """A third line (an estimated size, or why it can't be picked)."""
        self.note_lbl.configure(text=_visual(text), text_color=color or INK)
        if text and not self.note_lbl.winfo_manager():
            self.note_lbl.pack(anchor=_W, pady=(6, 0))
        elif not text and self.note_lbl.winfo_manager():
            self.note_lbl.pack_forget()

    def set_extra(self, text):
        self.extra_lbl.configure(text=_visual(text))
        if text and not self.extra_lbl.winfo_manager():
            self.extra_lbl.pack(side=_R)


class _Chips(ctk.CTkFrame):
    """A row of small choices (2 3 4 …, 128 kbps …): the picked one is dark, like the
    format toggle on the Download page."""

    def __init__(self, master, fonts, values, command, labels=None, width=56):
        super().__init__(master, fg_color="transparent", corner_radius=0)
        self.command, self.value, self.buttons = command, None, {}
        labels = labels or {}
        for v in values:
            b = ctk.CTkButton(self, text=_visual(labels.get(v, str(v))), width=width, height=38,
                              corner_radius=R_CTL, font=fonts.medium, fg_color=FIELD, hover_color=FIELD_HOVER,
                              text_color=INK, command=lambda v=v: self._pick(v))
            _focusable(b, b.invoke, YELLOW)
            b.pack(side=_L, padx=_px(0, 6))
            self.buttons[v] = b

    def _pick(self, v):
        if self.buttons[v].cget("state") == "disabled":
            return
        self.set(v)
        if self.command:
            self.command(v)

    def set(self, v):
        self.value = v
        for k, b in self.buttons.items():
            on = k == v
            b.configure(fg_color=INK if on else FIELD, text_color=PASS if on else INK,
                        hover_color=INK if on else FIELD_HOVER)

    def enable(self, v, on):
        b = self.buttons[v]
        b.configure(state="normal" if on else "disabled", text_color_disabled=LINE_STRONG)


class _SessionCard(tk.Frame):
    """One job in the list: a header line that is always there, and details that open and
    close under it (the clip frame's height is animated, so nothing below it jumps)."""

    TOOL_ICON = {"split": "split", "compress": "compress", "convert": "convert"}

    def __init__(self, lab, master, data):
        super().__init__(master, bg=_mode_pick(BOARD), bd=0, highlightthickness=0)
        ctk.AppearanceModeTracker.add(lambda m: self.winfo_exists() and self.configure(bg=_mode_pick(BOARD)), self)
        self.lab, self.f, self.data = lab, lab.f, data
        self.open = False
        self._anim = None
        self._details = None
        self._notes = {}
        self.card = ctk.CTkFrame(self, fg_color=BOARD_HOVER, corner_radius=R_CTL, bg_color=BOARD)
        self.card.pack(fill="x", anchor="n")
        head = ctk.CTkFrame(self.card, fg_color="transparent", corner_radius=0, height=64)
        head.pack(fill="x", padx=14, pady=(10, 10))
        self.head = head
        self.badge = _disc(head, self.TOOL_ICON.get(data.get("tool"), "wave"), 40, 20, bg=BOARD_HOVER)
        self.badge.pack(side=_L)
        txt = ctk.CTkFrame(head, fg_color="transparent", corner_radius=0)
        txt.pack(side=_L, fill="x", expand=True, padx=_px(12, 12))
        self.title = ctk.CTkLabel(txt, text="", font=self.f.medium, text_color=BOARD_TEXT, anchor=_W, height=22)
        self.title.pack(fill="x")
        self.sub = ctk.CTkLabel(txt, text="", font=self.f.small, text_color=BOARD_MUTED, anchor=_W, height=18)
        self.sub.pack(fill="x")
        self.chev = ctk.CTkLabel(head, text="", width=24, image=ctk_icon("chevron-down", 16, BOARD_MUTED))
        self.chev.pack(side=_R)
        self.when = ctk.CTkLabel(head, text="", font=self.f.small, text_color=BOARD_MUTED, width=70, anchor=_E)
        self.when.pack(side=_R, padx=_px(8, 6))
        self.pill = ctk.CTkLabel(head, text="", font=self.f.label, height=24, corner_radius=12, width=92,
                                 fg_color=BOARD_LINE, text_color=BOARD_TEXT)
        self.pill.pack(side=_R, padx=_px(8, 0))
        self.bar = ctk.CTkProgressBar(self.card, height=4, corner_radius=2, fg_color=BOARD_LINE,
                                      progress_color=YELLOW)
        self.bar.set(0)
        for w in (head, self.badge, self.badge.inner, txt, self.title, self.sub, self.chev, self.when, self.pill):
            w.bind("<Button-1>", lambda e: self.toggle(), add="+")
            try:
                w.configure(cursor="hand2")
            except (tk.TclError, ValueError):
                pass
        _focusable(self.card, self.toggle, YELLOW)
        self.refresh()

    # ------------------------------------------------------------ the header
    def refresh(self):
        d = self.data
        _set_text(self.title, _fit(d.get("name") or "", self.f.medium, 420 * self.lab.sc, self.lab.sc), self.f.medium)
        _set_text(self.sub, _visual(self.lab.summary(d)), self.f.small)
        status = d.get("status")
        words = {"running": ("Working", YELLOW, ON_YELLOW), "done": ("Done", GREEN, "#0E1013"),
                 "failed": ("Failed", RED, "#0E1013"), "cancelled": ("Cancelled", BOARD_LINE, BOARD_TEXT)}
        word, bg, fg = words.get(status, words["done"])
        label = T(word)
        if status == "running":
            label = "%s %d%%" % (T(word), round(100 * d.get("progress", 0)))
        self.pill.configure(text=label, fg_color=bg, text_color=fg)
        self.when.configure(text=_visual(self.lab.when(d.get("started"))))
        if status == "running":
            if not self.bar.winfo_manager():
                self.bar.pack(fill="x", padx=14, pady=(0, 10), after=self.head)
            self.bar.set(d.get("progress", 0))
        elif self.bar.winfo_manager():
            self.bar.pack_forget()

    def set_progress(self, p):
        self.data["progress"] = p
        self.bar.set(p)
        self.pill.configure(text="%s %d%%" % (T("Working"), round(100 * p)))

    # ------------------------------------------------------------ opening and closing
    def toggle(self):
        self.set_open(not self.open)

    def set_open(self, on, animate=True):
        if on == self.open and (self._details is not None or not on):
            return
        self.open = on
        if self._anim:
            self._anim.cancel()
            self._anim = None
        start = self.winfo_height() if self.winfo_ismapped() else self.winfo_reqheight()
        if on:
            self._build_details()
            self._details.pack(fill="x", padx=14, pady=(0, 14))
        self.chev.configure(image=ctk_icon("chevron-up" if on else "chevron-down", 16, BOARD_MUTED))
        self.update_idletasks()
        end = self.card.winfo_reqheight()
        if not on:
            end = self.head.winfo_reqheight() + round(20 * _scale(self)) + (
                self.bar.winfo_reqheight() + round(10 * _scale(self)) if self.bar.winfo_manager() else 0)
        if not animate or not _animations_on() or not self.winfo_ismapped():
            if not on and self._details is not None:
                self._details.pack_forget()
            self.pack_propagate(True)
            self.configure(height=0)
            return
        self.pack_propagate(False)
        self.configure(height=start)

        def step(p):
            self.configure(height=max(1, round(start + (end - start) * p)))

        def done():
            self._anim = None
            if not self.open and self._details is not None:
                self._details.pack_forget()
            self.pack_propagate(True)
            self.lab._page_moved()
        self._anim = Animator(self, "base", step, ease=_ease_in_out if not on else _ease_out, done=done,
                              name="lab-card")

    def _build_details(self):
        if self._details is not None:
            self._details.destroy()
        f, d = self.f, self.data
        box = ctk.CTkFrame(self.card, fg_color="transparent", corner_radius=0)
        self._details = box
        ctk.CTkFrame(box, height=1, fg_color=BOARD_LINE, corner_radius=0).pack(fill="x", pady=(0, 12))
        facts = ctk.CTkFrame(box, fg_color="transparent", corner_radius=0)
        facts.pack(fill="x")
        rows = [("TOOL", self.lab.settings_text(d)), ("FROM", d.get("src") or ""),
                ("SAVED TO", d.get("out_dir") or os.path.dirname(d.get("src") or "")),
                ("TOOK", self.lab.took(d))]
        if d.get("message") and d.get("status") in ("failed", "cancelled", "done"):
            rows.append(("RESULT", tr(d["message"]) if d.get("status") != "failed" else d["message"]))
        for r, (k, v) in enumerate(rows):
            if not v:
                continue
            ctk.CTkLabel(facts, text=T(k), font=f.label, text_color=BOARD_MUTED, anchor=_W, width=96,
                         height=22).grid(row=r, column=_gc(0), sticky=_st("nw"))
            ctk.CTkLabel(facts, text=_wrapped(v, f.small, 640), font=f.small, anchor=_W, justify=_JL,
                         text_color=ERROR_TEXT if k == "RESULT" and d.get("status") == "failed" else BOARD_TEXT,
                         wraplength=round(640 * _scale(self))).grid(row=r, column=_gc(1), sticky=_st("w"),
                                                                     padx=_px(8, 0), pady=1)
        outs = [p for p in d.get("outputs") or [] if p]
        if outs:
            ctk.CTkLabel(box, text="%s  ·  %d" % (T("FILES"), len(outs)), font=f.label, text_color=BOARD_MUTED,
                         anchor=_W, height=20).pack(anchor=_W, pady=(14, 6))
            for p in outs:
                self._file_row(box, p)
        acts = ctk.CTkFrame(box, fg_color="transparent", corner_radius=0)
        acts.pack(fill="x", pady=(14, 0))
        if d.get("status") == "running":
            self._btn(acts, "Cancel", "close", self.lab.cancel_job).pack(side=_L)
        else:
            if len([p for p in outs if os.path.isfile(p)]) > 1:
                self._btn(acts, "Save all to a folder…", "save",
                          lambda: self.lab.save_all(d)).pack(side=_L, padx=_px(0, 8))
            if d.get("src"):
                self._btn(acts, "Use this file again", "redo", lambda: self.lab.reuse(d)).pack(side=_L, padx=_px(0, 8))
            self._btn(acts, "Remove from list", "trash", lambda: self.lab.forget(self)).pack(side=_R)

    def _btn(self, master, text, icon, cmd, width=0):
        b = ctk.CTkButton(master, text=T(text), image=ctk_icon(icon, 16, BOARD_TEXT), compound=_L, height=34,
                          width=width or 10, corner_radius=R_SMALL, font=self.f.small, fg_color=BOARD_LINE,
                          hover_color=CHROME_HOVER, text_color=BOARD_TEXT, command=cmd)
        _focusable(b, b.invoke, YELLOW)
        return b

    def _file_row(self, master, path):
        f = self.f
        row = ctk.CTkFrame(master, fg_color=BOARD, corner_radius=R_SMALL)
        row.pack(fill="x", pady=2)
        there = os.path.isfile(path)
        ctk.CTkLabel(row, text="", image=ctk_icon("wave", 16, YELLOW if there else BOARD_MUTED),
                     width=24).pack(side=_L, padx=_px(10, 6), pady=8)
        name = os.path.basename(path)
        size = audiolab.human_size(os.path.getsize(path)) if there else tr("Moved or deleted")
        ctk.CTkLabel(row, text=_fit(name, f.small, 360 * self.lab.sc, self.lab.sc), font=f.small, text_color=BOARD_TEXT if there else BOARD_MUTED,
                     anchor=_W).pack(side=_L, fill="x", expand=True)
        if there:
            for text, icon, cmd in (("Show in folder", "folder", lambda: _reveal(path, os.path.dirname(path))),
                                    ("Save a copy…", "save", None),
                                    ("Play", "play", lambda: self.lab.play(path))):
                b = self._btn(row, text, icon, cmd)
                if cmd is None:
                    b.configure(command=lambda b=b: self.lab.save_copy(path, b))
                b.pack(side=_R, padx=_px(0, 6), pady=6)
        ctk.CTkLabel(row, text=_visual(size), font=f.small, text_color=BOARD_MUTED, width=80,
                     anchor=_E).pack(side=_R, padx=_px(6, 10))

    def rebuild(self):
        """The job changed (finished, failed): redraw the header and, when open, the details."""
        self.refresh()
        if self.open:
            self._build_details()
            self._details.pack(fill="x", padx=14, pady=(0, 14))


class AudioLabView(ctk.CTkFrame):
    """The Audio lab tab: a workbench card (the file, three tools as cards, the tool's options,
    where to save, the yellow button) over a list of past jobs that open to show their files.

    The work (vidgrab.audiolab) runs on a worker thread and reports through App._call, so the
    window never waits on ffmpeg. Outputs land next to the original unless another folder is
    chosen; the original is never touched. One job at a time: while it runs, the button turns
    into Cancel."""

    MODES = ("Split", "Compress", "Convert")
    TOOLS = {"Split": ("split", "Cut it into parts, without losing quality."),
             "Compress": ("compress", "Make it smaller, for sharing or a phone."),
             "Convert": ("convert", "The sound only, in the format you pick.")}
    LEVEL_WORDS = {"light": ("High", "Hard to tell from the original."),
                   "medium": ("Medium", "Good for music."),
                   "small": ("Small", "Speech and casual music."),
                   "tiny": ("Tiny", "Speech only, one channel.")}
    FORMAT_WORDS = {"mp3": "Plays everywhere", "m4a": "Small, good quality", "aac": "Plain AAC",
                    "ogg": "Open format", "opus": "Best for speech", "flac": "Lossless, large",
                    "wav": "Uncompressed, largest", "wma": "Older Windows players", "aiff": "Uncompressed, Apple"}
    PAGE = 30            # cards built at a time

    def __init__(self, master, app, fonts):
        super().__init__(master, fg_color=PAPER, corner_radius=0)
        self.app, self.f = app, fonts
        self.path = None
        self.meta = {}
        self.mode = "Split"
        self.split_how = "parts"
        self.parts = 2
        self.every = 10
        self.level = "medium"
        self.fmt = "mp3"
        self.kbps = 192
        self.busy = False
        self.cancel = threading.Event()
        self.outputs = []
        self._formats = None
        self._job = None             # the running job's session dict
        self._cards = {}             # session id -> _SessionCard
        self._shown = 0
        self._opt_anim = None
        self._save_lock = threading.Lock()
        self._save_pending = None
        self._file_token = 0
        self.sessions_path = os.path.join(config.app_data_dir(), audiolab.SESSIONS_FILE)
        self.sessions = audiolab.load_sessions(self.sessions_path)
        for s in self.sessions:     # a job that was running when the app closed did not finish
            if s.get("status") == "running":
                s["status"], s["message"] = "cancelled", "The app was closed while this was running."
        sc = self.sc = _scale(app)

        self.page = ctk.CTkScrollableFrame(self, fg_color=PAPER, corner_radius=0,
                                           scrollbar_button_color=LINE_STRONG, scrollbar_button_hover_color=STEEL)
        self.page.pack(fill="both", expand=True)
        page = self.page

        # ---------------------------------------------------------------- the workbench
        bench = ctk.CTkFrame(page, fg_color=PASS, border_width=1, border_color=LINE, corner_radius=R_CARD)
        bench.pack(fill="x", padx=(0, 4))
        inner = ctk.CTkFrame(bench, fg_color="transparent", corner_radius=0)
        inner.pack(fill="x", padx=24, pady=20)
        self.inner = inner

        self._label(inner, "FILE").pack(anchor=_W, pady=(0, 6))
        self._build_file_tile(inner)

        self._label(inner, "TOOL").pack(anchor=_W, pady=(20, 6))
        tools = ctk.CTkFrame(inner, fg_color="transparent", corner_radius=0)
        tools.pack(fill="x")
        self.tool_tiles = {}
        for i, m in enumerate(self.MODES):
            icon, body = self.TOOLS[m]
            t = _Tile(tools, fonts, m, body, icon=icon, command=lambda m=m: self._set_mode(m), wrap=270)
            t.grid(row=0, column=_gc(i), sticky="nsew", padx=(0 if i == 0 else 6, 0 if i == 2 else 6))
            tools.grid_columnconfigure(_gc(i), weight=1, uniform="tools")
            self.tool_tiles[m] = t

        # the chosen tool's options: one frame per tool, the holder's height eases between them
        self.opt_holder = tk.Frame(inner, bg=_mode_pick(PASS), bd=0, highlightthickness=0)
        ctk.AppearanceModeTracker.add(lambda m: self.opt_holder.configure(bg=_mode_pick(PASS)), self.opt_holder)
        self.opt_holder.pack(fill="x", pady=(20, 0))
        self.opt_frames = {"Split": self._build_split(), "Compress": self._build_compress(),
                           "Convert": self._build_convert()}

        # where, and go
        Hairline(inner, vertical=False).pack(fill="x", pady=(22, 16))
        foot = ctk.CTkFrame(inner, fg_color="transparent", corner_radius=0)
        foot.pack(fill="x")
        where = ctk.CTkFrame(foot, fg_color="transparent", corner_radius=0)
        where.pack(side=_L, fill="x", expand=True)
        self._label(where, "SAVE TO").pack(anchor=_W)
        line = ctk.CTkFrame(where, fg_color="transparent", corner_radius=0)
        line.pack(anchor=_W, pady=(4, 0))
        self.where_lbl = ctk.CTkLabel(line, text="", font=fonts.body, text_color=INK, anchor=_W)
        self.where_lbl.pack(side=_L)
        text_button(line, T("Change"), self._choose_out_dir, fonts).pack(side=_L, padx=_px(12, 0))
        self.reset_where = text_button(line, T("Next to the original"), self._reset_out_dir, fonts)
        self.go_btn = ctk.CTkButton(foot, text=T("Start"), width=200, height=48, corner_radius=R_CTL,
                                    font=fonts.button, fg_color=YELLOW, hover_color=YELLOW_HOVER,
                                    text_color=ON_YELLOW, border_color=YELLOW, command=self._go)
        _focusable(self.go_btn, self.go_btn.invoke, ON_YELLOW)
        self.go_btn.pack(side=_R)
        self.bar = ctk.CTkProgressBar(inner, height=6, corner_radius=3, fg_color=FIELD, progress_color=YELLOW)
        self.bar.set(0)
        self.status = ctk.CTkLabel(inner, text="", font=fonts.body, text_color=STEEL, anchor=_W, justify=_JL,
                                   wraplength=round(720 * sc))
        self.status.pack(anchor=_W, pady=(10, 0))
        self._show_where()

        # ---------------------------------------------------------------- the list of jobs
        head = ctk.CTkFrame(page, fg_color="transparent", corner_radius=0)
        head.pack(fill="x", pady=(26, 8), padx=(0, 4))
        self.count_lbl = self._label(head, "SESSIONS")
        self.count_lbl.pack(side=_L)
        self.clear_btn = text_button(head, T("Clear list"), self._clear_list, fonts)
        self.clear_btn.pack(side=_R)
        self.board = ctk.CTkFrame(page, fg_color=BOARD, corner_radius=R_CARD)
        self.board.pack(fill="x", padx=(0, 4), pady=(0, 8))
        self.list = ctk.CTkFrame(self.board, fg_color="transparent", corner_radius=0)
        self.list.pack(fill="x", padx=12, pady=12)
        self.empty = ctk.CTkFrame(self.list, fg_color="transparent", corner_radius=0)
        ctk.CTkLabel(self.empty, text=T("Nothing here yet"), font=fonts.heading,
                     text_color=BOARD_TEXT, anchor=_W).pack(anchor=_W)
        ctk.CTkLabel(self.empty, text=_wrapped(tr("Every split, compress and convert shows up here, with its files."),
                                               fonts.body, 640),
                     font=fonts.body, text_color=BOARD_MUTED, anchor=_W, justify=_JL).pack(anchor=_W, pady=(4, 0))
        self.more_btn = text_button(self.board, T("Show older"), self._show_more, fonts, on_board=True)
        self._show_more()
        self._set_mode("Split", animate=False)
        self._refresh_options()

    # ================================================================ pieces
    def _label(self, master, text):
        return ctk.CTkLabel(master, text=T(text).upper() if not RTL else T(text), font=self.f.label,
                            text_color=STEEL, height=16, anchor=_W)

    def _page_moved(self):
        """A card opened or closed: let the scroll area learn the page's new height."""
        try:
            canvas = self.page._parent_canvas
            canvas.configure(scrollregion=canvas.bbox("all"))
        except (tk.TclError, AttributeError):
            pass

    # ---------------------------------------------------------------- the file
    def _build_file_tile(self, inner):
        f = self.f
        tile = ctk.CTkFrame(inner, fg_color=FIELD, corner_radius=R_CTL, border_width=2, border_color=FIELD)
        tile.pack(fill="x")
        self.file_tile = tile
        row = ctk.CTkFrame(tile, fg_color="transparent", corner_radius=0)
        row.pack(fill="x", padx=16, pady=14)
        self.file_icon = _disc(row, "wave", 52, 24)
        self.file_icon.pack(side=_L)
        col = ctk.CTkFrame(row, fg_color="transparent", corner_radius=0)
        col.pack(side=_L, fill="x", expand=True, padx=_px(14, 12))
        self.file_lbl = ctk.CTkLabel(col, text=T("Choose an audio or video file"), font=f.heading, text_color=INK,
                                     anchor=_W, justify=_JL, height=26)
        self.file_lbl.pack(fill="x")
        self.file_sub = ctk.CTkLabel(col, text=T("MP3, M4A, WAV, FLAC, MP4, MKV and more. Nothing is changed in the original."),
                                     font=f.small, text_color=STEEL, anchor=_W, height=18)
        self.file_sub.pack(fill="x", pady=(2, 0))
        self.facts = ctk.CTkFrame(col, fg_color="transparent", corner_radius=0)
        self.file_btns = ctk.CTkFrame(row, fg_color="transparent", corner_radius=0)
        self.file_btns.pack(side=_R)
        self.pick_btn = ctk.CTkButton(self.file_btns, text=T("Choose a file…"), width=150, height=40,
                                      corner_radius=R_CTL, font=f.medium, fg_color=INK, hover_color=STEEL,
                                      text_color=PASS, command=self._choose)
        _focusable(self.pick_btn, self.pick_btn.invoke, YELLOW)
        self.pick_btn.pack(side=_R)
        self.play_btn = ctk.CTkButton(self.file_btns, text=T("Play"), image=ctk_icon("play", 14, INK), compound=_L,
                                      width=90, height=40, corner_radius=R_CTL, font=f.medium, fg_color=PASS,
                                      hover_color=FIELD_HOVER, text_color=INK, border_width=1, border_color=LINE,
                                      command=lambda: self.path and self.play(self.path))
        _focusable(self.play_btn, self.play_btn.invoke, YELLOW)
        self.remove_btn = ctk.CTkButton(self.file_btns, text="", image=ctk_icon("close", 16, INK), width=40,
                                        height=40, corner_radius=R_CTL, fg_color=PASS, hover_color=FIELD_HOVER,
                                        border_width=1, border_color=LINE, command=self._clear_file)
        _focusable(self.remove_btn, self.remove_btn.invoke, YELLOW)
        for w in (tile, row, col, self.file_lbl, self.file_sub, self.file_icon, self.file_icon.inner):
            w.bind("<Button-1>", lambda e: (not self.path) and self._choose(), add="+")

    def _fact(self, text):
        return ctk.CTkLabel(self.facts, text=_visual(text), font=self.f.small, text_color=INK, fg_color=PASS,
                            corner_radius=R_SMALL, height=24)

    def _choose(self):
        if self.busy:
            return
        exts = " ".join("*" + e for e in audiolab.AUDIO_EXTS + audiolab.VIDEO_EXTS)
        p = filedialog.askopenfilename(title=tr("Choose a file…"), parent=self.app,
                                       filetypes=[(tr("Audio and video"), exts), (tr("All files"), "*.*")])
        if p:
            self.set_file(p)

    def set_file(self, path):
        self.path = path
        self.meta = {}
        self._file_token += 1
        token = self._file_token
        _set_text(self.file_lbl, _fit(os.path.basename(path), self.f.heading, 520 * self.sc, self.sc), self.f.heading)
        self.file_sub.configure(text=T("Reading the file…"))
        self._show_facts([])
        self.pick_btn.configure(text=T("Change"), fg_color=PASS, hover_color=FIELD_HOVER, text_color=INK,
                                border_width=1, border_color=LINE, width=100)
        self.remove_btn.pack(side=_R, padx=_px(8, 0))
        self.file_tile.configure(border_color=FIELD)
        self._say("")
        self._refresh_options()
        ff = engine.find_ffmpeg()
        if not ff:      # said now, not only after the user presses the button
            self.file_sub.configure(text="")
            self._say(tr("ffmpeg is needed for this and could not be found."), error=True)
            return

        # read the length off the window's thread, and learn which formats this ffmpeg can write
        def work():
            try:
                meta = audiolab.info(ff, path)
                fmts = self._formats or audiolab.available_formats(ff)
                size = os.path.getsize(path)
            except Exception as e:
                # it used to stop here without a word: the file looked chosen but nothing
                # about it ever appeared
                log.warning("reading %s for the audio lab failed: %s", path, e)
                self.app._call(lambda: token == self._file_token and self._file_failed())
                return
            self.app._call(lambda: self._file_ready(token, path, meta, fmts, size))
        threading.Thread(target=work, daemon=True).start()

    def _file_failed(self):
        self.file_sub.configure(text="")
        self._say(tr("This file can't be read."), error=True)

    def _file_ready(self, token, path, meta, fmts, size):
        if token != self._file_token or path != self.path:
            return
        self._formats = fmts
        self.meta = dict(meta, size=size)
        self.file_sub.configure(text=_visual(_short(os.path.dirname(path), 90)))
        if not meta.get("has_audio"):
            self._say(tr("This file has no sound to work on."), error=True)
        facts = []
        if meta.get("duration"):
            facts.append(audiolab.fmt_time(meta["duration"]))
        facts.append(audiolab.human_size(size))
        ext = os.path.splitext(path)[1].lstrip(".").upper()
        if ext:
            facts.append(ext + (" · " + tr("video") if meta.get("has_video") else ""))
        if meta.get("bitrate"):
            facts.append("%d kbps" % meta["bitrate"])
        if meta.get("sample_rate"):
            facts.append("%.1f kHz" % (meta["sample_rate"] / 1000))
        if meta.get("channels"):
            facts.append(tr(meta["channels"].capitalize()) if meta["channels"] in ("mono", "stereo")
                         else meta["channels"])
        self._show_facts(facts)
        if meta.get("has_audio"):
            self.play_btn.pack(side=_R, padx=_px(8, 0))
        self._refresh_options()

    def _show_facts(self, facts):
        for w in self.facts.winfo_children():
            w.destroy()
        if not facts:
            self.facts.pack_forget()
            return
        for t in facts:
            self._fact(" %s " % t).pack(side=_L, padx=_px(0, 6))
        self.facts.pack(fill="x", pady=(8, 0))

    def _clear_file(self):
        if self.busy:
            return
        self.path, self.meta = None, {}
        self._file_token += 1
        self.file_lbl.configure(text=T("Choose an audio or video file"), font=self.f.heading)
        self.file_sub.configure(text=T("MP3, M4A, WAV, FLAC, MP4, MKV and more. Nothing is changed in the original."))
        self._show_facts([])
        self.play_btn.pack_forget()
        self.remove_btn.pack_forget()
        self.pick_btn.configure(text=T("Choose a file…"), fg_color=INK, hover_color=STEEL, text_color=PASS,
                                border_width=0, width=150)
        self._say("")
        self._refresh_options()

    # ---------------------------------------------------------------- the tools' options
    def _build_split(self):
        f = self.f
        box = ctk.CTkFrame(self.opt_holder, fg_color="transparent", corner_radius=0)
        top = ctk.CTkFrame(box, fg_color="transparent", corner_radius=0)
        top.pack(fill="x")
        how = ctk.CTkFrame(top, fg_color="transparent", corner_radius=0)
        how.pack(side=_L, padx=_px(0, 28))
        self._label(how, "HOW").pack(anchor=_W, pady=(0, 6))
        hows = ["Equal parts", "By length"]
        self.how_toggle = Toggle(how, hows[::-1] if RTL else hows, f, command=self._set_how, width=130)
        self.how_toggle.set("Equal parts")
        self.how_toggle.pack(anchor=_W)
        pick = ctk.CTkFrame(top, fg_color="transparent", corner_radius=0)
        pick.pack(side=_L, fill="x", expand=True)
        self.split_pick_lbl = self._label(pick, "NUMBER OF PARTS")
        self.split_pick_lbl.pack(anchor=_W, pady=(0, 6))
        nums = list(audiolab.PARTS)
        self.parts_chips = _Chips(pick, f, nums, self._set_parts, width=44)
        self.parts_chips.set(self.parts)
        mins = list(audiolab.EVERY_MIN)
        self.every_chips = _Chips(pick, f, mins, self._set_every,
                                  labels={m: tr("{n} min", n=m) for m in mins}, width=64)
        self.every_chips.set(self.every)
        self.parts_chips.pack(anchor=_W)
        self.plan_head = ctk.CTkFrame(box, fg_color="transparent", corner_radius=0)
        self.plan_head.pack(fill="x", pady=(18, 6))
        self._label(self.plan_head, "PARTS").pack(side=_L)
        self.plan_lbl = ctk.CTkLabel(self.plan_head, text="", font=f.small, text_color=STEEL, anchor=_W, height=16)
        self.plan_lbl.pack(side=_L, padx=_px(10, 0))
        self.plan_grid = ctk.CTkFrame(box, fg_color="transparent", corner_radius=0)
        self.plan_grid.pack(fill="x")
        for c in range(4):
            self.plan_grid.grid_columnconfigure(c, weight=1, uniform="parts")
        self.plan_note = ctk.CTkLabel(box, text="", font=f.small, text_color=STEEL, anchor=_W, justify=_JL)
        return box

    def _set_how(self, value):
        self.split_how = "every" if value == "By length" else "parts"
        if self.split_how == "every":
            self.parts_chips.pack_forget()
            self.every_chips.pack(anchor=_W)
            self.split_pick_lbl.configure(text=self._label_text("ONE PART EVERY"))
        else:
            self.every_chips.pack_forget()
            self.parts_chips.pack(anchor=_W)
            self.split_pick_lbl.configure(text=self._label_text("NUMBER OF PARTS"))
        self._refresh_plan(animate=True)

    def _label_text(self, text):
        return T(text).upper() if not RTL else T(text)

    def _set_parts(self, n):
        self.parts = n
        self._refresh_plan(animate=True)

    def _set_every(self, m):
        self.every = m
        self._refresh_plan(animate=True)

    def _plan(self):
        d = self.meta.get("duration")
        if not d:
            return None
        try:
            if self.split_how == "every":
                return audiolab.plan_for(d, every=self.every * 60)
            return audiolab.plan_for(d, parts=self.parts)
        except audiolab.AudioLabError as e:
            return str(e)

    def _refresh_plan(self, animate=False):
        start = self.opt_holder.winfo_height()
        for w in self.plan_grid.winfo_children():
            w.destroy()
        self.plan_note.pack_forget()
        # minutes longer than the file make one part: not a split
        d = self.meta.get("duration")
        for m in audiolab.EVERY_MIN:
            self.every_chips.enable(m, not d or m * 60 < d)
        for n in audiolab.PARTS:
            self.parts_chips.enable(n, not d or d / n >= 1)
        plan = self._plan()
        if plan is None:
            self.plan_lbl.configure(text="")
            self.plan_note.configure(text=T("Choose a file to see its parts here. Each part can be saved on its own."))
            self.plan_note.pack(anchor=_W, pady=(2, 0))
        elif isinstance(plan, str):
            self.plan_lbl.configure(text="")
            self.plan_note.configure(text=_visual(tr(plan)), text_color=ERROR_TEXT)
            self.plan_note.pack(anchor=_W, pady=(2, 0))
        else:
            self.plan_note.configure(text_color=STEEL)
            total = len(plan)
            self.plan_lbl.configure(text=_visual(tr("{n} parts · press one to save just that part", n=total)))
            for i, (s0, ln) in enumerate(plan):
                self._part_tile(i, total, s0, ln)
        if animate:
            self._ease_options(start)

    def _part_tile(self, i, total, start, length):
        f = self.f
        t = ctk.CTkFrame(self.plan_grid, fg_color=FIELD, corner_radius=R_CTL)
        cols = 4
        r, c = divmod(i, cols)
        t.grid(row=r, column=_gc(c) if RTL else c, sticky="nsew", padx=3, pady=3)
        top = ctk.CTkFrame(t, fg_color="transparent", corner_radius=0)
        top.pack(fill="x", padx=12, pady=(10, 0))
        ctk.CTkLabel(top, text=_visual(tr("Part {i} of {n}", i=i + 1, n=total)), font=f.label, text_color=STEEL,
                     anchor=_W, height=16).pack(side=_L)
        ctk.CTkLabel(t, text=_visual("%s – %s" % (audiolab.fmt_time(start), audiolab.fmt_time(start + length))),
                     font=f.medium, text_color=INK, anchor=_W, height=22).pack(fill="x", padx=12, pady=(2, 0))
        est = ""
        if self.meta.get("size") and self.meta.get("duration"):
            est = "  ·  ≈ " + audiolab.human_size(self.meta["size"] * length / self.meta["duration"])
        ctk.CTkLabel(t, text=_visual(tr("{t} long", t=audiolab.fmt_time(length)) + est), font=f.small,
                     text_color=STEEL, anchor=_W, height=18).pack(fill="x", padx=12)
        b = ctk.CTkButton(t, text=T("Save this part"), image=ctk_icon("save", 14, INK), compound=_L, height=32,
                          corner_radius=R_SMALL, font=f.small, fg_color=PASS, hover_color=FIELD_HOVER,
                          text_color=INK, border_width=1, border_color=LINE,
                          command=lambda i=i: self._go(only=[i + 1]))
        _focusable(b, b.invoke, YELLOW)
        b.pack(fill="x", padx=10, pady=(8, 10))

    def _build_compress(self):
        box = ctk.CTkFrame(self.opt_holder, fg_color="transparent", corner_radius=0)
        self._label(box, "SIZE").pack(anchor=_W, pady=(0, 6))
        grid = ctk.CTkFrame(box, fg_color="transparent", corner_radius=0)
        grid.pack(fill="x")
        self.level_tiles = {}
        for i, lv in enumerate(audiolab.LEVEL_NAMES):
            word, body = self.LEVEL_WORDS[lv]
            t = _Tile(grid, self.f, word, body, extra="%d kbps" % audiolab.LEVELS[lv],
                      command=lambda lv=lv: self._set_level(lv), wrap=150)
            t.grid(row=0, column=_gc(i), sticky="nsew", padx=3)
            grid.grid_columnconfigure(_gc(i), weight=1, uniform="levels")
            self.level_tiles[lv] = t
        self._set_level(self.level)
        self.compress_note = ctk.CTkLabel(box, text=_wrapped(tr(
            "A file that is already small is not made bigger. Lossless files (WAV, FLAC) become M4A."),
            self.f.small, 720), font=self.f.small, text_color=STEEL, anchor=_W, justify=_JL)
        self.compress_note.pack(anchor=_W, pady=(10, 0))
        return box

    def _set_level(self, lv):
        self.level = lv
        for k, t in self.level_tiles.items():
            t.set_selected(k == lv)

    def _build_convert(self):
        f = self.f
        box = ctk.CTkFrame(self.opt_holder, fg_color="transparent", corner_radius=0)
        self._label(box, "FORMAT").pack(anchor=_W, pady=(0, 6))
        grid = ctk.CTkFrame(box, fg_color="transparent", corner_radius=0)
        grid.pack(fill="x")
        self.fmt_tiles = {}
        cols = 5
        for i, fm in enumerate(audiolab.CONVERT_NAMES):
            t = _Tile(grid, f, "", self.FORMAT_WORDS[fm], command=lambda fm=fm: self._set_fmt(fm), wrap=120)
            t.title_lbl.configure(text=fm.upper())
            r, c = divmod(i, cols)
            t.grid(row=r, column=_gc(c) if RTL else c, sticky="nsew", padx=3, pady=3)
            self.fmt_tiles[fm] = t
        for c in range(cols):
            grid.grid_columnconfigure(c, weight=1, uniform="fmts")
        q = ctk.CTkFrame(box, fg_color="transparent", corner_radius=0)
        q.pack(fill="x", pady=(16, 0))
        self._label(q, "QUALITY").pack(anchor=_W, pady=(0, 6))
        kb = list(audiolab.CONVERT_KBPS)
        self.kbps_chips = _Chips(q, f, kb, self._set_kbps,
                                 labels={k: "%d kbps" % k for k in kb}, width=96)
        self.kbps_chips.set(self.kbps)
        self.kbps_chips.pack(anchor=_W)
        self.kbps_note = ctk.CTkLabel(q, text="", font=f.small, text_color=STEEL, anchor=_W)
        self._set_fmt(self.fmt)
        return box

    def _set_fmt(self, fm):
        if self._formats is not None and fm not in self._formats:
            return
        self.fmt = fm
        for k, t in self.fmt_tiles.items():
            t.set_selected(k == fm)
        lossless = fm in audiolab.LOSSLESS
        for k in audiolab.CONVERT_KBPS:
            self.kbps_chips.enable(k, not lossless)
        self.kbps_note.configure(text=T("Lossless: every detail is kept, so there is no quality to pick.")
                                 if lossless else "")
        if lossless and not self.kbps_note.winfo_manager():
            self.kbps_note.pack(anchor=_W, pady=(6, 0))
        elif not lossless:
            self.kbps_note.pack_forget()

    def _set_kbps(self, k):
        self.kbps = k

    def _refresh_options(self):
        """A file was chosen or read: parts, estimated sizes and the formats this ffmpeg can write."""
        start = self.opt_holder.winfo_height()
        self._refresh_plan()
        d = self.meta.get("duration")
        for lv, t in self.level_tiles.items():
            if d:
                _fmt, kb = audiolab.compress_target(os.path.splitext(self.path or "")[1], lv, self.meta.get("bitrate"))
                est = audiolab.estimate_size(d, kb)
                size = self.meta.get("size")
                t.set_note(tr("About the same size") if size and est and est >= size * 0.95
                           else tr("About {size}", size=audiolab.human_size(est)))
            else:
                t.set_note("")
        if self._formats is not None:
            for fm, t in self.fmt_tiles.items():
                t.set_enabled(fm in self._formats, tr("Not in this ffmpeg"))
            if self.fmt not in self._formats and self._formats:
                self._set_fmt(self._formats[0])
        self._ease_options(start)

    def _set_mode(self, mode, animate=True):
        self.mode = mode if mode in self.MODES else "Split"
        for m, t in self.tool_tiles.items():
            t.set_selected(m == self.mode)
        start = self.opt_holder.winfo_height()
        for m, fr in self.opt_frames.items():
            if m != self.mode:
                fr.pack_forget()
        self.opt_frames[self.mode].pack(fill="x", anchor="n")
        self.go_btn.configure(text=T(self._go_text())) if not self.busy else None
        if animate:
            self._ease_options(start)

    def _go_text(self):
        return {"Split": "Split", "Compress": "Compress", "Convert": "Convert"}[self.mode]

    def _ease_options(self, start):
        """The options area grows or shrinks to its new content instead of jumping."""
        if self._opt_anim:
            self._opt_anim.cancel()
            self._opt_anim = None
        holder = self.opt_holder
        holder.pack_propagate(True)
        holder.configure(height=0)
        if not _animations_on() or not holder.winfo_ismapped() or start <= 1:
            self._page_moved()
            return
        holder.update_idletasks()
        end = holder.winfo_reqheight()
        if abs(end - start) < 2:
            return
        holder.pack_propagate(False)
        holder.configure(height=start)

        def step(p):
            holder.configure(height=max(1, round(start + (end - start) * p)))

        def done():
            self._opt_anim = None
            holder.pack_propagate(True)
            holder.configure(height=0)
            self._page_moved()
        self._opt_anim = Animator(self, "base", step, ease=_ease_out, done=done, name="lab-options")

    # ---------------------------------------------------------------- where the files go
    def _out_dir(self):
        d = (self.app.settings or {}).get("audiolab_out_dir") if hasattr(self.app, "settings") else None
        return d if d and os.path.isdir(d) else None

    def _show_where(self):
        d = self._out_dir()
        self.where_lbl.configure(text=_visual(_short_path(d, 56)) if d else T("Next to the original file"))
        if d and not self.reset_where.winfo_manager():
            self.reset_where.pack(side=_L, padx=_px(12, 0))
        elif not d:
            self.reset_where.pack_forget()

    def _choose_out_dir(self):
        d = filedialog.askdirectory(title=tr("Save to"), parent=self.app,
                                    initialdir=self._out_dir() or (os.path.dirname(self.path) if self.path else None))
        if d:
            self._remember_out_dir(d)

    def _reset_out_dir(self):
        self._remember_out_dir(None)

    def _remember_out_dir(self, d):
        s = getattr(self.app, "settings", None)
        if isinstance(s, dict):
            if d:
                s["audiolab_out_dir"] = d
            else:
                s.pop("audiolab_out_dir", None)
            config.save(s)
        self._show_where()

    # ---------------------------------------------------------------- running
    def _say(self, text, error=False):
        self.status.configure(text=_visual(text) if text else "", text_color=ERROR_TEXT if error else STEEL)

    def _go(self, only=None):
        if self.busy:
            if only:
                self._say(tr("One job at a time. Wait for this one to finish, or cancel it."))
                return
            self.cancel.set()
            self._say(tr("Cancelling…"))
            return
        ff = engine.find_ffmpeg()
        if not self.path:
            self._say(tr("Choose a file first."), error=True)
            self.file_tile.configure(border_color=ERROR_TEXT)
            return
        if not ff:
            self._say(tr("ffmpeg is needed for this and could not be found."), error=True)
            return
        mode, path, out_dir = self.mode if not only else "Split", self.path, self._out_dir()
        parts = self.parts if self.split_how == "parts" else None
        every = self.every * 60 if self.split_how == "every" else None
        level, fmt, kbps = self.level, self.fmt, self.kbps
        settings = {"how": self.split_how, "parts": self.parts, "every": self.every, "only": only,
                    "level": level, "format": fmt, "kbps": kbps}
        job = {"id": "%x%04x" % (int(time.time() * 1000), random.randrange(65536)), "tool": mode.lower(),
               "src": path, "name": os.path.basename(path), "out_dir": out_dir, "settings": settings,
               "status": "running", "progress": 0.0, "started": time.time(), "outputs": [], "message": ""}
        if only:
            job["total"] = len(self._plan() or []) if isinstance(self._plan(), list) else None
        self.busy = True
        self.cancel = threading.Event()
        cancel = self.cancel
        self._job = job
        self.go_btn.configure(text=T("Cancel"), fg_color=FIELD, hover_color=FIELD_HOVER, text_color=INK)
        self.bar.set(0)
        self.bar.pack(fill="x", pady=(14, 0), before=self.status)
        self._say(tr("Working…"))
        self.sessions.insert(0, job)
        self._add_card(job, top=True)
        last = [0.0]

        def progress(p):
            now = time.perf_counter()
            if p < 1 and now - last[0] < 0.1:        # ten updates a second is plenty for a bar
                return
            last[0] = now
            self.app._call(lambda: self._progress(job, p))

        def work():
            try:
                if mode == "Split":
                    outs = audiolab.split(ff, path, parts, out_dir, cancel=cancel, progress=progress,
                                          every=every, only=only)
                    msg = (tr("Done: part saved.") if only else
                           tr("Done: {n} files saved.", n=len(outs)))
                elif mode == "Compress":
                    r = audiolab.compress(ff, path, level, out_dir, cancel=cancel, progress=progress)
                    outs = [r["path"]]
                    msg = tr("Done: {before} → {after} ({kbps} kbps).", before=audiolab.human_size(r["before"]),
                             after=audiolab.human_size(r["after"]), kbps=r["kbps"])
                else:
                    outs = [audiolab.convert(ff, path, fmt, out_dir, cancel=cancel, progress=progress, kbps=kbps)]
                    msg = tr("Done: saved.")
                self.app._call(lambda: self._finished(job, outs, msg, "done"))
            except audiolab.Cancelled:
                self.app._call(lambda: self._finished(job, [], tr("Cancelled."), "cancelled"))
            except audiolab.AudioLabError as e:
                why = tr(str(e))
                self.app._call(lambda: self._finished(job, [], why, "failed"))
            except Exception as e:
                log.exception("audio lab failed")
                why = tr("Something went wrong: {why}", why=str(e)[-160:])
                self.app._call(lambda: self._finished(job, [], why, "failed"))
        threading.Thread(target=work, daemon=True).start()
        self._save()

    def _progress(self, job, p):
        self.bar.set(p)
        card = self._cards.get(job["id"])
        if card is not None and card.winfo_exists():
            card.set_progress(p)

    def cancel_job(self):
        if self.busy:
            self.cancel.set()
            self._say(tr("Cancelling…"))

    def _finished(self, job, outs, msg, status):
        self.busy = False
        self._job = None
        self.outputs = outs
        job.update(status=status, outputs=outs, message=msg, progress=1.0 if outs else job.get("progress", 0),
                   took=round(time.time() - job["started"], 1))
        self.go_btn.configure(text=T(self._go_text()), fg_color=YELLOW, hover_color=YELLOW_HOVER,
                              text_color=ON_YELLOW)
        self._say(msg, error=status == "failed")
        if outs:
            self.bar.set(1)
        else:
            self.bar.pack_forget()
        card = self._cards.get(job["id"])
        if card is not None and card.winfo_exists():
            card.rebuild()
            if outs and not card.open:
                card.set_open(True)
        self._save()

    # ---------------------------------------------------------------- the list
    def _add_card(self, data, top=False):
        self.empty.pack_forget()
        card = _SessionCard(self, self.list, data)
        self._cards[data["id"]] = card
        first = next((c for c in self.list.winfo_children() if isinstance(c, _SessionCard) and c is not card
                      and c.winfo_manager()), None)
        if top and first is not None:
            card.pack(fill="x", pady=(0, 8), before=first)
        else:
            card.pack(fill="x", pady=(0, 8))
        if top and _animations_on() and self.winfo_ismapped():
            # a new job drops in from nothing at the top of the list
            card.update_idletasks()
            end = card.winfo_reqheight()
            card.pack_propagate(False)
            card.configure(height=1)

            def step(p):
                card.configure(height=max(1, round(end * p)))

            def done():
                card.pack_propagate(True)
                card._anim = None
                if data.get("status") == "running":
                    card.set_open(True)
                self._page_moved()
            card._anim = Animator(card, "base", step, ease=_ease_out, done=done, name="lab-new")
        elif top and data.get("status") == "running":
            card.set_open(True, animate=False)
        self._update_count()
        return card

    def _show_more(self):
        more = self.sessions[self._shown:self._shown + self.PAGE]
        for d in more:
            self._add_card(d)
        self._shown += len(more)
        if self._shown < len(self.sessions):
            self.more_btn.pack(pady=(0, 12))
        else:
            self.more_btn.pack_forget()
        self._update_count()

    def _update_count(self):
        n = len(self.sessions)
        self.count_lbl.configure(text=self._label_text("SESSIONS") + ("   %d" % n if n else ""))
        if n:
            self.empty.pack_forget()
            if not self.clear_btn.winfo_manager():
                self.clear_btn.pack(side=_R)
        else:
            self.empty.pack(fill="x", padx=8, pady=14)
            self.clear_btn.pack_forget()

    def forget(self, card):
        """Remove a job from the list (its files stay where they are)."""
        d = card.data
        if d.get("status") == "running":
            return
        if d in self.sessions:
            self.sessions.remove(d)
            self._shown = max(0, self._shown - 1)
        self._cards.pop(d.get("id"), None)
        if card._anim:
            card._anim.cancel()
        start = card.winfo_height()

        def gone():
            card.destroy()
            self._update_count()
            self._page_moved()
        if _animations_on() and card.winfo_ismapped() and start > 1:
            card.pack_propagate(False)
            card._anim = Animator(card, "base", lambda p: card.configure(height=max(1, round(start * (1 - p)))),
                                  ease=_ease_in_out, done=gone, name="lab-forget")
        else:
            gone()
        self._save()

    def _clear_list(self):
        for card in [c for c in self._cards.values()]:
            if card.data.get("status") != "running":
                self._cards.pop(card.data.get("id"), None)
                card.destroy()
        self.sessions = [s for s in self.sessions if s.get("status") == "running"]
        self._shown = len(self.sessions)
        self.more_btn.pack_forget()
        self._update_count()
        self._page_moved()
        self._save()

    def _save(self):
        """Write the list on a worker thread: the newest copy wins, writes never overlap."""
        snapshot = [dict(s) for s in self.sessions]
        self._save_pending = snapshot

        def write():
            with self._save_lock:
                data = self._save_pending
                if data is None:
                    return
                self._save_pending = None
                audiolab.save_sessions(self.sessions_path, data)
        threading.Thread(target=write, daemon=True).start()

    # ---------------------------------------------------------------- what a card shows
    def summary(self, d):
        s = d.get("settings") or {}
        tool = d.get("tool")
        if tool == "split":
            if s.get("only"):
                base = tr("Part {i} only", i=s["only"][0])
            elif s.get("how") == "every":
                base = tr("Split · a part every {n} min", n=s.get("every"))
            else:
                base = tr("Split into {n} parts", n=s.get("parts"))
        elif tool == "compress":
            base = tr("Compress · {level}", level=tr(self.LEVEL_WORDS.get(s.get("level"), ("Medium",))[0]))
        else:
            fm = s.get("format") or ""
            base = tr("Convert to {fmt}", fmt=fm.upper()) + (
                "" if fm in audiolab.LOSSLESS else " · %s kbps" % s.get("kbps", 192))
        outs = [p for p in d.get("outputs") or [] if p]
        if d.get("status") == "done" and outs:
            base += "  ·  " + (tr("{n} files", n=len(outs)) if len(outs) > 1 else tr("1 file"))
        elif d.get("status") == "failed" and d.get("message"):
            base += "  ·  " + _short(d["message"], 70)
        return base

    def settings_text(self, d):
        return self.summary(dict(d, status=None))

    @staticmethod
    def took(d):
        t = d.get("took")
        if t is None:
            return ""
        return tr("{t} s", t="%.1f" % t) if t < 60 else audiolab.fmt_time(t)

    @staticmethod
    def when(ts):
        if not ts:
            return ""
        lt, now = time.localtime(ts), time.localtime()
        if lt[:3] == now[:3]:
            return time.strftime("%H:%M", lt)
        return time.strftime("%d/%m", lt) if lt[0] == now[0] else time.strftime("%d/%m/%Y", lt)

    # ---------------------------------------------------------------- actions on files
    def play(self, path):
        """VidGrab's own player first (as the library does), the system player if it can't."""
        if not os.path.isfile(path):
            return
        panel = getattr(self.app, "player_panel", None)
        try:
            if panel is not None and panel.play_file(path):
                return
        except Exception:
            log.exception("the player refused an audio lab file")
        try:
            os.startfile(path)
        except (OSError, AttributeError):
            _reveal(path, os.path.dirname(path))

    def save_copy(self, path, btn=None):
        """Save a copy of one output wherever the user picks (the file itself stays put)."""
        base = os.path.basename(path)
        ext = os.path.splitext(base)[1]
        dest = filedialog.asksaveasfilename(title=tr("Save a copy…"), parent=self.app, initialfile=base,
                                            defaultextension=ext, filetypes=[(ext.lstrip(".").upper() or "*", "*" + ext),
                                                                             (tr("All files"), "*.*")])
        if dest:
            self._copy([(path, dest)], btn)

    def save_all(self, d):
        outs = [p for p in d.get("outputs") or [] if os.path.isfile(p)]
        folder = filedialog.askdirectory(title=tr("Save all to a folder…"), parent=self.app)
        if folder and outs:
            pairs = [(p, audiolab.unique_path(os.path.join(folder, os.path.basename(p)))) for p in outs]
            self._copy(pairs, None)

    def _copy(self, pairs, btn):
        """Copy on a worker thread (a long recording is hundreds of MB); say how it went."""
        if btn is not None:
            btn.configure(text=T("Saving…"))
        self._say(tr("Saving…"))

        def work():
            done, err = 0, None
            for src, dest in pairs:
                if os.path.normcase(os.path.abspath(src)) == os.path.normcase(os.path.abspath(dest)):
                    done += 1
                    continue
                try:
                    shutil.copy2(src, dest)
                    done += 1
                except OSError as e:
                    log.warning("copying %s to %s failed: %s", src, dest, e)
                    err = e
            self.app._call(lambda: self._copied(done, len(pairs), err, btn))
        threading.Thread(target=work, daemon=True).start()

    def _copied(self, done, total, err, btn):
        if err is not None:
            self._say(tr("Couldn't save: {why}", why=str(err)[-120:]), error=True)
        else:
            self._say(tr("Saved {n} of {total}.", n=done, total=total) if total > 1 else tr("Saved."))
        if btn is not None and btn.winfo_exists():
            btn.configure(text=T("Saved ✓") if err is None else T("Save a copy…"))
            self.after(1600, lambda: btn.winfo_exists() and btn.configure(text=T("Save a copy…")))

    def reuse(self, d):
        """Load the job's file and settings back into the workbench."""
        if self.busy or not d.get("src"):
            return
        if not os.path.isfile(d["src"]):
            self._say(tr("That file is gone."), error=True)
            return
        s = d.get("settings") or {}
        tool = {"split": "Split", "compress": "Compress", "convert": "Convert"}.get(d.get("tool"), "Split")
        if tool == "Split":
            if s.get("how") in ("parts", "every"):
                self.how_toggle.set("By length" if s["how"] == "every" else "Equal parts")
                self._set_how("By length" if s["how"] == "every" else "Equal parts")
            if s.get("parts") in audiolab.PARTS:
                self.parts = s["parts"]
                self.parts_chips.set(self.parts)
            if s.get("every") in audiolab.EVERY_MIN:
                self.every = s["every"]
                self.every_chips.set(self.every)
        elif tool == "Compress" and s.get("level") in audiolab.LEVELS:
            self._set_level(s["level"])
        elif tool == "Convert":
            if s.get("format") in audiolab.FORMATS:
                self._set_fmt(s["format"])
            if s.get("kbps") in audiolab.CONVERT_KBPS:
                self.kbps = s["kbps"]
                self.kbps_chips.set(self.kbps)
        self._set_mode(tool)
        self.set_file(d["src"])
        try:
            self.page._parent_canvas.yview_moveto(0)
        except (tk.TclError, AttributeError):
            pass
