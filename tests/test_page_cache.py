"""After an update the window must not show the previous version's page from WebView2's cache."""
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from vidgrab import config, webapp  # noqa: E402


def test_cache_is_emptied_once_per_version(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "app_data_dir", lambda: str(tmp_path))
    default = tmp_path / "webview" / "EBWebView" / "Default"

    def fill():
        for name in ("Cache", "Code Cache", "Local Storage"):
            (default / name).mkdir(parents=True, exist_ok=True)
            (default / name / "x").write_text("old")

    fill()
    monkeypatch.setattr(webapp, "APP_VERSION", "1.0.0")
    webapp._drop_old_page_cache()
    assert not (default / "Cache").exists() and not (default / "Code Cache").exists()
    assert (default / "Local Storage" / "x").exists()

    fill()
    webapp._drop_old_page_cache()                       # same version: the cache stays
    assert (default / "Cache" / "x").exists()

    monkeypatch.setattr(webapp, "APP_VERSION", "1.0.1")
    webapp._drop_old_page_cache()
    assert not (default / "Cache").exists()
