"""VidGrab window: the link box is a boarding pass, the queue is a departures board."""
from __future__ import annotations

import ctypes
import glob
import io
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
import webbrowser
from dataclasses import dataclass, field
from tkinter import filedialog, messagebox

import customtkinter as ctk
from customtkinter.windows.widgets.core_widget_classes import DropdownMenu

from . import APP_NAME, APP_VERSION, config, converter, engine, updater

# --------------------------------------------------------------------------- tokens
# (light, dark) pairs; single strings are the same in both modes.
PAPER = ("#EDEDEB", "#1B1D20")
PASS = ("#FFFFFF", "#25282C")
INK = ("#101214", "#ECECEA")
STEEL = ("#5C6166", "#A4A9AE")
SELECT = ("#DADCDF", "#3A3F46")
HOVER_PAPER = ("#E2E3E1", "#2E3236")
ERROR_TEXT = ("#B3261E", "#FF8A80")
FOCUS = ("#101214", "#F5C400")
HEADER = ("#101214", "#0B0C0E")
BOARD = ("#15181C", "#0E1013")
BOARD_LINE = ("#272B31", "#1E2226")
BOARD_HOVER = ("#22262B", "#1A1D21")
LIT = ("#2E2A10", "#2A260E")
BOARD_TEXT = "#ECEDEE"
BOARD_MUTED = "#9AA0A6"
YELLOW = "#F5C400"
YELLOW_HOVER = "#FFD633"
GREEN = "#4CC38A"
RED = "#FF6B5B"

VIDEO_QUALITIES = ["Best", "2160p", "1440p", "1080p", "720p", "480p", "360p"]
AUDIO_QUALITIES = ["320 kbps", "256 kbps", "192 kbps", "128 kbps"]
FORMATS = ["MP4 video", "MP3 audio"]
BROWSERS = ["None", "Firefox", "Edge", "Chrome", "Brave", "Opera", "Vivaldi"]
URL_RE = re.compile(r"https?://\S+")
_FLAP_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"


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
        self.body = ctk.CTkFont(body, 15)
        self.entry = ctk.CTkFont(body, 17)
        self.small = ctk.CTkFont(body, 13)
        self.medium = ctk.CTkFont(medium, 15)
        self.row_title = ctk.CTkFont(medium, 16)
        self.link = ctk.CTkFont(medium, 14, underline=True)
        self.button = ctk.CTkFont(semi, 17)
        self.label = ctk.CTkFont(cond, 13)
        self.status = ctk.CTkFont(cond, 18)
        self.number = ctk.CTkFont(cond, 22)
        self.wordmark = ctk.CTkFont(cond, 28)
        self.tab = ctk.CTkFont(medium, 16)
        self.heading = ctk.CTkFont(semi, 18)


_ANIM = None


def _animations_on():
    """Respect Windows 'Animation effects' (Settings > Accessibility > Visual effects)."""
    global _ANIM
    if _ANIM is None:
        _ANIM = True
        if sys.platform == "win32":
            try:
                flag = ctypes.c_bool(True)
                if ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(flag), 0):
                    _ANIM = bool(flag.value)
            except Exception:
                pass
    return _ANIM


def _mode_pick(pair):
    if isinstance(pair, str):
        return pair
    return pair[1] if ctk.get_appearance_mode() == "Dark" else pair[0]


def _reveal(path, fallback_dir):
    if path and os.path.exists(path):
        subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')
    elif fallback_dir and os.path.isdir(fallback_dir):
        os.startfile(fallback_dir)


def _short(text, limit):
    return text if len(text) <= limit else text[:limit - 1] + "…"


# Tk draws each Arabic word correctly but lays the words out left to right, so an
# Arabic title reads backwards. _visual puts the words in display order itself.
_RTL = re.compile(r"[֐-ࣿיִ-﷿ﹰ-﻿]")
_LTR = re.compile(r"[A-Za-z0-9À-ɏЀ-ӿ٠-٩۰-۹]")
_TOKENS = re.compile(r"\s+|[()\[\]{}<>«»|\"“”!?¡¿،؛؟…:;,]|[^\s()\[\]{}<>«»|\"“”!?¡¿،؛؟…:;,]+")
_MIRROR = str.maketrans("()[]{}<>«»", ")(][}{><»«")


def _is_rtl(text):
    for ch in text:
        if _RTL.match(ch):
            return True
        if _LTR.match(ch):
            return False
    return False


def _visual(text):
    """Word order for an Arabic/Hebrew line as it should appear on screen (left to right)."""
    if not text or not _RTL.search(text):
        return text
    tail = ""
    if text.endswith("…"):
        text, tail = text[:-1].rstrip(), "…"
    toks = _TOKENS.findall(text)
    kinds = ["r" if _RTL.search(t) else "l" if _LTR.search(t) else "n" for t in toks]
    rtl = _is_rtl(text)
    other = "l" if rtl else "r"
    # group runs of the non-base direction (with the neutrals between them) into one unit
    units, i = [], 0
    while i < len(toks):
        if kinds[i] == other:
            j = last = i
            while j < len(toks) and kinds[j] in (other, "n"):
                if kinds[j] == other:
                    last = j
                j += 1
            units.append((other, toks[i:last + 1]))
            i = last + 1
        else:
            units.append((kinds[i], [toks[i]]))
            i += 1
    if rtl:
        out = []
        for kind, ts in reversed(units):
            out.append("".join(ts) if kind == "l" else ts[0].translate(_MIRROR))
        return tail + "".join(out).strip()
    out = []
    for kind, ts in units:
        out.append("".join(t.translate(_MIRROR) for t in reversed(ts)) if kind == "r" else ts[0])
    return "".join(out) + tail


def _wrap_visual(text, font, px):
    """Wrap a right-to-left text into lines no wider than px, each in display order."""
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}" if line else word
        if line and font.measure(trial) > px:
            lines.append(line)
            line = word
        else:
            line = trial
    if line:
        lines.append(line)
    return "\n".join(_visual(l) for l in lines)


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


def _nice_date(yyyymmdd):
    """"20261130" -> "30 Nov 2026"."""
    try:
        y, m, d = int(yyyymmdd[:4]), int(yyyymmdd[4:6]), int(yyyymmdd[6:8])
        return f"{d} {'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()[m - 1]} {y}"
    except (TypeError, ValueError, IndexError):
        return ""


def _count(n, noun):
    """12345 -> "12K views"."""
    if not n:
        return ""
    for div, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if n >= div:
            v = n / div
            num = f"{v:.1f}".rstrip("0").rstrip(".") if v < 10 else f"{v:.0f}"
            return f"{num}{suffix} {noun}s"
    return f"{n} {noun}{'s' if n != 1 else ''}"


def _set_text(label, text):
    """Configure only on change: every CTkLabel configure redraws it."""
    if label.cget("text") != text:
        label.configure(text=text)


def _short_path(path, limit=60):
    return path if len(path) <= limit else "…" + path[-(limit - 1):]


# --------------------------------------------------------------------------- widgets
class DashedRule(tk.Canvas):
    """The perforation between boarding-pass segments."""

    def __init__(self, master, vertical=True, color=INK, bg=PASS, thickness=2):
        super().__init__(master, highlightthickness=0, bd=0,
                         width=thickness if vertical else 10, height=10 if vertical else thickness)
        self.vertical, self.color, self.bg_pair, self.t = vertical, color, bg, thickness
        self.bind("<Configure>", lambda e: self._draw())
        ctk.AppearanceModeTracker.add(lambda m: self._draw(), self)
        self._draw()

    def _draw(self):
        self.configure(bg=_mode_pick(self.bg_pair))
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        c = _mode_pick(self.color)
        if self.vertical:
            self.create_line(self.t / 2, 0, self.t / 2, max(h, 10), fill=c, width=self.t, dash=(5, 4))
        else:
            self.create_line(0, self.t / 2, max(w, 10), self.t / 2, fill=c, width=self.t, dash=(5, 4))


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
        animate = bool(self._target) and text.isalpha() and _animations_on()
        self._target = text
        if self._after:
            self.after_cancel(self._after)
            self._after = None
        if not animate:
            self.configure(text=text)
            return
        self._frame(0)

    def _frame(self, k, frames=7):
        text = self._target
        settled = int(len(text) * k / frames)
        shown = text[:settled] + "".join(random.choice(_FLAP_CHARS) for _ in text[settled:])
        self.configure(text=shown)
        if k < frames:
            self._after = self.after(32, lambda: self._frame(k + 1))
        else:
            self.configure(text=text)
            self._after = None


class Toggle(ctk.CTkFrame):
    """Two or more joined buttons; the chosen one is printed in reverse (ink block)."""

    def __init__(self, master, values, fonts, command=None, width=96):
        super().__init__(master, fg_color=INK, corner_radius=0)
        self.command = command
        self.value = values[0]
        self.buttons = {}
        for i, val in enumerate(values):
            b = ctk.CTkButton(self, text=val, width=width, height=30, corner_radius=0, font=fonts.medium,
                              command=lambda v=val: self._click(v))
            b.grid(row=0, column=i, padx=(2 if i == 0 else 0, 2), pady=2)
            self.buttons[val] = b
            _focusable(b, lambda v=val: self._click(v),
                       lambda v=val: YELLOW if v == self.value else FOCUS)
        self.set(values[0])

    def _click(self, val):
        self.set(val)
        if self.command:
            self.command(val)

    def get(self):
        return self.value

    def set(self, val):
        self.value = val
        for v, b in self.buttons.items():
            on = v == val
            b.configure(fg_color=INK if on else PASS, hover_color=INK if on else HOVER_PAPER,
                        text_color=PASS if on else INK)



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

def text_button(master, text, command, fonts, on_board=False):
    btn = ctk.CTkButton(
        master, text=text, command=command, width=20, height=30, corner_radius=0,
        fg_color="transparent", font=fonts.link,
        text_color=BOARD_TEXT if on_board else INK,
        hover_color=BOARD_HOVER if on_board else HOVER_PAPER, border_width=0, border_color=PASS)
    return _focusable(btn, btn.invoke, YELLOW if on_board else FOCUS)


def _scale(widget):
    return ctk.ScalingTracker.get_widget_scaling(widget)


class Mark(tk.Canvas):
    """The VidGrab mark: a play triangle turned down into a tray (play + save in one shape)."""

    TRIANGLE = ((0.24, 0.17), (0.76, 0.17), (0.50, 0.62))
    TRAY = (0.24, 0.72, 0.76, 0.82)

    def __init__(self, master, size=30, bg=HEADER):
        s = int(size * _scale(master))
        super().__init__(master, width=s, height=s, highlightthickness=0, bd=0)
        self.s, self.bg_pair = s, bg
        ctk.AppearanceModeTracker.add(lambda m: self._draw(), self)
        self._draw()

    def _draw(self):
        s = self.s
        self.configure(bg=_mode_pick(self.bg_pair))
        self.delete("all")
        self.create_rectangle(0, 0, s, s, fill=YELLOW, width=0)
        self.create_polygon(*[c * s for xy in self.TRIANGLE for c in xy], fill="#101214", width=0)
        x0, y0, x1, y1 = self.TRAY
        self.create_rectangle(x0 * s, y0 * s, x1 * s, y1 * s, fill="#101214", width=0)


class Chevron(tk.Canvas):
    """A drawn 2px chevron, identical in both modes (no font glyph)."""

    def __init__(self, master, color=INK, bg=PASS, size=12):
        s = int(size * _scale(master))
        super().__init__(master, width=s, height=s, highlightthickness=0, bd=0, cursor="hand2")
        self.s, self.color, self.bg_pair = s, color, bg
        ctk.AppearanceModeTracker.add(lambda m: self._draw(), self)
        self._draw()

    def _draw(self, color=None):
        s = self.s
        self.configure(bg=_mode_pick(self.bg_pair))
        self.delete("all")
        self.create_line(2, s * 0.32, s / 2, s * 0.72, s - 2, s * 0.32, width=max(2, round(s / 6)),
                         fill=_mode_pick(color or self.color), capstyle="projecting", joinstyle="miter")


class Select(ctk.CTkFrame):
    """Dropdown: current value plus a drawn chevron; opens CustomTkinter's menu list."""

    def __init__(self, master, values, fonts, command=None, width=130):
        super().__init__(master, fg_color=PASS, corner_radius=0, width=width, height=34)
        self.pack_propagate(False)
        self.values, self.command, self.enabled = list(values), command, True
        self.value = self.values[0]
        self.label = ctk.CTkLabel(self, text=self.value, font=fonts.medium, text_color=INK, anchor="w",
                                  cursor="hand2")
        self.label.pack(side="left", fill="both", expand=True, padx=(4, 0))
        self.chev = Chevron(self)
        self.chev.pack(side="right", padx=(6, 6))
        self.menu = DropdownMenu(self, values=self.values, command=self._pick, fg_color=PASS,
                                 hover_color=SELECT, text_color=INK, font=fonts.body)
        for w in (self, self.label, self.chev):
            w.bind("<Button-1>", self._open, add="+")
        _focusable(self, self._open)
        self._canvas.bind("<Down>", self._open, add="+")

    def _open(self, _=None):
        if self.enabled:
            self.menu.open(self.winfo_rootx(), self.winfo_rooty() + self.winfo_height())

    def _pick(self, value):
        self.set(value)
        if self.command:
            self.command(value)

    def get(self):
        return self.value

    def set(self, value):
        self.value = value
        self.label.configure(text=value)

    def set_values(self, values):
        self.values = list(values)
        self.menu.configure(values=self.values)

    def set_enabled(self, on):
        self.enabled = on
        self.label.configure(text_color=INK if on else STEEL)
        self.chev._draw(None if on else STEEL)


def option_menu(master, values, fonts, command=None, width=130):
    return Select(master, values, fonts, command=command, width=width)


# Board columns: one spec for heads and rows (logical px, scaled like every CTk size).
_COLS = {0: 80, 2: 140, 3: 90, 4: 250}


def _board_columns(frame):
    sc = _scale(frame)
    frame.grid_columnconfigure(1, weight=1)
    for col, w in _COLS.items():
        frame.grid_columnconfigure(col, minsize=int(w * sc))


def checkbox(master, text, variable, fonts, command=None):
    box = ctk.CTkCheckBox(
        master, text=text, variable=variable, command=command, corner_radius=0, border_width=2,
        checkbox_width=20, checkbox_height=20, fg_color=INK, hover_color=STEEL, border_color=INK,
        checkmark_color=PASS, text_color=INK, font=fonts.body)
    return _focusable(box, box.toggle, ("#F5C400", "#F5C400"))


class Pass(ctk.CTkFrame):
    """White ticket with perforated segments; the last column is the action block."""

    def __init__(self, master, fonts):
        super().__init__(master, fg_color=PASS, border_width=2, border_color=INK, corner_radius=0)
        self.fonts = fonts
        self._col = 0

    def segment(self, label, weight=0, minsize=0):
        if self._col:
            DashedRule(self).grid(row=0, column=self._col, sticky="ns", pady=10)
            self._col += 1
        seg = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        seg.grid(row=0, column=self._col, sticky="nsew", padx=16, pady=(10, 10))
        self.grid_columnconfigure(self._col, weight=weight, minsize=minsize)
        ctk.CTkLabel(seg, text=label.upper(), font=self.fonts.label, text_color=STEEL,
                     height=16, anchor="w").pack(anchor="w")
        self._col += 1
        return seg

    def action(self, text, command):
        btn = ctk.CTkButton(self, text=text, command=command, corner_radius=0, width=168,
                            fg_color=YELLOW, hover_color=YELLOW_HOVER, text_color="#101214",
                            font=self.fonts.button, border_color=YELLOW)
        _focusable(btn, btn.invoke, "#101214")
        btn.grid(row=0, column=self._col, sticky="nsew", padx=(0, 2), pady=2)
        return btn


# --------------------------------------------------------------------------- board
_ORDER = {"error": 0, "active": 1, "wait": 2, "done": 3, "cancelled": 4}


def _status(job):
    s = job.status
    if s == "queued":
        return "WAITING", BOARD_MUTED, "wait"
    if s == "running":
        return (f"{job.percent:.0f}%" if job.percent > 0 else "BOARDING"), YELLOW, "active"
    if s == "processing":
        return "FINISHING", YELLOW, "active"
    if s == "done":
        return "READY", GREEN, "done"
    if s == "error":
        return "FAILED", RED, "error"
    return "CANCELLED", BOARD_MUTED, "cancelled"


@dataclass
class ConvertJob:
    url: str                 # source file path
    fmt: str
    bitrate: str
    out_dir: str | None
    title: str = ""
    status: str = "queued"
    percent: float = 0.0
    detail: str = "Waiting for the converter"
    filepath: str = ""
    item: str = ""
    size_text: str = ""
    cancel_event: threading.Event = field(default_factory=threading.Event)

    @property
    def finished(self):
        return self.status in ("done", "error", "cancelled")


class BoardRow(ctk.CTkFrame):
    def __init__(self, master, board, job, seq, badge):
        super().__init__(master, fg_color=BOARD, corner_radius=0)
        self.board, self.job, self.seq, self.badge = board, job, seq, badge
        f = board.fonts
        self.category = None
        self.lit = False
        _board_columns(self)

        self.num = ctk.CTkLabel(self, text=f"{seq:02d}", font=f.number, text_color=BOARD_MUTED,
                                width=46, height=34, corner_radius=0, fg_color="transparent", anchor="center")
        self.num.grid(row=0, column=0, sticky="nw", padx=(16, 0), pady=(10, 0))
        self.mid = mid = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        mid.grid(row=0, column=1, sticky="ew", pady=(12, 12))
        self._texts = ("", "")
        self._fitted = None
        mid.bind("<Configure>", lambda e: self._fit_texts(), add="+")
        self.title = ctk.CTkLabel(mid, text="", font=f.row_title, text_color=BOARD_TEXT, anchor="w", height=22)
        self.title.pack(fill="x")
        self.meta = ctk.CTkLabel(mid, text="", font=f.small, text_color=BOARD_MUTED, anchor="w", height=18)
        self.meta.pack(fill="x")
        self.bar = ctk.CTkProgressBar(mid, height=3, corner_radius=0, border_width=0,
                                      fg_color="#2C3036", progress_color=YELLOW)
        self.bar.set(0)
        self.status = FlapLabel(self, text="", font=f.status, anchor="w")
        self.status.grid(row=0, column=2, sticky="nw", padx=(16, 0), pady=(14, 0))
        self.size = ctk.CTkLabel(self, text="—", font=f.body, text_color=BOARD_MUTED, anchor="e")
        self.size.grid(row=0, column=3, sticky="ne", pady=(14, 0))
        self.acts = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0, width=1, height=1)
        self.acts.grid(row=0, column=4, sticky="ne", padx=(0, 14), pady=(10, 0))
        ctk.CTkFrame(self, height=1, fg_color=BOARD_LINE, corner_radius=0).grid(
            row=1, column=0, columnspan=5, sticky="ew")

        for w in (self, mid, self.num, self.title, self.meta, self.status, self.size):
            w.bind("<Enter>", self._seen, add="+")
        self.refresh()

    def _fit_texts(self):
        """Cut title and meta to the column's real width, ending in an ellipsis."""
        width = self.mid.winfo_width()
        if width <= 1:
            width = 10_000
        width -= int(8 * _scale(self))
        if (self._texts, width) == self._fitted:      # progress ticks often change nothing here
            return
        self._fitted = (self._texts, width)
        f = self.board.fonts
        for label, text, font in ((self.title, self._texts[0], f.row_title), (self.meta, self._texts[1], f.small)):
            _set_text(label, _fit(text, font, width, _scale(self)))

    def _seen(self, _=None):
        if self.lit:
            self.set_lit(False)

    def set_lit(self, on):
        self.lit = on
        self.configure(fg_color=LIT if on else BOARD)
        # the board's own "changed" mark: the number printed in reverse
        self.num.configure(fg_color=YELLOW if on else "transparent", text_color="#101214" if on else BOARD_MUTED)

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
            if abs(self.bar.get() - job.percent / 100) >= 0.002:
                self.bar.set(job.percent / 100)
            if not self.bar.winfo_ismapped():
                self.bar.pack(fill="x", pady=(8, 0))
        elif self.bar.winfo_ismapped():
            self.bar.pack_forget()

        if cat != self.category:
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
            text_button(self.acts, text, cmd, f, on_board=True).pack(side="left", padx=1)

        if cat in ("active", "wait"):
            add("Cancel", lambda: b.on_cancel(self))
        elif cat == "done":
            if job.filepath and os.path.isfile(job.filepath):
                add("Play", lambda: os.startfile(job.filepath))
            add("Show in folder", lambda: _reveal(job.filepath, job.out_dir))
        else:
            add("Retry", lambda: b.on_retry(self))
            add("Remove", lambda: b.remove(self))


class Board(ctk.CTkFrame):
    """Header line on paper + the dark board with its column heads and rows."""

    def __init__(self, master, fonts, title, empty_title, empty_body, on_cancel, on_retry, on_remove=None):
        super().__init__(master, fg_color="transparent", corner_radius=0)
        self.fonts = fonts
        self.on_cancel, self.on_retry, self.on_remove_cb = on_cancel, on_retry, on_remove
        self.rows: list[BoardRow] = []
        self._order: list[BoardRow] = []
        self._seq = 0

        top = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        top.pack(fill="x", pady=(0, 8))
        ctk.CTkLabel(top, text=title.upper(), font=fonts.label, text_color=INK, height=18).pack(side="left")
        self.counts = ctk.CTkLabel(top, text="", font=fonts.small, text_color=STEEL, height=18)
        self.counts.pack(side="left", padx=14)
        text_button(top, "Clear finished", self.clear_finished, fonts).pack(side="right")

        panel = ctk.CTkFrame(self, fg_color=BOARD, corner_radius=0)
        panel.pack(fill="both", expand=True)
        self.heads = heads = ctk.CTkFrame(panel, fg_color=BOARD, corner_radius=0)
        heads.pack(fill="x")
        _board_columns(heads)
        for col, txt, sticky, padx, w in [(0, "NO.", "w", (16, 0), 46), (1, "TITLE", "w", 0, 0),
                                          (2, "STATUS", "w", (16, 0), 0), (3, "SIZE", "e", 0, 0),
                                          (4, "ACTIONS", "e", (0, 14), 0)]:
            ctk.CTkLabel(heads, text=txt, font=fonts.label, text_color=BOARD_MUTED, height=34, width=w,
                         anchor="center" if col == 0 else sticky).grid(row=0, column=col, sticky=sticky, padx=padx)
        ctk.CTkFrame(panel, height=1, fg_color=BOARD_LINE, corner_radius=0).pack(fill="x")
        self.list = ctk.CTkScrollableFrame(panel, fg_color=BOARD, corner_radius=0,
                                           scrollbar_button_color="#3A3F46",
                                           scrollbar_button_hover_color="#50565E")
        self.list.pack(fill="both", expand=True)
        self.list._parent_canvas.bind("<Configure>", lambda e: self.after_idle(self._sync_scrollbar), add="+")
        self.empty = ctk.CTkFrame(self.list, fg_color="transparent", corner_radius=0)
        ctk.CTkLabel(self.empty, text=empty_title, font=fonts.heading, text_color=BOARD_TEXT).pack(anchor="w")
        ctk.CTkLabel(self.empty, text=empty_body, font=fonts.body, text_color=BOARD_MUTED,
                     justify="left", anchor="w").pack(anchor="w", pady=(4, 0))
        self.empty.pack(fill="x", padx=20, pady=26)
        self._update_counts()

    def add(self, job, badge):
        self._seq += 1
        row = BoardRow(self.list, self, job, self._seq, badge)
        self.rows.append(row)
        self.empty.pack_forget()
        self.resort(force=True)
        return row

    def remove(self, row):
        if row in self.rows:
            self.rows.remove(row)
        if self.on_remove_cb:
            self.on_remove_cb(row)
        row.destroy()
        self._order = [r for r in self._order if r is not row]
        if not self.rows:
            self.empty.pack(fill="x", padx=20, pady=26)
        self._update_counts()
        self.after_idle(self._sync_scrollbar)

    def _sync_scrollbar(self):
        """Show the scrollbar only when rows overflow, and keep the heads over their columns."""
        canvas, bar = self.list._parent_canvas, self.list._scrollbar
        self.list.update_idletasks()
        need = self.list.winfo_reqheight() > canvas.winfo_height() + 2
        if need and not bar.winfo_ismapped():
            bar.grid()
        elif not need and bar.winfo_ismapped():
            bar.grid_remove()
        self.list.update_idletasks()
        right = max(0, self.list._parent_frame.winfo_width() - canvas.winfo_x() - canvas.winfo_width())
        self.heads.pack(fill="x", padx=(0, right / _scale(self)))

    def clear_finished(self):
        for row in [r for r in self.rows if r.job.finished]:
            self.remove(row)

    def resort(self, force=False):
        order = sorted(self.rows, key=lambda r: (_ORDER.get(r.category, 9), r.seq))
        if force or order != self._order:
            for r in self._order:
                r.pack_forget()
            for r in order:
                r.pack(fill="x")
            self._order = order
            self.after_idle(self._sync_scrollbar)
        self._update_counts()

    def _update_counts(self):
        cats = [r.category for r in self.rows]
        parts = []
        for cat, word in (("active", "in progress"), ("wait", "waiting"), ("done", "ready"), ("error", "failed")):
            n = cats.count(cat)
            if n:
                parts.append(f"{n} {word}")
        self.counts.configure(text="  ·  ".join(parts))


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
     "Convert (top right) turns a video already on your PC into MP3 or another format.",
     "If a video only plays when you're signed in, open Settings and pick your browser under "
     "“Use cookies from browser”."),
]


class Welcome(ctk.CTkFrame):
    """First launch only: choose the download folder, then three short tips."""

    def __init__(self, app):
        super().__init__(app.body, fg_color=PAPER, corner_radius=0)
        self.app, self.f, self.step = app, app.f, 0
        self.folder = app.settings["download_dir"]
        self.card = ctk.CTkFrame(self, fg_color=PASS, border_width=2, border_color=INK, corner_radius=0)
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
            Mark(top, size=30, bg=PASS).pack(side="left", padx=(0, 12))
        ctk.CTkLabel(top, text=f"STEP {self.step + 1} OF {total}" if self.step else "WELCOME TO VIDGRAB",
                     font=f.label, text_color=STEEL, height=18).pack(side="left")
        self._dots(top, total)

        def text(t, font, color, pady):
            ctk.CTkLabel(inner, text=t, font=font, text_color=color, anchor="w", justify="left",
                         wraplength=int(540)).pack(fill="x", pady=pady)

        if self.step == 0:
            text("Where should your downloads go?", f.heading, INK, (22, 6))
            text("Pick a folder once. You can change it any time in Settings.", f.body, STEEL, (0, 18))
            row = ctk.CTkFrame(inner, fg_color=PAPER, corner_radius=0)
            row.pack(fill="x")
            self.path_lbl = ctk.CTkLabel(row, text=_short_path(self.folder, 58), font=f.medium,
                                         text_color=INK, anchor="w")
            self.path_lbl.pack(side="left", fill="x", expand=True, padx=14, pady=10)
            text_button(row, "Choose another folder", self._choose, f).pack(side="right", padx=8)
            primary = "Use this folder"
        else:
            title, line1, line2 = _TIPS[self.step - 1]
            text(title, f.heading, INK, (22, 6))
            text(line1, f.body, INK, (0, 10))
            text(line2, f.body, STEEL, (0, 4))
            primary = "Start downloading" if self.step == len(_TIPS) else "Next"

        bar = ctk.CTkFrame(inner, fg_color="transparent", corner_radius=0)
        bar.pack(fill="x", pady=(28, 0))
        go = ctk.CTkButton(bar, text=primary, command=self._next, corner_radius=0, height=42, width=190,
                           fg_color=YELLOW, hover_color=YELLOW_HOVER, text_color="#101214",
                           font=f.button, border_color=YELLOW)
        _focusable(go, go.invoke, "#101214")
        go.pack(side="right")
        if self.step:
            text_button(bar, "Back", self._back, f).pack(side="left")
            if self.step < len(_TIPS):
                text_button(bar, "Skip tips", self._finish, f).pack(side="left", padx=(12, 0))
        # after the app's own focus on the link box; the step may be gone by then (quick Enter presses)
        self.after(300, lambda: go.winfo_exists() and go._canvas.focus_set())

    def _dots(self, parent, total):
        holder = ctk.CTkFrame(parent, fg_color="transparent", corner_radius=0)
        holder.pack(side="right")
        for i in range(total):
            ctk.CTkFrame(holder, width=18 if i == self.step else 8, height=8, corner_radius=0,
                         fg_color=INK if i == self.step else SELECT).pack(side="left", padx=2)

    def _choose(self):
        d = filedialog.askdirectory(initialdir=self.folder if os.path.isdir(self.folder) else os.path.expanduser("~"),
                                    title="Choose where downloads go", parent=self.app)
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
        self.app.unbind("<Return>")
        self.app.unbind("<Escape>")
        self.destroy()
        self.app.url_entry.focus_set()


# --------------------------------------------------------------------------- motion
def _ease_out(t):
    return 1 - (1 - t) ** 3


def _ease_in_out(t):
    return 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def _ease_back(t, s=1.4):
    t -= 1
    return 1 + (s + 1) * t ** 3 + s * t ** 2


def _span(t, a, b):
    """0..1 progress of t through the window a..b."""
    return 0.0 if t <= a else 1.0 if t >= b else (t - a) / (b - a)


def _lerp(a, b, p):
    return a + (b - a) * p


def _mix(c1, c2, p):
    """Colour between two #rrggbb values (canvas items have no opacity, so fades mix colours)."""
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(_lerp(x, y, p)):02x}" for x, y in zip(a, b))


class Animator:
    """Time-based tween on Tk's event loop: step(p) gets eased progress 0..1."""

    def __init__(self, widget, ms, step, ease=_ease_out, done=None):
        self.widget, self.ms, self.step, self.ease, self.done = widget, ms, step, ease, done
        self.job = None
        self.t0 = time.perf_counter()
        self._tick()

    def _tick(self):
        p = min(1.0, (time.perf_counter() - self.t0) * 1000 / self.ms)
        try:
            self.step(self.ease(p))
        except tk.TclError:          # widget went away mid-animation
            return
        if p < 1:
            self.job = self.widget.after(15, self._tick)
        else:
            self.job = None
            if self.done:
                self.done()

    def cancel(self):
        if self.job:
            self.widget.after_cancel(self.job)
            self.job = None


class Intro(tk.Canvas):
    """Launch intro on the header's ink: the mark assembles (play triangle drops into the
    tray), the name settles letter by letter like the departures board, then the whole
    sheet rolls up into the header, the logo landing exactly where the header's sits."""

    TAGLINE = "PASTE A LINK  ·  GET THE FILE"
    COLLAPSE = (1.45, 1.95)          # seconds: rise into the header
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
        self.t0 = None
        self._target = None
        self.bind("<Button-1>", lambda e: self.skip())
        self._key = app.bind("<KeyPress>", lambda e: self.skip(), add="+")

    def font(self, family, px):
        key = (family, max(1, round(px)))
        if key not in self._fonts:
            self._fonts[key] = tkinter.font.Font(root=self, family=family, size=-key[1])
        return self._fonts[key]

    def play(self, done):
        self._done = done
        self.t0 = time.perf_counter()
        self._frame()

    def skip(self):
        """Click or key: jump straight to the roll-up (still smooth, just sooner)."""
        if self.t0 is not None and time.perf_counter() - self.t0 < self.COLLAPSE[0]:
            self.t0 = time.perf_counter() - self.COLLAPSE[0]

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
                          btn.winfo_rooty() - oy + btn.winfo_height() / 2, name, tab_px,
                          "#F2F2F0" if name == app._current else "#A4A9AE"))
        ind = app.indicator
        if ind.winfo_ismapped():
            x, y = ind.winfo_rootx() - ox, ind.winfo_rooty() - oy
            items.append(("bar", x, y, x + ind.winfo_width(), y + ind.winfo_height()))
        return items

    def _frame(self):
        t = time.perf_counter() - self.t0
        try:
            self._draw(t)
        except tk.TclError:
            return
        if t < self.END:
            self._job = self.after(15, self._frame)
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
        tabs = _span(t, 1.65, self.END - 0.05)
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

        # rule and tagline: in after the name, out before the roll-up
        fade_out = 1 - _span(t, 1.30, 1.50)
        rule = _ease_out(_span(t, 0.85, 1.25)) * fade_out
        if rule > 0:
            ry = cy + S / 2 + 22 * sc
            x1 = gx + (S + gap + tw) * _ease_out(_span(t, 0.85, 1.25))
            self.create_rectangle(gx, ry, x1, ry + max(2, round(2 * sc)), width=0,
                                  fill=_mix(self.bg, YELLOW, fade_out))
        tag = _span(t, 0.95, 1.30) * fade_out
        if tag > 0:
            self.create_text(W / 2, cy + S / 2 + 52 * sc, text=self.TAGLINE, anchor="center",
                             font=self.font(self.label_family, 15 * sc), fill=_mix(self.bg, "#A4A9AE", tag))

    def _draw_mark(self, x, y, s, t):
        grow = _ease_back(_span(t, 0.05, 0.45))
        if grow <= 0:
            return
        half = s * grow / 2
        cx, cy = x + s / 2, y + s / 2
        self.create_rectangle(cx - half, cy - half, cx + half, cy + half, fill=YELLOW, width=0)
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
        done, self._done = self._done, None
        self.destroy()
        self.app.update_idletasks()
        if done:
            done()


# --------------------------------------------------------------------------- app
class App(ctk.CTk):
    def __init__(self):
        self.settings = config.load()
        ctk.set_appearance_mode(self.settings["appearance"])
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
        self.title(APP_NAME)
        self._place_window(1080, 700)
        self.minsize(900, 600)
        # Background threads (engine load, link checks, downloads) run Python too; a short
        # switch interval hands the GIL back to the window quickly so it never stalls.
        sys.setswitchinterval(0.001)

        # the intro covers the window from its first frame, so nothing is seen being built
        self.intro = Intro(self) if _animations_on() else None
        if self.intro:
            self._present()

        self._events: queue.Queue = queue.Queue()
        self.rows: dict[str, BoardRow] = {}
        self.manager = engine.DownloadManager(self.settings, lambda j: self._events.put(("job", j)))
        self._video_opts: list[dict] = []   # real qualities of the checked link
        self._audio_opts: list[dict] = []
        self._probed_url = None
        self._typing_after = None
        self._preview_img = None
        self._preview_token = 0
        self._convert_files: list[str] = []
        self._convert_lock = threading.Lock()
        self._update: updater.Release | None = None
        self._updating = False

        self.views: dict[str, ctk.CTkFrame] = {}
        self._current = None
        self._slide = None
        self._build_header()
        self.body = ctk.CTkFrame(self, fg_color=PAPER, corner_radius=0)
        self.body.pack(fill="both", expand=True)
        # Views stay mapped and are swapped by moving them, not packing: re-packing a view
        # re-maps hundreds of native widgets, which is what made tab switches stutter.
        sc = _scale(self)
        self.slot = tk.Frame(self.body, bg=_mode_pick(PAPER), bd=0, highlightthickness=0)
        self.slot.pack(fill="both", expand=True, padx=round(28 * sc), pady=round(24 * sc))
        ctk.AppearanceModeTracker.add(lambda m: self.slot.configure(bg=_mode_pick(PAPER)), self.slot)
        self._build_download(self._view("Download"))
        self._build_convert(self._view("Convert"))
        self._build_settings(self._view("Settings"))
        self.show("Download")
        if not self.settings.get("welcomed"):
            self.welcome = Welcome(self)

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._poll)
        if self.intro:
            tk.Misc.lift(self.intro)
            self.update()                  # draw everything under the intro, not during it
            self.intro.play(self._ready)
        else:
            self._present()
            self._ready()

    def _ready(self):
        """The window is fully on screen: start the work that would compete with it."""
        self.intro = None
        self._move_indicator(animate=False)
        if not getattr(self, "welcome", None) or not self.welcome.winfo_exists():
            self.url_entry.focus_set()
        # load the download engine in the background, so the first link check is quick
        self.after(150, lambda: threading.Thread(target=self._warm_up, daemon=True).start())
        if self.settings.get("check_updates", True):
            self.after(4000, lambda: self._check_updates(quiet=True))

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
        self.lift()
        self.focus_force()

    def _titlebar(self):
        """Dark or light Windows title bar to match the app, without hiding the window."""
        if sys.platform != "win32":
            return
        try:
            dark = ctypes.c_int(1 if ctk.get_appearance_mode() == "Dark" else 0)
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
        mark.pack(side="left", padx=(28, 0))
        self.header_mark = Mark(mark, size=30)
        self.header_mark.pack(side="left", padx=(0, 12))
        self.header_word = ctk.CTkLabel(mark, text="VidGrab", font=self.f.wordmark, text_color="#F2F2F0")
        self.header_word.pack(side="left")
        self.tabs = {}
        for name in ("Settings", "Convert", "Download"):
            holder = ctk.CTkFrame(bar, fg_color="transparent", corner_radius=0, width=1, height=1)
            holder.pack(side="right", padx=(0, 6 if name != "Settings" else 22), fill="y")
            btn = ctk.CTkButton(holder, text=name, width=20, height=56, corner_radius=0, font=self.f.tab,
                                fg_color="transparent", hover_color="#1E2226", text_color="#A4A9AE",
                                command=lambda n=name: self.show(n), border_color=HEADER)
            _focusable(btn, btn.invoke, YELLOW)
            btn.pack(fill="x", padx=10)
            line = ctk.CTkFrame(holder, height=4, width=1, corner_radius=0, fg_color=HEADER)
            line.pack(fill="x", side="bottom")
            self.tabs[name] = (btn, holder)
        # one yellow bar that slides to the chosen tab
        self.indicator = tk.Frame(bar, bg=YELLOW, bd=0, highlightthickness=0)
        self._ind_pos = None
        self._ind_anim = None
        bar.bind("<Configure>", lambda e: self.after_idle(self._move_indicator, False), add="+")

    def _tab_spot(self, name):
        holder = self.tabs[name][1]
        h = max(2, round(4 * _scale(self)))
        return holder.winfo_x(), holder.winfo_y() + holder.winfo_height() - h, holder.winfo_width(), h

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

        self._ind_anim = Animator(self, 320, step, ease=lambda p: p)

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
        for n, v in self.views.items():
            if n != name:
                v.place(x=-20000, y=0, relwidth=1, relheight=1)    # parked, still mapped
        if prev and prev != name and _animations_on() and not self.intro:
            # the new page rises a few pixels into place
            self._slide = Animator(self, 220, lambda p: view.place(x=0, y=round(14 * (1 - p)),
                                                                   relwidth=1, relheight=1))
        else:
            view.place(x=0, y=0, relwidth=1, relheight=1)
        view.lift()
        for n, (btn, _holder) in self.tabs.items():
            btn.configure(text_color="#F2F2F0" if n == name else "#A4A9AE")
        self._move_indicator(animate=prev is not None)
        if name == "Download":
            self.after(50, self.url_entry.focus_set)

    # ------------------------------------------------------------------ download view
    def _build_download(self, v):
        p = Pass(v, self.f)
        p.pack(fill="x")

        link = p.segment("Link", weight=1)
        row = ctk.CTkFrame(link, fg_color="transparent", corner_radius=0)
        row.pack(fill="x", pady=(2, 0))
        self.url_entry = ctk.CTkEntry(row, height=34, border_width=0, corner_radius=0, fg_color=PASS,
                                      text_color=INK, font=self.f.entry, placeholder_text_color=STEEL,
                                      placeholder_text="Paste a video link, or several")
        self.url_entry.pack(side="left", fill="x", expand=True)
        text_button(row, "Paste", self._paste, self.f).pack(side="left", padx=(6, 0))
        # Focus line; _poll keeps it in step with real focus (FocusIn isn't sent at launch).
        # plain tk.Frame: CTkFrame draws nothing at a 2 px height
        self.link_line = tk.Frame(link, height=max(2, round(2 * _scale(link))), bg=_mode_pick(PASS), bd=0)
        self.link_line.pack(fill="x")
        self.link_fill = tk.Frame(self.link_line, bg=_mode_pick(FOCUS), bd=0)
        self._link_anim = None
        ctk.AppearanceModeTracker.add(lambda m: setattr(self, "_link_focused", None), self.link_line)
        self._link_focused = None
        self._link_flash = False
        self.url_entry.bind("<Return>", lambda e: self._start_downloads())
        self.url_entry.bind("<<Paste>>", lambda e: self.after(60, self._auto_preview))
        self.url_entry.bind("<KeyRelease>", self._on_link_typed, add="+")

        fmt = p.segment("Format")
        self.format_btn = Toggle(fmt, FORMATS, self.f, command=self._on_format)
        self.format_btn.set(FORMATS[0] if self.settings["mode"].startswith("Video") else FORMATS[1])
        self.format_btn.pack(anchor="w", pady=(2, 0))

        qual = p.segment("Quality")
        self.quality_menu = option_menu(qual, VIDEO_QUALITIES, self.f, command=self._on_quality, width=186)
        self.quality_menu.pack(anchor="w", pady=(2, 0))

        opts = p.segment("Playlist")
        self.playlist_var = ctk.BooleanVar(value=self.settings["playlist"])
        checkbox(opts, "Whole playlist", self.playlist_var, self.f,
                 command=lambda: self._set("playlist", self.playlist_var.get())).pack(anchor="w", pady=(8, 0))
        p.action("Download", self._start_downloads)
        self._on_format(self.format_btn.get(), save=False)

        # preview stub
        self.stub = ctk.CTkFrame(v, fg_color=PASS, border_width=2, border_color=INK, corner_radius=0)
        self.stub.grid_columnconfigure(1, weight=1)
        self.thumb = ctk.CTkLabel(self.stub, text="", width=160, height=90, fg_color=PAPER, corner_radius=0)
        self.thumb.grid(row=0, column=0, rowspan=3, padx=(14, 18), pady=12)
        self.pv_title = ctk.CTkLabel(self.stub, text="", font=self.f.heading, text_color=INK, anchor="w",
                                     justify="left", wraplength=640)
        self.pv_title.grid(row=0, column=1, sticky="sw", pady=(0, 2))
        self.pv_meta = ctk.CTkLabel(self.stub, text="", font=self.f.body, text_color=STEEL, anchor="w",
                                    justify="left", wraplength=640)
        self.pv_meta.grid(row=1, column=1, sticky="nw")
        # the video itself: resolution, frame rate, codec, size, audio
        self.pv_details = ctk.CTkLabel(self.stub, text="", font=self.f.small, text_color=STEEL, anchor="w",
                                       justify="left", wraplength=640, height=18)
        self.pv_details.grid(row=2, column=1, sticky="nw", pady=(2, 0))
        self.stub.grid_rowconfigure((0, 2), weight=1)

        save = ctk.CTkFrame(v, fg_color="transparent", corner_radius=0)
        save.pack(fill="x", pady=(10, 18))
        self.save_anchor = save
        ctk.CTkLabel(save, text="Saving to", font=self.f.small, text_color=STEEL).pack(side="left")
        self.dir_lbl = ctk.CTkLabel(save, text=_short_path(self.settings["download_dir"]),
                                    font=self.f.small, text_color=INK)
        self.dir_lbl.pack(side="left", padx=8)
        text_button(save, "Change", self._choose_dir, self.f).pack(side="left")
        text_button(save, "Open folder", self._open_download_dir, self.f).pack(side="left", padx=4)

        self.board = Board(v, self.f, "Departures", "Nothing on the board yet",
                           "Paste a link in the pass above and press Download. Ctrl+V then Enter is the fastest way.",
                           on_cancel=lambda r: self.manager.cancel(r.job),
                           on_retry=self._retry_download,
                           on_remove=lambda r: self.rows.pop(getattr(r.job, "id", ""), None))
        self.board.pack(fill="both", expand=True)

    def _quality_items(self, video):
        """(menu label, value) pairs: this link's real qualities once checked, else generic caps."""
        if video and self._video_opts:
            return [(o["label"] + (f"  ·  {engine.fmt_bytes(o['size'])}" if o["size"] else ""), o["res"])
                    for o in self._video_opts]
        if not video and self._audio_opts:
            return [(f"{o['kbps']} kbps" + (f"  ·  {engine.fmt_bytes(o['size'])}" if o["size"] else ""), o["kbps"])
                    for o in self._audio_opts]
        if video:
            return [(q, 0 if q == "Best" else int(q.rstrip("p"))) for q in VIDEO_QUALITIES]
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

    # ------------------------------------------------------------------ preview
    def _on_link_typed(self, event=None):
        if event is not None and event.keysym in ("Return", "Tab", "Shift_L", "Shift_R",
                                                  "Control_L", "Control_R", "Left", "Right"):
            return
        if self._typing_after:
            self.after_cancel(self._typing_after)
        self._typing_after = self.after(500, self._auto_preview)

    def _auto_preview(self):
        self._typing_after = None
        urls = URL_RE.findall(self.url_entry.get())
        if not urls:
            if self._probed_url:
                self._hide_stub()
            return
        if urls[0] == self._probed_url:
            return
        self._probed_url = urls[0]
        self._preview_token += 1
        token = self._preview_token
        self._show_stub("Checking the link…", "", None, error=False)
        settings = dict(self.settings, playlist=self.playlist_var.get())

        def work():
            try:
                info = engine.probe(urls[0], settings)
            except Exception as e:
                msg = engine.clean_error(e)
                self._call(lambda: token == self._preview_token and self._preview_failed())
                self._call(lambda: token == self._preview_token and self._show_stub(
                    "This link can't be read", msg + " You can still press Download to try.", None, error=True))
                return
            # show title and qualities now; the thumbnail follows when it arrives
            self._call(lambda: token == self._preview_token and self._preview_ok(info, None))
            if info.get("thumbnail"):
                try:
                    from PIL import Image, ImageOps
                    req = urllib.request.Request(info["thumbnail"], headers={"User-Agent": "Mozilla/5.0"})
                    img = Image.open(io.BytesIO(urllib.request.urlopen(req, timeout=10).read())).convert("RGB")
                    img = ImageOps.fit(img, (160, 90))
                    self._call(lambda: token == self._preview_token and self._set_thumb(img))
                except Exception:
                    pass

        threading.Thread(target=work, daemon=True).start()

    def _preview_ok(self, info, img):
        site = info.get("domain") or info.get("site")
        uploader = info.get("uploader")
        meta = [site, uploader if uploader and uploader != info.get("site") else ""]
        if info.get("is_live"):
            meta.append("LIVE")
        elif info.get("duration"):
            meta.append(engine.fmt_eta(info["duration"]))
        meta.append(_nice_date(info.get("upload_date")))
        meta.append(_count(info.get("view_count"), "view"))
        meta.append(_count(info.get("like_count"), "like"))
        if info.get("is_playlist"):
            meta.append(f"playlist of {info.get('count') or '?'}")

        details = []
        if info.get("width") and info.get("height"):
            details.append(f"{info['width']}×{info['height']}")
        elif info.get("video_options"):
            details.append(f"up to {info['video_options'][0]['label']}")
        if info.get("fps"):
            details.append(f"{info['fps']} fps")
        details.append(info.get("vcodec"))
        if info.get("best_size"):
            details.append(f"~{engine.fmt_bytes(info['best_size'])}")
        if info.get("audio_source_kbps"):
            details.append(f"audio {info['audio_source_kbps']} kbps")
        self._video_opts = info.get("video_options") or []
        self._audio_opts = info.get("audio_options") or []
        self._on_format(self.format_btn.get(), save=False)
        self._show_stub(info["title"], "  ·  ".join(p for p in meta if p), img, error=False,
                        details="  ·  ".join(p for p in details if p))

    def _preview_failed(self):
        self._video_opts, self._audio_opts = [], []
        self._on_format(self.format_btn.get(), save=False)

    def _set_thumb(self, img):
        self._preview_img = ctk.CTkImage(light_image=img, dark_image=img, size=img.size)
        self.thumb.configure(image=self._preview_img)

    def _show_stub(self, title, meta, img, error, details=""):
        self.stub.pack(fill="x", pady=(10, 0), before=self.save_anchor)
        title = _short(title, 120)
        if _RTL.search(title):
            self.pv_title.configure(text=_wrap_visual(title, self.f.heading, 630),
                                    justify="right" if _is_rtl(title) else "left")
        else:
            self.pv_title.configure(text=title, justify="left")
        self.pv_meta.configure(text=meta, text_color=ERROR_TEXT if error else STEEL)
        self.pv_details.configure(text=details)
        if img:
            self._preview_img = ctk.CTkImage(light_image=img, dark_image=img, size=img.size)
            self.thumb.configure(image=self._preview_img)
        else:
            self._preview_img = None
            self.thumb.configure(image=None)

    def _hide_stub(self):
        self._preview_token += 1
        self.stub.pack_forget()
        self._video_opts, self._audio_opts = [], []
        self._probed_url = None
        self._on_format(self.format_btn.get(), save=False)

    # ------------------------------------------------------------------ downloads
    def _start_downloads(self):
        urls = URL_RE.findall(self.url_entry.get())
        if not urls:
            self._link_flash = True
            if self._link_anim:
                self._link_anim.cancel()
            self.link_fill.configure(bg=_mode_pick(ERROR_TEXT))
            self.link_fill.place(x=0, y=0, relheight=1, relwidth=1)
            self.url_entry.focus_set()

            def unflash():
                self._link_flash, self._link_focused = False, None
            self.after(900, unflash)
            return
        video = self.format_btn.get() == FORMATS[0]
        quality = self._selected_quality(video)
        for url in dict.fromkeys(urls):
            self._add_job(engine.Job(url=url, mode="video" if video else "audio", quality=quality,
                                     playlist=self.playlist_var.get(), out_dir=self.settings["download_dir"]))
        self.url_entry.delete(0, "end")
        self._hide_stub()

    def _add_job(self, job):
        badge = ("MP4" if job.mode == "video" else "MP3")
        if job.mode == "video" and job.quality != "best":
            badge += f" {job.quality}p"
        row = self.board.add(job, badge)
        self.rows[job.id] = row
        self.manager.submit(job)

    def _retry_download(self, row):
        old = row.job
        self.board.remove(row)
        self._add_job(engine.Job(url=old.url, mode=old.mode, quality=old.quality,
                                 playlist=old.playlist, out_dir=old.out_dir))

    def _choose_dir(self):
        d = filedialog.askdirectory(initialdir=self.settings["download_dir"], title="Choose where downloads go")
        if d:
            self._apply_download_dir(d)

    def _apply_download_dir(self, d):
        self._set("download_dir", os.path.normpath(d))
        self.dir_lbl.configure(text=_short_path(self.settings["download_dir"]))
        self.set_dir_lbl.configure(text=_short_path(self.settings["download_dir"], 48))

    def _open_download_dir(self):
        os.makedirs(self.settings["download_dir"], exist_ok=True)
        os.startfile(self.settings["download_dir"])

    # ------------------------------------------------------------------ convert view
    def _build_convert(self, v):
        p = Pass(v, self.f)
        p.pack(fill="x")
        files = p.segment("Files", weight=1)
        row = ctk.CTkFrame(files, fg_color="transparent", corner_radius=0)
        row.pack(fill="x", pady=(2, 0))
        choose = ctk.CTkButton(row, text="Choose files", command=self._choose_convert_files, width=120, height=34,
                               corner_radius=0, border_width=2, border_color=INK, fg_color=PASS,
                               hover_color=HOVER_PAPER, text_color=INK, font=self.f.medium)
        _focusable(choose, choose.invoke, FOCUS)
        choose.pack(side="left")
        self.conv_count = ctk.CTkLabel(row, text="No files yet", font=self.f.body, text_color=STEEL)
        self.conv_count.pack(side="left", padx=12)
        to = p.segment("Convert to")
        self.conv_fmt = option_menu(to, list(converter.FORMATS), self.f, width=180,
                                    command=lambda val: self.conv_bitrate.set_enabled(val.startswith(("MP3", "M4A"))))
        self.conv_fmt.pack(anchor="w", pady=(2, 0))
        br = p.segment("Bitrate")
        self.conv_bitrate = option_menu(br, AUDIO_QUALITIES, self.f, width=120)
        self.conv_bitrate.pack(anchor="w", pady=(2, 0))
        where = p.segment("Save")
        self.conv_same_dir = ctk.BooleanVar(value=True)
        checkbox(where, "Next to original", self.conv_same_dir, self.f).pack(anchor="w", pady=(8, 0))
        p.action("Convert", self._start_convert)

        ctk.CTkFrame(v, fg_color="transparent", height=18).pack(fill="x")
        self.conv_board = Board(v, self.f, "Conversions", "No conversions yet",
                                "Choose files above, pick a format, and press Convert. "
                                "Files are converted one at a time.",
                                on_cancel=lambda r: r.job.cancel_event.set(),
                                on_retry=self._retry_convert)
        self.conv_board.pack(fill="both", expand=True)

    def _choose_convert_files(self):
        files = filedialog.askopenfilenames(
            title="Choose files to convert",
            filetypes=[("Media files", "*.mp4 *.mkv *.webm *.mov *.avi *.flv *.wmv *.m4a *.mp3 *.wav "
                                       "*.aac *.ogg *.opus *.flac *.ts *.3gp"), ("All files", "*.*")])
        if files:
            self._convert_files = list(files)
            n = len(files)
            self.conv_count.configure(text=f"{n} file{'s' if n != 1 else ''} chosen", text_color=INK)

    def _start_convert(self):
        if not self._convert_files:
            self._choose_convert_files()
            if not self._convert_files:
                return
        out_dir = None if self.conv_same_dir.get() else self.settings["download_dir"]
        for path in self._convert_files:
            self._add_convert(ConvertJob(url=path, fmt=self.conv_fmt.get(),
                                         bitrate=self.conv_bitrate.get().split()[0],
                                         out_dir=out_dir, title=os.path.basename(path)))
        self._convert_files = []
        self.conv_count.configure(text="No files yet", text_color=STEEL)

    def _retry_convert(self, row):
        j = row.job
        self.conv_board.remove(row)
        self._add_convert(ConvertJob(url=j.url, fmt=j.fmt, bitrate=j.bitrate, out_dir=j.out_dir, title=j.title))

    def _add_convert(self, job):
        ext = converter.FORMATS[job.fmt][0].upper()
        badge = f"{ext} {job.bitrate} kbps" if ext in ("MP3", "M4A") else ext
        row = self.conv_board.add(job, badge)

        def refresh():
            if row.winfo_exists():
                row.refresh()
                self.conv_board.resort()

        def work():
            with self._convert_lock:
                if job.cancel_event.is_set():
                    job.status, job.detail = "cancelled", "Cancelled"
                    self._call(refresh)
                    return
                job.status, job.detail = "running", "Converting"
                self._call(refresh)

                def progress(pct):
                    job.percent = pct
                    self._call(refresh)
                try:
                    if job.out_dir:
                        os.makedirs(job.out_dir, exist_ok=True)
                    job.filepath = converter.convert(job.url, job.fmt, job.bitrate, job.out_dir,
                                                     progress, job.cancel_event)
                    job.out_dir = os.path.dirname(job.filepath)
                    job.status = "done"
                    job.size_text = engine.fmt_bytes(os.path.getsize(job.filepath))
                    job.detail = os.path.basename(job.filepath)
                except InterruptedError:
                    job.status, job.detail = "cancelled", "Cancelled"
                except Exception as e:
                    job.status, job.detail = "error", str(e)[:200]
                self._call(refresh)

        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------ settings view
    def _build_settings(self, v):
        panel = ctk.CTkFrame(v, fg_color=PASS, border_width=2, border_color=INK, corner_radius=0)
        panel.pack(fill="x")
        panel.grid_columnconfigure(0, weight=1)
        self._srow = 0

        def row(title, hint, make):
            if self._srow:
                DashedRule(panel, vertical=False).grid(row=self._srow, column=0, columnspan=2,
                                                        sticky="ew", padx=20)
                self._srow += 1
            left = ctk.CTkFrame(panel, fg_color="transparent", corner_radius=0)
            left.grid(row=self._srow, column=0, sticky="w", padx=24, pady=16)
            ctk.CTkLabel(left, text=title, font=self.f.medium, text_color=INK, anchor="w").pack(anchor="w")
            if hint:
                ctk.CTkLabel(left, text=hint, font=self.f.small, text_color=STEEL, anchor="w",
                             justify="left", wraplength=560).pack(anchor="w")
            ctl = make(panel)
            ctl.grid(row=self._srow, column=1, sticky="e", padx=24)
            self._srow += 1

        def folder(parent):
            f = ctk.CTkFrame(parent, fg_color="transparent", corner_radius=0)
            self.set_dir_lbl = ctk.CTkLabel(f, text=_short_path(self.settings["download_dir"], 48),
                                            font=self.f.small, text_color=INK)
            self.set_dir_lbl.pack(side="left", padx=(0, 8))
            text_button(f, "Change", self._choose_dir, self.f).pack(side="left")
            return f

        def menu(values, key, cast=str, after=None):
            def make(parent):
                m = option_menu(parent, values, self.f, width=150,
                                command=lambda val: (self._set(key, cast(val)), after and after(val)))
                m.set(str(self.settings[key]))
                return m
            return make

        def switch(key):
            def make(parent):
                t = Toggle(parent, ["On", "Off"], self.f, width=56,
                           command=lambda val: self._set(key, val == "On"))
                t.set("On" if self.settings[key] else "Off")
                return t
            return make

        row("Download folder", "Where new videos and MP3s are saved.", folder)
        row("Downloads at the same time", "More is faster on a quick connection.",
            menu(["1", "2", "3", "4", "5"], "concurrent", int, lambda _: self.manager.concurrency_changed()))
        row("Prefer H.264 video", "Plays everywhere: Windows player, phones, editors. Turn off to get "
                                  "4K and other high resolutions where only newer formats exist.", switch("prefer_h264"))
        row("Add cover art to MP3s", "Uses the video thumbnail, plus title and artist tags.", switch("embed_thumbnail"))
        row("Use cookies from browser", "For videos that need you to be signed in. Firefox works best; "
                                        "close the browser first if it fails.", menu(BROWSERS, "cookies_browser"))
        row("Appearance", None, menu(["Light", "Dark", "System"], "appearance",
                                     after=lambda val: ctk.set_appearance_mode(val)))

        def updates(parent):
            f = ctk.CTkFrame(parent, fg_color="transparent", corner_radius=0)
            self.update_lbl = ctk.CTkLabel(f, text=f"You have {APP_VERSION}", font=self.f.small, text_color=STEEL)
            self.update_lbl.pack(side="left", padx=(0, 8))
            self.update_btn = text_button(f, "Check now", self._update_clicked, self.f)
            self.update_btn.pack(side="left")
            return f

        row("Updates", "VidGrab looks for a new version when it starts and asks before installing it.", updates)
        row("Check for updates on start", None, switch("check_updates"))

        self.about_lbl = ctk.CTkLabel(v, text=f"{APP_NAME} {APP_VERSION}", font=self.f.small, text_color=STEEL,
                                      anchor="w", justify="left", wraplength=900)
        self.about_lbl.pack(anchor="w", pady=(16, 0))

    def _warm_up(self):
        """Background: load the download engine, then fill in the Settings status line."""
        engine.warm_up()
        engine.clean_work_dir(self.settings["download_dir"])
        js = next((n for n in ("deno", "node", "bun") if shutil.which(n)), None)
        ff = engine.find_ffmpeg()
        about = (f"{APP_NAME} {APP_VERSION}  ·  download engine {engine.ytdlp_version()}  ·  "
                 f"{'MP3 and MP4 converter ready' if ff else 'Converter missing: MP3 and merging will fail'}  ·  "
                 f"{'YouTube support ready' if js else 'For YouTube, install Node.js from nodejs.org'}")
        self._call(lambda: self.about_lbl.configure(text=about))

    # ------------------------------------------------------------------ updates
    def _check_updates(self, quiet=False):
        """Background check; quiet=True is the start-up check, which asks once per new version."""
        if self._updating:
            return
        if not quiet:
            self.update_lbl.configure(text="Checking…", text_color=STEEL)

        def work():
            try:
                rel = updater.check()
            except Exception:
                if not quiet:
                    self._call(lambda: self.update_lbl.configure(
                        text="Couldn't reach GitHub. Check your connection.", text_color=ERROR_TEXT))
                return
            self._call(lambda: self._update_found(rel, quiet))
        threading.Thread(target=work, daemon=True).start()

    def _update_found(self, rel, quiet):
        self._update = rel
        if not rel:
            self.update_lbl.configure(text=f"{APP_VERSION} is the latest version", text_color=STEEL)
            self.update_btn.configure(text="Check now")
            return
        self.update_lbl.configure(text=f"Version {rel.version} is available", text_color=INK)
        self.update_btn.configure(text=f"Install {rel.version}")
        if quiet and self.settings.get("skipped_version") == rel.version:
            return
        notes = f"\n\nWhat's new:\n{_short(rel.notes, 600)}" if rel.notes else ""
        if messagebox.askyesno(APP_NAME, f"VidGrab {rel.version} is available (you have {APP_VERSION})."
                                         f"{notes}\n\nUpdate now? VidGrab restarts when it's done.",
                               parent=self):
            self._install_update()
        else:
            self._set("skipped_version", rel.version)

    def _update_clicked(self):
        if self._update:
            self._install_update()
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
        active = [r for r in self.rows.values() if not r.job.finished]
        if active and not messagebox.askyesno(
                APP_NAME, f"{len(active)} download{'s are' if len(active) != 1 else ' is'} still running "
                          "and will stop when VidGrab restarts. Update anyway?", parent=self):
            return
        self._updating = True
        self.show("Settings")
        self.update_btn.configure(state="disabled")

        def progress(frac):
            self._call(lambda: self.update_lbl.configure(text=f"Downloading {rel.version}… {frac:.0%}",
                                                         text_color=INK))

        def work():
            try:
                new_dir = updater.download(rel, progress)
                self._call(lambda: self._restart_into(new_dir))
            except Exception as e:
                def failed(msg=str(e)):
                    self._updating = False
                    self.update_btn.configure(state="normal")
                    self.update_lbl.configure(text=f"Update failed: {_short(msg, 60)}", text_color=ERROR_TEXT)
                self._call(failed)
        threading.Thread(target=work, daemon=True).start()

    def _restart_into(self, new_dir):
        self.update_lbl.configure(text="Restarting…", text_color=INK)
        try:
            updater.apply(new_dir)
        except Exception as e:
            self._updating = False
            self.update_btn.configure(state="normal")
            self.update_lbl.configure(text=f"Update failed: {_short(str(e), 60)}", text_color=ERROR_TEXT)
            return
        config.save(self.settings)
        self.destroy()

    # ------------------------------------------------------------------ plumbing
    def _set(self, key, value):
        self.settings[key] = value
        config.save(self.settings)

    def _call(self, fn):
        self._events.put(("call", fn))

    def _poll(self):
        seen = set()
        try:
            for _ in range(300):
                kind, payload = self._events.get_nowait()
                if kind == "job":
                    if payload.id not in seen and payload.id in self.rows:
                        seen.add(payload.id)
                        self.rows[payload.id].refresh()
                else:
                    payload()
        except queue.Empty:
            pass
        if seen:
            self.board.resort()
        try:
            focused = self.focus_get() is self.url_entry._entry
        except Exception:     # focus_get raises while a dropdown menu is open
            focused = False
        if focused != self._link_focused and not self._link_flash:
            self._link_focused = focused
            self._draw_link_line(focused)
        self.after(100, self._poll)

    def _draw_link_line(self, focused):
        """The link box's underline: draws in from the left on focus, gone on blur."""
        if self._link_anim:
            self._link_anim.cancel()
            self._link_anim = None
        self.link_line.configure(bg=_mode_pick(PASS))
        self.link_fill.configure(bg=_mode_pick(FOCUS))
        if not focused:
            self.link_fill.place_forget()
        elif _animations_on():
            self._link_anim = Animator(self, 240, lambda p: self.link_fill.place(
                x=0, y=0, relheight=1, relwidth=max(0.001, p)))
        else:
            self.link_fill.place(x=0, y=0, relheight=1, relwidth=1)

    def _on_close(self):
        active = [r for r in self.rows.values() if not r.job.finished]
        if active and not messagebox.askyesno(
                APP_NAME, f"{len(active)} download{'s are' if len(active) != 1 else ' is'} still running. "
                          "Quit anyway?\n\nUnfinished downloads continue where they stopped "
                          "if you download the same link again."):
            return
        config.save(self.settings)
        self.destroy()


def run():
    App().mainloop()
