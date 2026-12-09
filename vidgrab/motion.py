"""Motion: one vocabulary for every animation in the app, and the frame pacing that keeps it even.

The window already had a time-based tween (theme.Animator), easing curves and a "Windows animation
effects" check. What it did not have was a single place saying how long a thing should take, and a
frame rule that survives a slow frame. Both live here, with no tkinter in sight, so they can be
tested on a machine that has no display.

Two things this fixes:

  * **A slow frame no longer starts a burst.** The tween aimed the next tick at "16 ms minus what
    this frame cost". When a frame cost 40 ms the next one fired after 1 ms, then another after
    1 ms, and the movement arrived in a clump - which reads as a stutter even though every frame
    drew. The rule now keeps the 16 ms grid anchored to the animation's start and skips a frame
    when it is more than one interval behind: the movement stays evenly spaced, it just arrives a
    frame later.
  * **Every animation takes one of four lengths.** Ad-hoc numbers (140 here, 160 there, 220
    somewhere else) made the same kind of change feel different in different parts of the window.
"""
from __future__ import annotations

# how long a thing takes, in milliseconds
DURATIONS = {
    "instant": 0,       # nothing moves; the new state is simply there
    "quick": 160,       # a colour, a hover, a status word
    "base": 250,        # a card opening, a panel sliding, a row settling in
    "slow": 380,        # the preview growing into the player
}

# how it moves
CURVES = ("out", "in_out", "expo", "back", "linear")

FRAME_MS = 16           # ~60 frames a second; Tk's own timer is finer (theme.fine_timer)


def ease_out(t: float) -> float:
    t = _clamp(t)
    return 1 - (1 - t) ** 3


def ease_in_out(t: float) -> float:
    t = _clamp(t)
    return 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def ease_out_expo(t: float) -> float:
    t = _clamp(t)
    return 1.0 if t >= 1 else 1 - 2 ** (-10 * t)


def ease_back(t: float, s: float = 1.4) -> float:
    """Overshoots and comes back: for something arriving, never for something leaving."""
    t = _clamp(t) - 1
    return 1 + (s + 1) * t ** 3 + s * t ** 2


def ease_linear(t: float) -> float:
    return _clamp(t)


def _clamp(t: float) -> float:
    return 0.0 if t <= 0 else 1.0 if t >= 1 else float(t)


EASES = {
    "out": ease_out,
    "in_out": ease_in_out,
    "expo": ease_out_expo,
    "back": ease_back,
    "linear": ease_linear,
}


def ease(kind: str, t: float) -> float:
    """Eased progress 0..1 for the named curve; an unknown name is ease_out, not a crash."""
    return EASES.get(kind, ease_out)(t)


def duration(name: str, default: str = "base") -> int:
    """The length of a named motion, in ms. Unknown names fall back to `default`."""
    return DURATIONS.get(name, DURATIONS.get(default, DURATIONS["base"]))


def progress(elapsed_ms: float, total_ms: float, kind: str = "out") -> float:
    """Eased 0..1 for how far through the motion we are. A zero-length motion is finished."""
    if total_ms <= 0:
        return 1.0
    return ease(kind, elapsed_ms / total_ms)


def next_delay(spent_ms: float, frame_ms: int = FRAME_MS) -> tuple[int, bool]:
    """(ms until the next frame, whether this frame's step should be skipped).

    The frames sit on a grid that starts with the animation, so one slow frame cannot drag the
    rest of the motion with it. `spent_ms` is what the frame just drawn cost: a frame that cost
    more than two slots means the next grid mark is already behind us, and stepping there would
    put two positions a millisecond apart, which is the clump that reads as a stutter. Skipping
    one step keeps the movement evenly spaced; it arrives a frame later and looks calmer.
    """
    frame_ms = max(1, int(frame_ms))
    spent = max(0.0, float(spent_ms))
    if spent > 2 * frame_ms:
        return frame_ms, True
    return max(1, int(round(frame_ms - min(spent, frame_ms)))), False


def frame_estimate(total_ms: int, frame_ms: int = FRAME_MS) -> int:
    """How many frames a motion of this length should take: what a profile line should show."""
    if total_ms <= 0:
        return 1
    return max(1, int(round(total_ms / max(1, frame_ms))))
