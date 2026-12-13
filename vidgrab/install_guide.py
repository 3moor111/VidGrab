"""Installing the browser extension: the steps for each browser, where the extension lives on
this computer, and the first-run flag.

Three rules shape this file.

1. Only browsers whose steps actually work are listed. Chrome, Edge, Brave, Opera, Opera GX,
   Vivaldi, Yandex, Arc and Chromium are the same Chromium flow with a different address in the
   bar. Firefox is not: it will not load an unsigned unpacked extension the Chromium way, so it
   says that plainly instead of showing steps that fail halfway.

2. The person is given the extension's exact folder, ready to copy. The app carries the
   extension inside it and keeps a copy in its data folder (extension_dir()): one path that
   doesn't change when VidGrab updates itself, so the browser keeps finding it. It used to say
   "the folder from the zip you unpacked", and the app's zip had no such folder.

3. Nothing here touches the network. Detection is a list of Windows paths plus an `exists`
   function, so it can be tested without a browser installed; the only writing is the copy of
   the extension into VidGrab's own data folder.

The English strings here are the translation keys (see i18n.py); the window passes them
through T() with the fields from fields_for().
"""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
import sys

log = logging.getLogger(__name__)

SEEN_KEY = "extension_guide_seen"      # settings: the guide has been shown and put away

FOLDER = "extension"                   # the folder inside the zip the browser is pointed at

# key, name, family, the address to type, the Windows install paths, and the browser's own
# names for "developer mode" and "load unpacked", which is what the person has to find
_DEV = "Developer mode"       # the browser's own words; the Arabic window adds its own beside them
_LOAD = "Load unpacked"
BROWSERS = [
    {
        "key": "chrome", "name": "Chrome", "family": "chromium",
        "page": "chrome://extensions", "dev": _DEV, "load": _LOAD,
        "paths": [r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
                  r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
                  r"%LocalAppData%\Google\Chrome\Application\chrome.exe"],
    },
    {
        "key": "edge", "name": "Edge", "family": "chromium",
        "page": "edge://extensions", "dev": _DEV, "load": _LOAD,
        "paths": [r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
                  r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"],
    },
    {
        "key": "brave", "name": "Brave", "family": "chromium",
        "page": "brave://extensions", "dev": _DEV, "load": _LOAD,
        "paths": [r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe",
                  r"%LocalAppData%\BraveSoftware\Brave-Browser\Application\brave.exe"],
    },
    {
        "key": "opera", "name": "Opera", "family": "chromium",
        "page": "opera://extensions", "dev": _DEV, "load": _LOAD,
        "paths": [r"%LocalAppData%\Programs\Opera\opera.exe",
                  r"%ProgramFiles%\Opera\opera.exe"],
    },
    {
        "key": "opera_gx", "name": "Opera GX", "family": "chromium",
        "page": "opera://extensions", "dev": _DEV, "load": _LOAD,
        "paths": [r"%LocalAppData%\Programs\Opera GX\opera.exe"],
    },
    {
        "key": "vivaldi", "name": "Vivaldi", "family": "chromium",
        "page": "vivaldi://extensions", "dev": _DEV, "load": _LOAD,
        "paths": [r"%LocalAppData%\Vivaldi\Application\vivaldi.exe"],
    },
    {
        "key": "yandex", "name": "Yandex", "family": "chromium",
        "page": "browser://extensions", "dev": _DEV, "load": _LOAD,
        "paths": [r"%LocalAppData%\Yandex\YandexBrowser\Application\browser.exe"],
    },
    {
        "key": "arc", "name": "Arc", "family": "chromium",
        "page": "arc://extensions", "dev": _DEV, "load": _LOAD,
        "paths": [r"%LocalAppData%\Microsoft\WindowsApps\Arc.exe"],
    },
    {
        "key": "chromium", "name": "Chromium", "family": "chromium",
        "page": "chrome://extensions", "dev": _DEV, "load": _LOAD,
        "paths": [r"%LocalAppData%\Chromium\Application\chrome.exe"],
    },
    {
        "key": "firefox", "name": "Firefox", "family": "firefox",
        "page": "about:debugging#/runtime/this-firefox",
        "dev": "Temporary add-on", "load": "Load Temporary Add-on",
        "paths": [r"%ProgramFiles%\Mozilla Firefox\firefox.exe",
                  r"%ProgramFiles(x86)%\Mozilla Firefox\firefox.exe"],
    },
]

BY_KEY = {b["key"]: b for b in BROWSERS}

# The Chromium flow, shared by every browser in that family: {page}, {path}, {dev}, {load} and
# {code} are filled in per browser and per moment. "action" names the button the window puts
# under the step: the thing to copy (or open) is right there, not described.
CHROMIUM_STEPS = [
    ("Copy the extension's folder", "{path}", "path"),
    ("Open this page in {name}", "Paste it in the address bar and press Enter.", "page"),
    ("Turn on «{dev}», then press «{load}»",
     "Paste the folder path in the window that opens, then press «Select Folder».", ""),
    ("Click the VidGrab icon and type this code", "{code}", "code"),
]

FIREFOX_STEPS = [
    ("Firefox is not covered yet", "Firefox does not load an unpacked extension the way Chrome "
                                   "does, and VidGrab does not ship a signed Firefox build. "
                                   "Nothing to install here yet.", ""),
    ("Use Chrome, Edge, Brave, Opera or Vivaldi", "One of those gets the button on videos today. "
                                                  "When a Firefox build exists it will be listed "
                                                  "here.", ""),
]


def steps(key: str) -> list[dict]:
    """The steps for one browser, as {"title", "body", "action"} English strings with {fields}
    in them. action: "path", "page", "code" or "" (what the window offers under the step)."""
    b = BY_KEY.get(key)
    if not b:
        return []
    src = FIREFOX_STEPS if b["family"] == "firefox" else CHROMIUM_STEPS
    return [{"title": t, "body": body, "action": action} for t, body, action in src]


def fields_for(key: str, code: str = "", path: str = "") -> dict:
    b = BY_KEY.get(key) or {}
    return {"page": b.get("page", ""), "dev": b.get("dev", ""), "load": b.get("load", ""),
            "name": b.get("name", ""), "folder": FOLDER, "path": path or FOLDER,
            "code": code_text(code)}


def code_text(code: str) -> str:
    """123456 -> 123 456: easier to read out loud and to type."""
    c = "".join(ch for ch in str(code or "") if ch.isdigit())
    return f"{c[:3]} {c[3:]}" if len(c) == 6 else str(code or "")


def chromium_keys() -> list[str]:
    return [b["key"] for b in BROWSERS if b["family"] == "chromium"]


def installed(exists=None, platform: str | None = None) -> list[str]:
    """The browsers found in their usual Windows install paths, in the order above.

    Anywhere else this is empty, and the window shows every section instead of guessing."""
    plat = sys.platform if platform is None else platform
    if not plat.startswith("win"):
        return []
    check = exists or os.path.exists
    found = []
    for b in BROWSERS:
        for path in b["paths"]:
            try:
                if check(os.path.expandvars(path)):
                    found.append(b["key"])
                    break
            except Exception:
                continue
    return found


def sections(found: list[str] | None = None) -> tuple[list[str], list[str]]:
    """(the sections to show first, the rest behind «باقي المتصفحات»).

    With nothing detected the two most common browsers are shown and the rest wait, so the
    guide is never a wall of six browsers on a machine that has one."""
    found = installed() if found is None else found
    order = [b["key"] for b in BROWSERS]
    primary = [k for k in order if k in found]
    if not primary:
        primary = ["chrome", "edge"]
    rest = [k for k in order if k not in primary]
    return primary, rest


def guide_lines(key: str, code: str = "", path: str = "") -> list[str]:
    """The same steps as plain text: what the preview tool prints and the tests read."""
    b = BY_KEY.get(key) or {}
    out = [f"{b.get('name', key)} - {b.get('page', '')}"]
    f = fields_for(key, code, path)
    for i, s in enumerate(steps(key), 1):
        try:
            title = s["title"].format(**f)
            body = s["body"].format(**f)
        except (KeyError, IndexError):
            title, body = s["title"], s["body"]
        out.append(f"{i}. {title}: {body}")
    return out


def is_first_run(settings: dict) -> bool:
    return not bool((settings or {}).get(SEEN_KEY))


# --------------------------------------------------------------------------- the folder
def bundled_dir() -> str:
    """Where the extension ships: inside the built app (PyInstaller's folder), or the repo's
    own extension folder when VidGrab runs from source. '' when neither has it."""
    here = os.path.dirname(os.path.abspath(__file__))
    for base in (getattr(sys, "_MEIPASS", ""), os.path.dirname(here)):
        if base:
            path = os.path.join(base, FOLDER)
            if os.path.isfile(os.path.join(path, "manifest.json")):
                return path
    return ""


def extension_dir(data_dir: str) -> str:
    """The folder the browser is pointed at: VidGrab's data folder, which stays put when the
    app updates itself (the app's own folder is replaced)."""
    return os.path.join(data_dir, FOLDER)


_STAMP = ".vidgrab-copy"


def _fingerprint(folder: str) -> str:
    h = hashlib.sha1()
    for root, dirs, files in os.walk(folder):
        dirs.sort()
        for name in sorted(files):
            if name == _STAMP:
                continue
            path = os.path.join(root, name)
            h.update(os.path.relpath(path, folder).replace("\\", "/").encode("utf-8"))
            with open(path, "rb") as f:
                h.update(hashlib.sha1(f.read()).digest())
    return h.hexdigest()


def ensure_copy(data_dir: str, src: str | None = None) -> str:
    """Put the extension in extension_dir(data_dir), or bring the copy there up to date, and
    return that folder. '' when the app carries no extension or the copy failed (logged).

    An up-to-date copy is left alone (one small read of each file to check it); a new VidGrab
    with a new extension replaces the files in the same folder, so the browser picks the new
    version up on its next start without being pointed anywhere new."""
    src = bundled_dir() if src is None else src
    if not src:
        return ""
    dst = extension_dir(data_dir)
    try:
        want = _fingerprint(src)
        try:
            with open(os.path.join(dst, _STAMP), encoding="utf-8") as f:
                if f.read().strip() == want and os.path.isfile(os.path.join(dst, "manifest.json")):
                    return dst
        except OSError:
            pass
        tmp = dst + ".new"
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.copytree(src, tmp)
        with open(os.path.join(tmp, _STAMP), "w", encoding="utf-8") as f:
            f.write(want)
        if os.path.isdir(dst):
            # files replaced in place, not the folder swapped: a browser holding the folder open
            # would block a rename on Windows, and it reads the files, not the folder
            for root, _dirs, files in os.walk(tmp):
                rel = os.path.relpath(root, tmp)
                os.makedirs(os.path.join(dst, rel), exist_ok=True)
                for name in files:
                    shutil.copy2(os.path.join(root, name), os.path.join(dst, rel, name))
            shutil.rmtree(tmp, ignore_errors=True)
        else:
            os.replace(tmp, dst)
        return dst
    except OSError as e:
        log.warning("could not copy the browser extension to %s: %s", dst, e)
        return dst if os.path.isfile(os.path.join(dst, "manifest.json")) else ""
