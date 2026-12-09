"""An update is code that runs on the user's machine: these pin the checks around it.

Nothing here needs the network. The redirect cap is exercised by handing the resolver a
fake opener that always answers 302, which is exactly what a hostile or broken host does.
"""
import hashlib
import pathlib
import sys
import urllib.error

import pytest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from vidgrab import updater  # noqa: E402


def test_plain_http_is_refused():
    with pytest.raises(ValueError):
        updater._require_https("http://github.com/x.zip")
    with pytest.raises(ValueError):
        updater._require_https("ftp://example.com/x.zip")
    with pytest.raises(ValueError):
        updater._require_https("")
    updater._require_https("https://github.com/x.zip")   # no raise


def test_resolver_never_falls_back_to_http():
    with pytest.raises(ValueError):
        updater._resolve_final_url("http://objects.githubusercontent.com/x.zip")


def test_redirect_chain_is_capped(monkeypatch):
    hops = []

    class Fake:
        def open(self, req, timeout=None):
            hops.append(req.full_url)
            raise urllib.error.HTTPError(req.full_url, 302, "Found",
                                         {"Location": "https://example.com/next"}, None)

    monkeypatch.setattr(updater, "_NO_REDIRECT", Fake())
    with pytest.raises(ValueError):
        updater._resolve_final_url("https://example.com/start")
    assert len(hops) == updater._MAX_REDIRECTS + 1


def test_a_redirect_to_http_is_refused(monkeypatch):
    class Fake:
        def open(self, req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 302, "Found",
                                         {"Location": "http://evil.example.com/x.zip"}, None)

    monkeypatch.setattr(updater, "_NO_REDIRECT", Fake())
    with pytest.raises(ValueError):
        updater._resolve_final_url("https://example.com/start")


def test_parse_sha256sums():
    digest = "a" * 64
    text = f"{'b' * 64}  VidGrab-1.0-win64.zip\n{digest} *./VidGrab-2.0-win64.zip\n"
    assert updater.parse_sha256sums(text, "VidGrab-2.0-win64.zip") == digest
    assert updater.parse_sha256sums(text, "VidGrab-3.0-win64.zip") is None
    assert updater.parse_sha256sums("nonsense line", "x.zip") is None


def test_verify_sha256(tmp_path):
    f = tmp_path / "pkg.zip"
    f.write_bytes(b"hello update")
    good = hashlib.sha256(b"hello update").hexdigest()
    updater.verify_sha256(str(f), good)                 # no raise
    with pytest.raises(RuntimeError):
        updater.verify_sha256(str(f), "0" * 64)


def test_a_release_without_a_checksum_is_refused():
    rel = updater.Release(version="9.9.9", notes="", asset_url="https://x/y.zip",
                          asset_size=1, page="https://x")
    with pytest.raises(RuntimeError):
        updater._published_sha256(rel, "y.zip")
