"""The Android exporter must never delete a file it could not save.

Kotlin cannot be compiled in this environment, so these pin the source shape: the failure is
kept, the folder survives, and the row keeps a way to save again without downloading.
"""
import pathlib

BASE = pathlib.Path(__file__).resolve().parents[1] / "android/app/src/main/java/app/vidgrab"


def src(name):
    return (BASE / name).read_text(encoding="utf-8")


def test_export_all_keeps_what_failed():
    s = src("Exporter.kt")
    body = s.split("fun exportAll(")[1].split("\n    }")[0]
    assert "catch (t: Throwable)" in body
    assert "failed += f.name" in body
    assert "if (failed.isEmpty()) dir.deleteRecursively()" in body
    # the old shape: swallow the error, then wipe the folder whatever happened
    assert "runCatching { export(ctx, f, settings) }.getOrNull()" not in s


def test_a_partial_save_is_not_reported_as_done():
    s = src("VidGrabApp.kt")
    body = s.split("private fun finish(")[1].split("\n    /** Saves again")[0]
    assert "result.clean" in body
    assert "pending = result.failed" in body
    assert "if (result.clean) outDirs.remove(id)" in body


def test_the_export_can_be_retried_without_downloading():
    s = src("VidGrabApp.kt")
    assert "fun retryExport(id: String)" in s
    assert 'BoardAction(Icons.Default.Refresh, "Retry save")' in src("ui/Components.kt")


def test_android_updater_checks_https_redirects_and_hash():
    s = src("Updater.kt")
    assert "MAX_REDIRECTS" in s and "requireHttps(" in s
    assert 'setRequestProperty("Range"' in s
    assert "MessageDigest.getInstance(\"SHA-256\")" in s
    assert "SHA256SUMS.txt" in s
    assert "the update failed its SHA-256 check" in s
