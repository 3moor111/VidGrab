"""A second way to find a site's address when the computer's own DNS can't.

Some internet providers answer "no such site" for file hosts they block by name (an
Egyptian provider does this for vidara.to). The site itself is still up and reachable:
only the name lookup fails. When, and only when, the system lookup fails, VidGrab asks a
public DNS-over-HTTPS resolver (Cloudflare, then Google, each by its IP address so this
lookup needs no DNS of its own) and connects to the address it gives.

Two kinds of connection need it:
- Python's own sockets (urllib, yt-dlp's plain handlers, the extension bridge): through a
  wrapper around socket.getaddrinfo.
- libcurl through curl_cffi (yt-dlp's browser-like requests, the stream relay): libcurl
  resolves names itself, so the address is handed to it with CURLOPT_RESOLVE when the URL
  is set.

Nothing changes for a name the system resolves: its answer is always used first.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import socket
import threading
import time
import urllib.request
from urllib.parse import urlsplit

log = logging.getLogger("vidgrab")

_orig_getaddrinfo = socket.getaddrinfo
_RESOLVERS = (
    ("https://1.1.1.1/dns-query?name={name}&type={kind}", {"Accept": "application/dns-json"}),
    ("https://8.8.8.8/resolve?name={name}&type={kind}", {}),
)
_OK_FOR = 300          # seconds a system answer is trusted before the system is asked again
_DOH_FOR = 600         # seconds a DNS-over-HTTPS answer is kept
_lock = threading.Lock()
_cache: dict[str, tuple[float, list[str]]] = {}     # host -> (expires, [] = system works | ips)
_installed = False


def _is_name(host) -> bool:
    if not isinstance(host, str) or "." not in host or host.endswith((".local", ".localhost")):
        return False
    try:
        ipaddress.ip_address(host.strip("[]"))
        return False
    except ValueError:
        return True


def doh_lookup(host: str, timeout: float = 4.0) -> list[str]:
    """Public addresses for host from a DNS-over-HTTPS resolver; [] when none answers."""
    for kind, code in (("A", 1), ("AAAA", 28)):
        for template, headers in _RESOLVERS:
            url = template.format(name=host, kind=kind)
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "VidGrab", **headers})
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    data = json.loads(r.read().decode("utf-8", "replace"))
            except Exception as e:
                log.info("DNS-over-HTTPS lookup of %s at %s failed: %s", host, url.split("/")[2], e)
                continue
            ips = []
            for a in data.get("Answer") or []:
                if a.get("type") != code:
                    continue
                try:
                    ip = ipaddress.ip_address(str(a.get("data", "")).strip())
                except ValueError:
                    continue
                if ip.is_global:        # never steer a name to this computer or the home network
                    ips.append(str(ip))
            if ips:
                return ips
            if data.get("Status") == 0:     # the resolver answered: this name has no such record
                break
    return []


def fallback_ips(host: str) -> list[str]:
    """[] when the system can find host (use it as usual); else the addresses
    DNS-over-HTTPS gives, which may also be []."""
    if not _is_name(host):
        return []
    host = host.lower().rstrip(".")
    now = time.monotonic()
    with _lock:
        hit = _cache.get(host)
    if hit and hit[0] > now:
        return hit[1]
    try:
        _orig_getaddrinfo(host, None)
        ips, keep = [], _OK_FOR
    except socket.gaierror as e:
        ips = doh_lookup(host)
        keep = _DOH_FOR if ips else 30
        if ips:
            log.info("the system couldn't find %s (%s); using DNS-over-HTTPS: %s", host, e, ", ".join(ips))
    with _lock:
        _cache[host] = (now + keep, ips)
    return ips


def _getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    if _is_name(host):
        key = host.lower().rstrip(".")
        with _lock:
            hit = _cache.get(key)
        if hit and hit[0] > time.monotonic() and hit[1]:
            return _numeric(hit[1], host, port, family, type, proto, flags)
    try:
        return _orig_getaddrinfo(host, port, family, type, proto, flags)
    except socket.gaierror:
        if not _is_name(host):
            raise
        ips = fallback_ips(host)
        if not ips:
            raise
        return _numeric(ips, host, port, family, type, proto, flags)


def _numeric(ips, host, port, family, type, proto, flags):
    out = []
    for ip in ips:
        try:
            out.extend(_orig_getaddrinfo(ip, port, family, type, proto, flags | socket.AI_NUMERICHOST))
        except socket.gaierror:
            continue            # an IPv6 address when only IPv4 was asked for, and so on
    if not out:
        raise socket.gaierror(socket.EAI_NONAME, f"no usable address for {host}")
    return out


def _patch_curl():
    try:
        from curl_cffi.curl import Curl, CurlOpt
    except Exception:
        return
    if getattr(Curl.setopt, "_vidgrab_dns", False):
        return
    plain = Curl.setopt

    def setopt(self, option, value):
        ret = plain(self, option, value)
        if option == CurlOpt.URL:
            try:
                u = urlsplit(value.decode() if isinstance(value, bytes) else str(value))
                ips = fallback_ips(u.hostname or "")
                if ips:
                    port = u.port or (443 if u.scheme in ("https", "wss") else 80)
                    ip = ips[0]
                    plain(self, CurlOpt.RESOLVE, [f"{u.hostname}:{port}:{'[' + ip + ']' if ':' in ip else ip}"])
            except Exception:
                log.warning("couldn't hand libcurl a DNS-over-HTTPS address", exc_info=True)
        return ret

    setopt._vidgrab_dns = True
    Curl.setopt = setopt


def install():
    """Call once at start-up, before any connection is made."""
    global _installed
    if _installed:
        return
    _installed = True
    socket.getaddrinfo = _getaddrinfo
    _patch_curl()
