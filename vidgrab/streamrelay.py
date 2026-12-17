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
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_lock = threading.Lock()
_server = None
_ROUTE_CAP = 400                   # routes kept at once; a long preview session used to grow forever
_routes: dict[str, dict] = {}      # key -> that stream's request headers (and allowed hosts)
_idle: list = []                   # curl_cffi sessions not in use: their connections stay open

_PASS_BACK = ("Content-Type", "Content-Range", "Accept-Ranges", "Last-Modified", "ETag")


def _note(what):
    """Why the relay refused the player, for the log (stderr): the player only sees a 502."""
    import sys
    import traceback
    print(f"relay: {what} request failed: {traceback.format_exc(limit=3)}", file=sys.stderr, flush=True)


def _diagnose(url):
    """For the log: what the host of `url` resolves to, and whether each address answers."""
    import socket
    import sys
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port or (443 if parts.scheme == "https" else 80)
        infos = socket.getaddrinfo(parts.hostname, port, type=socket.SOCK_STREAM)
    except Exception as e:
        print(f"relay: can't resolve {url[:80]}: {e}", file=sys.stderr, flush=True)
        return
    for fam, typ, proto, _, addr in infos:
        s = socket.socket(fam, typ, proto)
        s.settimeout(6)
        try:
            s.connect(addr)
            result = "connects"
        except OSError as e:
            result = f"fails ({e})"
        finally:
            s.close()
        print(f"relay: {parts.hostname} {addr[0]} port {port}: {result}", file=sys.stderr, flush=True)


_target = None


def browser_target() -> str:
    """The browser the relay passes for: the same one yt-dlp picks for the probe and the download
    (engine.probe / build_options use ImpersonateTarget(), i.e. yt-dlp's first choice).

    File hosts sign the stream link for the browser that opened the page. curl_cffi's own
    "chrome" is a newer Chrome than yt-dlp's pick, and LuluStream answered 403 to it on every
    stream request while the download, asking as yt-dlp's Chrome, got 200 (site check, Dec 13)."""
    global _target
    if _target is None:
        try:
            from yt_dlp.networking._curlcffi import CurlCFFIRH
            _target = next(iter(CurlCFFIRH._SUPPORTED_IMPERSONATE_TARGET_MAP.values()))
        except Exception as e:           # an older or newer yt-dlp without this table
            print(f"relay: yt-dlp's browser target unknown ({e}); using curl_cffi's Chrome",
                  file=sys.stderr, flush=True)
            _target = "chrome"
    return _target


class _PlainResponse:
    """The bits of a curl_cffi response the handler reads, over a urllib response."""

    def __init__(self, raw, url):
        self._raw = raw
        self.status_code = getattr(raw, "status", None) or raw.getcode()
        self.headers = raw.headers
        self.url = raw.geturl() or url

    def iter_content(self, chunk_size=64 * 1024):
        while True:
            chunk = self._raw.read(chunk_size)
            if not chunk:
                return
            yield chunk

    def close(self):
        self._raw.close()


class _PlainSession:
    """For a Python without curl_cffi (the phone): plain HTTPS with a browser's User-Agent.
    Enough for streams that need only their signature or headers carried along (Loom's
    signed pieces); not for hosts that check the browser itself."""

    def get(self, url, headers=None, stream=True, timeout=25, allow_redirects=True):
        h = dict(headers or {})
        if not any(k.lower() == "user-agent" for k in h):
            try:
                from yt_dlp.utils.networking import std_headers
                h["User-Agent"] = std_headers["User-Agent"]
            except Exception:
                pass
        req = urllib.request.Request(url, headers=h)
        try:
            raw = urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as e:    # 4xx/5xx: pass the answer on, as curl_cffi does
            raw = e
        return _PlainResponse(raw, url)

    def close(self):
        pass


def _take_session():
    """A session with a warm connection to the host if one is free (each new TLS handshake
    costs a second or more on these hosts); sessions aren't thread-safe, so one per request."""
    with _lock:
        if _idle:
            return _idle.pop()
    try:
        from curl_cffi import requests as creq
    except ImportError:
        return _PlainSession()
    return creq.Session(impersonate=browser_target())


def _give_back(s):
    with _lock:
        if len(_idle) < 6:
            _idle.append(s)
            return
    s.close()


def _store(key: str, value: dict) -> None:
    """Remember a route, dropping the oldest once there are too many."""
    with _lock:
        _routes[key] = value
        for old in list(_routes)[:-_ROUTE_CAP]:
            _routes.pop(old, None)


def _allow(key: str, url: str) -> None:
    """Record a host this route may fetch: the one it was handed out for, plus every host the
    site's own playlists point at (segments often sit on another host)."""
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if not host:
        return
    with _lock:
        route = _routes.get(key)
        if route is not None:
            route.setdefault("hosts", set()).add(host)


def _relay_url(key: str, url: str) -> str:
    _allow(key, url)
    return f"http://127.0.0.1:{_server.server_address[1]}/r/{key}?u={urllib.parse.quote(url, safe='')}"


def _with_query(url: str, extra: str) -> str:
    """`url` with the site's signing parameters added (yt-dlp's extra_param_to_segment_url):
    Loom signs only its playlist address, and every piece needs the same signature."""
    if not extra:
        return url
    parts = urllib.parse.urlsplit(url)
    have = dict(urllib.parse.parse_qsl(parts.query, keep_blank_values=True))
    have.update(urllib.parse.parse_qsl(extra, keep_blank_values=True))
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(have)))


def _rewrite_playlist(text: str, base: str, key: str) -> str:
    with _lock:
        extra = (_routes.get(key) or {}).get("extra", "")
    out = []
    for line in text.splitlines():
        s = line.strip()
        if s and not s.startswith("#"):
            out.append(_relay_url(key, _with_query(urllib.parse.urljoin(base, s), extra)))
        elif 'URI="' in s:       # EXT-X-KEY, EXT-X-MAP, EXT-X-MEDIA
            out.append(re.sub(r'URI="([^"]+)"',
                              lambda m: f'URI="{_relay_url(key, _with_query(urllib.parse.urljoin(base, m.group(1)), extra))}"',
                              line))
        else:
            out.append(line)
    return "\n".join(out) + "\n"


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):          # quiet
        pass

    def end_headers(self):
        # The window's own player reads playlists and pieces with fetch (hls.js) from a page
        # opened from disk; without these the browser hands it nothing. The relay listens on
        # 127.0.0.1 only and every route needs its random key, so "*" opens nothing new.
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Expose-Headers", "Content-Length, Content-Range, Accept-Ranges")
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Range, Content-Type")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _file(self, path):
        """A file on this computer, with byte ranges (the window's player seeks with them)."""
        import mimetypes
        import os
        try:
            size = os.path.getsize(path)
            f = open(path, "rb")
        except OSError:
            self.send_error(404)
            return
        try:
            start, end = 0, size - 1
            rng = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
            if rng and (rng.group(1) or rng.group(2)):
                if rng.group(1):
                    start = int(rng.group(1))
                    end = min(int(rng.group(2)), size - 1) if rng.group(2) else size - 1
                else:                                   # the last N bytes
                    start = max(0, size - int(rng.group(2)))
                if start >= size or start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            else:
                self.send_response(200)
            ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
            if path.lower().endswith((".mkv", ".mka")):
                ctype = "video/x-matroska"
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            self.end_headers()
            if self.command == "HEAD":
                return
            f.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = f.read(min(256 * 1024, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)
        except (ConnectionError, OSError):
            self.close_connection = True     # the player hung up (it seeks with new requests)
        finally:
            f.close()

    def do_HEAD(self):
        mf = re.match(r"/f/([A-Za-z0-9_-]+)$", self.path)
        route = _routes.get("f:" + mf.group(1)) if mf else None
        if route is None:
            self.send_error(404)
            return
        self._file(route["path"])

    def _mega(self, src):
        """Play an encrypted MEGA file: fetch the asked byte range, decrypt it, pass it on."""
        from . import mega
        size = int(src.get("filesize") or 0)
        start, end = 0, size - 1
        rng = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
        if rng and rng.group(1):
            start = int(rng.group(1))
            if rng.group(2):
                end = min(int(rng.group(2)), size - 1)
        if start >= size:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        key, nonce = mega.file_key(bytes.fromhex(src["mega_key"]))
        aligned = start - start % 16
        url = None
        try:
            with _lock:
                url = src.get("_mega_url")
            if not url:
                url = mega.fresh_url(src)
                with _lock:
                    src["_mega_url"] = url
            r = mega.open_range(f"{url}/{aligned}-{end}", timeout=25)
        except Exception:
            _note("MEGA")
            if url:
                _diagnose(url)
            with _lock:
                src.pop("_mega_url", None)          # maybe expired: the next request asks anew
            self.send_error(502)
            return
        ext = mega.ext_of(src.get("mega_name") or "") or src.get("ext") or "mp4"
        self.send_response(206 if rng else 200)
        self.send_header("Content-Type", "audio/" + ext if ext in mega.AUDIO_EXTS else "video/" + ext)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if rng:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        dec = mega.cipher_at(key, nonce, aligned)
        skip = start - aligned
        try:
            with r:
                while True:
                    block = r.read(64 * 1024)
                    if not block:
                        break
                    plain = dec.decrypt(block)
                    if skip:
                        plain, skip = plain[skip:], 0
                    self.wfile.write(plain)
        except (ConnectionError, OSError):
            pass

    def _abyss(self, fmt):
        """Play an Abyss file: its parts as one file, with the encrypted start decrypted."""
        from . import abyss
        size = int(fmt["filesize"])
        start, end = 0, size - 1
        rng = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
        if rng and rng.group(1):
            start = int(rng.group(1))
            if rng.group(2):
                end = min(int(rng.group(2)), size - 1)
        if start >= size:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = abyss.read_range(fmt, start, end)
        try:
            first = next(body, b"")         # fail before the headers if the server refuses
        except Exception:
            _note("Abyss")
            body.close()
            self.send_error(502)
            return
        self.send_response(206 if rng else 200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if rng:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        try:
            self.wfile.write(first)
            for block in body:
                self.wfile.write(block)
        except Exception:
            self.close_connection = True     # the player hung up, or the server dropped us
        finally:
            body.close()

    def _transcode(self, route):
        """Play a video the device can't decode (vidgrab.playable): ffmpeg converts it as it
        streams, as MPEG-TS. No seeking: the preview plays from the start."""
        import subprocess
        from . import engine, playable
        ff = engine.find_ffmpeg()
        if not ff:
            self.send_error(502)
            return
        proc = subprocess.Popen(playable.live_command(ff, route["url"], route["headers"], route.get("audio")),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                creationflags=playable._NO_WINDOW)
        try:
            first = proc.stdout.read(188 * 64)
            if not first:
                err = proc.stderr.read().decode("utf-8", "replace")[-400:]
                print(f"relay: live conversion failed: {err}", file=__import__("sys").stderr, flush=True)
                self.send_error(502)
                return
            self.send_response(200)
            self.send_header("Content-Type", "video/mp2t")
            self.send_header("Connection", "close")
            self.close_connection = True
            self.end_headers()
            self.wfile.write(first)
            while True:
                chunk = proc.stdout.read(64 * 1024)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except (ConnectionError, OSError):
            pass                         # the player hung up
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()

    def _plain(self, route):
        """Pass a file through with Python's own HTTP (byte ranges kept), for ffmpeg: on Android
        its own connections time out where Python's work."""
        req = urllib.request.Request(route["url"], headers=route["headers"])
        if self.headers.get("Range"):
            req.add_header("Range", self.headers["Range"])
        try:
            r = urllib.request.urlopen(req, timeout=25)
        except urllib.error.HTTPError as e:
            self.send_error(e.code)
            return
        except Exception:
            _note("pass-through")
            self.send_error(502)
            return
        try:
            self.send_response(r.status)
            for h in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
                if r.headers.get(h):
                    self.send_header(h, r.headers[h])
            if not r.headers.get("Content-Length"):
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()
            while True:
                chunk = r.read(64 * 1024)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except (ConnectionError, OSError):
            pass                         # ffmpeg hung up (it seeks with new requests)
        finally:
            r.close()

    def do_GET(self):
        mf = re.match(r"/f/([A-Za-z0-9_-]+)$", self.path)
        if mf:
            route = _routes.get("f:" + mf.group(1))
            if route is None:
                self.send_error(404)
            else:
                self._file(route["path"])
            return
        mp = re.match(r"/p/([A-Za-z0-9_-]+)$", self.path)
        if mp:
            route = _routes.get("p:" + mp.group(1))
            if route is None:
                self.send_error(404)
            else:
                self._plain(route)
            return
        mt = re.match(r"/t/([A-Za-z0-9_-]+)$", self.path)
        if mt:
            route = _routes.get("t:" + mt.group(1))
            if route is None:
                self.send_error(404)
            else:
                self._transcode(route)
            return
        ma = re.match(r"/a/([A-Za-z0-9_-]+)$", self.path)
        if ma:
            fmt = _routes.get("a:" + ma.group(1))
            if fmt is None:
                self.send_error(404)
            else:
                self._abyss(fmt)
            return
        mm = re.match(r"/m/([A-Za-z0-9_-]+)$", self.path)
        if mm:
            src = _routes.get("m:" + mm.group(1))
            if src is None:
                self.send_error(404)
            else:
                self._mega(src)
            return
        m = re.match(r"/r/([A-Za-z0-9_-]+)\?u=(.+)$", self.path)
        route = _routes.get(m.group(1)) if m else None
        if route is None:
            self.send_error(404)
            return
        key, url = m.group(1), urllib.parse.unquote(m.group(2))
        # Only the host this stream was handed out for, and the hosts its own playlists point at.
        # The address comes from the query string, so an unchecked one turns the relay into an
        # open proxy that carries the user's cookies.
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        with _lock:
            allowed = set(route.get("hosts") or ())
        if host not in allowed:
            self.send_error(403)
            return
        req = dict(route.get("headers") or {})
        playlist_path = urllib.parse.urlsplit(url).path.endswith(".m3u8")
        if self.headers.get("Range") and not playlist_path:   # playlists are always fetched whole
            req["Range"] = self.headers["Range"]
        session = _PlainSession() if route.get("plain") else _take_session()
        try:
            r = session.get(url, headers=req, stream=True, timeout=25, allow_redirects=True)
        except Exception:
            _note("relay")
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


def wrap(url: str, headers: dict, extra: str = "", plain: bool = False) -> str:
    """A 127.0.0.1 URL that plays `url` through the relay with the given request headers.
    extra: query parameters every piece of an HLS stream needs (see _with_query).
    plain: ask with Python's own HTTP and every header the site gave (its User-Agent too), the
    way mpv asked for an ordinary stream; the window's own player can't send those headers."""
    _ensure()
    key = secrets.token_urlsafe(8)
    if plain:
        h = {k: v for k, v in (headers or {}).items() if k.lower() not in ("accept-encoding", "range", "host")}
        _store(key, {"headers": h, "hosts": set(), "extra": extra or "", "plain": True})
        return _relay_url(key, url)
    # Only who-is-asking headers. curl_cffi sends Chrome's own User-Agent, Accept and Sec-Fetch-*
    # to match its TLS; adding yt-dlp's page-visit ones (Accept: text/html, Sec-Fetch-Mode:
    # navigate) on top makes LuluStream's video server answer 403.
    # Accept-Language stays: LuluStream signs the stream for the page visit's language (see
    # extractors._UA_PAGE_HEADERS), and yt-dlp's download sends it too.
    keep = ("referer", "origin", "cookie", "authorization", "accept-language")
    clean = {k: v for k, v in (headers or {}).items() if k.lower() in keep}
    _store(key, {"headers": clean, "hosts": set(), "extra": extra or ""})
    return _relay_url(key, url)      # also records the host it was handed out for

def wrap_mega(fmt: dict) -> str:
    """A 127.0.0.1 URL that plays a MEGA file (a format from the MEGA extractor), decrypted."""
    _ensure()
    key = secrets.token_urlsafe(8)
    _store("m:" + key, {k: fmt.get(k) for k in
                        ("mega_handle", "mega_key", "mega_folder", "filesize", "ext")})
    return f"http://127.0.0.1:{_server.server_address[1]}/m/{key}"


def wrap_abyss(fmt: dict) -> str:
    """A 127.0.0.1 URL that plays an Abyss file (a format from the Abyss extractor), decrypted."""
    _ensure()
    key = secrets.token_urlsafe(8)
    _store("a:" + key, {k: fmt.get(k) for k in
                        ("filesize", "abyss_base", "abyss_part", "abyss_referer")})
    return f"http://127.0.0.1:{_server.server_address[1]}/a/{key}"


def _wrap_plain(url: str, headers: dict) -> str:
    """A 127.0.0.1 URL serving `url` through Python's HTTP (see _Handler._plain)."""
    _ensure()
    key = secrets.token_urlsafe(8)
    _store("p:" + key, {"url": url, "headers": dict(headers or {})})
    return f"http://127.0.0.1:{_server.server_address[1]}/p/{key}"


def wrap_transcode(url: str, headers: dict, audio_url: str | None = None) -> str:
    """A 127.0.0.1 URL that plays `url` converted to ordinary H.264 (for decoders that refuse it).
    ffmpeg reads the file through the relay too (Python's HTTP, with the site's headers)."""
    _ensure()
    local = f"http://127.0.0.1:{_server.server_address[1]}/"

    def via_relay(u):
        return u if not u or u.startswith(local) else _wrap_plain(u, headers)

    src, audio = via_relay(url), via_relay(audio_url)     # (they take the lock themselves)
    key = secrets.token_urlsafe(8)
    _store("t:" + key, {"url": src, "headers": {}, "audio": audio})
    return f"http://127.0.0.1:{_server.server_address[1]}/t/{key}"


def wrap_file(path: str) -> str:
    """A 127.0.0.1 URL serving a file on this computer to the window's own player."""
    _ensure()
    key = secrets.token_urlsafe(8)
    _store("f:" + key, {"path": path})
    return f"http://127.0.0.1:{_server.server_address[1]}/f/{key}"
