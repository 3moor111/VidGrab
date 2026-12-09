"""The browser extension's way into the app, and nothing else's.

The extension lives in Chrome or Edge. It needs two things from the desktop app: the real
qualities of the video in the open tab, and a way to put that video in the download queue.
This module is that door: a small HTTP server on 127.0.0.1, a pairing code the window shows,
and a token the extension keeps.

Why it is shaped this way (the lessons the relay taught):

  * 127.0.0.1 only. Nothing on the network, and nothing on another machine, can reach it.
  * Every request after pairing carries a token, and the token travels in a header a web page
    cannot set without a preflight we refuse. So a random site open in the same browser cannot
    queue a download, and cannot read an answer either: only extension origins get CORS headers,
    and an http/https Origin is refused before anything else happens.
  * The pairing code is six digits, expires when the app closes, is rate limited (five wrong
    tries locks pairing for five minutes), and a new one can be made at any time.
  * The URL is checked, not trusted: http/https only, no userinfo, no loopback or private
    address (resolved, so a name pointing at 192.168.x.x is refused too), bounded length,
    bounded body, one probe at a time.
  * Four endpoints, no file access, no settings, no path and no command line from outside.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import re
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

PORTS = range(8731, 8741)          # the extension tries these in order; the first free one wins
MAX_BODY = 64 * 1024
DRAIN_LIMIT = 1024 * 1024    # a too-large body up to this size is read and dropped, so the sender gets the 413
MAX_URL = 2048
MAX_TOKENS = 8                     # Chrome + Edge + a reinstall; older ones fall off
PAIR_TRIES = 5                     # wrong codes before pairing locks
PAIR_LOCK = 300.0                  # seconds the lock lasts
PROBE_TIMEOUT = 90.0
MAX_CONNECTIONS = 4
DOWNLOADS_PER_MINUTE = 20

_QUALITY = re.compile(r"^(?:best|\d{2,4})$")
_EXTENSION_ORIGIN = ("chrome-extension://", "moz-extension://", "safari-web-extension://")
_BAD_HOSTS = ("localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback")
_BAD_SUFFIX = (".local", ".internal", ".localhost", ".home.arpa", ".lan")
_HOST_CACHE: dict[str, tuple[float, bool]] = {}
_HOST_CACHE_TTL = 60.0


class BridgeError(Exception):
    """A request the bridge refuses, with the code the extension shows as its own Arabic text."""

    def __init__(self, code: str, status: int = 400, message: str = ""):
        super().__init__(code)
        self.code = code
        self.status = status
        self.message = message


def _public_ip(text: str) -> bool:
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return False
    return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
                or ip.is_reserved or ip.is_unspecified)


def host_is_public(host: str) -> bool:
    """False for localhost, a private/link-local literal, or a name that resolves to one."""
    host = (host or "").strip().lower().rstrip(".")
    if not host or host in _BAD_HOSTS or host.endswith(_BAD_SUFFIX):
        return False
    try:                                    # a literal address: no lookup needed
        ipaddress.ip_address(host)
        return _public_ip(host)
    except ValueError:
        pass
    now = time.monotonic()
    hit = _HOST_CACHE.get(host)
    if hit and now - hit[0] < _HOST_CACHE_TTL:
        return hit[1]
    ok = True
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError:
        ok = False                          # a name that does not resolve is not worth probing
    else:
        ok = bool(infos) and all(_public_ip(info[4][0]) for info in infos)
    _HOST_CACHE[host] = (now, ok)
    return ok


def safe_url(url: str) -> str:
    """The URL, if it is an http(s) address on the public internet. Raises BridgeError."""
    url = (url or "").strip()
    if not url or len(url) > MAX_URL:
        raise BridgeError("bad_url")
    try:
        parts = urlsplit(url)
    except ValueError:
        raise BridgeError("bad_url")
    if parts.scheme not in ("http", "https"):
        raise BridgeError("bad_url")
    if not parts.hostname or parts.username or parts.password:
        raise BridgeError("bad_url")
    if not host_is_public(parts.hostname):
        raise BridgeError("bad_url")
    return url


class Bridge:
    """Runs the local server. `probe`, `queue` and `info` are the app's own functions."""

    def __init__(self, settings: dict, probe, queue, info, save=None, ports=None):
        self.settings = settings
        self.probe = probe          # url -> the dict engine.probe() returns
        self.queue = queue          # {"url","mode","quality"} -> job id
        self.info = info            # () -> {"app","version","test","language"}
        self.save = save            # () -> None, persists settings
        self.port: int | None = None
        self._ports = list(ports) if ports else list(PORTS)
        self._srv: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._probe_lock = threading.Lock()
        self._pair_tries: list[float] = []
        self._pair_locked_until = 0.0
        self._downloads: list[float] = []
        self._tokens = [t for t in (settings.get("bridge_tokens") or [])
                        if isinstance(t, dict) and isinstance(t.get("token"), str) and t["token"]]
        self.code = self.new_code()

    # --- lifecycle ---------------------------------------------------------------------------
    def start(self) -> int | None:
        """Bind the first free port. None when every port in the range is taken."""
        if self._srv:
            return self.port
        for port in self._ports:
            try:
                srv = _Server(("127.0.0.1", port), _Handler)
            except OSError:
                continue
            srv.bridge = self
            self._srv, self.port = srv, srv.server_address[1]
            self._thread = threading.Thread(target=srv.serve_forever, name="vidgrab-bridge", daemon=True)
            self._thread.start()
            self.settings["bridge_port"] = self.port
            log.info("browser extension bridge on 127.0.0.1:%s", self.port)
            return self.port
        log.warning("browser extension bridge: no free port in %s", self._ports)
        return None

    def stop(self) -> None:
        if self._srv:
            self._srv.shutdown()
            self._srv.server_close()
            self._srv = None
        self.port = None

    @property
    def running(self) -> bool:
        return self._srv is not None

    @property
    def paired(self) -> bool:
        return bool(self._tokens)

    # --- pairing -----------------------------------------------------------------------------
    def new_code(self) -> str:
        self.code = f"{secrets.randbelow(1_000_000):06d}"
        self._pair_tries.clear()
        self._pair_locked_until = 0.0
        return self.code

    def pair(self, code: str, label: str = "") -> str:
        now = time.monotonic()
        if now < self._pair_locked_until:
            raise BridgeError("locked", 429, f"{int(self._pair_locked_until - now)}s")
        self._pair_tries = [t for t in self._pair_tries if now - t < PAIR_LOCK]
        if len(self._pair_tries) >= PAIR_TRIES:
            self._pair_locked_until = now + PAIR_LOCK
            log.warning("browser extension bridge: pairing locked after %s wrong codes", len(self._pair_tries))
            raise BridgeError("locked", 429, f"{int(PAIR_LOCK)}s")
        if not isinstance(code, str) or not secrets.compare_digest(code.strip(), self.code):
            self._pair_tries.append(now)
            log.info("browser extension bridge: wrong pairing code (%s/%s)", len(self._pair_tries), PAIR_TRIES)
            raise BridgeError("wrong_code", 401)
        token = secrets.token_urlsafe(32)
        self._tokens.append({"token": token, "label": (label or "browser")[:40], "added": int(time.time())})
        del self._tokens[:-MAX_TOKENS]
        self.settings["bridge_tokens"] = self._tokens
        self._persist()
        log.info("browser extension bridge: paired with %s", (label or "browser")[:40])
        return token

    def unpair_all(self) -> None:
        self._tokens = []
        self.settings["bridge_tokens"] = []
        self._persist()
        self.new_code()

    def _persist(self) -> None:
        if self.save:
            try:
                self.save()
            except Exception:
                log.exception("saving the paired browsers failed")

    # --- requests ----------------------------------------------------------------------------
    def _authorized(self, token: str | None) -> bool:
        if not token:
            return False
        return any(secrets.compare_digest(token, t["token"]) for t in self._tokens)

    def _count_download(self) -> None:
        now = time.monotonic()
        self._downloads = [t for t in self._downloads if now - t < 60.0]
        if len(self._downloads) >= DOWNLOADS_PER_MINUTE:
            raise BridgeError("too_many", 429)
        self._downloads.append(now)

    def status(self) -> dict:
        try:
            extra = self.info() or {}
        except Exception:
            extra = {}
        out = {"bridge": 1, "paired": self.paired, "probe_busy": self._probe_lock.locked()}
        out.update({k: v for k, v in extra.items() if isinstance(v, (str, int, float, bool))})
        return out

    def do_probe(self, url: str) -> dict:
        url = safe_url(url)
        if not self._probe_lock.acquire(blocking=False):
            raise BridgeError("busy", 429)
        try:
            started = time.monotonic()
            try:
                info = self.probe(url)
            except BridgeError:
                raise
            except Exception as e:            # yt-dlp could not read the page
                log.info("browser extension bridge: probe failed: %s", str(e)[:200])
                raise BridgeError("probe_failed", 502, str(e)[:300])
            if not isinstance(info, dict):
                raise BridgeError("probe_failed", 502)
            log.info("browser extension bridge: probed %s in %.1fs", urlsplit(url).hostname,
                     time.monotonic() - started)
            return info
        finally:
            self._probe_lock.release()

    def do_download(self, body: dict) -> dict:
        url = safe_url(body.get("url"))
        mode = body.get("mode") if body.get("mode") in ("video", "audio") else None
        if not mode:
            raise BridgeError("bad_mode")
        quality = str(body.get("quality") or "best").strip()
        if not _QUALITY.match(quality):
            raise BridgeError("bad_quality")
        if mode == "audio" and quality == "best":
            quality = "320"        # the popup always sends one; this is the safe floor, not a guess
        self._count_download()
        job_id = self.queue({"url": url, "mode": mode, "quality": quality})
        if not job_id:
            raise BridgeError("queue_failed", 500)
        log.info("browser extension bridge: queued %s as %s/%s -> %s",
                 urlsplit(url).hostname, mode, quality, job_id)
        return {"job_id": job_id}


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    bridge: Bridge
    _slots = threading.BoundedSemaphore(MAX_CONNECTIONS)   # a local flood gets dropped, not served

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "VidGrabBridge/1"
    sys_version = ""

    # --- plumbing ----------------------------------------------------------------------------
    @property
    def bridge(self) -> Bridge:
        return self.server.bridge

    def log_message(self, fmt, *args):        # the app's log, not stderr
        log.debug("bridge: " + fmt, *args)

    def _origin(self) -> str | None:
        return self.headers.get("Origin")

    def _cors(self, origin: str | None) -> dict:
        if origin and origin.startswith(_EXTENSION_ORIGIN):
            return {"Access-Control-Allow-Origin": origin,
                    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                    "Access-Control-Allow-Headers": "Content-Type, X-VidGrab-Token",
                    "Access-Control-Max-Age": "600"}
        return {}

    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in self._cors(self._origin()).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _fail(self, err: BridgeError) -> None:
        self._send(err.status, {"error": err.code, "message": err.message})

    def _drain(self, n: int) -> None:
        try:
            self.connection.settimeout(2)
            while n > 0:
                chunk = self.rfile.read(min(n, 65536))
                if not chunk:
                    break
                n -= len(chunk)
        except OSError:
            pass

    def _body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise BridgeError("bad_body")
        if length < 0 or length > MAX_BODY:
            self.close_connection = True        # the body is not kept, so the socket is not reused
            # Read what was sent and drop it before answering: closing on a client that is still
            # sending resets the connection (Windows), and it then sees a network error instead
            # of the 413. Past DRAIN_LIMIT it is simply cut off.
            if 0 < length <= DRAIN_LIMIT:
                self._drain(length)
            raise BridgeError("too_large", 413)
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            raise BridgeError("bad_type", 415)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise BridgeError("bad_json")
        if not isinstance(data, dict):
            raise BridgeError("bad_json")
        return data

    def _check_origin(self) -> None:
        # DNS rebinding: a website can point its own name at 127.0.0.1 and then talk to this port
        # as "same origin", with no Origin header on a GET. The Host it sends is still its own
        # name, so only a loopback Host is served.
        host = (self.headers.get("Host") or "").strip().lower()
        name = host.rsplit(":", 1)[0] if not host.startswith("[") else host.split("]")[0] + "]"
        if name not in ("127.0.0.1", "localhost", "[::1]"):
            log.warning("browser extension bridge: refused a request for host %s", host[:60])
            raise BridgeError("forbidden_host", 403)
        origin = self._origin()
        if origin and not origin.startswith(_EXTENSION_ORIGIN):
            # A page in the browser: refuse before reading anything it sent.
            log.warning("browser extension bridge: refused a request from origin %s", origin[:60])
            raise BridgeError("forbidden_origin", 403)

    def _require_token(self) -> None:
        if not self.bridge._authorized(self.headers.get("X-VidGrab-Token")):
            raise BridgeError("no_token", 401)

    # --- verbs -------------------------------------------------------------------------------
    def do_OPTIONS(self):
        if self._origin() and self._origin().startswith(_EXTENSION_ORIGIN):
            self.send_response(204)
            for k, v in self._cors(self._origin()).items():
                self.send_header(k, v)
            self.send_header("Content-Length", "0")
            self.end_headers()
        else:
            self._send(403, {"error": "forbidden_origin"})

    def do_GET(self):
        try:
            self._check_origin()
            path = urlsplit(self.path).path.rstrip("/")
            if path != "/v1/status":
                raise BridgeError("not_found", 404)
            if not self.bridge._authorized(self.headers.get("X-VidGrab-Token")):
                # still say who is here, so the popup can tell "app closed" from "not paired"
                payload = self.bridge.status()
                payload.update({"error": "no_token", "paired": self.bridge.paired})
                self._send(401, payload)
                return
            self._send(200, self.bridge.status())
        except BridgeError as e:
            self._fail(e)

    def do_POST(self):
        try:
            self._check_origin()
            path = urlsplit(self.path).path.rstrip("/")
            if path == "/v1/pair":
                body = self._body()
                token = self.bridge.pair(str(body.get("code") or ""), str(body.get("label") or ""))
                self._send(200, {"token": token, **self.bridge.status()})
                return
            if path not in ("/v1/probe", "/v1/download"):
                raise BridgeError("not_found", 404)
            self._require_token()
            body = self._body()
            if path == "/v1/probe":
                self._send(200, self.bridge.do_probe(body.get("url") or ""))
            else:
                self._send(200, self.bridge.do_download(body))
        except BridgeError as e:
            self._fail(e)
        except Exception as e:                      # never leak a traceback to the extension
            log.exception("browser extension bridge: %s failed", self.path)
            self._send(500, {"error": "server_error", "message": str(e)[:200]})
