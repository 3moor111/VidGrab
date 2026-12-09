"""Subtitles and local files: the two pure pieces the player round starts with.

No display, no mpv: parsing takes bytes, `local_src` takes a path. Everything here runs.
"""

import os
import unittest

from vidgrab import player, subtitles

SRT = (b"1\r\n00:00:01,000 --> 00:00:03,500\r\n<i>Hello</i>\r\n\r\n"
       b"2\r\n00:01:04,250 --> 00:01:06,000\r\nLine one\r\nLine two\r\n")
VTT = b"WEBVTT\n\n00:00:05.000 --> 00:00:06.500\nSecond cue\n"


class Parse(unittest.TestCase):
    def test_srt_cues_with_times_and_markup_removed(self):
        cues = subtitles.parse(SRT)
        self.assertEqual(len(cues), 2)
        self.assertEqual((cues[0].start, cues[0].end), (1.0, 3.5))
        self.assertEqual(cues[0].text, "Hello")
        self.assertEqual(cues[1].start, 64.25)
        self.assertEqual(cues[1].text, "Line one\nLine two")

    def test_vtt_uses_the_same_parser(self):
        cues = subtitles.parse(VTT)
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0].text, "Second cue")
        self.assertAlmostEqual(cues[0].start, 5.0)

    def test_an_end_before_the_start_is_given_a_short_life(self):
        cue = subtitles.parse(b"1\n00:00:09,000 --> 00:00:02,000\nodd\n")[0]
        self.assertGreater(cue.end, cue.start)

    def test_garbage_is_empty_not_an_exception(self):
        for junk in (b"", b"<html>no</html>", b"1\n\n2\n", b"\xff\xfe\x00"):
            self.assertEqual(subtitles.parse(junk), [], junk)

    def test_an_arabic_file_in_cp1256_decodes(self):
        text = "1\n00:00:01,000 --> 00:00:02,000\nمرحبا\n"
        self.assertIn("مرحبا", subtitles.parse(text.encode("cp1256"))[0].text)

    def test_which_cue_is_being_spoken(self):
        cues = subtitles.parse(SRT)
        self.assertEqual(subtitles.find(cues, 2.0).text, "Hello")
        self.assertIsNone(subtitles.find(cues, 10.0))

    def test_a_round_trip_through_webvtt_keeps_the_times(self):
        back = subtitles.parse(subtitles.to_vtt(subtitles.parse(SRT)).encode())
        self.assertEqual([round(c.start, 2) for c in back], [1.0, 64.25])

    def test_looks_like_subtitles_says_no_to_a_page(self):
        self.assertTrue(subtitles.looks_like_subtitles(SRT))
        self.assertTrue(subtitles.looks_like_subtitles(VTT))
        self.assertFalse(subtitles.looks_like_subtitles(b"<!doctype html><html>nope</html>"))


class LocalFiles(unittest.TestCase):
    def test_a_file_becomes_a_source_the_player_can_open(self):
        src = player.local_src("/home/someone/videos/a.mp4")
        self.assertEqual(src["url"], "/home/someone/videos/a.mp4")
        self.assertTrue(src["local"])
        self.assertEqual(src["label"], "a.mp4")
        self.assertEqual(src["headers"], {})

    def test_it_is_not_a_stream(self):
        src = player.local_src("C:\\Users\\omar\\Videos\\b.mp4")
        self.assertNotIn("relay", src)
        # the same keys a stream has, so Player.open and default_source read it without a
        # KeyError (the library's Play used to fall back to the system player on one)
        self.assertEqual(src["video"]["url"], src["url"])
        self.assertIsNone(src["audio"])
        self.assertEqual(src["res"], 0)

    def test_mpv_is_not_here_so_the_panel_cannot_play_anything_in_this_sandbox(self):
        # a fact worth asserting where it holds: these tests never claim a frame was decoded.
        # A checkout with vendor\mpv\libmpv-2.dll (the Windows build machine) does have mpv.
        if player.available():
            self.skipTest("libmpv is present on this machine")
        self.assertFalse(player.available())


if __name__ == "__main__":
    unittest.main()


# --------------------------------------------------------------------------- sidecars
def test_sidecars_find_the_files_next_to_the_video(tmp_path):
    from vidgrab import subtitles
    video = tmp_path / "film.mp4"
    video.write_bytes(b"x")
    for name in ("film.srt", "film.en.vtt", "film.ar.srt", "other.srt", "film.txt"):
        (tmp_path / name).write_text("1\n00:00:01,000 --> 00:00:02,000\nhi\n", encoding="utf-8")
    found = [os.path.basename(p) for p in subtitles.sidecars(str(video))]
    assert found[0] == "film.srt"                     # the plain name comes first
    assert set(found) == {"film.srt", "film.en.vtt", "film.ar.srt"}
    assert "other.srt" not in found                   # a different film's subtitles stay out
    assert "film.txt" not in found


def test_sidecars_are_empty_when_there_are_none(tmp_path):
    from vidgrab import subtitles
    video = tmp_path / "lonely.mp4"
    video.write_bytes(b"x")
    assert subtitles.sidecars(str(video)) == []


def test_sidecars_survive_a_missing_folder():
    from vidgrab import subtitles
    assert subtitles.sidecars("/no/such/folder/film.mp4") == []


def test_label_drops_the_video_name_and_keeps_the_language():
    from vidgrab import subtitles
    assert subtitles.label("/v/film.en.srt") == "en"
    assert subtitles.label("/v/film.srt") == "film.srt"      # nothing left to name it by
