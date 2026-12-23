"""Settings persisted to %APPDATA%\\VidGrab\\settings.json."""
import json
import logging
import os
import threading
import time

from . import DATA_DIR_NAME, TEST_BUILD


def app_data_dir() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    path = os.path.join(base, DATA_DIR_NAME)
    os.makedirs(path, exist_ok=True)
    return path


DEFAULTS = {
    "download_dir": os.path.join(os.path.expanduser("~"), "Downloads", DATA_DIR_NAME),
    "mode": "Video (MP4)",
    "video_quality": "Best",
    "audio_bitrate": "320 kbps",
    "playlist": False,
    "concurrent": 2,
    "prefer_h264": True,
    "embed_thumbnail": True,
    "cookies_browser": "None",
    "appearance": "Light",
    "animations": "auto",       # "auto" (follow Windows), "on" or "off": one switch for every motion
    "player_speed": 1.0,        # last speed picked in the player (remembered across runs)
    "player_fit": "-1",         # -1 fit, "16:9", "4:3" (mpv video-aspect-override)
    "settings_version": 2,
    "welcomed": False,          # first-run folder choice and tips have been shown
    "whats_new_seen": "",       # the version whose "What's new" cards were last shown
    "check_updates": not TEST_BUILD,   # look for a new release on start (never in a test copy)
    "skipped_version": "",      # release the user said "Not now" to (not asked again on start)
    "language": "auto",         # "auto" (follow Windows), "en" or "ar"
    # The browser extension's door (bridge.py). 127.0.0.1 only, one token per paired browser.
    "bridge_enabled": True,
    "bridge_port": 0,           # the port the bridge got last time (the extension tries them all)
    "bridge_tokens": [],        # paired browsers; a token is only usable from this computer
    "extension_guide_seen": False,   # the first-run install guide has been shown and put away
    # folders picked with the library's Find files: their videos show in the library too, and
    # files that were moved there are found again
    "library_folders": [],
}

_PATH = os.path.join(app_data_dir(), "settings.json")
log = logging.getLogger(__name__)


def load() -> dict:
    settings = dict(DEFAULTS)
    try:
        with open(_PATH, encoding="utf-8") as f:
            saved = json.load(f)
        if saved.get("settings_version", 1) < 2:
            saved.pop("appearance", None)   # v1 defaulted to Dark without the user choosing it
            saved.pop("settings_version", None)
        settings.update({k: v for k, v in saved.items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    return settings


_SAVE_LOCK = threading.Lock()


def save(settings: dict) -> None:
    """Write settings.json whole and atomically: a crash or a full disk mid-write used to leave
    a truncated file, and the next start silently fell back to every default. A failure is
    logged and the settings stay in memory; the next save tries again."""
    # One save at a time: the page sets two settings at once (speed and volume, a switch and
    # its neighbour) on two threads, both wrote the same .tmp file, and Windows refused one of
    # them ("Permission denied"), so that change was lost.
    with _SAVE_LOCK:
        tmp = _PATH + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(dict(settings), f, indent=2)
            for attempt in range(5):
                try:
                    os.replace(tmp, _PATH)
                    break
                except PermissionError:
                    # a virus scanner or a backup tool can hold settings.json for a moment
                    if attempt == 4:
                        raise
                    time.sleep(0.05 * (attempt + 1))
        except (OSError, TypeError, ValueError) as e:
            log.warning("could not save settings to %s: %s", _PATH, e)
