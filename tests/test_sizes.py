"""The preview's file sizes: the formats the download will really fetch, measured at the server."""
from vidgrab import engine

FMTS = [
    {"format_id": "hls-1080", "protocol": "m3u8_native", "url": "https://cdn.example/1080.m3u8", "height": 1080,
     "width": 1920, "vcodec": "avc1.640028", "acodec": "none", "tbr": 5000, "ext": "mp4"},
    {"format_id": "hls-720", "protocol": "m3u8_native", "url": "https://cdn.example/720.m3u8", "height": 720,
     "width": 1280, "vcodec": "avc1.4d401f", "acodec": "none", "tbr": 2500, "ext": "mp4"},
    {"format_id": "vp9-1080", "protocol": "https", "url": "https://cdn.example/v.webm", "height": 1080, "width": 1920,
     "vcodec": "vp9", "acodec": "none", "tbr": 4000, "ext": "webm", "filesize": 90_000_000},
    {"format_id": "aud", "protocol": "https", "url": "https://cdn.example/a.m4a", "vcodec": "none",
     "acodec": "mp4a.40.2", "abr": 128, "tbr": 128, "ext": "m4a"},
]


def test_options_name_the_downloads_own_formats():
    opts = engine.video_options({"formats": FMTS, "duration": 300}, True)
    assert [o["res"] for o in opts] == [1080, 720]
    assert opts[0]["formats"] == ["hls-1080", "aud"]
    assert opts[1]["formats"] == ["hls-720", "aud"]
    assert engine.download_pick({"formats": FMTS}, True, 720)[0]["format_id"] == "hls-720"


class FakeResp:
    def __init__(self, headers=None, body=b""):
        self.headers, self._body = headers or {}, body

    def read(self, n=-1):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeYdl:
    """Answers like a server: file lengths by URL, and two HLS lists."""
    def __init__(self):
        self.asked = []

    def urlopen(self, req):
        self.asked.append((req.method, req.url))
        if req.url.endswith("1080.m3u8"):
            body = "#EXTM3U\n" + "".join(f"#EXTINF:10.0,\nseg{i}.ts\n" for i in range(30))
            return FakeResp(body=body.encode())
        if req.url.endswith("720.m3u8"):
            body = "#EXTM3U\n" + "".join(f"#EXTINF:10.0,\n#EXT-X-BYTERANGE:1000@{i * 1000}\nall.ts\n" for i in range(30))
            return FakeResp(body=body.encode())
        if "/seg" in req.url:
            return FakeResp({"Content-Length": "2500000"})
        if req.url.endswith("a.m4a"):
            if req.method == "HEAD":
                return FakeResp({})              # no length on HEAD: the range request says it
            return FakeResp({"Content-Range": "bytes 0-0/4800000"})
        raise OSError("not found")


def test_measuring_reads_the_servers():
    ydl = FakeYdl()
    by_id = {f["format_id"]: f for f in FMTS}
    assert engine._measure(ydl, by_id["vp9-1080"]) == 90_000_000          # the site's own exact size
    assert engine._measure(ydl, by_id["aud"]) == 4_800_000                # Content-Range total
    assert engine._measure(ydl, by_id["hls-1080"]) == 2_500_000 * 30      # 3 pieces sampled, scaled
    assert sum(1 for m, u in ydl.asked if "/seg" in u) == 3
    assert engine._measure(ydl, by_id["hls-720"]) == 30_000                # byte ranges in the list


def test_apply_sizes_only_when_every_file_was_measured():
    opts = [{"res": 1080, "size": 1, "formats": ["hls-1080", "aud"]}, {"res": 720, "size": 2, "formats": ["hls-720", "aud"]}]
    engine.apply_sizes(opts, {"hls-1080": 75_000_000, "aud": 4_800_000})
    assert opts[0]["size"] == 79_800_000 and opts[0]["exact"]
    assert opts[1]["size"] == 2 and "exact" not in opts[1]
