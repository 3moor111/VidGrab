"""Settings persisted to %APPDATA%\\VidGrab\\settings.json."""
import json
import os

from . import APP_NAME


def app_data_dir() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    path = os.path.join(base, APP_NAME)
    os.makedirs(path, exist_ok=True)
    return path


DEFAULTS = {
    "download_dir": os.path.join(os.path.expanduser("~"), "Downloads", APP_NAME),
    "mode": "Video (MP4)",
    "video_quality": "Best",
    "audio_bitrate": "320 kbps",
    "playlist": False,
    "concurrent": 2,
    "prefer_h264": True,
    "embed_thumbnail": True,
    "cookies_browser": "None",
    "appearance": "Light",
    "settings_version": 2,
    "welcomed": False,          # first-run folder choice and tips have been shown
    "check_updates": True,      # look for a new release on start
    "skipped_version": "",      # release the user said "Not now" to (not asked again on start)
    "language": "auto",         # "auto" (follow Windows), "en" or "ar"
}

_PATH = os.path.join(app_data_dir(), "settings.json")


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


def save(settings: dict) -> None:
    try:
        with open(_PATH, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=2)
    except OSError:
        pass
