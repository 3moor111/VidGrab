"""Colour tokens, motion helpers and anti-aliased drawing shared by the window and the player."""
from __future__ import annotations

import ctypes
import sys
import time
import tkinter as tk

import customtkinter as ctk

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


def animations_on():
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


class Animator:
    """Time-based tween on Tk's event loop: step(p) gets eased progress 0..1.
    With Windows animations off it jumps straight to the end."""

    def __init__(self, widget, ms, step, ease=ease_out, done=None):
        self.widget, self.ms, self.step, self.ease, self.done = widget, ms, step, ease, done
        self.job = None
        self.t0 = time.perf_counter()
        if not animations_on():
            self.ms = 1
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
            try:
                self.widget.after_cancel(self.job)
            except tk.TclError:
                pass
            self.job = None


class ColorFade:
    """Fades one colour property of a widget; a new target interrupts smoothly."""

    def __init__(self, widget, apply, ms=140):
        self.widget, self.apply, self.ms = widget, apply, ms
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
    img = img.resize((px * _SS, px * _SS), Image.LANCZOS)
    _cache[key] = img
    return img


def ctk_icon(name, px, color):
    """CTkImage of a drawn icon; color may be a (light, dark) pair."""
    if isinstance(color, tuple):
        return ctk.CTkImage(light_image=icon(name, px, color[0]), dark_image=icon(name, px, color[1]),
                            size=(px, px))
    img = icon(name, px, color)
    return ctk.CTkImage(light_image=img, dark_image=img, size=(px, px))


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
