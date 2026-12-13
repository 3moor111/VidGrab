"""Colour tokens, motion helpers and anti-aliased drawing shared by the window and the player."""
from __future__ import annotations

import ctypes
import logging
import os
import sys
import time
import tkinter as tk

import customtkinter as ctk

from . import motion

log = logging.getLogger(__name__)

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
BOARD_HOVER = ("#1E2227", "#171A1E")
LIT = ("#2E2A10", "#2A260E")
BOARD_TEXT = "#ECEDEE"
BOARD_MUTED = "#9AA0A6"
YELLOW = "#F5C400"
YELLOW_HOVER = "#FFD633"
ON_YELLOW = "#101214"
GREEN = "#4CC38A"
RED = "#FF6B5B"
# soft surfaces: hairlines and input wells instead of 2px ink edges
LINE = ("#DCDDD9", "#373B41")
LINE_STRONG = ("#C4C6C8", "#4A4F56")
FIELD = ("#F3F3F1", "#1E2125")
FIELD_HOVER = ("#EAEAE7", "#2A2E33")
# the player's own dark chrome (always dark, like the board)
STAGE = "#0B0C0E"
CHROME = "#15181C"
CHROME_HOVER = "#262A30"
CHROME_TRACK = "#3A3F46"

# corner radii (logical px)
R_CARD = 14
R_CTL = 10
R_SMALL = 7


def mode_pick(pair):
    if isinstance(pair, str):
        return pair
    return pair[1] if ctk.get_appearance_mode() == "Dark" else pair[0]


def scale(widget):
    return ctk.ScalingTracker.get_widget_scaling(widget)


def fine_timer(on: bool):
    """Windows ticks timers every 15.6 ms by default, so after(15) lands at 15 or 31 ms and
    animations judder. 1 ms resolution while VidGrab runs gives even frames."""
    if sys.platform != "win32":
        return
    try:
        (ctypes.windll.winmm.timeBeginPeriod if on else ctypes.windll.winmm.timeEndPeriod)(1)
    except Exception:
        pass


_ANIM = None
_ANIM_SWITCH = os.environ.get("VIDGRAB_ANIMATIONS", "auto").lower()   # "auto" | "on" | "off"


def set_animations(mode):
    """The user's own switch (settings.json "animations"): "off" turns every tween, fade and
    glide into a jump to the end state; "on" ignores Windows' setting; "auto" follows it."""
    global _ANIM_SWITCH
    _ANIM_SWITCH = mode if mode in ("auto", "on", "off") else "auto"


def animations_on():
    """One switch for the whole app: the user's choice first, else Windows' 'Animation
    effects' (Settings > Accessibility > Visual effects)."""
    global _ANIM
    if _ANIM_SWITCH == "off":
        return False
    if _ANIM_SWITCH == "on":
        return True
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


# --------------------------------------------------------------------------- motion
def ease_out(t):
    return 1 - (1 - t) ** 3


def ease_out_expo(t):
    return 1.0 if t >= 1 else 1 - 2 ** (-10 * t)


def ease_in_out(t):
    return 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def ease_back(t, s=1.4):
    t -= 1
    return 1 + (s + 1) * t ** 3 + s * t ** 2


def span(t, a, b):
    """0..1 progress of t through the window a..b."""
    return 0.0 if t <= a else 1.0 if t >= b else (t - a) / (b - a)


def lerp(a, b, p):
    return a + (b - a) * p


def mix(c1, c2, p):
    """Colour between two #rrggbb values (Tk has no opacity, so fades mix colours)."""
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(lerp(x, y, p)):02x}" for x, y in zip(a, b))


_PROFILE = bool(os.environ.get("VIDGRAB_PROFILE"))
# VIDGRAB_SLOWMO=5 plays every animation five times slower (for checking frames by eye)
try:
    _SLOWMO = max(1.0, float(os.environ.get("VIDGRAB_SLOWMO") or 1))
except ValueError:
    _SLOWMO = 1.0


def settle(widget):
    """Finish pending layout and repaint now: geometry first, then the exposures it caused
    (Windows reports those as paint messages), then the redraws they ask for. Without this a
    frame that moves widgets reaches the screen in pieces: doubled edges, stale black areas."""
    widget.update_idletasks()
    try:
        import _tkinter
        # IDLE_EVENTS only. Tk does its redraws as idle callbacks, which is all this needs.
        # WINDOW_EVENTS was pumping the user's queued clicks and keypresses from inside the
        # handler that was mid-animation: a button could run its action twice, and a click
        # that arrived during a settle could start a second animation over the first.
        flags = _tkinter.IDLE_EVENTS | _tkinter.DONT_WAIT
        for _ in range(200):
            if not widget.tk.dooneevent(flags):
                break
    except (AttributeError, tk.TclError):
        pass
    widget.update_idletasks()


def stepped(levels, fn):
    """Wrap an animation step so it only runs when the eased progress moves to a new one of
    `levels` positions (and always on the last frame). For steps that are costly because they
    rebuild an image or restyle many widgets: a fade has no use for 20 distinct frames in 220 ms
    when the eye can only tell about a dozen apart, and every skipped step is time given back
    to the frames that carry the movement."""
    last = [None]

    def step(p):
        k = round(p * levels)
        if p >= 1 or k != last[0]:
            last[0] = k
            fn(p)
    return step


class Animator:
    """Time-based tween on Tk's event loop: step(p) gets eased progress 0..1.
    With Windows animations off it jumps straight to the end.

    flush=True settles the layout and drawing at the first and last frames only (use it
    for animations that move or resize widgets): the opening frame lands whole and the
    closing frame is settled before done() runs, while intermediate frames are left for
    the normal event loop to paint. Settling every frame pumped up to 200 window events
    per frame and stalled the loop it was meant to keep smooth."""

    def __init__(self, widget, ms, step, ease=ease_out, done=None, flush=False, name=""):
        if isinstance(ms, str):          # a name from motion.DURATIONS
            ms = motion.duration(ms)
        self.widget, self.ms, self.step, self.ease, self.done = widget, ms * _SLOWMO, step, ease, done
        self.flush, self.name = flush, name
        self._flush_first_done = False
        self.job = None
        self.cancelled = False
        self.t0 = time.perf_counter()
        self._frames, self._worst, self._last = 0, 0.0, self.t0
        if not animations_on():
            self.ms = 1
        self._tick()

    def _tick(self):
        self.job = None
        if self.cancelled:
            return
        now = time.perf_counter()
        prev = getattr(self, "_prev_tick", None)
        ticks = getattr(self, "_ticks", 0)
        if prev is not None and ticks < 4 and now - prev > 0.05:
            # The opening frames waited on a first paint (a view drawn for the first time):
            # start the motion from there instead of jumping past most of it.
            self.t0 += now - prev - motion.FRAME_MS / 1000
        self._prev_tick, self._ticks = now, ticks + 1
        p = min(1.0, (now - self.t0) * 1000 / self.ms)
        try:
            self.step(self.ease(p))
            t1 = time.perf_counter()
            if self.flush and not self.cancelled:
                # Settle only at the animation boundaries: the first frame (so the move
                # starts from a whole, painted frame) and the last (so done() sees the
                # final layout settled). Intermediate frames are painted by the normal
                # event loop between the 16 ms ticks; geometry is likewise applied by
                # its idle callbacks, so a mid-animation cancel still reads the live
                # size (e.g. _open_stub turning a closing card around from winfo_height()).
                if p >= 1.0 or not self._flush_first_done:
                    first = not self._flush_first_done
                    settle(self.widget)
                    self._flush_first_done = True
                    if first and p < 1.0:
                        # The clock starts once the first frame is on screen. Painting a big
                        # view for the first time (the library's rows) can take a few hundred
                        # ms; counted, it used up the whole motion and the view just appeared.
                        self.t0 += time.perf_counter() - t1
            if _PROFILE:
                self._cost = getattr(self, "_cost", [])
                self._cost.append(((t1 - now) * 1000, (time.perf_counter() - t1) * 1000))
        except tk.TclError:          # widget went away mid-animation
            return
        except Exception:
            # A step that raised used to end the animation without done(): whatever done()
            # resets (an "animating" flag the next click checks) stayed set, and the button or
            # key that waits for it stopped answering until the app was restarted. Log the
            # bug, skip the remaining frames and still finish.
            log.exception("animation %r failed at p=%.2f", self.name or "?", p)
            self._finish()
            return
        if self.cancelled:           # a click handled while settling turned it round
            return
        if _PROFILE:
            self._frames += 1
            self._worst = max(self._worst, now - self._last)
            self._last = now
        # Frame pacing lives in motion.next_delay: the grid stays anchored to the animation's
        # start, and a frame that cost more than two slots waits for the next slot instead of
        # firing 1 ms later (the burst that read as a stutter even though every frame drew).
        spent = (time.perf_counter() - now) * 1000
        if p < 1:
            delay, _skip = motion.next_delay(spent, motion.FRAME_MS)
            self.job = self.widget.after(max(1, delay), self._tick)
        else:
            self.job = None
            if _PROFILE and self.ms > 1:
                total = (time.perf_counter() - self.t0) * 1000
                print(f"[anim] {self.name or '?':<14} {self.ms:>4} ms planned  {total:6.0f} ms real  "
                      f"{self._frames:3d} frames  worst gap {self._worst * 1000:5.1f} ms", flush=True)
                print("        step/settle ms:", " ".join(f"{a:.0f}/{b:.0f}" for a, b in getattr(self, "_cost", [])),
                      flush=True)
            if self.done:
                self.done()

    def _finish(self):
        self.job = None
        if self.cancelled or not self.done:
            return
        try:
            self.done()
        except tk.TclError:
            pass                     # widget went away
        except Exception:
            log.exception("animation %r: done() failed after a failed frame", self.name or "?")

    def cancel(self):
        self.cancelled = True
        if self.job:
            try:
                self.widget.after_cancel(self.job)
            except tk.TclError:
                pass
            self.job = None


class ColorFade:
    """Fades one colour property of a widget; a new target interrupts smoothly."""

    def __init__(self, widget, apply, ms=140):
        self.widget, self.apply = widget, apply
        self.ms = motion.duration(ms) if isinstance(ms, str) else ms
        self.current = None
        self.anim = None

    def to(self, color, instant=False):
        if self.anim:
            self.anim.cancel()
            self.anim = None
        start = self.current
        if instant or start is None or start == color:
            self.current = color
            self.apply(color)
            return

        def step(p):
            self.current = mix(start, color, p)
            self.apply(self.current)
        self.anim = Animator(self.widget, self.ms, step)


def snapshot(widget, box=None):
    """What `widget` (or the box (x, y, w, h) inside it) shows right now, as a PIL image in
    real pixels, or None. When VidGrab is the active window its pixels are copied straight
    off the screen (a few ms); otherwise Windows is asked for the window's own drawing
    (PrintWindow, ~50 ms), so a window lying over VidGrab doesn't end up in the picture."""
    if sys.platform != "win32":
        return None
    try:
        from ctypes import wintypes
        from PIL import Image
        user32, gdi32 = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")    # own copies: own signatures
        H = ctypes.c_void_p
        user32.GetParent.restype = user32.GetDC.restype = H
        user32.GetParent.argtypes = [H]
        user32.GetDC.argtypes = [H]
        user32.ReleaseDC.argtypes = [H, H]
        user32.ClientToScreen.argtypes = [H, ctypes.c_void_p]
        user32.GetClientRect.argtypes = [H, ctypes.c_void_p]
        user32.PrintWindow.argtypes = [H, H, ctypes.c_uint]
        gdi32.CreateCompatibleDC.restype = gdi32.CreateCompatibleBitmap.restype = H
        gdi32.SelectObject.restype = H
        gdi32.CreateCompatibleDC.argtypes = [H]
        gdi32.CreateCompatibleBitmap.argtypes = [H, ctypes.c_int, ctypes.c_int]
        gdi32.SelectObject.argtypes = [H, H]
        gdi32.DeleteObject.argtypes = [H]
        gdi32.DeleteDC.argtypes = [H]
        gdi32.GetDIBits.argtypes = [H, H, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p,
                                    ctypes.c_uint]
        top = widget.winfo_toplevel()
        hwnd = user32.GetParent(top.winfo_id())
        origin = wintypes.POINT(0, 0)
        user32.ClientToScreen(hwnd, ctypes.byref(origin))
        rect = wintypes.RECT()
        user32.GetClientRect(hwnd, ctypes.byref(rect))
        cw, ch = rect.right, rect.bottom
        x, y = widget.winfo_rootx() - origin.x, widget.winfo_rooty() - origin.y
        w, h = widget.winfo_width(), widget.winfo_height()
        if box:
            x, y, w, h = x + box[0], y + box[1], box[2], box[3]
        x, y = max(0, x), max(0, y)
        w, h = min(w, cw - x), min(h, ch - y)
        if cw <= 0 or ch <= 0 or w <= 1 or h <= 1:
            return None
        user32.GetForegroundWindow.restype = H
        quick = user32.GetForegroundWindow() == hwnd and not user32.IsIconic(H(hwnd))
        if _PROFILE:
            print(f"[snap] {'screen copy' if quick else 'PrintWindow'} {w}x{h}", flush=True)
        bw, bh = (w, h) if quick else (cw, ch)
        hdc = user32.GetDC(hwnd)
        mem = gdi32.CreateCompatibleDC(hdc)
        bmp = gdi32.CreateCompatibleBitmap(hdc, bw, bh)
        old = gdi32.SelectObject(mem, bmp)
        try:
            if quick:
                gdi32.BitBlt.argtypes = [H, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, H,
                                         ctypes.c_int, ctypes.c_int, ctypes.c_uint32]
                ok = gdi32.BitBlt(mem, 0, 0, w, h, hdc, x, y, 0x00CC0020)       # SRCCOPY
            else:
                ok = user32.PrintWindow(hwnd, mem, 3)   # PW_CLIENTONLY | PW_RENDERFULLCONTENT
            if not ok:
                return None
            cw, ch = bw, bh

            class BMI(ctypes.Structure):
                _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32),
                            ("biHeight", ctypes.c_int32), ("biPlanes", ctypes.c_uint16),
                            ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32),
                            ("biSizeImage", ctypes.c_uint32), ("biXPelsPerMeter", ctypes.c_int32),
                            ("biYPelsPerMeter", ctypes.c_int32), ("biClrUsed", ctypes.c_uint32),
                            ("biClrImportant", ctypes.c_uint32)]
            bmi = BMI(ctypes.sizeof(BMI), cw, -ch, 1, 32, 0, 0, 0, 0, 0, 0)
            buf = ctypes.create_string_buffer(cw * ch * 4)
            gdi32.SelectObject(mem, old)
            if not gdi32.GetDIBits(mem, bmp, 0, ch, buf, ctypes.byref(bmi), 0):
                return None
            old = None
            img = Image.frombuffer("RGB", (cw, ch), buf, "raw", "BGRX", 0, 1)
            return img.copy() if quick else img.crop((x, y, x + w, y + h))
        finally:
            if old is not None:
                gdi32.SelectObject(mem, old)
            gdi32.DeleteObject(bmp)
            gdi32.DeleteDC(mem)
            user32.ReleaseDC(hwnd, hdc)
    except Exception:
        return None


# --------------------------------------------------------------------------- drawing
# Tk's canvas draws without anti-aliasing, so curves are drawn with Pillow at 4x and scaled
# down. Images are cached: the same pill or icon is asked for many times.
_SS = 4
_cache: dict = {}


def _rgba(color, alpha=255):
    color = color.lstrip("#")
    return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4)) + (alpha,)


def rounded_image(w, h, r, fill, outline=None, width=0, bg=None):
    """A smooth rounded rectangle as a PIL image (transparent outside unless bg is given)."""
    from PIL import Image, ImageDraw
    key = ("rr", w, h, r, fill, outline, width, bg)
    if key in _cache:
        return _cache[key]
    W, H, R = max(1, w) * _SS, max(1, h) * _SS, r * _SS
    img = Image.new("RGBA", (W, H), _rgba(bg) if bg else (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, W - 1, H - 1), radius=R, fill=_rgba(fill) if fill else None,
                        outline=_rgba(outline) if outline else None, width=width * _SS)
    img = img.resize((max(1, w), max(1, h)), Image.LANCZOS)
    _cache[key] = img
    return img


def icon(name, px, color):
    """A drawn icon (no font glyphs) at px logical pixels; returns a PIL RGBA image at 4x."""
    from PIL import Image, ImageDraw
    key = ("icon", name, px, color)
    if key in _cache:
        return _cache[key]
    S = px * _SS * 2          # drawn at 8x, kept at 4x: CTkImage scales it for the screen's DPI
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = _rgba(color)
    lw = max(1, round(S * 0.085))

    def P(*pts):
        return [(x * S, y * S) for x, y in pts]

    def line(*pts, w=lw):
        d.line(P(*pts), fill=c, width=w, joint="curve")
        for x, y in pts:      # round caps
            d.ellipse((x * S - w / 2, y * S - w / 2, x * S + w / 2, y * S + w / 2), fill=c)

    if name == "play":
        d.polygon(P((0.30, 0.18), (0.30, 0.82), (0.84, 0.50)), fill=c)
    elif name == "pause":
        d.rounded_rectangle((0.24 * S, 0.18 * S, 0.42 * S, 0.82 * S), radius=S * 0.04, fill=c)
        d.rounded_rectangle((0.58 * S, 0.18 * S, 0.76 * S, 0.82 * S), radius=S * 0.04, fill=c)
    elif name in ("volume", "mute"):
        d.polygon(P((0.12, 0.38), (0.28, 0.38), (0.50, 0.18), (0.50, 0.82), (0.28, 0.62), (0.12, 0.62)), fill=c)
        if name == "volume":
            d.arc((0.40 * S, 0.30 * S, 0.70 * S, 0.70 * S), -55, 55, fill=c, width=lw)
            d.arc((0.38 * S, 0.14 * S, 0.88 * S, 0.86 * S), -55, 55, fill=c, width=lw)
        else:
            line((0.64, 0.36), (0.88, 0.64))
            line((0.88, 0.36), (0.64, 0.64))
    elif name == "expand":
        for (x, y), (dx, dy) in (((0.16, 0.16), (1, 1)), ((0.84, 0.16), (-1, 1)),
                                 ((0.16, 0.84), (1, -1)), ((0.84, 0.84), (-1, -1))):
            line((x, y + 0.22 * dy), (x, y), (x + 0.22 * dx, y))
    elif name == "shrink":
        for (x, y), (dx, dy) in (((0.40, 0.40), (-1, -1)), ((0.60, 0.40), (1, -1)),
                                 ((0.40, 0.60), (-1, 1)), ((0.60, 0.60), (1, 1))):
            line((x, y + 0.22 * dy), (x, y), (x + 0.22 * dx, y))
    elif name == "chevron-down":
        line((0.26, 0.38), (0.50, 0.62), (0.74, 0.38))
    elif name == "chevron-up":
        line((0.26, 0.62), (0.50, 0.38), (0.74, 0.62))
    elif name == "close":
        line((0.28, 0.28), (0.72, 0.72))
        line((0.72, 0.28), (0.28, 0.72))
    elif name == "arrow-down":        # update: an arrow landing in a tray
        line((0.50, 0.16), (0.50, 0.62))
        line((0.30, 0.44), (0.50, 0.64), (0.70, 0.44))
        line((0.20, 0.84), (0.80, 0.84))
    elif name in ("rewind", "forward"):   # player: two arrowheads, back or ahead 10 s
        for tri in (((0.52, 0.24), (0.52, 0.76), (0.14, 0.50)), ((0.90, 0.24), (0.90, 0.76), (0.52, 0.50))):
            if name == "forward":
                tri = tuple((1 - x, y) for x, y in tri)
            d.polygon(P(*tri), fill=c)
    elif name == "speed":             # player: a gauge with its needle
        d.arc((0.10 * S, 0.22 * S, 0.90 * S, 1.02 * S), 180, 360, fill=c, width=lw)
        line((0.50, 0.62), (0.70, 0.40))
        d.ellipse((0.42 * S, 0.54 * S, 0.58 * S, 0.70 * S), fill=c)
    elif name == "subtitles":         # player: a caption box with two lines of text
        d.rounded_rectangle((0.08 * S, 0.20 * S, 0.92 * S, 0.80 * S), radius=S * 0.12, outline=c, width=lw)
        line((0.26, 0.44), (0.46, 0.44))
        line((0.56, 0.44), (0.74, 0.44))
        line((0.26, 0.60), (0.62, 0.60))
    elif name == "audio-track":       # player: a musical note
        d.ellipse((0.16 * S, 0.60 * S, 0.44 * S, 0.84 * S), fill=c)
        line((0.41, 0.72), (0.41, 0.18), (0.80, 0.30))
    elif name == "split":             # audio lab: scissors
        r = 0.13
        for cx in (0.30, 0.70):
            d.ellipse(((cx - r) * S, (0.74 - r) * S, (cx + r) * S, (0.74 + r) * S), outline=c, width=lw)
        line((0.38, 0.63), (0.72, 0.14))
        line((0.62, 0.63), (0.28, 0.14))
    elif name == "compress":          # audio lab: two arrows pressing on a line
        line((0.50, 0.08), (0.50, 0.36))
        line((0.36, 0.24), (0.50, 0.38), (0.64, 0.24))
        line((0.50, 0.92), (0.50, 0.64))
        line((0.36, 0.76), (0.50, 0.62), (0.64, 0.76))
        line((0.16, 0.50), (0.84, 0.50))
    elif name == "convert":           # audio lab: arrows both ways
        line((0.16, 0.34), (0.84, 0.34))
        line((0.68, 0.20), (0.84, 0.34), (0.68, 0.48))
        line((0.84, 0.66), (0.16, 0.66))
        line((0.32, 0.52), (0.16, 0.66), (0.32, 0.80))
    elif name == "wave":              # audio lab: a sound wave (the file)
        for x, hgt in ((0.16, 0.16), (0.30, 0.34), (0.44, 0.24), (0.58, 0.40), (0.72, 0.22), (0.86, 0.12)):
            line((x, 0.5 - hgt), (x, 0.5 + hgt))
    elif name == "folder":
        d.rounded_rectangle((0.10 * S, 0.30 * S, 0.90 * S, 0.82 * S), radius=S * 0.08, outline=c, width=lw)
        line((0.12, 0.30), (0.14, 0.20), (0.40, 0.20), (0.48, 0.30))
    elif name == "redo":              # audio lab: run a job again
        d.arc((0.18 * S, 0.18 * S, 0.82 * S, 0.82 * S), -40, 250, fill=c, width=lw)
        d.polygon(P((0.60, 0.12), (0.90, 0.20), (0.74, 0.44)), fill=c)
    elif name == "save":              # audio lab: save a copy (arrow into a tray)
        line((0.50, 0.12), (0.50, 0.60))
        line((0.32, 0.44), (0.50, 0.62), (0.68, 0.44))
        line((0.16, 0.66), (0.16, 0.86), (0.84, 0.86), (0.84, 0.66))
    elif name == "trash":
        line((0.16, 0.26), (0.84, 0.26))
        line((0.38, 0.26), (0.40, 0.14), (0.60, 0.14), (0.62, 0.26))
        line((0.24, 0.26), (0.30, 0.86), (0.70, 0.86), (0.76, 0.26))
    elif name == "settings":          # player: a gear
        import math
        cx = cy = 0.5 * S
        rim = []
        for k in range(16):           # 8 teeth: outer and inner radius by turns
            a = (k / 16) * 2 * math.pi
            r = 0.46 if k % 2 == 0 else 0.34
            for da in (-0.14, 0.14):
                rim.append((cx + r * S * math.cos(a + da), cy + r * S * math.sin(a + da)))
        d.polygon(rim, fill=c)
        hole = 0.15 * S
        d.ellipse((cx - hole, cy - hole, cx + hole, cy + hole), fill=(0, 0, 0, 0))
    img = img.resize((px * _SS, px * _SS), Image.LANCZOS)
    _cache[key] = img
    return img


def ctk_icon(name, px, color):
    """CTkImage of a drawn icon; color may be a (light, dark) pair. Cached: a fade asks for
    the same few shades again and again."""
    key = ("ctk", name, px, color)
    if key in _cache:
        return _cache[key]
    if isinstance(color, tuple):
        img = ctk.CTkImage(light_image=icon(name, px, color[0]), dark_image=icon(name, px, color[1]),
                           size=(px, px))
    else:
        one = icon(name, px, color)
        img = ctk.CTkImage(light_image=one, dark_image=one, size=(px, px))
    _cache[key] = img
    return img


def play_badge(size, ring=False):
    """Yellow round play button, for stamping on thumbnails."""
    from PIL import Image, ImageDraw
    key = ("badge", size, ring)
    if key in _cache:
        return _cache[key]
    S = size * _SS
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((0, 0, S - 1, S - 1), fill=_rgba(YELLOW))
    tri = icon("play", size // 2, ON_YELLOW).resize((S // 2, S // 2), Image.LANCZOS)
    img.alpha_composite(tri, (S // 4 + S // 40, S // 4))
    img = img.resize((size, size), Image.LANCZOS)
    _cache[key] = img
    return img


def round_corners(img, r):
    """Clip a PIL image to rounded corners (transparent outside)."""
    from PIL import Image, ImageDraw
    w, h = img.size
    mask = Image.new("L", (w * _SS, h * _SS), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w * _SS - 1, h * _SS - 1), radius=r * _SS, fill=255)
    out = img.convert("RGBA")
    out.putalpha(mask.resize((w, h), Image.LANCZOS))
    return out


# --------------------------------------------------------------------------- whole-window repaints
# On Windows every Tk widget is a window of its own, painted on its own. The glitches seen
# across VidGrab (pages that stutter when switching tabs, a sheet that rebuilds piece by piece,
# the dark "refresh" after the app sat in the background) all come from one habit: making
# Windows repaint dozens or hundreds of those widgets while the user watches. The tools below
# keep that out of sight: a still picture fades over the change, and the toolkit's background
# watchers can no longer redraw every widget on a passing reading.

WS_EX_LAYERED = 0x00080000


def _hwnd(window):
    user32 = ctypes.windll.user32
    user32.GetParent.restype = ctypes.c_void_p
    user32.GetParent.argtypes = [ctypes.c_void_p]
    return user32.GetParent(window.winfo_id())


def unlayer(window):
    """Take the "layered" style off the main window once it is fully opaque again.

    Fading the window (`-alpha`) makes Windows treat it as a layered window. Left that way, it
    is composed off-screen as one picture; when the window comes back after being hidden or
    covered, Windows rebuilds that picture from its child windows, which shows as dark
    patches that fill in piece by piece. Nothing in VidGrab needs the style once the fade is
    over. Returns True when the style was found and removed (logged, so the cause shows)."""
    if sys.platform != "win32":
        return False
    try:
        if float(window.attributes("-alpha")) < 1.0:
            return False
        user32 = ctypes.windll.user32
        hwnd = _hwnd(window)
        get = user32.GetWindowLongW
        get.argtypes, get.restype = [ctypes.c_void_p, ctypes.c_int], ctypes.c_long
        style = get(hwnd, -20)                                   # GWL_EXSTYLE
        if not style & WS_EX_LAYERED:
            return False
        put = user32.SetWindowLongW
        put.argtypes, put.restype = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long], ctypes.c_long
        put(hwnd, -20, style & ~WS_EX_LAYERED)
        user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p] + [ctypes.c_int] * 4 + [ctypes.c_uint]
        # SWP_NOSIZE|NOMOVE|NOZORDER|NOACTIVATE|FRAMECHANGED
        user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)
        user32.RedrawWindow.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
        user32.RedrawWindow(hwnd, None, None, 0x0001 | 0x0004 | 0x0080 | 0x0400)  # INVALIDATE|ERASE|ALLCHILDREN|FRAME
        log.info("main window was still layered after a fade; style removed")
        return True
    except Exception as e:          # an odd Windows build: the app still works, say why
        log.warning("could not check the window's layered style: %s", e)
        return False


class Crossfade:
    """Make a change under a still picture of how it looked, then fade the picture away.

    For changes that swap or rebuild many widgets at once (a tab, a set of steps). The real
    widgets change in one go behind the picture, fully drawn before they show, and the only
    thing that moves is the picture's opacity, which Windows' compositor does on the graphics
    card: no widget is repainted during the fade. Where no picture can be taken (not Windows,
    animations off, the window not on screen), the change just happens."""

    def __init__(self, root):
        self.root = root
        self.win = None
        self.label = None
        self.photo = None
        self.anim = None

    def run(self, widget, change, ms=200):
        self.finish()
        pic = None
        try:
            if animations_on() and widget.winfo_ismapped() and self.root.state() in ("normal", "zoomed"):
                pic = snapshot(widget)
        except tk.TclError:
            pic = None
        if pic is None:
            change()
            return False
        try:
            from PIL import ImageTk
            if self.win is None or not self.win.winfo_exists():
                self.win = tk.Toplevel(self.root)
                self.win.withdraw()
                self.win.overrideredirect(True)
                self.label = tk.Label(self.win, bd=0, highlightthickness=0, padx=0, pady=0)
                self.label.pack()
            self.photo = ImageTk.PhotoImage(pic, master=self.root)
            self.label.configure(image=self.photo)
            self.win.attributes("-alpha", 1.0)
            self.win.geometry("%dx%d+%d+%d" % (pic.width, pic.height, widget.winfo_rootx(), widget.winfo_rooty()))
            self.win.deiconify()
            self.win.lift()
            self.win.update_idletasks()
        except Exception as e:
            log.warning("cross-fade picture failed, changing without it: %s", e)
            self._hide()
            change()
            return False
        try:
            change()
        finally:
            try:
                self.root.update_idletasks()     # the new widgets lay out and draw under the picture
            except tk.TclError:
                pass
            win = self.win

            def step(p):
                if win.winfo_exists():
                    win.attributes("-alpha", max(0.0, 1.0 - p))
            self.anim = Animator(self.root, ms, step, ease=ease_in_out, done=self._hide, name="crossfade")
        return True

    def finish(self):
        if self.anim is not None:
            self.anim.cancel()
            self.anim = None
        self._hide()

    def _hide(self):
        self.anim = None
        try:
            if self.win is not None and self.win.winfo_exists():
                self.win.withdraw()
                self.label.configure(image="")
        except tk.TclError:
            pass
        self.photo = None


_DPI_SEEN = {}          # window -> (new reading, first seen at)
DPI_STEADY_S = 1.0      # a new screen scale has to hold this long before everything is redrawn


def steady_dpi_watch():
    """Replace customtkinter's screen-scale watcher with one that waits for a steady reading.

    customtkinter asks Windows for the window's screen scale ten times a second and, on any
    change, fades the window to 15 % and redraws every widget at the new size. When the screen
    sleeps, locks or wakes, Windows can report another scale for a moment, so an app left in
    the background came back with that dark fade and every widget redrawing in turn. A real
    change (the window dragged to another monitor) holds; a passing one is ignored now."""
    st = ctk.ScalingTracker
    if getattr(st, "_vidgrab_steady", False):
        return

    def check(cls=st):
        now = time.monotonic()
        changed = False
        for window in list(cls.window_widgets_dict):
            try:
                if not window.winfo_exists() or window.state() in ("iconic", "withdrawn"):
                    _DPI_SEEN.pop(window, None)
                    continue
                value = cls.get_window_dpi_scaling(window)
            except (tk.TclError, OSError, AttributeError):
                continue
            if value == cls.window_dpi_scaling_dict.get(window):
                if window in _DPI_SEEN:
                    log.info("screen scale read %.2f for a moment and went back; ignored", _DPI_SEEN[window][0])
                _DPI_SEEN.pop(window, None)
                continue
            seen = _DPI_SEEN.get(window)
            if seen is None or seen[0] != value:
                _DPI_SEEN[window] = (value, now)
                continue
            if now - seen[1] < DPI_STEADY_S:
                continue
            _DPI_SEEN.pop(window, None)
            log.info("screen scale changed %.2f -> %.2f; redrawing", cls.window_dpi_scaling_dict.get(window, 0), value)
            cls.window_dpi_scaling_dict[window] = value
            hidden = sys.platform == "win32"
            if hidden:
                window.attributes("-alpha", 0.0)
            window.block_update_dimensions_event()
            try:
                cls.update_scaling_callbacks_for_window(window)
            finally:
                window.unblock_update_dimensions_event()
                if hidden:
                    try:
                        window.update_idletasks()
                        window.attributes("-alpha", 1.0)
                        unlayer(window)
                    except tk.TclError:
                        pass
            changed = True
        for app in list(cls.window_widgets_dict):
            try:
                app.after(cls.loop_pause_after_new_scaling if changed else cls.update_loop_interval, cls.check_dpi_scaling)
                return
            except Exception:
                continue
        cls.update_loop_running = False

    st.check_dpi_scaling = staticmethod(check)
    st._vidgrab_steady = True


def system_theme():
    """'Dark' or 'Light' from Windows, or None when it can't be read just now."""
    try:
        import darkdetect
        t = darkdetect.theme()
    except Exception:
        return None
    return t if t in ("Dark", "Light") else None
