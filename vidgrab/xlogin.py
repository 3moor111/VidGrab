"""Signing in to X (Twitter) inside VidGrab.

Most posts need no sign-in, also ones X hides from visitors (extractors.TwitterRelayIE). Posts
from private accounts do: nothing outside X can read those, so the app lets the user sign in to
their own X account, in a window of its own (Windows) or a web page in the app (Android).
The session cookies X sets are kept in one file, in the app's own data folder, in the
Netscape format yt-dlp reads, and are loaded into every download and link check. The cookies
are domain-scoped (.x.com, .twitter.com), so no other site ever receives them.

The password never passes through VidGrab: the user types it into X's own page.
Sign out deletes the file (and the window's X cookies).
"""
from __future__ import annotations

import logging
import os
import time
from email.utils import parsedate_to_datetime

from .config import app_data_dir

log = logging.getLogger("vidgrab")

FILE_NAME = "x-cookies.txt"
LOGIN_URL = "https://x.com/i/flow/login"
DOMAINS = (".x.com", ".twitter.com")
# the cookie that proves the session; without it the file is no use
SESSION = "auth_token"


def path() -> str:
    return os.path.join(app_data_dir(), FILE_NAME)


def _is_x(domain: str) -> bool:
    d = (domain or "").lstrip(".").lower()
    return d in ("x.com", "twitter.com") or d.endswith((".x.com", ".twitter.com"))


def read_names(p: str | None = None) -> set:
    names = set()
    try:
        with open(p or path(), encoding="utf-8") as f:
            for line in f:
                if line.startswith("#") and not line.startswith("#HttpOnly_"):
                    continue
                parts = line.rstrip("\n").split("\t")
                if len(parts) == 7:
                    names.add(parts[5])
    except OSError:
        pass
    return names


def signed_in() -> bool:
    return SESSION in read_names()


def session_pair(cookies: list[dict]):
    """X's session cookie and the ct0 that must match it, or None until both are there."""
    found = {c.get("name"): c.get("value") for c in cookies or [] if _is_x(c.get("domain") or "x.com")}
    pair = (found.get(SESSION), found.get("ct0"))
    return pair if all(pair) else None


def _expiry(value) -> int:
    """Seconds since 1970 from a number or an HTTP date; a year from now when unknown."""
    if isinstance(value, (int, float)) and value > 0:
        return int(value)
    if isinstance(value, str) and value.strip():
        try:
            return int(parsedate_to_datetime(value).timestamp())
        except (TypeError, ValueError, OverflowError):
            pass
    return int(time.time()) + 365 * 86400


def save(cookies: list[dict]) -> bool:
    """cookies: dicts with name, value and optionally domain, path, expires, secure, httponly.
    Keeps X's own cookies only, written for both of X's names. True when the session is in it."""
    rows = {}
    for c in cookies or []:
        name, value = str(c.get("name") or ""), str(c.get("value") or "")
        if not name or not value or any(ch in name + value for ch in "\t\r\n"):
            continue
        if c.get("domain") and not _is_x(c["domain"]):
            continue
        for dom in DOMAINS:
            rows[(dom, name)] = (dom, c.get("path") or "/", bool(c.get("secure", True)),
                                 _expiry(c.get("expires")), name, value, bool(c.get("httponly")))
    if not any(name == SESSION for _, name in rows):
        return False
    lines = ["# Netscape HTTP Cookie File", "# VidGrab's X sign-in. Delete this file to sign out."]
    for dom, p, secure, exp, name, value, http_only in rows.values():
        lines.append("\t".join([("#HttpOnly_" if http_only else "") + dom, "TRUE", p,
                                "TRUE" if secure else "FALSE", str(exp), name, value]))
    tmp = path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path())
    return True


def sign_out() -> None:
    try:
        os.remove(path())
    except FileNotFoundError:
        pass


def load_into(cookiejar) -> bool:
    """Add the saved X session to a yt-dlp cookie jar (only X's domains get it). Never written
    back: yt-dlp saves a jar only to its own cookiefile, which this file is not."""
    p = path()
    if not os.path.isfile(p):
        return False
    try:
        cookiejar.load(p, ignore_discard=True, ignore_expires=True)
        return True
    except Exception as e:
        log.warning("the saved X sign-in could not be read: %s", e)
        return False
