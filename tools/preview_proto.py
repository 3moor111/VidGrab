"""Prototype: preview a video inside a Tkinter window with libmpv, before downloading.

Not part of the app yet. Needs libmpv-2.dll in vendor/mpv/ and `pip install python-mpv`.

    python tools/preview_proto.py [URL]          # window with player
    python tools/preview_proto.py --check URL    # headless: does each quality play and seek?
"""
from __future__ import annotations

import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
_MPV_DIR = os.path.join(ROOT, "vendor", "mpv")
os.environ["PATH"] = _MPV_DIR + os.pathsep + os.environ["PATH"]
if hasattr(os, "add_dll_directory") and os.path.isdir(_MPV_DIR):
    os.add_dll_directory(_MPV_DIR)

import mpv  # noqa: E402

from vidgrab import config, engine  # noqa: E402

# Cheapest-to-decode first: AV1 at 1080p+ stutters on PCs without AV1 hardware decoding.
_CODEC_RANK = (("avc", 0), ("h264", 0), ("vp9", 1), ("vp09", 1), ("hev", 2), ("hvc", 2), ("av01", 3))
SPEEDS = ["0.25", "0.5", "0.75", "1", "1.25", "1.5", "1.75", "2", "3"]


def _codec_rank(f):
    v = (f.get("vcodec") or "").lower()
    return next((r for p, r in _CODEC_RANK if v.startswith(p)), 4)


def _has(f, kind):
    return f.get(kind) not in (None, "none")


def qualities(info: dict) -> list[dict]:
    """One playable source per resolution, best first: {label, video, audio, headers}."""
    formats = [f for f in info.get("formats") or [] if f.get("url")]
    if not formats and info.get("url"):
        formats = [info]
    audios = [f for f in formats if _has(f, "acodec") and not _has(f, "vcodec")]
    audios.sort(key=lambda f: ((f.get("acodec") or "").startswith("mp4a"), f.get("abr") or f.get("tbr") or 0))
    best_audio = audios[-1] if audios else None
    videos = [f for f in formats if _has(f, "vcodec") and engine._res(f)
              and "watermark" not in (f.get("format_note") or "").lower()]
    out = []
    for res in sorted({engine._res(f) for f in videos}, reverse=True):
        at = [f for f in videos if engine._res(f) == res]
        # Muxed (video+audio) beats separate streams, then the cheapest codec, then direct over HLS.
        pick = min(at, key=lambda f: (not _has(f, "acodec") and best_audio is not None, _codec_rank(f),
                                      "m3u8" in (f.get("protocol") or ""), -(f.get("fps") or 0), -(f.get("tbr") or 0)))
        fps = round(pick.get("fps") or 0)
        out.append({
            "label": f"{res}p" + (str(fps) if fps > 30 else ""),
            "video": pick,
            "audio": None if _has(pick, "acodec") else best_audio,
            "headers": pick.get("http_headers") or info.get("http_headers") or {},
        })
    if not out and formats:   # audio-only or unknown-resolution sources still play
        f = formats[-1]
        out.append({"label": "Source", "video": f, "audio": None,
                    "headers": f.get("http_headers") or info.get("http_headers") or {}})
    return out


def fetch_info(url: str, settings: dict) -> dict:
    """The full yt-dlp info VidGrab's probe already fetched (and cached for the download)."""
    engine.probe(url, settings)
    info = engine._cache_get(engine._cache_key(url, settings.get("playlist"), settings))
    if not info:
        raise RuntimeError("No playable formats (playlist, live stream or unsupported page).")
    return info


def new_player(**extra) -> mpv.MPV:
    return mpv.MPV(
        input_default_bindings=False, input_vo_keyboard=False, osc=False,
        keep_open="yes", hwdec="auto-safe", cache="yes",
        demuxer_max_bytes="200MiB", demuxer_readahead_secs=20,
        audio_pitch_correction=True, ytdl=False, **extra)


def play(player: mpv.MPV, q: dict, start: float = 0.0):
    h = dict(q["headers"])
    ua = h.pop("User-Agent", None)
    ref = h.pop("Referer", None)
    if ua:
        player["user-agent"] = ua
    player["referrer"] = ref or ""
    player["http-header-fields"] = [f"{k}: {v}" for k, v in h.items()]
    opts = {"start": f"{start:.2f}"} if start else {}
    if q["audio"]:
        opts["audio-files"] = q["audio"]["url"]
    player.loadfile(q["video"]["url"], "replace", **opts)


def _fmt(t):
    if t is None:
        return "--:--"
    t = int(t)
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"


# --------------------------------------------------------------------------- headless check
def check(url: str):
    settings = config.load()
    t0 = time.monotonic()
    info = fetch_info(url, settings)
    print(f"probe: {time.monotonic() - t0:.1f}s  {info.get('title')!r}  duration={info.get('duration')}")
    qs = qualities(info)
    print("qualities:", [q["label"] for q in qs])
    player = new_player(vo="null", ao="null")
    try:
        for q in qs[:3] + qs[-1:] if len(qs) > 4 else qs:
            v = q["video"]
            started = threading.Event()
            player.register_event_callback(lambda e, s=started: s.set() if e.event_id.value == mpv.MpvEventID.PLAYBACK_RESTART else None)
            t1 = time.monotonic()
            play(player, q)
            ok = started.wait(25)
            first = time.monotonic() - t1
            seek_s = None
            if ok and player.duration:
                started.clear()
                t2 = time.monotonic()
                player.seek(player.duration * 0.6, "absolute")
                seek_ok = started.wait(20)
                seek_s = time.monotonic() - t2 if seek_ok else None
            player.speed = 2
            time.sleep(1.0)
            pos = player.time_pos
            player.speed = 1
            print(f"  {q['label']:>8} {v.get('format_id')}/{(q['audio'] or {}).get('format_id', '-')}"
                  f" {(v.get('vcodec') or '')[:9]:<9} {v.get('protocol')}: "
                  + (f"plays in {first:.1f}s, seek {seek_s:.1f}s, pos {pos:.1f}" if ok and seek_s
                     else f"plays in {first:.1f}s, seek FAILED" if ok else "DID NOT PLAY"))
            player._event_callbacks.clear()
    finally:
        player.terminate()


# --------------------------------------------------------------------------- window
def window(url: str | None):
    import tkinter as tk
    import customtkinter as ctk

    YELLOW, INK, BOARD, TEXT, MUTED = "#F5C400", "#101214", "#15181C", "#ECEDEE", "#9AA0A6"
    ctk.set_appearance_mode("dark")
    root = ctk.CTk(fg_color=BOARD)
    root.title("VidGrab preview (prototype)")
    root.geometry("960x640")
    root.minsize(560, 380)
    settings = config.load()

    top = ctk.CTkFrame(root, fg_color="transparent")
    top.pack(fill="x", padx=12, pady=(12, 8))
    entry = ctk.CTkEntry(top, placeholder_text="Paste a video link", height=34)
    entry.pack(side="left", fill="x", expand=True)
    load_btn = ctk.CTkButton(top, text="Preview", width=96, height=34, fg_color=YELLOW,
                             hover_color="#FFD633", text_color=INK)
    load_btn.pack(side="left", padx=(8, 0))

    video = tk.Frame(root, bg="black", highlightthickness=0)
    video.pack(fill="both", expand=True, padx=12)
    status = tk.Label(video, text="", bg="black", fg=MUTED, font=("Segoe UI", 11))
    status.place(relx=0.5, rely=0.5, anchor="center")

    bar = ctk.CTkFrame(root, fg_color="transparent")
    bar.pack(fill="x", padx=12, pady=(8, 12))
    play_btn = ctk.CTkButton(bar, text="▶", width=40, height=32, fg_color=YELLOW, hover_color="#FFD633",
                             text_color=INK, font=("Segoe UI Symbol", 14))
    play_btn.pack(side="left")
    time_lbl = ctk.CTkLabel(bar, text="--:-- / --:--", text_color=TEXT, width=110)
    time_lbl.pack(side="left", padx=8)
    seek = ctk.CTkSlider(bar, from_=0, to=1, button_color=YELLOW, button_hover_color="#FFD633",
                         progress_color=YELLOW)
    seek.set(0)
    seek.pack(side="left", fill="x", expand=True, padx=4)
    ctk.CTkLabel(bar, text="Vol", text_color=MUTED).pack(side="left", padx=(10, 2))
    vol = ctk.CTkSlider(bar, from_=0, to=100, width=90, button_color=TEXT, progress_color=TEXT)
    vol.set(100)
    vol.pack(side="left")
    speed = ctk.CTkOptionMenu(bar, values=[s + "×" for s in SPEEDS], width=74)
    speed.set("1×")
    speed.pack(side="left", padx=(10, 0))
    quality = ctk.CTkOptionMenu(bar, values=["—"], width=96)
    quality.pack(side="left", padx=(6, 0))
    full_btn = ctk.CTkButton(bar, text="⛶", width=36, height=32, fg_color="#272B31", hover_color="#22262B",
                             font=("Segoe UI Symbol", 14))
    full_btn.pack(side="left", padx=(6, 0))

    root.update_idletasks()
    player = new_player(wid=str(video.winfo_id()), vo="gpu-next")
    state = {"qs": [], "dragging": False, "loaded_at": None, "error": None, "restarted": False}

    @player.event_callback("end-file")
    def _end(event):    # runs on mpv's thread: only stash, the UI loop reads it
        d = event.data
        if getattr(d, "reason", None) == mpv.MpvEventEndFile.ERROR:
            state["error"] = "Couldn't play this stream: the site may be blocking playback outside a browser."

    @player.event_callback("playback-restart")
    def _restart(_):
        state["restarted"] = True

    def show(msg):
        status.configure(text=msg)
        if msg:
            status.place(relx=0.5, rely=0.5, anchor="center")
            status.lift()
        else:
            status.place_forget()

    def load(_=None):
        link = entry.get().strip()
        if not link:
            return
        player.command("stop")
        show("Checking the link…")
        load_btn.configure(state="disabled")
        t0 = time.monotonic()

        def work():
            try:
                info = fetch_info(link, settings)
                qs = qualities(info)
                if not qs:
                    raise RuntimeError("This page has no playable video.")
                root.after(0, lambda: ready(info, qs, t0))
            except Exception as e:
                msg = engine.clean_error(str(e))
                root.after(0, lambda: (show(msg), load_btn.configure(state="normal")))
        threading.Thread(target=work, daemon=True).start()

    def ready(info, qs, t0):
        load_btn.configure(state="normal")
        state["qs"] = qs
        labels = [q["label"] for q in qs]
        quality.configure(values=labels)
        start_at = next((i for i, q in enumerate(qs) if engine._res(q["video"]) <= 1080), 0)
        quality.set(labels[start_at])
        root.title(f"{info.get('title')} — preview (prototype)")
        print(f"probe {time.monotonic() - t0:.1f}s; starting {labels[start_at]}")
        start(qs[start_at])

    def start(q, at=0.0):
        state.update(error=None, restarted=False, loaded_at=time.monotonic())
        show("Loading…")
        play(player, q, at)
        player.pause = False

    def on_quality(label):
        q = next((q for q in state["qs"] if q["label"] == label), None)
        if q:
            paused = player.pause
            start(q, player.time_pos or 0.0)
            player.pause = paused

    def toggle(_=None):
        if player.idle_active is False or state["qs"]:
            player.pause = not player.pause

    def nudge(sec):
        if player.duration:
            player.seek(sec, "relative")

    def fullscreen(_=None):
        fs = not root.attributes("-fullscreen")
        root.attributes("-fullscreen", fs)
        top.pack_forget() if fs else top.pack(fill="x", padx=12, pady=(12, 8), before=video)

    def leave_fs(_=None):
        if root.attributes("-fullscreen"):
            fullscreen()

    def tick():
        if state["error"]:
            show(state["error"])
            state["error"] = None
        if state["restarted"]:
            state["restarted"] = False
            if state["loaded_at"]:
                print(f"first frame after {time.monotonic() - state['loaded_at']:.1f}s")
                state["loaded_at"] = None
                if os.environ.get("VG_SNAP"):    # debug: screenshot the window, then quit
                    root.after(4000, snap)
            show("")
        pos, dur = player.time_pos, player.duration
        if dur and not state["dragging"]:
            seek.set(min(1, (pos or 0) / dur))
        time_lbl.configure(text=f"{_fmt(pos)} / {_fmt(dur)}")
        play_btn.configure(text="▶" if player.pause or not dur else "❚❚")
        if player.paused_for_cache and dur:
            show("Buffering…")
        root.after(150, tick)

    def seek_press(_):
        state["dragging"] = True

    def seek_release(_):
        state["dragging"] = False
        if player.duration:
            player.seek(seek.get() * player.duration, "absolute")

    load_btn.configure(command=load)
    entry.bind("<Return>", load)
    play_btn.configure(command=toggle)
    full_btn.configure(command=fullscreen)
    speed.configure(command=lambda v: setattr(player, "speed", float(v.rstrip("×"))))
    quality.configure(command=on_quality)
    vol.configure(command=lambda v: setattr(player, "volume", v))
    seek.bind("<ButtonPress-1>", seek_press)
    seek.bind("<ButtonRelease-1>", seek_release)
    video.bind("<Button-1>", toggle)
    video.bind("<Double-Button-1>", fullscreen)
    for key, fn in (("<space>", toggle), ("<Left>", lambda e: nudge(-5)), ("<Right>", lambda e: nudge(5)),
                    ("<f>", fullscreen), ("<Escape>", leave_fs)):
        root.bind(key, lambda e, fn=fn: None if e.widget.winfo_class() == "Entry" else fn(e))

    def snap():
        from PIL import ImageGrab
        root.lift()
        root.attributes("-topmost", True)
        root.update()
        x, y = root.winfo_rootx(), root.winfo_rooty()
        ImageGrab.grab((x, y, x + root.winfo_width(), y + root.winfo_height()), all_screens=True).save(
            os.environ["VG_SNAP"])
        print("pos at snap", player.time_pos, "speed", player.speed)
        close()

    def close():
        player.terminate()
        root.destroy()
    root.protocol("WM_DELETE_WINDOW", close)

    engine.warm_up()
    if url:
        entry.insert(0, url)
        root.after(200, load)
    tick()
    root.mainloop()


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["--check"] and len(args) > 1:
        check(args[1])
    else:
        window(args[0] if args else None)
