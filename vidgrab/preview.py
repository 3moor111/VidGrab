"""The in-window video player: video, poster with spinner, and a dark control bar.

It is a child of the main window placed *over* a slot in the preview card (place in_=slot),
so it follows the card as it grows. For fullscreen the same panel becomes a borderless
window of its own over the monitor, without being rebuilt (mpv keeps drawing into the same
window handle) and without touching the main window.
"""
from __future__ import annotations

import logging
import math
import os
import sys
import time
import tkinter as tk

import customtkinter as ctk
from customtkinter.windows.widgets.core_widget_classes import DropdownMenu

from . import config, motion, player, subtitles
from .i18n import has_rtl, tr, wrap_visual
from .theme import (BOARD_MUTED, BOARD_TEXT, CHROME, CHROME_HOVER, CHROME_TRACK, ON_YELLOW, STAGE,
                    YELLOW, YELLOW_HOVER, Animator, ctk_icon, scale)

SPEEDS = [("0.25×", 0.25), ("0.5×", 0.5), ("0.75×", 0.75), ("1×", 1.0), ("1.25×", 1.25),
          ("1.5×", 1.5), ("1.75×", 1.75), ("2×", 2.0)]
# How the picture fills the panel: mpv's video-aspect-override. "-1" keeps the file's own
# shape and letterboxes it; the other two stretch it to a shape. They live in the gear menu:
# a chip that read "Fit" on the bar told nobody what it was for.
FITS = [("Original shape", "-1"), ("Stretch to 16:9", "16:9"), ("Stretch to 4:3", "4:3")]
SKIP_S = 10         # the back / forward buttons (the arrow keys keep their 5 s)
MARK = "\u2713  "   # ahead of the current choice in the gear menu
log = logging.getLogger(__name__)
STALL_S = 4.0       # playing but the clock has not moved this long: say so
BAR_H = 84


class _WinFullscreen:
    """Fullscreen done with Windows itself. Tk's own -fullscreen sizes the window from its
    DPI-scaled idea of the screen (1536×864 on a 1920×1080 screen at 125%), so the player
    covered only the top-left 80% with the desktop showing round it. Here the frame comes
    off and the window takes the monitor's real pixel bounds; leaving puts both back."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

        class WINDOWPLACEMENT(ctypes.Structure):
            _fields_ = [("length", wintypes.UINT), ("flags", wintypes.UINT), ("showCmd", wintypes.UINT),
                        ("ptMinPosition", wintypes.POINT), ("ptMaxPosition", wintypes.POINT),
                        ("rcNormalPosition", wintypes.RECT)]
        u = ctypes.windll.user32
        u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        u.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
        u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
        u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        u.MonitorFromWindow.restype = wintypes.HMONITOR
        u.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        self.ctypes, self.u = ctypes, u
        self.MI, self.WP = MONITORINFO, WINDOWPLACEMENT
        self.saved = None

    def enter(self, app):
        c, u = self.ctypes, self.u
        hwnd = u.GetParent(app.winfo_id())
        mi = self.MI()
        mi.cbSize = c.sizeof(mi)
        if not u.GetMonitorInfoW(u.MonitorFromWindow(hwnd, 2), c.byref(mi)):   # MONITOR_DEFAULTTONEAREST
            raise OSError("GetMonitorInfo failed")
        wp = self.WP()
        wp.length = c.sizeof(wp)
        u.GetWindowPlacement(hwnd, c.byref(wp))
        style = u.GetWindowLongPtrW(hwnd, -16)                                 # GWL_STYLE
        self.saved = (hwnd, style, wp)
        u.SetWindowLongPtrW(hwnd, -16, style & ~(0x00C00000 | 0x00040000))      # no caption, no sizing frame
        m = mi.rcMonitor
        # SWP_FRAMECHANGED | SWP_NOOWNERZORDER | SWP_SHOWWINDOW
        u.SetWindowPos(hwnd, 0, m.left, m.top, m.right - m.left, m.bottom - m.top, 0x0020 | 0x0200 | 0x0040)

    def leave(self, app):
        if self.saved is None:
            return
        c, u = self.ctypes, self.u
        hwnd, style, wp = self.saved
        self.saved = None
        u.SetWindowLongPtrW(hwnd, -16, style)
        u.SetWindowPlacement(hwnd, c.byref(wp))      # back where it was (maximised included)
        # SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_FRAMECHANGED | SWP_NOOWNERZORDER
        u.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0020 | 0x0200)


def _monitor_rect(app):
    """(x, y, width, height) of the monitor the window is on, in real pixels (what Tk's
    window geometry takes; winfo_screenwidth reports DPI-scaled ones)."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class MONITORINFO(ctypes.Structure):
                _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                            ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]
            u = ctypes.windll.user32
            u.MonitorFromWindow.restype = wintypes.HMONITOR
            u.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
            mi = MONITORINFO()
            mi.cbSize = ctypes.sizeof(mi)
            if u.GetMonitorInfoW(u.MonitorFromWindow(u.GetParent(app.winfo_id()), 2), ctypes.byref(mi)):
                r = mi.rcMonitor
                return r.left, r.top, r.right - r.left, r.bottom - r.top
        except Exception:
            pass
    return 0, 0, app.winfo_screenwidth(), app.winfo_screenheight()


def _fmt(t):
    if t is None:
        return "0:00"
    t = max(0, int(t))
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"


class SeekBar(tk.Canvas):
    """Track with buffered and played parts; the knob swells under the pointer."""

    def __init__(self, master, on_seek, on_scrub):
        sc = scale(master)
        super().__init__(master, bg=CHROME, highlightthickness=0, bd=0, height=round(28 * sc), cursor="hand2")
        self.sc, self.on_seek, self.on_scrub = sc, on_seek, on_scrub
        self.frac, self.buffered = 0.0, 0.0
        self.drag = False
        self.hover = 0.0          # 0..1, animated
        self._hover_anim = None
        self.pad = round(8 * sc)
        self.track = self.create_line(0, 0, 0, 0, fill=CHROME_TRACK, capstyle="round")
        self.buf = self.create_line(0, 0, 0, 0, fill="#5A6068", capstyle="round")
        self.played = self.create_line(0, 0, 0, 0, fill=YELLOW, capstyle="round")
        self.knob = self.create_oval(0, 0, 0, 0, fill=YELLOW, outline="")
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Enter>", lambda e: self._hover_to(1))
        self.bind("<Leave>", lambda e: None if self.drag else self._hover_to(0))
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._move)
        self.bind("<ButtonRelease-1>", self._release)

    def _hover_to(self, target):
        if self._hover_anim:
            self._hover_anim.cancel()
        start = self.hover

        def step(p):
            self.hover = start + (target - start) * p
            self._draw()
        self._hover_anim = Animator(self, "quick", step)

    def _x_to_frac(self, x):
        w = self.winfo_width() - 2 * self.pad
        return min(1.0, max(0.0, (x - self.pad) / max(1, w)))

    def _press(self, e):
        self.drag = True
        self.frac = self._x_to_frac(e.x)
        self.on_scrub(self.frac)
        self._draw()

    def _move(self, e):
        if self.drag:
            self.frac = self._x_to_frac(e.x)
            self.on_scrub(self.frac)
            self._draw()

    def _release(self, e):
        if self.drag:
            self.drag = False
            self.frac = self._x_to_frac(e.x)
            self.on_seek(self.frac)
            if not (0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height()):
                self._hover_to(0)

    def set(self, frac, buffered):
        if self.drag:
            return
        if abs(frac - self.frac) > 1e-4 or abs(buffered - self.buffered) > 1e-3:
            self.frac, self.buffered = frac, buffered
            self._draw()

    def _draw(self):
        w, h = self.winfo_width(), self.winfo_height()
        sc, cy = self.sc, h / 2
        lw = round((4 + 2 * self.hover) * sc)
        x0, x1 = self.pad, max(self.pad + 1, w - self.pad)
        xp = x0 + (x1 - x0) * self.frac
        xb = x0 + (x1 - x0) * max(self.frac, self.buffered)
        for item, a, b in ((self.track, x0, x1), (self.buf, x0, xb), (self.played, x0, xp)):
            self.coords(item, a, cy, max(a + 0.1, b), cy)
            self.itemconfigure(item, width=lw)
        r = (5 + 2.5 * self.hover) * sc
        self.coords(self.knob, xp - r, cy - r, xp + r, cy + r)


def poster_parts(img):
    """(dimmed poster, small copy of it) for PlayerPanel. Pure PIL, safe on any thread: about
    10 ms for a 1280×720 thumbnail, which the link check now spends on its own thread instead
    of the window's (it landed while the preview card was opening)."""
    from PIL import ImageEnhance
    dim = ImageEnhance.Brightness(img).enhance(0.45)
    small = dim.copy()
    small.thumbnail((480, 270))
    return dim, small


def _panel_for(widget):
    """Walk up the master chain to the enclosing PlayerPanel, if any."""
    w = widget
    while w is not None:
        if isinstance(w, PlayerPanel):
            return w
        w = getattr(w, "master", None)
    return None


class Chip(ctk.CTkButton):
    """Small dark dropdown on the control bar. With icon= it shows that icon instead of a
    chevron (what the chip is for), and with text=False only the icon (the gear)."""

    def __init__(self, master, fonts, values, command, icon=None, text=True):
        super().__init__(master, text="", width=10 if text else 36, height=round(30) if text else 36,
                         corner_radius=8, fg_color=CHROME if text else "transparent",
                         hover_color=CHROME_HOVER, text_color=BOARD_TEXT, font=fonts.medium,
                         image=ctk_icon(icon or "chevron-down", 16 if icon else 14,
                                        BOARD_TEXT if icon else BOARD_MUTED),
                         compound="left" if icon else "right", command=self._open)
        self.cmd = command
        self.has_text = text
        self.menu = DropdownMenu(self, values=values, command=self._pick, fg_color="#1E2227",
                                 hover_color=CHROME_HOVER, text_color=BOARD_TEXT, font=fonts.body)

    def set_values(self, values):
        self.menu.configure(values=values)

    def _open(self):
        _Tip.hide_all()
        self.menu.open(self.winfo_rootx(), self.winfo_rooty() + self.winfo_height() + 2)
        panel = _panel_for(self)
        if panel is not None:
            panel._chip_menu_open = True

    def _pick(self, value):
        if self.has_text:
            self.show(value)
        self.cmd(value)
        panel = _panel_for(self)
        if panel is not None:
            panel._chip_menu_open = False
            if panel.fullscreen:
                panel._motion()      # menu closed without moving the mouse: re-arm the hide timer

    def show(self, value):
        if self.has_text:
            self.configure(text=(" " + value + " ") if self.cget("compound") == "left" else value + " ")


class _Tip:
    """A short label that appears above a control while the pointer rests on it: what the
    button does and its key. Only one shows at a time; any click hides it."""

    _live = []
    DELAY_MS = 450

    def __init__(self, widget, text, fonts):
        self.w, self.text, self.f = widget, text, fonts
        self.win = None
        self.job = None
        widget.bind("<Enter>", self._enter, add="+")
        widget.bind("<Leave>", self._leave, add="+")
        widget.bind("<ButtonPress>", lambda _e: self.hide(), add="+")
        _Tip._live.append(self)

    @classmethod
    def hide_all(cls):
        for tip in list(cls._live):
            tip.hide()

    def set(self, text):
        self.text = text
        if self.win is not None:
            self.hide()

    def _enter(self, _e=None):
        if self.job is None and self.win is None:
            self.job = self.w.after(self.DELAY_MS, self._show)

    def _inside(self):
        # CTkButton is a canvas plus a label: going from one to the other is a Leave and an
        # Enter on the same button, which must not make the tip blink
        try:
            x, y = self.w.winfo_pointerxy()
            x0, y0 = self.w.winfo_rootx(), self.w.winfo_rooty()
            return x0 <= x < x0 + self.w.winfo_width() and y0 <= y < y0 + self.w.winfo_height()
        except tk.TclError:
            return False

    def _leave(self, _e=None):
        if not self._inside():
            self.hide()

    def _show(self):
        self.job = None
        try:
            if not self.w.winfo_viewable() or not self._inside():
                return
        except tk.TclError:
            return
        _Tip.hide_all()
        win = tk.Toplevel(self.w)
        win.withdraw()
        win.overrideredirect(True)
        try:
            win.attributes("-topmost", True)
        except tk.TclError:
            pass
        lbl = tk.Label(win, text=self.text, bg="#1E2227", fg=BOARD_TEXT, bd=0, padx=8, pady=4,
                       font=(self.f.small.cget("family"),
                             -round(abs(int(self.f.small.cget("size"))) * scale(self.w))),
                       highlightthickness=1, highlightbackground=CHROME_HOVER)
        lbl.pack()
        win.update_idletasks()
        tw, th = win.winfo_reqwidth(), win.winfo_reqheight()
        x = self.w.winfo_rootx() + self.w.winfo_width() // 2 - tw // 2
        y = self.w.winfo_rooty() - th - 6
        sw = self.w.winfo_screenwidth()
        x = max(4, min(x, sw - tw - 4))
        if y < 4:
            y = self.w.winfo_rooty() + self.w.winfo_height() + 6
        win.geometry(f"+{x}+{y}")
        win.deiconify()
        self.win = win

    def hide(self):
        if self.job is not None:
            try:
                self.w.after_cancel(self.job)
            except tk.TclError:
                pass
            self.job = None
        if self.win is not None:
            try:
                self.win.destroy()
            except tk.TclError:
                pass
            self.win = None


def _icon_button(master, name, command, px=20, size=36):
    return ctk.CTkButton(master, text="", image=ctk_icon(name, px, BOARD_TEXT), width=size, height=size,
                         corner_radius=8, fg_color="transparent", hover_color=CHROME_HOVER,
                         command=command)


class PlayerPanel(tk.Frame):
    def __init__(self, app, fonts, on_close_fullscreen=None):
        super().__init__(app, bg=STAGE, bd=0, highlightthickness=0)
        self.app, self.f = app, fonts
        # on_close_fullscreen was previously accepted and never used; it is now
        # wired up: exit_fullscreen() calls it after the window is restored, so
        # the app can re-fit the stage to its (restored) size.
        self.on_close_fullscreen = on_close_fullscreen
        self.sc = scale(app)
        self.srcs: list[dict] = []
        self.idx = 0
        self.player: player.Player | None = None
        self.state = "idle"          # idle, loading, playing, error
        self.docked_in = None
        self.fullscreen = False
        self._fs_mode = None         # "window" (a window of its own) or "cover" (fallback) while fullscreen
        self._winfs = None           # _WinFullscreen, made on first use (fallback only)
        self._pointer_job = None     # fullscreen pointer watch (see _watch_pointer)
        self._fs_pointer = None
        self._cursor_hidden = False
        self._tick_job = None
        self._spin_job = None
        self._poster_src = None
        self._poster_tk = None
        self._hide_job = None
        self._scrub = None
        self._last_motion = 0
        self._click_job = None       # pending single-click play/pause (cancelled by double-click)
        self._fs_resize_job = None   # debounced resize-while-fullscreen redraw
        self._chip_menu_open = False # a speed/quality Chip menu is open (see Chip._open/_pick)

        self.video = tk.Frame(self, bg=STAGE, bd=0, highlightthickness=0)
        self.bar = tk.Frame(self, bg=CHROME, bd=0, highlightthickness=0, height=round(BAR_H * self.sc))
        self.bar.pack(side="bottom", fill="x")
        self.bar.pack_propagate(False)
        self.video.pack(fill="both", expand=True)
        # poster: thumbnail + spinner until the first frame (a sibling above the video window)
        self.poster = tk.Canvas(self, bg=STAGE, highlightthickness=0, bd=0)
        self._poster_hq_job = None
        self._poster_dim = self._poster_small = self._poster_bright = None
        self.poster.bind("<Configure>", lambda e: self._poster_resized())
        self._poster_items = {}
        self._prepared = None
        self._message = None

        # seek bar across the top of the controls, buttons in a row beneath it
        self.seek = SeekBar(self.bar, self._seek_to, self._scrub_to)
        self.seek.pack(fill="x", padx=8, pady=(4, 0))
        inner = ctk.CTkFrame(self.bar, fg_color=CHROME, corner_radius=0)
        inner.pack(fill="both", expand=True, padx=(12, 8), pady=(0, 6))
        # Left: play, back / forward 10 s, the clock, sound. Right: fullscreen, the gear
        # (picture shape), then the pickers, each shown only when there is something to pick:
        # a chip with a single choice in it was a button that did nothing.
        self.play_btn = ctk.CTkButton(inner, text="", image=ctk_icon("play", 16, ON_YELLOW), width=40,
                                      height=40, corner_radius=20, fg_color=YELLOW, hover_color=YELLOW_HOVER,
                                      command=self.toggle)
        self.play_btn.pack(side="left", padx=(0, 6))
        self.back_btn = _icon_button(inner, "rewind", lambda: self.nudge(-SKIP_S), px=18, size=34)
        self.back_btn.pack(side="left")
        self.fwd_btn = _icon_button(inner, "forward", lambda: self.nudge(SKIP_S), px=18, size=34)
        self.fwd_btn.pack(side="left", padx=(0, 8))
        self.time_lbl = ctk.CTkLabel(inner, text="0:00 / 0:00", font=fonts.small, text_color=BOARD_TEXT,
                                     width=96, anchor="w")
        self.time_lbl.pack(side="left")
        self.vol = ctk.CTkSlider(inner, from_=0, to=100, width=80, height=16, button_length=0,
                                 fg_color=CHROME_TRACK, progress_color=BOARD_TEXT, button_color=BOARD_TEXT,
                                 button_hover_color="#FFFFFF", command=self._volume)
        self.vol.set(100)
        self.vol_btn = _icon_button(inner, "volume", self._toggle_mute)
        self.vol_btn.pack(side="left", padx=(6, 0))
        self.vol.pack(side="left", padx=(2, 0))

        self.fs_btn = _icon_button(inner, "expand", self.toggle_fullscreen)
        self.gear = Chip(inner, fonts, [], self._pick_fit, icon="settings", text=False)
        self._fill_gear()
        self.quality = Chip(inner, fonts, [], self._pick_quality)          # 2+ sources
        self.speed = Chip(inner, fonts, [tr(s) for s, _ in SPEEDS], self._pick_speed, icon="speed")
        self.speed.show(tr("1×"))
        self.subs = Chip(inner, fonts, [tr("Off")], self._pick_subtitle, icon="subtitles")   # 1+ files
        self.subs.show(tr("Off"))
        self.audio = Chip(inner, fonts, [], self._pick_audio, icon="audio-track")           # 2+ tracks
        self._audio_ids = {}
        self._sub_files = {tr("Off"): None}
        self._right_shown = {"quality": False, "subs": False, "audio": False}
        self._repack_right()

        # what each control does, and its key, while the pointer rests on it
        self.tips = {
            "play": _Tip(self.play_btn, tr("Play / pause") + "  (Space)", fonts),
            "back": _Tip(self.back_btn, tr("Back 10 seconds") + "  (\u2190 5 s)", fonts),
            "fwd": _Tip(self.fwd_btn, tr("Forward 10 seconds") + "  (\u2192 5 s)", fonts),
            "mute": _Tip(self.vol_btn, tr("Mute") + "  (M)", fonts),
            "vol": _Tip(self.vol, tr("Volume") + "  (\u2191 \u2193)", fonts),
            "fs": _Tip(self.fs_btn, tr("Fullscreen") + "  (F)", fonts),
            "gear": _Tip(self.gear, tr("Picture shape"), fonts),
            "quality": _Tip(self.quality, tr("Video quality"), fonts),
            "speed": _Tip(self.speed, tr("Playback speed"), fonts),
            "subs": _Tip(self.subs, tr("Subtitles"), fonts),
            "audio": _Tip(self.audio, tr("Audio track"), fonts),
        }

        inner.bind("<Configure>", self._fit_controls, add="+")
        self._slim = False

        # Single click toggles play/pause, double click goes fullscreen. Tk
        # fires Button-1 twice before Double-Button-1, so an immediate toggle
        # would pause and then resume (a flicker) on every double-click. The
        # single click is therefore delayed 250 ms and cancelled by a double.
        for w in (self.video, self.poster):
            w.bind("<Button-1>", self._on_click)
            w.bind("<Double-Button-1>", self._on_double_click)
        # <Motion> on a parent does not fire when the pointer is over a child,
        # so the bar's children (seek bar, buttons, chips, slider) never woke
        # the auto-hide timer. Bind motion on the panel and on every bar
        # descendant instead; _motion itself is a no-op outside fullscreen.
        self.bind("<Motion>", self._motion, add="+")
        for w in (self.video, self.poster, self.bar):
            w.bind("<Motion>", self._motion, add="+")
        self._bind_motion_recursive(self.bar)
        self.bind("<Configure>", self._on_panel_configure, add="+")

    def _bind_motion_recursive(self, widget):
        """Bind <Motion> on widget and every descendant, so moving the pointer
        over any control in the bar still wakes the fullscreen auto-hide."""
        for child in widget.winfo_children():
            try:
                child.bind("<Motion>", self._motion, add="+")
            except tk.TclError:
                pass
            self._bind_motion_recursive(child)

    def _cancel_click(self):
        if self._click_job is not None:
            try:
                self.after_cancel(self._click_job)
            except tk.TclError:
                pass
            self._click_job = None

    def _on_click(self, _event=None):
        # First click of a possible double-click: wait 250 ms before toggling,
        # so a double-click does not also pause/resume. A second Button-1
        # while one is pending is the double-click's first half, not a new click.
        if self._click_job is not None:
            return
        self._click_job = self.after(250, self._fire_click)

    def _fire_click(self):
        self._click_job = None
        self.toggle()

    def _on_double_click(self, _event=None):
        self._cancel_click()
        self.toggle_fullscreen()

    def _on_panel_configure(self, _event=None):
        """Resize while fullscreen: redraw the poster at the new size (debounced,
        so a drag-resize does not pay for a LANCZOS draw on every event)."""
        if not self.fullscreen:
            return
        if self._fs_resize_job is not None:
            try:
                self.after_cancel(self._fs_resize_job)
            except tk.TclError:
                pass
        self._fs_resize_job = self.after(80, self._fs_resized)

    def _fs_resized(self):
        self._fs_resize_job = None
        if not self.fullscreen:
            return
        self._draw_poster(fast=True)
        if self._poster_hq_job:
            self.after_cancel(self._poster_hq_job)
        self._poster_hq_job = self.after(140, self._draw_poster)

    def _fit_controls(self, e):
        """Narrow player: drop the volume slider first (the mute button stays), then the back /
        forward buttons (the arrow keys still skip)."""
        slim = e.width < round(600 * self.sc)
        tiny = e.width < round(470 * self.sc)
        if slim != self._slim:
            self._slim = slim
            if slim:
                self.vol.pack_forget()
            else:
                self.vol.pack(side="left", padx=(2, 0), after=self.vol_btn)
        if tiny != getattr(self, "_tiny", False):
            self._tiny = tiny
            if tiny:
                self.back_btn.pack_forget()
                self.fwd_btn.pack_forget()
            else:
                self.back_btn.pack(side="left", after=self.play_btn)
                self.fwd_btn.pack(side="left", padx=(0, 8), after=self.back_btn)

    def _repack_right(self):
        """Right side, from the edge in: fullscreen, gear, quality, speed, subtitles, audio.
        Pickers with nothing to pick stay off the bar."""
        order = [(self.fs_btn, True, (0, 0)), (self.gear, True, (2, 2)),
                 (self.quality, self._right_shown["quality"], (4, 4)), (self.speed, True, (4, 4)),
                 (self.subs, self._right_shown["subs"], (4, 4)), (self.audio, self._right_shown["audio"], (4, 4))]
        for w, _show, _pad in order:
            if w.winfo_manager():
                w.pack_forget()
        for w, show, pad in order:
            if show:
                w.pack(side="right", padx=pad)

    def _show_right(self, name, show):
        if self._right_shown.get(name) != bool(show):
            self._right_shown[name] = bool(show)
            self._repack_right()

    def _fill_gear(self):
        """The gear's menu: the picture shapes, a check mark ahead of the one in use."""
        cur = self._setting("player_fit", "-1")
        if cur not in [v for _, v in FITS]:
            cur = "-1"
        self.gear.set_values([(MARK if v == cur else "     ") + tr(k) for k, v in FITS])

    # ------------------------------------------------------------------ placement
    def dock(self, slot, size=None, hidden=False):
        """Sit exactly over slot (a frame in the preview card) and follow it. With size=(w, h):
        wait at that fixed size underneath everything, out of sight, while the slot animates
        to it (resizing the video window every frame is what made that animation stutter)."""
        self.docked_in = slot
        if self.fullscreen:
            return
        if size:      # tied to the window, not the slot, so the slot's every move costs nothing
            self.place(in_=self.app, x=0, y=0, width=size[0], height=size[1], relwidth=0, relheight=0)
            self.lower()
        else:
            if self.winfo_manager() and self.place_info().get("in") != str(slot):
                # off and on again, not moved: Windows moves a window by copying its pixels along,
                # and parked at the corner those were the window's own top left (a ghost copy of
                # the app flashed in the player's place for a frame)
                self.place_forget()
            self.place(in_=slot, x=0, y=0, width=0, height=0, relwidth=1, relheight=1)
            if hidden:          # in place, behind everything, until dock(slot) brings it up
                self.lower()
            else:
                self.lift()

    def poster_still(self, w, h, p, top=None):
        """A still of the player for the grow/shrink animation, w×h: the thumbnail as it is at
        p=0, turning into `top` (the frame the player showed, or else the dimmed poster) by
        p=1. None when there's nothing to show."""
        from PIL import Image, ImageOps
        small = self._poster_small
        top = top if top is not None else small
        if top is None:
            return None
        if small is None:
            img = top
        else:
            if self._poster_bright is None:
                self._poster_bright = self._poster_src.convert(small.mode).resize(small.size, Image.BILINEAR)
            img = Image.blend(self._poster_bright, top, p) if p < 1 else top
        # crop to the frame's shape first: a tall poster (TikTok) scaled whole is 3x the pixels
        return ImageOps.fit(img, (max(1, w), max(1, h)), method=Image.BILINEAR)

    def capture_frame(self):
        """What the player shows right now (letterboxing included), the size of the small
        poster, for the shrink animation to start from. None when it isn't showing video."""
        if self.player is None or self.state != "playing" or self.fullscreen:
            return None
        try:
            from PIL import ImageOps
            small = self._poster_small
            img = self.player.m.screenshot_raw("window").convert(small.mode if small is not None else "RGB")
            return ImageOps.fit(img, small.size if small is not None else (480, 270))
        except Exception:
            return None

    def capture_frame_async(self, done):
        """capture_frame on the player's worker thread (it waits for mpv's core, ~80 ms that
        froze the window when Hide was pressed); done(image or None) runs on the UI thread."""
        if self.player is None or self.state != "playing" or self.fullscreen:
            done(None)
            return
        small = self._poster_small

        def work():
            try:
                from PIL import ImageOps
                img = self.player.m.screenshot_raw("window").convert(small.mode if small is not None else "RGB")
                img = ImageOps.fit(img, small.size if small is not None else (480, 270))
            except Exception:
                img = None
            self.app._call(lambda: done(img))
        self.player._later(work)

    def bar_height(self, p=1.0):
        return round(BAR_H * self.sc * p)

    def undock(self):
        self.place_forget()

    # ------------------------------------------------------------------ remembered choices
    def _setting(self, key, default=None):
        s = getattr(self.app, "settings", None)
        return s.get(key, default) if isinstance(s, dict) else default

    def _remember(self, key, value):
        """Keep a player choice in settings.json: the next launch opens the same way."""
        s = getattr(self.app, "settings", None)
        if not isinstance(s, dict) or s.get(key) == value:
            return
        s[key] = value
        config.save(s)               # logs its own failure; the choice still holds this run

    def _speed_value(self):
        v = self._setting("player_speed", 1.0)
        try:
            v = float(v)
        except (TypeError, ValueError):
            v = 1.0
        return v if any(abs(v - s) < 1e-6 for _, s in SPEEDS) else 1.0

    def _speed_label(self):
        v = self._speed_value()
        return tr(next((k for k, s in SPEEDS if abs(s - v) < 1e-6), "1×"))

    # ------------------------------------------------------------------ loading
    def prepare(self, srcs, poster=None):
        """Get ready for these sources while nothing is animating: rebuilding the quality menu
        and starting mpv take ~80 ms, which made the player's first grow stutter."""
        if not player.available():
            return
        if self.player is None:
            self.player = player.Player(self.video.winfo_id(), self._event)
        if srcs is not self._prepared:
            self._prepared = srcs
            self.quality.set_values([s["label"] for s in srcs])
        idx = player.default_source(srcs)
        self.quality.show(srcs[idx]["label"] if srcs else "—")
        self._show_right("quality", len(srcs) > 1)
        self.speed.show(self._speed_label())
        self.player.set("video-aspect-override", self._setting("player_fit", "-1"))
        if poster is not None and poster is not self._poster_src:
            self._set_poster_src(poster)

    def load(self, srcs, poster=None):
        if not player.available():
            return False
        self.prepare(srcs, poster)
        self.srcs = srcs
        self.idx = player.default_source(srcs)
        self.player.set("speed", self._speed_value())
        self._retried = set()
        self._open(self.srcs[self.idx], 0.0)
        return True

    def play_file(self, path):
        """Play a file already on this computer, in this panel and with these controls.

        The library's Play button comes here instead of handing the path to Windows: the
        user keeps VidGrab's seek bar, speed, subtitles and fullscreen, and closing the
        panel does not leave another player running behind the window."""
        if not player.available():
            return False
        src = player.local_src(path)
        self.prepare([src])
        self.srcs, self.idx = [src], 0
        self.quality.show(src["label"])
        self._refresh_subs(path)
        self._retried = set()
        # the picker starts at Off: mpv must not load a sidecar on its own behind it
        self.player.set("sub-auto", "no")
        self._open(src, 0.0)
        # A file from the library has no preview card to grow out of: give the panel a home to
        # come back to and open it over the window. Esc or F brings it back down, and the app
        # puts the library back on screen (see App._player_fs_exited).
        stage = getattr(self.app, "stage", None)
        if stage is not None:
            try:
                self.dock(stage)
            except Exception:
                pass
        # the card is closed, so the usual "is the preview open" checks would refuse and
        # leave the video playing unseen in a hidden slot
        self.enter_fullscreen(force=True)
        return True

    def _refresh_subs(self, path=None):
        """Fill the subtitle picker from the files sitting next to this video."""
        files = subtitles.sidecars(path) if path else []
        self._sub_files = {tr("Off"): None}
        values = [tr("Off")]
        for p in files:
            name = subtitles.label(p)
            if name in self._sub_files:
                name = "%s (%s)" % (name, os.path.basename(p))
            self._sub_files[name] = p
            values.append(name)
        self.subs.set_values(values)
        self.subs.show(tr("Off"))
        self._show_right("subs", len(values) > 1)

    def _retry_through_relay(self):
        """A stream that failed to open gets one more try through the local relay before the
        preview gives up. Some file hosts (fngml.com's, behind Cloudflare) now and then refuse
        mpv's own connection but serve the relay, which connects like Chrome; a dropped
        connection also gets its second chance this way."""
        src = getattr(self, "_current", None)
        retried = getattr(self, "_retried", None)
        if src is None or retried is None or id(src) in retried or self.state != "loading":
            return False
        retried.add(id(src))
        src["relay"] = True
        self.player.open(src, getattr(self, "_current_start", 0.0), False)
        return True

    def _set_poster_src(self, img, parts=None):
        """Dim the poster once; keep a small copy to scale from while the player is resizing.
        parts: poster_parts(img), made ahead on a worker thread (see there)."""
        self._poster_src, self._poster_dim, self._poster_small = img, None, None
        self._poster_bright = None
        if img is not None:
            self._poster_dim, self._poster_small = parts if parts is not None else poster_parts(img)

    def _poster_resized(self):
        """Mid-animation: a quick draw from the small copy now, the sharp one once it settles."""
        self._draw_poster(fast=True)
        if self._poster_hq_job:
            self.after_cancel(self._poster_hq_job)
        self._poster_hq_job = self.after(140, self._draw_poster)

    def set_poster(self, img, parts=None):
        self._set_poster_src(img, parts)
        if self.state in ("loading", "error"):
            self._draw_poster()

    def _open(self, src, start, paused=False):
        self.state = "loading"
        self._current, self._current_start = src, start
        self._show_poster()
        self.player.open(src, start, paused)
        if not self._tick_job:
            self._tick()

    def _event(self, name):
        # mpv's thread: hand over to the window's thread
        self.app._call(lambda: self._on_event(name))

    def _on_event(self, name):
        if name == "playing":
            if self.state == "loading":
                self.state = "playing"
                self._hide_poster()
                self._refresh_audio()
        elif name == "error":
            if self.state not in ("loading", "playing"):
                # mpv reports a failure of the stream that stop() just closed (Hide, a new
                # link): it isn't this panel's news any more, and it used to put "won't stream
                # here" over the next video's poster
                return
            if self._retry_through_relay():
                return
            self.state = "error"
            self._show_poster(tr("This video won't stream here. You can still download it."))
        elif name == "ended":
            self._sync()

    # ------------------------------------------------------------------ poster
    def _show_poster(self, message=None):
        self._message = message
        self.poster.place(in_=self.video, x=0, y=0, relwidth=1, relheight=1)
        tk.Misc.lift(self.poster)
        # quick draw now (this runs as the player starts to grow), the sharp one a bit later
        self._draw_poster(fast=True)
        if self._poster_hq_job:
            self.after_cancel(self._poster_hq_job)
        self._poster_hq_job = self.after(600, self._draw_poster)
        if message is None and not self._spin_job:
            self._spin()

    def _hide_poster(self):
        if self._spin_job:
            self.after_cancel(self._spin_job)
            self._spin_job = None
        self.poster.place_forget()

    def _draw_poster(self, fast=False):
        self._poster_hq_job = None if not fast else self._poster_hq_job
        c = self.poster
        w, h = c.winfo_width(), c.winfo_height()
        if w < 4 or h < 4:
            return
        c.delete("all")
        self._poster_items = {}
        if self._poster_dim is not None:
            from PIL import Image, ImageOps, ImageTk
            if fast:
                img = ImageOps.fit(self._poster_small, (w, h), method=Image.BILINEAR)
            else:
                img = ImageOps.fit(self._poster_dim, (w, h), method=Image.LANCZOS)
            self._poster_tk = ImageTk.PhotoImage(img)
            c.create_image(0, 0, image=self._poster_tk, anchor="nw")
        sc = self.sc
        if getattr(self, "_message", None):
            text = self._message
            if has_rtl(text):          # Tk would wrap Arabic lines in the wrong order: wrap it here
                text = wrap_visual(text, self.f.body, w * 0.8 / sc)
            c.create_text(w / 2, h / 2, text=text, fill=BOARD_TEXT, width=w * 0.8,
                          font=self.f.body, justify="center")
        else:
            r = 18 * sc
            self._poster_items["track"] = c.create_oval(w / 2 - r, h / 2 - r, w / 2 + r, h / 2 + r,
                                                        outline="#3A3F46", width=round(3 * sc))
            self._poster_items["arc"] = c.create_arc(w / 2 - r, h / 2 - r, w / 2 + r, h / 2 + r, start=90,
                                                     extent=-100, style="arc", outline=YELLOW, width=round(3 * sc))

    def _spin(self):
        arc = self._poster_items.get("arc")
        if arc:
            t = time.perf_counter()
            start = (90 - t * 300) % 360
            extent = -(70 + 60 * (1 + math.sin(t * 4)) / 2)
            self.poster.itemconfigure(arc, start=start, extent=extent)
        self._spin_job = self.after(16, self._spin)

    # ------------------------------------------------------------------ controls
    def toggle(self):
        if not self.player or self.state == "error":
            return
        if self.player.get("eof_reached", False):
            self.player.seek(0)
            self.player.set("pause", False)
        else:
            self.player.set("pause", not self.player.get("pause", False))
        self._sync()

    def pause(self):
        if self.player:
            self.player.set("pause", True)
            self._sync()

    def stop(self):
        # Exit fullscreen first, while the player still exists: exit restores
        # the window geometry and re-docks the panel, and must not be skipped
        # just because the state below is about to become idle.
        if self.fullscreen:
            self.exit_fullscreen()
        self._hide_poster()
        if self._tick_job:
            self.after_cancel(self._tick_job)
            self._tick_job = None
        if self.player:
            self.player.stop()
        self.state = "idle"

    def nudge(self, seconds):
        if self.player and self.player.get("duration"):
            self.player.seek(seconds, "relative")

    def _seek_to(self, frac):
        self._scrub = None
        dur = self.player.get("duration") if self.player else None
        if dur:
            self.player.seek(frac * dur)

    def _scrub_to(self, frac):
        dur = self.player.get("duration") if self.player else None
        if dur:
            self._scrub = frac * dur
            self.time_lbl.configure(text=f"{_fmt(self._scrub)} / {_fmt(dur)}")

    def _pick_speed(self, label):
        value = {tr(k): v for k, v in SPEEDS}.get(label)
        if value is None:
            return
        self._remember("player_speed", value)
        if self.player:
            self.player.set("speed", value)

    def _refresh_audio(self):
        """Fill the audio-track picker from mpv's track-list; hidden unless there is a choice."""
        try:
            tracks = [t for t in (self.player.get("track_list", []) or []) if t.get("type") == "audio"]
        except Exception:
            tracks = []
        self._audio_ids = {}
        if len(tracks) < 2:
            self._show_right("audio", False)
            return
        for n, t in enumerate(tracks, 1):
            name = " ".join(x for x in (t.get("title"), (t.get("lang") or "").upper()) if x) or "%s %d" % (tr("Audio"), n)
            while name in self._audio_ids:
                name += " "
            self._audio_ids[name] = t.get("id")
        self.audio.set_values(list(self._audio_ids))
        cur = next((k for k, v in self._audio_ids.items() if v == self.player.get("aid")), next(iter(self._audio_ids)))
        self.audio.show(cur)
        self._show_right("audio", True)

    def _pick_audio(self, label):
        i = self._audio_ids.get(label)
        if i is not None and self.player:
            self.player.set("aid", i)

    def _pick_fit(self, label):
        value = {tr(k): v for k, v in FITS}.get(label.replace(MARK, "").strip(), "-1")
        self._remember("player_fit", value)
        self._fill_gear()
        if self.player:
            self.player.set("video-aspect-override", value)

    def _pick_subtitle(self, label):
        if not self.player:
            return
        path = (getattr(self, "_sub_files", None) or {}).get(label)
        if path is None:
            self.player.set("sub-visibility", False)
            return
        self.player.set("sub-visibility", True)
        self.player.command("sub-add", path, "select")

    def _pick_quality(self, label):
        i = next((i for i, s in enumerate(self.srcs) if s["label"] == label), None)
        if i is None or i == self.idx or not self.player:
            return
        self.idx = i
        pos = self.player.get("time_pos", 0.0)
        paused = self.player.get("pause", False)
        self._open(self.srcs[i], pos, paused)

    def _volume(self, v):
        if self.player:
            self.player.set("volume", float(v))
            if v > 0 and self.player.get("mute", False):
                self._toggle_mute()

    def nudge_volume(self, step):
        """Arrow keys: raise or lower the volume by step (0-100), moving the slider with it.
        In fullscreen the bar shows for a moment so the change is visible."""
        if not self.player:
            return
        v = max(0, min(100, round(self.vol.get()) + step))
        self.vol.set(v)
        self.player.set("volume", float(v))
        if step > 0 and self.player.get("mute", False):
            self._toggle_mute()
        self._motion()

    def _toggle_mute(self):
        if not self.player:
            return
        muted = not self.player.get("mute", False)
        self.player.set("mute", muted)
        self.vol_btn.configure(image=ctk_icon("mute" if muted else "volume", 20, BOARD_TEXT))
        self.tips["mute"].set(tr("Sound on" if muted else "Mute") + "  (M)")

    # ------------------------------------------------------------------ fullscreen
    def _can_fullscreen(self, force=False):
        """True when entering fullscreen makes sense: the preview is actually
        open (docked), a player exists, it is not idle/error, and no morph is
        running. Loading is allowed — the player exists and the poster is up.
        force: a library file, which has no open preview card to wait for."""
        app = self.app
        if self.fullscreen:
            return True
        if self.player is None or self.state in ("idle", "error"):
            return False
        if force:
            return True
        if self.docked_in is None:
            return False
        if getattr(app, "_stage_anim", None) is not None:
            return False
        if getattr(app, "_reveal_anim", None) is not None:
            return False
        if getattr(app, "_expanded", True) is not True:
            return False
        return True

    def toggle_fullscreen(self):
        if self.fullscreen:
            self.exit_fullscreen()
        else:
            self.enter_fullscreen()

    def enter_fullscreen(self, force=False):
        """The player in a window of its own, covering the monitor.

        The panel itself becomes a borderless top-level window the monitor's size (Tk's
        `wm manage`), keeping its native window, so mpv goes on drawing without a pause.
        The main window isn't touched at all. Making the main window fullscreen instead
        laid out and repainted every widget in it twice (300 ms to a second of stutter,
        and a half-drawn window for a moment on the way out), and Tk's -fullscreen sized
        it from the DPI-scaled screen: at 125% it covered only the top-left 80%.
        """
        if self.fullscreen or not self._can_fullscreen(force):
            return
        self._cancel_click()
        app = self.app
        self.fullscreen = True
        self._fs_mode = None
        try:
            x, y, w, h = _monitor_rect(app)
            self.place_forget()
            self.tk.call("wm", "manage", self._w)
            self.tk.call("wm", "overrideredirect", self._w, 1)
            self.tk.call("wm", "geometry", self._w, f"{w}x{h}+{x}+{y}")
            self._fs_mode = "window"
        except Exception:
            # no `wm manage`: the main window goes fullscreen and the player covers it
            try:
                self.tk.call("wm", "forget", self._w)
            except tk.TclError:
                pass
            self._cover_window(True)
            self._fs_mode = "cover"
            self.place(in_=app, x=0, y=0, width=0, height=0, relwidth=1, relheight=1)
        self.fs_btn.configure(image=ctk_icon("shrink", 20, BOARD_TEXT))
        self.tips["fs"].set(tr("Leave fullscreen") + "  (Esc)")
        try:
            app.update_idletasks()
            tk.Misc.lift(self)
            self.focus_force()          # keys (Esc, Space, F) come to the player's window
        except tk.TclError:
            pass
        if self.state == "playing":
            self._hide_poster()
        self._draw_poster(fast=True)
        self._show_bar()
        self._motion()
        self._fs_pointer = None
        self._watch_pointer()

    def _cover_window(self, on):
        """Fallback fullscreen: the main window itself, done with Windows where possible (Tk's
        -fullscreen gets the size wrong under display scaling)."""
        app = self.app
        if sys.platform == "win32":
            try:
                if self._winfs is None:
                    self._winfs = _WinFullscreen()
                (self._winfs.enter if on else self._winfs.leave)(app)
                return
            except Exception:
                pass
        try:
            app.attributes("-fullscreen", on)
        except tk.TclError:
            pass

    def exit_fullscreen(self):
        """Back into the card, exactly where it was.

        The flag is cleared first, so every exit path (button, F, Esc, stop(),
        close(), collapse) ends up restored even if a later step fails.
        """
        if not self.fullscreen:
            return
        self.fullscreen = False
        self._cancel_click()
        for job in ("_fs_resize_job", "_hide_job", "_pointer_job"):
            if getattr(self, job) is not None:
                try:
                    self.after_cancel(getattr(self, job))
                except tk.TclError:
                    pass
                setattr(self, job, None)
        app = self.app
        mode, self._fs_mode = self._fs_mode, None
        if not app.winfo_exists():
            # Window is already gone (WM close): nothing left to restore or
            # re-dock, and touching the widgets would raise TclError.
            return
        self._show_bar()
        self.fs_btn.configure(image=ctk_icon("expand", 20, BOARD_TEXT))
        self.tips["fs"].set(tr("Fullscreen") + "  (F)")
        if mode == "window":
            try:
                self.tk.call("wm", "forget", self._w)
            except tk.TclError:
                pass
        elif mode == "cover":
            self._cover_window(False)
        try:
            if self.docked_in is not None:
                self.place_forget()
                self.dock(self.docked_in)
            else:
                self.place_forget()
            app.update_idletasks()
            if mode == "window":
                app.focus_force()       # the main window is the active one again
        except tk.TclError:
            pass
        self._draw_poster(fast=True)
        if self.on_close_fullscreen is not None:
            try:
                self.on_close_fullscreen()
            except Exception:        # the panel is restored either way; the app's refit failed
                log.exception("re-fitting the window after fullscreen failed")

    def _any_menu_open(self):
        """True when a speed/quality Chip dropdown is open. The viewable check
        catches a menu closed by an outside click; the flag (set in Chip._open
        and cleared in Chip._pick) covers menus whose toplevel does not report
        itself as viewable."""
        for chip in (getattr(self, "speed", None), getattr(self, "quality", None), getattr(self, "gear", None),
                     getattr(self, "subs", None), getattr(self, "audio", None)):
            if chip is None:
                continue
            menu = getattr(chip, "menu", None)
            if menu is None:
                continue
            try:
                if menu.winfo_viewable():
                    return True
            except Exception:
                pass
            try:
                if menu.winfo_ismapped():
                    return True
            except Exception:
                pass
        return bool(getattr(self, "_chip_menu_open", False))

    def _pointer_over_bar(self):
        """True when the pointer is over the control bar or one of its children."""
        try:
            x, y = self.app.winfo_pointerx(), self.app.winfo_pointery()
            w = self.app.winfo_containing(x, y)
        except Exception:
            return False
        while w is not None:
            if w is self.bar:
                return True
            w = getattr(w, "master", None)
        return False

    def _watch_pointer(self):
        """Fullscreen: wake the bar when the pointer moves. Over the video the pointer is on
        mpv's window, which passes clicks through to Tk but not motion, so <Motion> never
        fires there and a hidden bar could never come back: the pointer is read instead."""
        self._pointer_job = None
        if not self.fullscreen:
            return
        try:
            p = self.winfo_pointerxy()
        except tk.TclError:
            return
        if p != self._fs_pointer:
            if self._fs_pointer is not None:
                self._motion()
            self._fs_pointer = p
        self._pointer_job = self.after(80, self._watch_pointer)

    def _set_cursor_hidden(self, hidden):
        """The pointer over the video is mpv's to draw: Tk's cursor="none" doesn't reach it."""
        if hidden == self._cursor_hidden:
            return
        self._cursor_hidden = hidden
        if self.player:
            self.player.set("cursor_autohide", "always" if hidden else "no")

    def _motion(self, _=None):
        """Fullscreen: the bar and pointer show on movement, hide after a quiet moment."""
        if not self.fullscreen:
            return
        self._show_bar()
        if self._hide_job:
            self.after_cancel(self._hide_job)
        self._hide_job = self.after(2600, self._hide_bar)

    def _show_bar(self):
        """In the card the bar sits under the video; fullscreen it floats over the video's
        bottom edge, so showing and hiding it never resizes the video (each resize made mpv
        redraw at a new size: the picture jumped every time the bar came and went)."""
        manager = self.bar.winfo_manager()
        if self.fullscreen:
            if manager == "pack":
                self.bar.pack_forget()
            if manager != "place":
                self.bar.place(in_=self, x=0, rely=1, y=0, anchor="sw", relwidth=1,
                               height=round(BAR_H * self.sc))
            tk.Misc.lift(self.bar)
        elif manager != "pack":
            if manager == "place":
                self.bar.place_forget()
            self.bar.pack(side="bottom", fill="x", before=self.video)
        for w in (self, self.video, self.poster, self.bar):
            try:
                w.configure(cursor="")
            except tk.TclError:
                pass
        self._set_cursor_hidden(False)

    def _hide_bar(self):
        self._hide_job = None
        if not self.fullscreen:
            return
        # Never strand the user: stay visible while paused, while still
        # loading/error/idle, while scrubbing, while the pointer is over the
        # bar, or while a speed/quality dropdown is open.
        if self.state != "playing":
            return
        if not self.player or self.player.get("pause", True):
            return
        if getattr(self.seek, "drag", False):
            return
        if self._pointer_over_bar():
            return
        if self._any_menu_open():
            return
        self.bar.place_forget()
        for w in (self, self.video, self.poster):
            try:
                w.configure(cursor="none")
            except tk.TclError:
                pass
        self._set_cursor_hidden(True)

    def _focus_is_textual(self):
        """True when keyboard focus is in a text field / dropdown, where F,
        Space and M are typing, not player shortcuts. Escape is exempt: it is
        checked before this, so it always exits fullscreen."""
        try:
            w = self.app.focus_get()
        except Exception:
            return False
        while w is not None:
            if isinstance(w, (tk.Entry, tk.Text)):
                return True
            try:
                cls = w.winfo_class()
            except Exception:
                cls = ""
            if cls in ("Entry", "Text", "CTkEntry", "CTkTextbox", "CTkComboBox",
                       "CTkOptionMenu", "TCombobox"):
                return True
            w = getattr(w, "master", None)
        return False

    def handle_key(self, event):
        """Keys while the player is open; returns True when used."""
        k = event.keysym
        # Escape always exits fullscreen, even from an entry, a dropdown or
        # any other widget — it is checked before the textual-focus guard.
        if k == "Escape" and self.fullscreen:
            self.exit_fullscreen()
            return True
        if self._focus_is_textual() or self._any_menu_open():
            return False
        if k == "space":
            self.toggle()
        elif k == "Left":
            self.nudge(-5)
        elif k == "Right":
            self.nudge(5)
        elif k in ("Up", "Down"):
            # only with a video open, and not when a focused control (a dropdown opens on Down)
            # wants the arrow itself
            try:
                focused_control = str(event.widget.cget("takefocus")) == "1"
            except Exception:
                focused_control = False
            if not self.player or self.state == "idle" or focused_control:
                return False
            self.nudge_volume(5 if k == "Up" else -5)
        elif k in ("f", "F"):
            # F is a toggle, but only when the preview is actually open;
            # _can_fullscreen() blocks it on idle/error/not-docked/morphing.
            if self.fullscreen or self._can_fullscreen():
                self.toggle_fullscreen()
            else:
                return False
        elif k in ("m", "M"):
            self._toggle_mute()
        else:
            return False
        return True

    # ------------------------------------------------------------------ status
    def _sync(self):
        p = self.player
        if not p:
            return
        paused = p.get("pause", False) or p.get("eof_reached", False)
        name = "play" if paused else "pause"
        if getattr(self, "_icon_now", None) != name:
            self._icon_now = name
            self.play_btn.configure(image=ctk_icon(name, 16, ON_YELLOW))
        dur = p.get("duration")
        pos = p.get("time_pos", 0.0) or 0.0
        if dur and self._scrub is None:
            cache = p.get("demuxer_cache_time", 0.0) or 0.0
            self.seek.set(min(1.0, pos / dur), min(1.0, cache / dur))
            txt = f"{_fmt(pos)} / {_fmt(dur)}"
            if p.get("paused_for_cache", False) and self.state == "playing":
                txt = "Buffering…"
            elif self.state == "playing" and self._is_stalled(pos, paused):
                txt = "Stalled…"
            if self.time_lbl.cget("text") != txt:
                self.time_lbl.configure(text=txt)

    def _is_stalled(self, pos, paused):
        """Playing, not paused for cache, and the clock has not moved for STALL_S seconds.

        mpv keeps reporting the same time_pos while a link is dead but the demuxer has not
        given up yet; without this the panel sits on a still frame with no sign that
        anything is wrong."""
        now = time.monotonic()
        seen = getattr(self, "_pos_seen", None)
        if paused or pos is None or pos != seen:
            self._pos_seen, self._pos_at = pos, now
            return False
        at = getattr(self, "_pos_at", None)
        return bool(at) and (now - at) >= STALL_S

    def _tick(self):
        self._sync()
        if self.state != "idle":
            # the seek bar moves a few pixels a second: at 120 ms it visibly steps. 50 ms while
            # playing, the relaxed rate when nothing is moving.
            busy = self.state == "playing" and self.player is not None and not self.player.get("pause", False)
            self._tick_job = self.after(50 if busy else 120, self._tick)
        else:
            self._tick_job = None

    def close(self):
        self.stop()
        if self.player:
            self.player.close()
            self.player = None
