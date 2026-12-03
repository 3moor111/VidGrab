"""The in-window video player: video, poster with spinner, and a dark control bar.

It is a child of the main window placed *over* a slot in the preview card (place in_=slot),
so it follows the card as it grows, and can cover the whole window for fullscreen without
being rebuilt (mpv keeps drawing into the same window handle).
"""
from __future__ import annotations

import math
import sys
import time
import tkinter as tk

import customtkinter as ctk
from customtkinter.windows.widgets.core_widget_classes import DropdownMenu

from . import player
from .theme import (BOARD_MUTED, BOARD_TEXT, CHROME, CHROME_HOVER, CHROME_TRACK, ON_YELLOW, STAGE,
                    YELLOW, YELLOW_HOVER, Animator, ctk_icon, scale)

SPEEDS = [("0.25×", 0.25), ("0.5×", 0.5), ("0.75×", 0.75), ("Normal", 1.0), ("1.25×", 1.25),
          ("1.5×", 1.5), ("1.75×", 1.75), ("2×", 2.0)]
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
        self._hover_anim = Animator(self, 140, step)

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


class Chip(ctk.CTkButton):
    """Small dark dropdown on the control bar (speed, quality)."""

    def __init__(self, master, fonts, values, command):
        super().__init__(master, text="", width=10, height=round(30), corner_radius=8, fg_color=CHROME,
                         hover_color=CHROME_HOVER, text_color=BOARD_TEXT, font=fonts.medium,
                         image=ctk_icon("chevron-down", 14, BOARD_MUTED), compound="right",
                         command=self._open)
        self.cmd = command
        self.menu = DropdownMenu(self, values=values, command=self._pick, fg_color="#1E2227",
                                 hover_color=CHROME_HOVER, text_color=BOARD_TEXT, font=fonts.body)

    def set_values(self, values):
        self.menu.configure(values=values)

    def _open(self):
        self.menu.open(self.winfo_rootx(), self.winfo_rooty() + self.winfo_height() + 2)

    def _pick(self, value):
        self.configure(text=value + " ")
        self.cmd(value)

    def show(self, value):
        self.configure(text=value + " ")


def _icon_button(master, name, command, px=20, size=36):
    return ctk.CTkButton(master, text="", image=ctk_icon(name, px, BOARD_TEXT), width=size, height=size,
                         corner_radius=8, fg_color="transparent", hover_color=CHROME_HOVER,
                         command=command)


class PlayerPanel(tk.Frame):
    def __init__(self, app, fonts, on_close_fullscreen=None):
        super().__init__(app, bg=STAGE, bd=0, highlightthickness=0)
        self.app, self.f = app, fonts
        self.sc = scale(app)
        self.srcs: list[dict] = []
        self.idx = 0
        self.player: player.Player | None = None
        self.state = "idle"          # idle, loading, playing, error
        self.docked_in = None
        self.fullscreen = False
        self._winfs = None
        self._tick_job = None
        self._spin_job = None
        self._poster_src = None
        self._poster_tk = None
        self._hide_job = None
        self._scrub = None
        self._last_motion = 0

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
        self.play_btn = ctk.CTkButton(inner, text="", image=ctk_icon("play", 16, ON_YELLOW), width=40,
                                      height=40, corner_radius=20, fg_color=YELLOW, hover_color=YELLOW_HOVER,
                                      command=self.toggle)
        self.play_btn.pack(side="left", padx=(0, 10))
        self.time_lbl = ctk.CTkLabel(inner, text="0:00 / 0:00", font=fonts.small, text_color=BOARD_TEXT,
                                     width=108, anchor="w")
        self.time_lbl.pack(side="left")
        self.fs_btn = _icon_button(inner, "expand", self.toggle_fullscreen)
        self.fs_btn.pack(side="right")
        self.quality = Chip(inner, fonts, [], self._pick_quality)
        self.quality.pack(side="right", padx=(4, 4))
        self.speed = Chip(inner, fonts, [s for s, _ in SPEEDS], self._pick_speed)
        self.speed.show("Normal")
        self.speed.pack(side="right", padx=4)
        self.vol = ctk.CTkSlider(inner, from_=0, to=100, width=80, height=16, button_length=0,
                                 fg_color=CHROME_TRACK, progress_color=BOARD_TEXT, button_color=BOARD_TEXT,
                                 button_hover_color="#FFFFFF", command=self._volume)
        self.vol.set(100)
        self.vol_btn = _icon_button(inner, "volume", self._toggle_mute)
        self.vol_btn.pack(side="left", padx=(6, 0))
        self.vol.pack(side="left", padx=(2, 0))

        inner.bind("<Configure>", self._fit_controls, add="+")
        self._slim = False

        for w in (self.video, self.poster):
            w.bind("<Button-1>", lambda e: self.toggle())
            w.bind("<Double-Button-1>", lambda e: self.toggle_fullscreen())
        for w in (self.video, self.poster, self.bar):
            w.bind("<Motion>", self._motion, add="+")

    def _fit_controls(self, e):
        """Narrow player: drop the volume slider (the mute button stays)."""
        slim = e.width < round(560 * self.sc)
        if slim != self._slim:
            self._slim = slim
            if slim:
                self.vol.pack_forget()
            else:
                self.vol.pack(side="left", padx=(2, 0), after=self.vol_btn)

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
        self.speed.show("Normal")
        if poster is not None and poster is not self._poster_src:
            self._set_poster_src(poster)

    def load(self, srcs, poster=None):
        if not player.available():
            return False
        self.prepare(srcs, poster)
        self.srcs = srcs
        self.idx = player.default_source(srcs)
        self.player.set("speed", 1.0)
        self._open(self.srcs[self.idx], 0.0)
        return True

    def _set_poster_src(self, img):
        """Dim the poster once; keep a small copy to scale from while the player is resizing."""
        self._poster_src, self._poster_dim, self._poster_small = img, None, None
        self._poster_bright = None
        if img is not None:
            from PIL import ImageEnhance
            self._poster_dim = ImageEnhance.Brightness(img).enhance(0.45)
            self._poster_small = self._poster_dim.copy()
            self._poster_small.thumbnail((480, 270))

    def _poster_resized(self):
        """Mid-animation: a quick draw from the small copy now, the sharp one once it settles."""
        self._draw_poster(fast=True)
        if self._poster_hq_job:
            self.after_cancel(self._poster_hq_job)
        self._poster_hq_job = self.after(140, self._draw_poster)

    def set_poster(self, img):
        self._set_poster_src(img)
        if self.state in ("loading", "error"):
            self._draw_poster()

    def _open(self, src, start, paused=False):
        self.state = "loading"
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
        elif name == "error":
            self.state = "error"
            self._show_poster("This video won't stream here. You can still download it.")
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
            c.create_text(w / 2, h / 2, text=self._message, fill=BOARD_TEXT, width=w * 0.8,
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
        self._hide_poster()
        if self._tick_job:
            self.after_cancel(self._tick_job)
            self._tick_job = None
        if self.player:
            self.player.stop()
        self.state = "idle"
        if self.fullscreen:
            self.toggle_fullscreen()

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
        if self.player:
            self.player.set("speed", dict(SPEEDS)[label])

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

    def _toggle_mute(self):
        if not self.player:
            return
        muted = not self.player.get("mute", False)
        self.player.set("mute", muted)
        self.vol_btn.configure(image=ctk_icon("mute" if muted else "volume", 20, BOARD_TEXT))

    def _set_window_fullscreen(self, on):
        app = self.app
        if sys.platform == "win32":
            try:
                if self._winfs is None:
                    self._winfs = _WinFullscreen()
                (self._winfs.enter if on else self._winfs.leave)(app)
                return
            except Exception:
                pass
        app.attributes("-fullscreen", on)

    def toggle_fullscreen(self):
        app = self.app
        self.fullscreen = not self.fullscreen
        self._set_window_fullscreen(self.fullscreen)
        if self.fullscreen:
            # width/height 0: dock() may have left a fixed size that would add to the window's
            self.place(in_=app, x=0, y=0, width=0, height=0, relwidth=1, relheight=1)
            self.lift()
            self._motion()
        else:
            if self._hide_job:
                self.after_cancel(self._hide_job)
                self._hide_job = None
            self._show_bar()
            if self.docked_in is not None:
                self.place(in_=self.docked_in, x=0, y=0, width=0, height=0, relwidth=1, relheight=1)
                self.lift()
        self.fs_btn.configure(image=ctk_icon("shrink" if self.fullscreen else "expand", 20, BOARD_TEXT))

    def _motion(self, _=None):
        """Fullscreen: the bar and pointer show on movement, hide after a quiet moment."""
        if not self.fullscreen:
            return
        self._show_bar()
        if self._hide_job:
            self.after_cancel(self._hide_job)
        self._hide_job = self.after(2600, self._hide_bar)

    def _show_bar(self):
        if not self.bar.winfo_ismapped():
            self.bar.pack(side="bottom", fill="x", before=self.video)
        self.video.configure(cursor="")
        self.poster.configure(cursor="")

    def _hide_bar(self):
        self._hide_job = None
        if self.fullscreen and self.player and not self.player.get("pause", True):
            self.bar.pack_forget()
            self.video.configure(cursor="none")
            self.poster.configure(cursor="none")

    def handle_key(self, event):
        """Keys while the player is open; returns True when used."""
        k = event.keysym
        if k == "space":
            self.toggle()
        elif k == "Left":
            self.nudge(-5)
        elif k == "Right":
            self.nudge(5)
        elif k in ("f", "F"):
            self.toggle_fullscreen()
        elif k == "Escape" and self.fullscreen:
            self.toggle_fullscreen()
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
            if self.time_lbl.cget("text") != txt:
                self.time_lbl.configure(text=txt)

    def _tick(self):
        self._sync()
        if self.state != "idle":
            self._tick_job = self.after(120, self._tick)
        else:
            self._tick_job = None

    def close(self):
        self.stop()
        if self.player:
            self.player.close()
            self.player = None
