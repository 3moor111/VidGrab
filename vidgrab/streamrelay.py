"""Local relay that lets the preview player stream from file hosts (LuluStream, DoodStream…).

Those hosts refuse any client that doesn't look like a real browser at the TLS level, on every
video piece. Downloads pass that check through yt-dlp's impersonation; libmpv can't. So the
player asks this relay (127.0.0.1 only) and the relay fetches each request with curl_cffi posing
as Chrome, with the page's Referer/Origin. HLS playlists are rewritten so every segment, key
and sub-playlist also comes back through the relay.
"""
from __future__ import annotations

import re
import secrets
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_lock = threading.Lock()
_server = None
_routes: dict[str, dict] = {}      # key -> request headers for that stream
_idle: list = []                   # curl_cffi sessions not in use: their connections stay open

_PASS_BACK = ("Content-Type", "Content-Range", "Accept-Ranges", "Last-Modified", "ETag")


def _take_session():
    """A session with a warm connection to the host if one is free (each new TLS handshake
    costs a second or more on these hosts); sessions aren't thread-safe, so one per request."""
    with _lock:
        if _idle:
            return _idle.pop()
    from curl_cffi import requests as creq
    return creq.Session(impersonate="chrome")


def _give_back(s):
    with _lock:
        if len(_idle) < 6:
            _idle.append(s)
            return
    s.close()


def _relay_url(key: str, url: str) -> str:
    return f"http://127.0.0.1:{_server.server_address[1]}/r/{key}?u={urllib.parse.quote(url, safe='')}"


def _rewrite_playlist(text: str, base: str, key: str) -> str:
    out = []
    for line in text.splitlines():
        s = line.strip()
        if s and not s.startswith("#"):
            out.append(_relay_url(key, urllib.parse.urljoin(base, s)))
        elif 'URI="' in s:       # EXT-X-KEY, EXT-X-MAP, EXT-X-MEDIA
            out.append(re.sub(r'URI="([^"]+)"',
                              lambda m: f'URI="{_relay_url(key, urllib.parse.urljoin(base, m.group(1)))}"', line))
        else:
            out.append(line)
    return "\n".join(out) + "\n"


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):          # quiet
        pass

    def do_GET(self):
        m = re.match(r"/r/([A-Za-z0-9_-]+)\?u=(.+)$", self.path)
        headers = _routes.get(m.group(1)) if m else None
        if headers is None:
            self.send_error(404)
            return
        key, url = m.group(1), urllib.parse.unquote(m.group(2))
        req = dict(headers)
        playlist_path = urllib.parse.urlsplit(url).path.endswith(".m3u8")
        if self.headers.get("Range") and not playlist_path:   # playlists are always fetched whole
            req["Range"] = self.headers["Range"]
        session = _take_session()
        try:
            r = session.get(url, headers=req, stream=True, timeout=25, allow_redirects=True)
        except Exception:
            session.close()
            self.send_error(502)
            return
        finished = False
        try:
            ctype = (r.headers.get("Content-Type") or "").lower()
            looks_hls = "mpegurl" in ctype or playlist_path
            if looks_hls and r.status_code < 300:
                body = b"".join(r.iter_content())
                if body.lstrip().startswith(b"#EXTM3U"):
                    body = _rewrite_playlist(body.decode("utf-8", "replace"), r.url or url, key).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.apple.mpegurl")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                finished = True
                return
            self.send_response(r.status_code)
            for h in _PASS_BACK:
                if r.headers.get(h):
                    self.send_header(h, r.headers[h])
            # curl_cffi hands over decoded bytes, so a compressed body's length would be wrong
            length = r.headers.get("Content-Length")
            if length and not r.headers.get("Content-Encoding"):
                self.send_header("Content-Length", length)
            else:
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()
            for chunk in r.iter_content(chunk_size=64 * 1024):
                self.wfile.write(chunk)
            finished = True
        except (ConnectionError, OSError):
            pass                         # the player hung up (seek, quality change, close)
        finally:
            try:
                r.close()
            except Exception:
                pass
            if finished:
                _give_back(session)
            else:
                session.close()


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass                             # the player drops connections on every seek: not an error


def _ensure():
    global _server
    with _lock:
        if _server is None:
            _server = _Server(("127.0.0.1", 0), _Handler)
            threading.Thread(target=_server.serve_forever, daemon=True, name="stream-relay").start()


def wrap(url: str, headers: dict) -> str:
    """A 127.0.0.1 URL that plays `url` through the relay with the given request headers."""
    _ensure()
    key = secrets.token_urlsafe(8)
    # Only who-is-asking headers. curl_cffi sends Chrome's own User-Agent, Accept and Sec-Fetch-*
    # to match its TLS; adding yt-dlp's page-visit ones (Accept: text/html, Sec-Fetch-Mode:
    # navigate) on top makes LuluStream's video server answer 403.
    keep = ("referer", "origin", "cookie", "authorization")
    clean = {k: v for k, v in (headers or {}).items() if k.lower() in keep}
    with _lock:
        _routes[key] = clean
    return _relay_url(key, url)
