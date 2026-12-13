"""The library: what it says about a download, what the filters do, and what delete may touch.

Everything here runs: the model in vidgrab/library.py has no widgets in it, so these are the
real decisions (status against the disk, the query, the row pool, the thumbnail cache) driven
with real files in a temporary folder. The view is checked by reading ui.py, at the bottom.
"""

import os
import tempfile
import time
import unittest
from pathlib import Path

from vidgrab import history, library
from vidgrab.engine import Job

UI = Path(__file__).resolve().parent.parent / "vidgrab" / "ui.py"


def job(**kw):
    base = dict(url="https://www.youtube.com/watch?v=abc", mode="video", quality="best",
                playlist=False, out_dir="/tmp")
    base.update(kw)
    return Job(**base)


class SiteOf(unittest.TestCase):
    def test_the_site_is_the_host_without_www(self):
        self.assertEqual(library.site_of("https://www.youtube.com/watch?v=1"), "youtube.com")
        self.assertEqual(library.site_of("http://vimeo.com:8080/1"), "vimeo.com")
        self.assertEqual(library.site_of("https://user:pw@cdn.example.com/x"), "cdn.example.com")

    def test_an_odd_url_does_not_raise(self):
        for url in ("", "not a url", "file:///tmp/a.mp4", "https://"):
            self.assertIsInstance(library.site_of(url), str)


class Status(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def file(self, name="v.mp4", size=10):
        path = os.path.join(self.dir, name)
        with open(path, "wb") as f:
            f.write(b"x" * size)
        return path

    def test_a_finished_file_that_is_there_is_present(self):
        it = library.item_of(job(status="done", filepath=self.file(), size_text="10 B"), "MP4")
        self.assertEqual(it.status, library.PRESENT)
        self.assertTrue(it.present)

    def test_a_finished_file_that_is_gone_is_missing_not_present(self):
        it = library.item_of(job(status="done", filepath=os.path.join(self.dir, "nope.mp4")), "MP4")
        self.assertEqual(it.status, library.MISSING)

    def test_a_download_still_going_is_running(self):
        it = library.item_of(job(status="running", percent=42.0), "MP4")
        self.assertEqual(it.status, library.RUNNING)
        self.assertAlmostEqual(it.percent, 42.0)

    def test_one_stopped_when_the_app_closed_is_paused(self):
        self.assertEqual(library.item_of(job(status="paused"), "MP4").status, library.PAUSED)

    def test_a_finished_job_with_no_file_at_all_is_failed(self):
        self.assertEqual(library.item_of(job(status="error"), "MP4").status, library.FAILED)

    def test_the_date_is_the_saved_one_and_falls_back_to_the_file(self):
        path = self.file()
        self.assertEqual(library.when_text("2026-12-01 09:30", path), "2026-12-01 09:30")
        self.assertTrue(library.when_text("", path)[:2] in ("20", "19"))
        self.assertEqual(library.when_text("", os.path.join(self.dir, "gone")), "")

    def test_the_kind_comes_from_the_mode(self):
        self.assertEqual(library.item_of(job(mode="audio"), "MP3").kind, "audio")
        self.assertEqual(library.item_of(job(mode="video"), "MP4").kind, "video")

    def test_the_size_parses_the_saved_text_and_falls_back_to_the_file(self):
        it = library.item_of(job(status="done", filepath=self.file(size=2048), size_text="1.5 MB"), "MP4")
        self.assertEqual(it.size_bytes(), int(1.5 * 1024 * 1024))
        bare = library.item_of(job(status="done", filepath=self.file(size=2048)), "MP4")
        self.assertEqual(bare.size_bytes(), 2048)


class Query(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.rows = []
        for i, (title, mode, stamp) in enumerate([
            ("Cooking pasta", "video", "2026-12-01 10:00"),
            ("Piano lesson", "audio", "2026-12-03 10:00"),
            ("Cooking bread", "video", "2026-12-02 10:00"),
        ]):
            path = os.path.join(self.dir, f"f{i}.mp4")
            with open(path, "wb") as f:
                f.write(b"x" * (1000 * (i + 1)))
            self.rows.append((job(id=f"j{i}", title=title, mode=mode, status="done", filepath=path,
                                  done_at=stamp, size_text=f"{i + 1} KB"), "MP3" if mode == "audio" else "MP4"))
        self.lib = library.Library()
        self.lib.reload(self.rows)

    def titles(self):
        return [i.title for i in self.lib.visible()]

    def test_newest_first_by_default(self):
        self.assertEqual(self.titles(), ["Piano lesson", "Cooking bread", "Cooking pasta"])

    def test_oldest_first(self):
        self.lib.sort = "oldest"
        self.assertEqual(self.titles(), ["Cooking pasta", "Cooking bread", "Piano lesson"])

    def test_largest_first(self):
        self.lib.sort = "largest"
        self.assertEqual(self.titles()[0], "Cooking bread")

    def test_by_name(self):
        self.lib.sort = "name"
        self.assertEqual(self.titles(), ["Cooking bread", "Cooking pasta", "Piano lesson"])

    def test_the_kind_filter_narrows(self):
        self.lib.kind = "audio"
        self.assertEqual(self.titles(), ["Piano lesson"])

    def test_search_looks_at_the_title_and_the_site(self):
        self.lib.text = "cook"
        self.assertEqual(len(self.titles()), 2)
        self.lib.text = "youtube"
        self.assertEqual(len(self.titles()), 3)
        self.lib.text = "nothing matches this"
        self.assertEqual(self.titles(), [])

    def test_the_state_filter_uses_the_disk(self):
        self.lib.state = library.MISSING
        self.assertEqual(self.titles(), [])
        os.remove(self.rows[2][0].filepath)
        self.lib.reload(self.rows)
        self.lib.state = library.MISSING
        self.assertEqual(self.titles(), ["Cooking bread"])

    def test_counts_by_state(self):
        self.assertEqual(self.lib.counts()[library.PRESENT], 3)

    def test_find_by_id(self):
        self.assertEqual(self.lib.find("j1").title, "Piano lesson")
        self.assertIsNone(self.lib.find("nope"))


class Delete(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "v.mp4")
        with open(self.path, "wb") as f:
            f.write(b"x" * 10)

    def present(self):
        return library.item_of(job(status="done", filepath=self.path, size_text="10 B", title="A video"), "MP4")

    def test_a_present_file_may_go(self):
        self.assertTrue(library.deletable(self.present()))

    def test_a_download_still_going_may_not(self):
        for status in ("running", "queued", "processing"):
            self.assertFalse(library.deletable(library.item_of(job(status=status), "MP4")), status)

    def test_a_paused_download_may_not(self):
        self.assertFalse(library.deletable(library.item_of(job(status="paused"), "MP4")))

    def test_delete_removes_the_file_and_says_so(self):
        ok, reason = library.delete(self.present())
        self.assertEqual((ok, reason), (True, "deleted"))
        self.assertFalse(os.path.exists(self.path))

    def test_delete_refuses_a_running_download_without_touching_the_disk(self):
        item = library.item_of(job(status="running", filepath=self.path), "MP4")
        self.assertEqual(library.delete(item), (False, "busy"))
        self.assertTrue(os.path.exists(self.path))

    def test_a_missing_file_just_clears_the_row(self):
        item = library.item_of(job(status="done", filepath=os.path.join(self.dir, "gone.mp4")), "MP4")
        self.assertEqual(library.delete(item), (True, "already gone"))

    def test_a_file_that_cannot_be_deleted_comes_back_as_a_reason(self):
        item = self.present()
        item.path = self.dir                 # a directory: os.remove refuses
        ok, reason = library.delete(item)
        self.assertFalse(ok)
        self.assertTrue(reason)

    def test_the_confirmation_names_the_title_the_file_and_the_size(self):
        text = library.confirm_text(self.present())
        self.assertIn("A video", text)
        self.assertIn(self.path, text)
        self.assertIn("10 B", text)

    def test_the_confirmation_for_a_gone_file_says_it_is_gone(self):
        item = library.item_of(job(status="done", filepath=os.path.join(self.dir, "gone.mp4")), "MP4")
        self.assertIn("already gone", library.confirm_text(item))


class Pool(unittest.TestCase):
    def test_the_widgets_are_built_once(self):
        pool = library.Pool(5)
        built = []
        pool.ensure(lambda i: built.append(i) or object())
        pool.ensure(lambda i: built.append(i) or object())
        self.assertEqual(built, [0, 1, 2, 3, 4])
        self.assertEqual(pool.created, 5)

    def test_five_hundred_items_do_not_build_five_hundred_rows(self):
        pool = library.Pool(40)
        pool.ensure(lambda i: object())
        items = [object() for _ in range(500)]
        changed, freed = pool.assign(items)
        self.assertEqual(len(changed), 40)
        self.assertEqual(pool.created, 40)
        self.assertEqual(freed, [])

    def test_assigning_the_same_items_again_changes_nothing(self):
        pool = library.Pool(3)
        pool.ensure(lambda i: object())
        items = [object(), object()]
        pool.assign(items)
        self.assertEqual(pool.assign(items), ([], []))   # the tail was already empty

    def test_a_narrower_filter_frees_the_tail(self):
        pool = library.Pool(4)
        pool.ensure(lambda i: object())
        items = [object() for _ in range(4)]
        pool.assign(items)
        changed, freed = pool.assign(items[:2])
        self.assertEqual(freed, [2, 3])
        self.assertEqual(changed, [])

    def test_grow_adds_slots_and_keeps_the_bound_ones(self):
        pool = library.Pool(2)
        pool.ensure(lambda i: object())
        first = pool.slots[0]
        pool.assign([object(), object()])
        pool.grow(2)
        self.assertEqual(pool.size, 4)
        self.assertEqual(pool.slots[0].__class__, first.__class__)


class Thumbs(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.calls = []

    def fake(self, url, path):
        self.calls.append(url)
        with open(path, "wb") as f:
            f.write(b"jpg")
        return True

    def test_the_cache_path_is_stable_and_inside_the_folder(self):
        t = library.Thumbs(self.dir, self.fake)
        a, b = t.path_for("https://x/1.jpg"), t.path_for("https://x/1.jpg")
        self.assertEqual(a, b)
        self.assertTrue(a.startswith(self.dir))
        self.assertNotEqual(a, t.path_for("https://x/2.jpg"))

    def test_a_picture_is_fetched_once(self):
        t = library.Thumbs(self.dir, self.fake)
        first = t.get("https://x/1.jpg")
        second = t.get("https://x/1.jpg")
        self.assertEqual(first, second)
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(os.path.isfile(first))

    def test_a_failed_fetch_is_empty_and_not_an_error(self):
        def no(url, path):
            self.calls.append(url)
            return False
        t = library.Thumbs(self.dir, no)
        self.assertEqual(t.get("https://x/1.jpg"), "")
        self.assertEqual(t.cached("https://x/1.jpg"), "")

    def test_no_url_means_no_picture(self):
        t = library.Thumbs(self.dir, self.fake)
        self.assertEqual(t.get(""), "")
        self.assertEqual(self.calls, [])

    def test_clear_removes_the_cache(self):
        t = library.Thumbs(self.dir, self.fake)
        t.get("https://x/1.jpg")
        t.clear()
        self.assertEqual(t.cached("https://x/1.jpg"), "")


class ThumbQueue(unittest.TestCase):
    def test_a_picture_arrives_through_the_queue(self):
        d = tempfile.mkdtemp()

        def fetch(url, path):
            with open(path, "wb") as f:
                f.write(b"jpg")
            return True

        q = library.ThumbQueue(library.Thumbs(d, fetch))
        q.start()
        q.ask("https://x/1.jpg")
        deadline = time.time() + 5
        got = []
        while time.time() < deadline and not got:
            got = q.poll()
            time.sleep(0.02)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0][0], "https://x/1.jpg")
        self.assertTrue(os.path.isfile(got[0][1]))


class HistoryKeepsIt(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._old = history._PATH
        history._PATH = os.path.join(self.dir, "history.json")

    def tearDown(self):
        history._PATH = self._old

    def test_the_two_new_facts_survive_a_round_trip(self):
        j = job(status="done", filepath="/tmp/a.mp4", done_at="2026-12-09 08:00",
                thumb="https://i.ytimg.com/vi/abc/hq.jpg")
        history.save([(j, "MP4")])
        (back, badge), = history.load()
        self.assertEqual(back.done_at, "2026-12-09 08:00")
        self.assertEqual(back.thumb, "https://i.ytimg.com/vi/abc/hq.jpg")
        self.assertEqual(badge, "MP4")

    def test_an_old_history_file_without_them_still_loads(self):
        Path(history._PATH).write_text(
            '[{"id":"a1","url":"https://x/1","mode":"video","quality":"best","playlist":false,'
            '"out_dir":"/tmp","status":"done","title":"Old row","filepath":"/tmp/a.mp4"}]',
            encoding="utf-8")
        (back, _), = history.load()
        self.assertEqual((back.done_at, back.thumb), ("", ""))
        self.assertEqual(library.item_of(back, "MP4").status, library.MISSING)


class TheViewIsAView(unittest.TestCase):
    """Read out of ui.py: the wiring that cannot be exercised without a display."""

    @classmethod
    def setUpClass(cls):
        cls.src = UI.read_text(encoding="utf-8")

    def test_the_library_covers_the_board_without_repacking_it(self):
        self.assertIn("view.place(in_=self.board_view, x=start", self.src)   # slides in over the board
        self.assertIn("def _open_library(self):", self.src)
        self.assertIn("def _close_library(self, animate=True):", self.src)

    def test_the_board_has_the_way_in(self):
        self.assertIn('text_button(top, T("Library"), on_library', self.src)
        self.assertIn("on_library=self._open_library", self.src)

    def test_an_open_library_is_not_reparented_by_a_card_animation(self):
        self.assertIn('if getattr(self, "_library_open", False):', self.src)

    def test_delete_asks_first_and_then_removes_the_file(self):
        ask = self.src.index("self._confirm(tr(ok_text), library.confirm_text")
        remove = self.src.index("library.delete(item)")
        self.assertLess(ask, remove)
        self.assertIn("if not library.deletable(item):", self.src)
        self.assertNotIn("messagebox", self.src, "the system's white box is not used")

    def test_the_rows_are_bound_not_rebuilt(self):
        self.assertIn("changed, freed = self.pool.assign(items)", self.src)
        self.assertIn("def bind_item(self, item):", self.src)
        self.assertIn("self.pool.ensure(self._new_row)", self.src)

    def test_the_play_button_prefers_the_apps_own_player(self):
        self.assertIn('getattr(self.player_panel, "play_file", None)', self.src)

    def test_the_library_does_not_keep_a_second_store(self):
        src = (UI.parent / "library.py").read_text(encoding="utf-8")
        self.assertNotIn("json.dump", src)
        self.assertNotIn("history.save", src)
        # the only file it writes is the thumbnail cache
        self.assertEqual(src.count("os.replace("), 1)


if __name__ == "__main__":
    unittest.main()
