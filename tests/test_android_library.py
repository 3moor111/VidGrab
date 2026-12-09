"""The Android library, checked by reading its Kotlin.

Nothing here compiles Kotlin: this machine has no Gradle, no Kotlin compiler and no Android SDK,
so the Android build cannot be produced or run in this sandbox. What these tests can do is hold
the decisions still - the ones that would be expensive to get wrong and easy to undo silently:

  * the library reads the app's own board, and keeps no list of its own;
  * it never deletes a file that is still being written;
  * it deletes the file before it forgets the row;
  * the rows come from a LazyColumn, which is what keeps a phone with hundreds of downloads
    laying out only the rows on screen;
  * the picture the site offered survives a restart (it is in toJson and fromJson);
  * every word the library says has Arabic;
  * the tab exists.

They are guards, not proof: the layout, the colours and the dialog have not been seen.
"""

import re
import unittest
from pathlib import Path

ANDROID = Path(__file__).resolve().parent.parent / "android" / "app" / "src" / "main" / "java" / "app" / "vidgrab"
LIB = ANDROID / "ui" / "LibraryScreen.kt"
APP = ANDROID / "VidGrabApp.kt"
MAIN = ANDROID / "MainActivity.kt"
I18N = ANDROID / "I18n.kt"
EXPORTER = ANDROID / "Exporter.kt"


class TheLibraryScreen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = LIB.read_text(encoding="utf-8")

    def test_it_exists_and_is_a_screen(self):
        self.assertIn("fun LibraryScreen(wide: Boolean)", self.src)

    def test_it_reads_the_apps_own_board(self):
        self.assertIn("val items by app.board.collectAsState()", self.src)

    def test_it_keeps_no_list_of_its_own(self):
        # no file, no preferences, no database: a view of the board and nothing else
        for writer in ("SharedPreferences", "getSharedPreferences", "FileOutputStream", "writeText(",
                       "Room", "SQLite", "json.dump"):
            self.assertNotIn(writer, self.src, writer)

    def test_the_rows_are_recycled_not_stacked(self):
        self.assertIn("LazyColumn(", self.src)
        self.assertIn("items(visible, key = { it.id })", self.src)

    def test_it_never_deletes_a_download_still_running(self):
        body = self.src.split("fun delete(item: Item)")[1].split("\n    }")[0]
        self.assertIn("if (!item.finished) return", body)
        self.assertLess(body.index("Exporter.delete"), body.index("app.remove"))

    def test_the_confirmation_comes_before_the_delete(self):
        self.assertIn("confirming = item", self.src)
        self.assertIn("Delete this download?", self.src)
        self.assertIn("This cannot be undone.", self.src)

    def test_a_missing_file_is_not_shown_as_fine(self):
        self.assertIn("Exporter.exists(ctx, Uri.parse(it))", self.src)
        self.assertIn("LState.GONE", self.src)
        self.assertIn('"Download again"', self.src)

    def test_the_states_are_decided_off_the_ui_thread(self):
        self.assertIn("withContext(Dispatchers.IO)", self.src)
        self.assertIn("produceState<Map<String, LState>>", self.src)

    def test_search_filters_and_sort_are_all_there(self):
        for needle in ('listOf("all", "video", "audio")', 'listOf("all", "on_disk", "gone", "paused")',
                       'listOf("newest", "oldest", "largest", "name")', "Search by name or site"):
            self.assertIn(needle, self.src)

    def test_every_word_it_says_has_arabic(self):
        arabic = I18N.read_text(encoding="utf-8")
        words = [
            "LIBRARY", "On disk", "File is gone", "Downloading", "Paused", "Failed", "Delete",
            "Remove row", "Search by name or site", "Clear search", "Kind", "Everything", "Video",
            "Audio", "State", "Any state", "Sort", "Newest first", "Oldest first", "Largest first",
            "Name", "Nothing here yet", "Nothing matches",
            "Download something and it will show up here.", "Change the search or the filters above.",
            "Delete this download?", "The file is already gone. This only clears the row.",
            "The file will be deleted from this phone. This cannot be undone.",
            "{n} items", "{n} gone", "{n} paused",
        ]
        missing = [w for w in words if (chr(34) + w + chr(34)) not in arabic]
        self.assertEqual(missing, [], "no Arabic for: %s" % missing)
        # and each of them is actually said by the screen
        said = [w for w in words if (chr(34) + w + chr(34)) in self.src]
        self.assertGreater(len(said), 20)


class TheRestOfThePort(unittest.TestCase):
    def test_the_tab_is_there(self):
        main = MAIN.read_text(encoding="utf-8")
        self.assertIn('listOf("Download", "Library", "Audio lab", "Settings")', main)
        self.assertIn('"Library" -> LibraryScreen(wide)', main)
        self.assertIn("import app.vidgrab.ui.LibraryScreen", main)

    def test_the_picture_survives_a_restart(self):
        app = APP.read_text(encoding="utf-8")
        self.assertIn('val thumb: String = ""', app)
        self.assertIn('.put("thumb", thumb)', app)
        self.assertIn('thumb = o.optString("thumb")', app)
        self.assertIn('looked?.optString("thumbnail")', app)

    def test_the_exporter_can_delete(self):
        self.assertIn("fun delete(ctx: Context, uri: Uri): Boolean", EXPORTER.read_text(encoding="utf-8"))

    def test_coming_back_to_the_app_fills_the_box_from_the_clipboard(self):
        main = MAIN.read_text(encoding="utf-8")
        screen = (ANDROID / "ui" / "DownloadScreen.kt").read_text(encoding="utf-8")
        self.assertIn("app.foregroundTick.value = app.foregroundTick.value + 1", main)
        self.assertIn("val tick by app.foregroundTick", screen)
        self.assertIn("CLIPBOARD_SERVICE", screen)



class TheAudioLab(unittest.TestCase):
    """The desktop's audiolab.py, run on the phone by the engine process."""
    SRC = ANDROID.parents[2]          # src/main

    def test_the_engine_carries_it(self):
        gradle = (ANDROID.parents[4] / "build.gradle.kts").read_text(encoding="utf-8")
        excluded = re.search(r'exclude\(([^)]*)\)', gradle).group(1)
        self.assertNotIn("audiolab.py", excluded)

    def test_the_server_answers_the_three_commands(self):
        server = (self.SRC / "python" / "vg_server.py").read_text(encoding="utf-8")
        for cmd in ("lab_info", "lab_run", "lab_cancel"):
            self.assertIn(f'cmd == "{cmd}"', server)
        self.assertIn("audiolab.Cancelled", server)

    def test_the_tab_and_its_words(self):
        main = MAIN.read_text(encoding="utf-8")
        self.assertIn('"Audio lab" -> AudioLabScreen(wide)', main)
        i18n = (ANDROID / "I18n.kt").read_text(encoding="utf-8")
        for key in ("Audio lab", "Split", "Compress", "Convert", "Start", "High"):
            self.assertIn(f'"{key}" to ', i18n)

    def test_results_are_saved_like_downloads(self):
        lab = (ANDROID / "AudioLab.kt").read_text(encoding="utf-8")
        self.assertIn("Exporter.exportAll(", lab)
        self.assertIn('"lab_cancel"', lab)


if __name__ == "__main__":
    unittest.main()
