"""Runs the real bridge (vidgrab/bridge.py) with a stand-in for the window.

Used by tools/extension-check.mjs so the extension can be exercised in a real Chrome without a
display, a real download, or a real site. The bridge, the pairing, the tokens and the checks are
the shipping ones; only probe() and queue() are replaced. --real swaps probe() for the app's own
engine.probe so a real site can be used.
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from vidgrab import bridge  # noqa: E402

FAKE = {
    "title": "فيديو تجريبي من الصفحة",
    "uploader": "قناة تجريبية",
    "duration": 754.0,
    "thumbnail": "https://upload.wikimedia.org/wikipedia/commons/thumb/8/8c/"
                 "Big_Buck_Bunny_first_frame.jpg/320px-Big_Buck_Bunny_first_frame.jpg",
    "is_playlist": False,
    "site": "Generic",
    "domain": "example.com",
    "vcodec": "avc1.640028",
    "width": 1920, "height": 1080, "fps": 30,
    "audio_source_kbps": 128,
    "best_size": 52_000_000,
    "video_options": [
        {"res": 1080, "fps": 30, "label": "1080p", "size": 52_000_000},
        {"res": 720, "fps": 30, "label": "720p", "size": 26_000_000},
        {"res": 480, "fps": 30, "label": "480p", "size": 12_000_000},
    ],
    "audio_options": [{"kbps": 320, "size": 9_000_000}, {"kbps": 192, "size": 5_400_000}],
}


class Stub:
    def __init__(self, real, log, probes="", fail_url=""):
        self.real = real
        self.log = log
        self.probes = probes
        self.fail_url = fail_url          # a page the app cannot read: probe raises, like the app

    def probe(self, url):
        if self.probes:                     # what the extension asked for, and when
            with open(self.probes, "a", encoding="utf-8") as f:
                f.write(url + "\n")
        if self.fail_url and self.fail_url in url:
            raise RuntimeError("this page has nothing the extractor can read")
        if self.real:
            from vidgrab import config, engine
            settings = dict(config.DEFAULTS)
            return engine.probe(url, settings)
        data = dict(FAKE)
        data["title"] = f"فيديو تجريبي ({url.rsplit('/', 1)[-1][:24]})"
        return data

    def queue(self, spec):
        with open(self.log, "a", encoding="utf-8") as f:
            f.write(json.dumps(spec, ensure_ascii=False) + "\n")
        return "job" + str(int(time.time() * 1000))[-6:]

    def info(self):
        return {"app": "VidGrabTest", "version": "0.1.12-test", "test": True, "language": "ar"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8731)
    ap.add_argument("--log", default="/tmp/bridge-queued.jsonl")
    ap.add_argument("--state", default="/tmp/bridge-state.json")
    ap.add_argument("--real", action="store_true")
    ap.add_argument("--probes", default="", help="append every probed url to this file")
    ap.add_argument("--fail-url", default="", help="probes whose url contains this fail like an unreadable page")
    args = ap.parse_args()

    stub = Stub(args.real, args.log, args.probes, args.fail_url)
    settings = {"bridge_tokens": []}
    b = bridge.Bridge(settings, stub.probe, stub.queue, stub.info, ports=[args.port])
    port = b.start()
    if not port:
        print(json.dumps({"error": "no free port"}), flush=True)
        sys.exit(1)
    with open(args.state, "w", encoding="utf-8") as f:
        json.dump({"port": port, "code": b.code}, f)
    print(json.dumps({"port": port, "code": b.code}), flush=True)
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        b.stop()


if __name__ == "__main__":
    main()
