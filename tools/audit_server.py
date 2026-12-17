"""A small local file server for the Windows audit run (.github/workflows/windows-audit.yml).

Serves one folder on 127.0.0.1 so VidGrab's downloads can be tested without any outside site:
  /<file>          the file, with Range requests (206) like a real file host
  /slow/<file>     the same file at about 300 KB/s per connection, to test cancel and resume
  /lag/<file>      the same file, each answer 0.7 s late (a far-away host)
  /gone/...        404
A query string is ignored, so /slow/big.mp4?n=2 is a separate link to the same file.

    python tools/audit_server.py <folder> <port>
"""
import mimetypes
import os
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

ROOT = os.path.abspath(sys.argv[1])
PORT = int(sys.argv[2])
SLOW = 300 * 1024


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *a):
        sys.stdout.write("%s %s\n" % (self.address_string(), fmt % a))
        sys.stdout.flush()

    def _target(self):
        path = unquote(urlsplit(self.path).path)
        slow = path.startswith("/slow/")
        if slow:
            path = path[len("/slow"):]
        if path.startswith("/lag/"):        # a far-away host: every answer starts 0.7 s late
            time.sleep(0.7)
            path = path[len("/lag"):]
        if path.startswith("/gone/") or path == "/404":
            return None, slow
        full = os.path.abspath(os.path.join(ROOT, path.lstrip("/")))
        if not full.startswith(ROOT + os.sep) or not os.path.isfile(full):
            return None, slow
        return full, slow

    def _head(self, send_body):
        full, slow = self._target()
        if not full:
            body = b"not found"
            self.send_response(404)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if send_body:
                self.wfile.write(body)
            return
        size = os.path.getsize(full)
        start, end = 0, size - 1
        m = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range") or "")
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else size - 1
            else:
                start = max(0, size - int(m.group(2)))
            end = min(end, size - 1)
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % size)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(206)
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        else:
            self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(full)[0] or "application/octet-stream")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Last-Modified", self.date_time_string(int(os.path.getmtime(full))))
        self.end_headers()
        if not send_body:
            return
        try:
            with open(full, "rb") as f:
                f.seek(start)
                left = end - start + 1
                chunk = 32 * 1024
                while left > 0:
                    data = f.read(min(chunk, left))
                    if not data:
                        break
                    self.wfile.write(data)
                    left -= len(data)
                    if slow:
                        time.sleep(len(data) / SLOW)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def do_HEAD(self):
        self._head(False)

    def do_GET(self):
        self._head(True)


if __name__ == "__main__":
    print("serving %s on 127.0.0.1:%d" % (ROOT, PORT), flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
