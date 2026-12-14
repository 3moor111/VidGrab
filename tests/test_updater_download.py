"""The Windows update download: checksum lookup by the asset's own name, and the
several-connection download with resume, expiry of the file host's address and a host
without ranges. A local HTTP server stands in for GitHub's file host."""
from __future__ import annotations

import hashlib
import http.server
import io
import json
import os
import re
import threading
import zipfile

import pytest

from vidgrab import updater


def _zip_bytes(size: int) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        z.writestr("VidGrab/VidGrab.exe", b"exe")
        z.writestr("VidGrab/_internal/blob.bin", os.urandom(size))
    return buf.getvalue()


class Host:
    """Serves /<path> files with optional Range support; counts the ranges asked for."""

    def __init__(self, files: dict[str, bytes], ranges: bool = True, refuse: set[str] | None = None):
        self.files, self.ranges, self.refuse = files, ranges, refuse or set()
        self.asked: list[tuple[str, str | None]] = []
        host = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                path = self.path.lstrip("/")
                rng = self.headers.get("Range")
                host.asked.append((path, rng))
                if path in host.refuse:
                    self.send_response(403); self.end_headers(); return
                data = host.files.get(path)
                if data is None:
                    self.send_response(404); self.end_headers(); return
                m = re.match(r"bytes=(\d+)-(\d*)", rng or "")
                if host.ranges and m:
                    a = int(m.group(1)); b = int(m.group(2)) if m.group(2) else len(data) - 1
                    body = data[a:b + 1]
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {a}-{a + len(body) - 1}/{len(data)}")
                else:
                    body = data
                    self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}/"

    def close(self):
        self.srv.shutdown()


@pytest.fixture
def small_pieces(monkeypatch, tmp_path):
    monkeypatch.setattr(updater, "_PAR_MIN", 64 * 1024)
    monkeypatch.setattr(updater, "_PAR_PIECE", 64 * 1024)
    monkeypatch.setattr(updater, "_CHUNK", 16 * 1024)
    monkeypatch.setattr(updater, "_backoff", lambda n: 0)
    monkeypatch.setattr(updater.tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(updater.subprocess, "run", lambda *a, **k: None)
    return tmp_path


def _release(host: Host, zname: str, version: str = "9.9.9") -> updater.Release:
    return updater.Release(version=version, notes="", asset_url=host.base + zname,
                           asset_size=len(host.files[zname]), page="", sums_url=host.base + "SHA256SUMS.txt",
                           asset_name=zname)


def _sums(*lines: tuple[bytes, str]) -> bytes:
    return "".join(f"{hashlib.sha256(d).hexdigest()}  {n}\r\n" for d, n in lines).encode()


def test_checksum_is_found_under_the_assets_own_name(small_pieces, monkeypatch):
    data = _zip_bytes(600_000)
    host = Host({"VidGrab-9.9.9-win64.zip": data,
                 "SHA256SUMS.txt": _sums((data, "VidGrab-9.9.9-win64.zip"))})
    monkeypatch.setattr(updater, "_resolve_final_url", lambda u, timeout=10: u)
    try:
        out = updater.download(_release(host, "VidGrab-9.9.9-win64.zip"))
        assert os.path.isfile(os.path.join(out, "VidGrab.exe"))
        ranged = [r for p, r in host.asked if p.endswith(".zip") and r and r != "bytes=0-0"]
        assert len(ranged) == len(updater._pieces(len(data)))      # every piece once, in parallel
    finally:
        host.close()


def test_an_old_checksum_file_with_the_local_name_still_works(small_pieces, monkeypatch):
    data = _zip_bytes(200_000)
    host = Host({"VidGrab-9.9.9-win64.zip": data, "SHA256SUMS.txt": _sums((data, "VidGrab-9.9.9.zip"))})
    monkeypatch.setattr(updater, "_resolve_final_url", lambda u, timeout=10: u)
    try:
        assert updater.download(_release(host, "VidGrab-9.9.9-win64.zip"))
    finally:
        host.close()


def test_a_dropped_download_resumes_only_the_missing_pieces(small_pieces, monkeypatch):
    data = _zip_bytes(600_000)
    name = "VidGrab-9.9.9-win64.zip"
    host = Host({name: data, "SHA256SUMS.txt": _sums((data, name))})
    monkeypatch.setattr(updater, "_resolve_final_url", lambda u, timeout=10: u)
    work = os.path.join(str(small_pieces), "VidGrab-update")
    os.makedirs(work)
    part = os.path.join(work, "VidGrab-9.9.9.zip.part")
    pieces = updater._pieces(len(data))
    have = {0, 2, 3}
    with open(part, "wb") as f:
        f.truncate(len(data))
        for i in have:
            f.seek(pieces[i][0]); f.write(data[pieces[i][0]:pieces[i][1]])
    with open(part + updater._PIECES_EXT, "w") as f:
        json.dump({"total": len(data), "piece": updater._PAR_PIECE, "done": sorted(have)}, f)
    try:
        assert updater.download(_release(host, name))
        asked = {r for p, r in host.asked if p == name and r != "bytes=0-0"}
        for i in have:
            assert f"bytes={pieces[i][0]}-{pieces[i][1] - 1}" not in asked
        assert len(asked) == len(pieces) - len(have)
        assert not os.path.exists(part + updater._PIECES_EXT)
    finally:
        host.close()


def test_an_expired_file_host_address_is_renewed(small_pieces, monkeypatch):
    data = _zip_bytes(300_000)
    name = "VidGrab-9.9.9-win64.zip"
    host = Host({name: data, "fresh/" + name: data, "SHA256SUMS.txt": _sums((data, name))})
    calls = []

    def resolve(u, timeout=10):
        calls.append(u)
        if u.endswith(name) and len([c for c in calls if c.endswith(name)]) == 1:
            return u                       # first answer: the address that will "expire"
        return u.replace(name, "fresh/" + name) if u.endswith(name) else u

    monkeypatch.setattr(updater, "_resolve_final_url", resolve)
    real = updater._ranged

    def ranged(url, start, end):           # the old address works for the probe, then expires
        if not url.endswith("fresh/" + name) and start > 0:
            host.refuse.add(name)
        return real(url, start, end)

    monkeypatch.setattr(updater, "_ranged", ranged)
    try:
        assert updater.download(_release(host, name))
        assert any(p == "fresh/" + name for p, _ in host.asked)
    finally:
        host.close()


def test_a_host_without_ranges_falls_back_to_one_connection(small_pieces, monkeypatch):
    data = _zip_bytes(300_000)
    name = "VidGrab-9.9.9-win64.zip"
    host = Host({name: data, "SHA256SUMS.txt": _sums((data, name))}, ranges=False)
    monkeypatch.setattr(updater, "_resolve_final_url", lambda u, timeout=10: u)
    try:
        assert updater.download(_release(host, name))
        assert not any(f.endswith(updater._PIECES_EXT) for f in os.listdir(os.path.join(str(small_pieces), "VidGrab-update")))
    finally:
        host.close()


def test_progress_is_reported_from_the_calling_thread(small_pieces, monkeypatch):
    data = _zip_bytes(400_000)
    name = "VidGrab-9.9.9-win64.zip"
    host = Host({name: data, "SHA256SUMS.txt": _sums((data, name))})
    monkeypatch.setattr(updater, "_resolve_final_url", lambda u, timeout=10: u)
    seen = []
    me = threading.get_ident()
    try:
        updater.download(_release(host, name), progress=lambda f: seen.append((f, threading.get_ident())))
        assert seen and all(t == me for _f, t in seen)
        assert max(f for f, _t in seen) == pytest.approx(1.0)
        assert all(0 <= f <= 1 for f, _t in seen)
    finally:
        host.close()
