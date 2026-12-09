import os
import sys

APP_NAME = "VidGrab"
APP_VERSION = "0.1.12"
GITHUB_REPO = "3moor111/VidGrab"   # where releases (and updates) are published

# --- test copy -------------------------------------------------------------------------------
# Set True to build a copy that runs next to the installed VidGrab without touching it: it
# gets its own name, its own data folder (%APPDATA%\VidGrabTest), its own downloads folder
# and no updater. Everything below follows from this one switch. Releases keep it False.
TEST_BUILD = False

APP_TITLE = f"{APP_NAME} (test)" if TEST_BUILD else APP_NAME
DATA_DIR_NAME = f"{APP_NAME}Test" if TEST_BUILD else APP_NAME   # %APPDATA%\%DATA_DIR_NAME%
EXE_NAME = DATA_DIR_NAME                                        # the updater swaps this .exe
if TEST_BUILD:
    APP_VERSION += "-test"


def plugin_path() -> str:
    """%APPDATA%\\VidGrab\\plugins: where a site fix is loaded from without a new release.

    yt-dlp picks up any `yt_dlp_plugins/extractor/*.py` package it finds on sys.path when it is
    imported, and a plugin extractor wins over the copy bundled in the app (extractors.register
    skips a key that is already there).
    """
    return os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), DATA_DIR_NAME, "plugins")


# yt-dlp reads sys.path once, at import, to find plugins. This package's own modules import it
# (vidgrab.extractors does, and the window imports that), so the folder has to be on sys.path
# here, before any of them is imported.
_PLUGINS = plugin_path()
try:                                   # created once so the folder is there to drop a fix into
    if sys.platform == "win32":
        os.makedirs(os.path.join(_PLUGINS, "yt_dlp_plugins", "extractor"), exist_ok=True)
except OSError:
    pass
if os.path.isdir(_PLUGINS) and _PLUGINS not in sys.path:
    sys.path.insert(0, _PLUGINS)
