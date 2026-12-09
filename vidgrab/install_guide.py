"""Installing the browser extension: the steps for each browser, and the first-run flag.

Two rules shape this file.

1. Only browsers whose steps actually work are listed. Chrome, Edge, Brave, Opera and Vivaldi
   are the same Chromium flow with a different address in the bar. Firefox is not: it will not
   load an unsigned unpacked extension the Chromium way, so it says that plainly instead of
   showing steps that fail halfway.

2. Nothing here touches the network, and nothing reads the disk except the install paths it is
   asked about: detection is a list of Windows paths plus an `exists` function, so the whole
   thing can be tested without a browser installed.

The English strings here are the translation keys (see i18n.py); the window passes them
through T() with the fields from fields_for().
"""
from __future__ import annotations

import os
import sys

SEEN_KEY = "extension_guide_seen"      # settings: the guide has been shown and put away

FOLDER = "extension"                   # the folder inside the zip the browser is pointed at

# key, name, family, the address to type, the Windows install paths, and the browser's own
# "developer mode" switch, which is what the person has to find first
BROWSERS = [
    {
        "key": "chrome", "name": "Chrome", "family": "chromium",
        "page": "chrome://extensions",
        "dev": "وضع المطوّر / Developer mode", "load": "تحميل غير مضغوط / Load unpacked",
        "paths": [r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
                  r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
                  r"%LocalAppData%\Google\Chrome\Application\chrome.exe"],
    },
    {
        "key": "edge", "name": "Edge", "family": "chromium",
        "page": "edge://extensions",
        "dev": "وضع المطوّر / Developer mode", "load": "تحميل غير مضغوط / Load unpacked",
        "paths": [r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
                  r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"],
    },
    {
        "key": "brave", "name": "Brave", "family": "chromium",
        "page": "brave://extensions",
        "dev": "وضع المطوّر / Developer mode", "load": "تحميل غير مضغوط / Load unpacked",
        "paths": [r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe",
                  r"%LocalAppData%\BraveSoftware\Brave-Browser\Application\brave.exe"],
    },
    {
        "key": "opera", "name": "Opera", "family": "chromium",
        "page": "opera://extensions",
        "dev": "وضع المطوّر / Developer mode", "load": "تحميل غير مضغوط / Load unpacked",
        "paths": [r"%LocalAppData%\Programs\Opera\opera.exe",
                  r"%ProgramFiles%\Opera\opera.exe"],
    },
    {
        "key": "vivaldi", "name": "Vivaldi", "family": "chromium",
        "page": "vivaldi://extensions",
        "dev": "وضع المطوّر / Developer mode", "load": "تحميل غير مضغوط / Load unpacked",
        "paths": [r"%LocalAppData%\Vivaldi\Application\vivaldi.exe"],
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

# The Chromium flow, shared by every browser in that family: {page}, {folder} and {code} are
# filled in per browser and per moment.
CHROMIUM_STEPS = [
    ("Type this address in the browser", "{page}"),
    ("Turn on {dev}", "Top right of the page."),
    ("Press «{load}»", "Choose the «{folder}» folder from the zip you unpacked. Keep the folder "
                       "where it is: the browser reads the extension from that path every time."),
    ("Pin the icon", "Click the puzzle piece in the toolbar, then the pin next to VidGrab."),
    ("Type this code in the VidGrab icon", "{code}"),
]

FIREFOX_STEPS = [
    ("Firefox is not covered yet", "Firefox does not load an unpacked extension the way Chrome "
                                   "does, and VidGrab does not ship a signed Firefox build. "
                                   "Nothing to install here yet."),
    ("Use Chrome, Edge, Brave, Opera or Vivaldi", "One of those gets the button on videos today. "
                                                  "When a Firefox build exists it will be listed "
                                                  "here."),
]


def steps(key: str) -> list[dict]:
    """The steps for one browser, as {"title", "body"} English strings with {fields} in them."""
    b = BY_KEY.get(key)
    if not b:
        return []
    src = FIREFOX_STEPS if b["family"] == "firefox" else CHROMIUM_STEPS
    return [{"title": t, "body": body} for t, body in src]


def fields_for(key: str, code: str = "") -> dict:
    b = BY_KEY.get(key) or {}
    return {"page": b.get("page", ""), "dev": b.get("dev", ""), "load": b.get("load", ""),
            "folder": FOLDER, "code": code_text(code)}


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


def guide_lines(key: str, code: str = "") -> list[str]:
    """The same steps as plain text: what the preview tool prints and the tests read."""
    b = BY_KEY.get(key) or {}
    out = [f"{b.get('name', key)} - {b.get('page', '')}"]
    f = fields_for(key, code)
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
