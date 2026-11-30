"""Updates from GitHub Releases.

A release is tagged vX.Y.Z and carries VidGrab-X.Y.Z-win64.zip: the dist\\VidGrab folder.
Installing downloads and unpacks it, then a small script waits for VidGrab to close, copies the
new files over the install folder and starts the new version.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass

from . import APP_NAME, APP_VERSION, GITHUB_REPO

API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{GITHUB_REPO}/releases/latest"
_HEADERS = {"User-Agent": f"{APP_NAME}/{APP_VERSION}", "Accept": "application/vnd.github+json"}


@dataclass
class Release:
    version: str
    notes: str
    asset_url: str | None
    asset_size: int
    page: str


def _parse(v: str) -> tuple:
    return tuple(int(n) for n in re.findall(r"\d+", v)[:3]) or (0,)


def is_newer(remote: str, local: str = APP_VERSION) -> bool:
    return _parse(remote) > _parse(local)


def latest(timeout: float = 10) -> Release:
    """The newest published release. Raises on network or API errors."""
    req = urllib.request.Request(API, headers=_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.load(r)
    asset = next((a for a in data.get("assets", []) if a["name"].lower().endswith("-win64.zip")), None)
    return Release(
        version=data.get("tag_name", "").lstrip("vV"),
        notes=(data.get("body") or "").strip(),
        asset_url=asset["browser_download_url"] if asset else None,
        asset_size=asset["size"] if asset else 0,
        page=data.get("html_url") or RELEASES_PAGE,
    )


def check() -> Release | None:
    """The latest release if it is newer than this copy, else None."""
    rel = latest()
    return rel if rel.version and is_newer(rel.version) else None


def install_dir() -> str | None:
    """The folder VidGrab.exe runs from, when it is a packaged build we can write to."""
    if not getattr(sys, "frozen", False):
        return None
    folder = os.path.dirname(sys.executable)
    try:
        probe = os.path.join(folder, ".vidgrab-write-test")
        with open(probe, "w"):
            pass
        os.remove(probe)
    except OSError:
        return None
    return folder


def can_self_update() -> bool:
    return install_dir() is not None


def download(rel: Release, progress=None) -> str:
    """Download and unpack the release; returns the folder holding the new VidGrab.exe."""
    work = os.path.join(tempfile.gettempdir(), f"{APP_NAME}-update")
    os.makedirs(work, exist_ok=True)
    zpath = os.path.join(work, f"{APP_NAME}-{rel.version}.zip")
    req = urllib.request.Request(rel.asset_url, headers={"User-Agent": _HEADERS["User-Agent"]})
    with urllib.request.urlopen(req, timeout=30) as r, open(zpath, "wb") as f:
        total = int(r.headers.get("Content-Length") or rel.asset_size or 0)
        done = 0
        while chunk := r.read(256 * 1024):
            f.write(chunk)
            done += len(chunk)
            if progress and total:
                progress(done / total)
    out = os.path.join(work, rel.version)
    if os.path.isdir(out):
        subprocess.run(["cmd", "/c", "rmdir", "/s", "/q", out], creationflags=0x08000000)
    with zipfile.ZipFile(zpath) as z:
        z.extractall(out)
    os.remove(zpath)
    # the zip holds a VidGrab folder; accept a flat zip too
    for cand in (os.path.join(out, APP_NAME), out):
        if os.path.isfile(os.path.join(cand, f"{APP_NAME}.exe")):
            return cand
    raise RuntimeError("The update package doesn't contain VidGrab.exe")


def apply(new_dir: str) -> None:
    """Start the swap script. The caller must quit right after so the files can be replaced."""
    dest = install_dir()
    if not dest:
        raise RuntimeError("VidGrab can't update itself from this folder")
    exe = os.path.join(dest, f"{APP_NAME}.exe")
    script = os.path.join(tempfile.gettempdir(), f"{APP_NAME}-update", "apply-update.cmd")
    log = os.path.join(tempfile.gettempdir(), f"{APP_NAME}-update", "update.log")
    with open(script, "w", encoding="utf-8") as f:
        f.write(f"""@echo off
chcp 65001 >nul
rem wait for VidGrab (pid {os.getpid()}) to close
:wait
tasklist /fi "PID eq {os.getpid()}" 2>nul | find "{os.getpid()}" >nul && (ping -n 2 127.0.0.1 >nul & goto wait)
robocopy "{new_dir}\\_internal" "{dest}\\_internal" /MIR /R:5 /W:1 /NFL /NDL /NP > "{log}"
robocopy "{new_dir}" "{dest}" "{APP_NAME}.exe" /R:5 /W:1 /NFL /NDL /NP >> "{log}"
start "" "{exe}"
rmdir /s /q "{os.path.dirname(new_dir) if os.path.basename(new_dir) == APP_NAME else new_dir}"
(goto) 2>nul & del "%~f0"
""")
    # CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW: a hidden console the copy tools share
    subprocess.Popen(["cmd", "/c", script], creationflags=0x00000200 | 0x08000000,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     close_fds=True, cwd=tempfile.gettempdir())
