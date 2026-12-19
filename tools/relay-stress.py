"""Hammer the preview's stream relay (vidgrab.streamrelay) the way a flaky host and an impatient
player do, to catch memory corruption in the browser-like requests (curl_cffi).

    python tools/relay-stress.py [seconds] [clients] [modes]

modes (comma separated, default all):
  ok    a 2 MB piece, read whole or dropped part way by the player
  slow  the same, sent slowly (a player that seeks or closes leaves mid-way)
  cut   the host drops the connection part way through the piece
  drop  the host closes the connection before answering ("empty reply")
  dead  nothing listens on the host's port ("connection refused")

curl_cffi 0.11.4 freed the same memory twice whenever a request failed before the host answered
(drop, dead): this process then died with "double free or corruption" on Linux and 0xc0000374
(heap corruption) on Windows, which is how VidGrab 0.2.6 closed while playing. Exit code 0 and
the line "relay-stress: survived" mean nothing went wrong.
"""
from __future__ import annotations

import os
import random
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from vidgrab import streamrelay  # noqa: E402

PIECE = 2_000_000


class _Host(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_GET(self):
        mode = self.path.split("/")[1]
        if mode == "drop":
            self.close_connection = True
            return
        self.send_response(200)
        self.send_header("Content-Type", "video/mp2t")
        self.send_header("Content-Length", str(PIECE))
        self.end_headers()
        try:
            sent = 0
            while sent < PIECE:
                if mode == "cut" and sent > 200_000:
                    self.close_connection = True
                    return
                self.wfile.write(b"\x47" * 65536)
                sent += 65536
                if mode == "slow":
                    time.sleep(0.01)
        except OSError:
            pass


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


def main():
    secs = float(sys.argv[1]) if len(sys.argv) > 1 else 30
    clients = int(sys.argv[2]) if len(sys.argv) > 2 else 24
    modes = sys.argv[3].split(",") if len(sys.argv) > 3 else ["ok", "slow", "cut", "drop", "dead"]
    import io
    sys.stderr = io.StringIO()           # the relay notes every refused request; keep the output short
    try:
        import curl_cffi
        version = curl_cffi.__version__
    except ImportError:
        version = "missing (plain HTTP only)"
    print(f"relay-stress: curl_cffi {version}, {secs:.0f} s, {clients} players, {','.join(modes)}", flush=True)

    host = _Server(("127.0.0.1", 0), _Host)
    threading.Thread(target=host.serve_forever, daemon=True).start()
    port = host.server_address[1]
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    dead_port = s.getsockname()[1]
    s.close()                            # nothing listens there now
    urls = []
    for m in modes:
        target = f"http://127.0.0.1:{dead_port}/seg.ts" if m == "dead" else f"http://127.0.0.1:{port}/{m}/seg.ts"
        urls.append(streamrelay.wrap(target, {"Referer": "http://127.0.0.1/"}))
    rport = streamrelay._server.server_address[1]
    stop = time.monotonic() + secs
    done = [0]

    def player():
        while time.monotonic() < stop:
            path = random.choice(urls).split(str(rport), 1)[1]
            c = socket.create_connection(("127.0.0.1", rport))
            c.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n".encode())
            want = random.choice([0, 100, 50_000, 300_000, 10 ** 9])     # 0: hangs up at once
            got = 0
            c.settimeout(10)
            try:
                while got < want:
                    b = c.recv(65536)
                    if not b:
                        break
                    got += len(b)
            except OSError:
                pass
            c.close()
            done[0] += 1

    threads = [threading.Thread(target=player, daemon=True) for _ in range(clients)]
    last = time.monotonic()
    for t in threads:
        t.start()
    while any(t.is_alive() for t in threads):
        time.sleep(0.5)
        if time.monotonic() - last >= 10:
            last = time.monotonic()
            print(f"relay-stress: {done[0]} requests so far", flush=True)
    print(f"relay-stress: survived {done[0]} requests", flush=True)


if __name__ == "__main__":
    main()
