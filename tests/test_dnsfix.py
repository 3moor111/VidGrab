import os
import socket

import pytest

from vidgrab import dnsfix


@pytest.fixture
def blocked(monkeypatch):
    """A system resolver that can't find blocked.example but finds everything else,
    and a DNS-over-HTTPS resolver that knows blocked.example."""
    real = dnsfix._orig_getaddrinfo

    def system(host, port, *a, **k):
        if host == "blocked.example":
            raise socket.gaierror(socket.EAI_NONAME, "not found")
        if host == "fine.example":
            return real("93.184.215.14", port, *a, **k)
        return real(host, port, *a, **k)
    asked = []

    def doh(host, timeout=4.0):
        asked.append(host)
        return ["93.184.215.14"] if host == "blocked.example" else []
    monkeypatch.setattr(dnsfix, "_orig_getaddrinfo", system)
    monkeypatch.setattr(dnsfix, "doh_lookup", doh)
    monkeypatch.setattr(dnsfix, "_cache", {})
    return asked


def test_system_answer_is_used_first(blocked):
    out = dnsfix._getaddrinfo("fine.example", 443, type=socket.SOCK_STREAM)
    assert out[0][4][0] == "93.184.215.14"
    assert blocked == []                     # DNS-over-HTTPS never asked
    assert dnsfix.fallback_ips("fine.example") == []


def test_blocked_name_gets_doh_address(blocked):
    out = dnsfix._getaddrinfo("blocked.example", 443, type=socket.SOCK_STREAM)
    assert {a[4][0] for a in out} == {"93.184.215.14"}
    assert all(a[4][1] == 443 for a in out)
    dnsfix._getaddrinfo("blocked.example", 80)
    assert blocked == ["blocked.example"]    # asked once, then kept


def test_unknown_everywhere_still_fails(blocked, monkeypatch):
    def system(host, *a, **k):
        raise socket.gaierror(socket.EAI_NONAME, "not found")
    monkeypatch.setattr(dnsfix, "_orig_getaddrinfo", system)
    with pytest.raises(socket.gaierror):
        dnsfix._getaddrinfo("nowhere.example", 443)


def test_addresses_and_local_names_are_left_alone(blocked):
    assert not dnsfix._is_name("127.0.0.1")
    assert not dnsfix._is_name("[::1]")
    assert not dnsfix._is_name("localhost")
    assert not dnsfix._is_name("printer.local")
    assert dnsfix.fallback_ips("10.0.0.1") == []


def test_doh_answer_must_be_public(monkeypatch):
    import io
    import json

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    body = {"Status": 0, "Answer": [{"type": 1, "data": "127.0.0.1"}, {"type": 1, "data": "192.168.1.5"},
                                    {"type": 5, "data": "alias.example."}, {"type": 1, "data": "93.184.215.14"}]}
    monkeypatch.setattr(dnsfix.urllib.request, "urlopen", lambda req, timeout: Resp(json.dumps(body).encode()))
    assert dnsfix.doh_lookup("blocked.example") == ["93.184.215.14"]


def test_libcurl_is_handed_the_address(blocked, monkeypatch):
    curl_mod = pytest.importorskip("curl_cffi.curl")
    seen = []

    def fake(self, option, value):
        seen.append((option, value))
        return 0
    monkeypatch.setattr(curl_mod.Curl, "setopt", fake)
    dnsfix._patch_curl()                     # wraps the fake; monkeypatch restores the real one
    c = curl_mod.Curl()
    c.setopt(curl_mod.CurlOpt.URL, "https://blocked.example/v.json")
    assert (curl_mod.CurlOpt.RESOLVE, ["blocked.example:443:93.184.215.14"]) in seen
    seen.clear()
    c.setopt(curl_mod.CurlOpt.URL, b"http://fine.example:8080/v.json")
    assert [o for o, _ in seen] == [curl_mod.CurlOpt.URL]
    c.close()


@pytest.mark.skipif(not os.environ.get("CI"), reason="needs the open internet (runs on CI)")
def test_live_doh_lookup():
    assert dnsfix.doh_lookup("example.com")


def test_unresolved_host_reads_plainly():
    from vidgrab import engine
    raw = ("ERROR: [Vidara] abc: Unable to download JSON metadata: Failed to perform, curl: (6) Could not "
           "resolve host: vidara.to. See https://curl.se/libcurl/c/libcurl-errors.html first for more details.")
    msg = engine.clean_error(raw)
    assert "vidara.to" in msg and "curl" not in msg and "provider" in msg
    assert "site.example" in engine.clean_error("Failed to resolve 'site.example' ([Errno 11001] getaddrinfo failed)")
