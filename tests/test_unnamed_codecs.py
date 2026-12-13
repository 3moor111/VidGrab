"""Sites that do not name their codecs still get their real qualities.

Found by tools/site-check.py: Twitch and Kick clips, Streamable, Loom and Imgur came back with
no video qualities at all, only MP3, because yt-dlp leaves vcodec empty (None) when the site
does not say, and the options treated "not said" like "no picture". The rule now: vcodec
"none" is audio-only; an unnamed codec with a resolution is a video; an unnamed pair of
codecs is one ordinary file with both picture and sound in it.
"""
from vidgrab import engine, player

# what yt-dlp gives for a Twitch clip: heights, URLs, and no codec names at all
CLIP = {
    "duration": 30,
    "formats": [
        {"format_id": "360", "url": "https://x/360.mp4", "height": 360, "width": 640, "tbr": 600},
        {"format_id": "720", "url": "https://x/720.mp4", "height": 720, "width": 1280, "tbr": 2500},
        {"format_id": "1080", "url": "https://x/1080.mp4", "height": 1080, "width": 1920, "tbr": 5000,
         "fps": 60},
    ],
}

# a normal split site: named codecs, separate sound
SPLIT = {
    "duration": 10,
    "formats": [
        {"format_id": "a", "url": "https://x/a.m4a", "vcodec": "none", "acodec": "mp4a.40.2", "abr": 128,
         "tbr": 128},
        {"format_id": "v720", "url": "https://x/720.mp4", "vcodec": "avc1.64001f", "acodec": "none",
         "height": 720, "width": 1280, "tbr": 2000},
    ],
}


def test_a_clip_with_unnamed_codecs_offers_its_qualities():
    opts = engine.video_options(CLIP, True)
    assert [o["res"] for o in opts] == [1080, 720, 360]
    assert opts[0]["label"] == "1080p60"
    assert all(o["size"] > 0 for o in opts)          # sizes from the bitrate and the length


def test_the_preview_offers_the_same_qualities_and_adds_no_second_sound():
    srcs = player.sources(CLIP)
    assert [s["res"] for s in srcs] == [1080, 720, 360]
    assert all(s["audio"] is None for s in srcs)      # one file, sound inside


def test_named_codecs_behave_as_before():
    opts = engine.video_options(SPLIT, True)
    assert [o["res"] for o in opts] == [720]
    assert opts[0]["size"] == (2000 + 128) * 1000 / 8 * 10   # picture plus the separate sound
    srcs = player.sources(SPLIT)
    assert srcs[0]["audio"]["format_id"] == "a"


def test_audio_only_stays_audio_only():
    song = {"duration": 60, "formats": [{"format_id": "mp3", "url": "https://x/s.mp3", "vcodec": "none",
                                          "acodec": "mp3", "abr": 128}]}
    assert engine.video_options(song, True) == []
    assert player.sources(song)[0]["label"] == "Auto"   # still playable, as before


def test_a_file_with_no_size_at_all_still_has_nothing_to_choose():
    bare = {"formats": [{"format_id": "0", "url": "https://x/f.mp4", "ext": "mp4"}]}
    assert engine.video_options(bare, True) == []      # the app offers "Best" for these


# ---- VK's low qualities came down empty: "Conflicting range" ----------------------------------
def test_the_range_size_reaches_whole_files_only():
    """http_chunk_size was a global yt-dlp option, so it also applied to DASH pieces that are
    byte ranges of one file (VK 144p): yt-dlp then asked past the piece's end and gave up with
    an empty file. The size is now VidGrab's own option, applied by the whole-file downloader."""
    from vidgrab import parallel
    whole = {"url": "https://x/v.mp4", "http_headers": {"User-Agent": "UA"}}
    got = parallel.whole_file_chunks(whole, 10 << 20)
    assert got["downloader_options"]["http_chunk_size"] == 10 << 20
    assert "downloader_options" not in whole                     # the format itself is untouched
    piece = {"url": "https://x/v.mp4", "http_headers": {"Range": "bytes=0-855"}}
    assert parallel.whole_file_chunks(piece, 10 << 20) is piece
    own = {"url": "https://x/v.mp4", "downloader_options": {"http_chunk_size": 1 << 20}}
    assert parallel.whole_file_chunks(own, 10 << 20) is own      # YouTube sets its own
    assert parallel.whole_file_chunks(whole, None) is whole


def test_yt_dlps_global_chunk_size_is_not_set():
    import inspect
    src = inspect.getsource(engine.DownloadManager.build_options)
    assert '"http_chunk_size"' not in src and '"vidgrab_chunk_size"' in src
