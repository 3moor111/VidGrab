"""The extension is a thin client: no engine, no remote code, no way round the app.

JavaScript cannot be exercised here the way a browser runs it (that is the puppeteer check in
tools/extension-check.mjs), so these pin the properties that would quietly break the promise:
the permissions it asks for, where it is allowed to talk, and that it carries no second copy of
the extractors.
"""
import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
EXT = ROOT / "extension"


def code_only(text):
    """The JavaScript without its block comments: they say what the code does not do."""
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)


def manifest():
    return json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))


def popup_js():
    return code_only((EXT / "popup.js").read_text(encoding="utf-8"))


def content_js():
    return code_only((EXT / "content.js").read_text(encoding="utf-8"))


def background_js():
    return code_only((EXT / "background.js").read_text(encoding="utf-8"))


def bridge_js():
    return code_only((EXT / "bridge-client.js").read_text(encoding="utf-8"))


def test_it_is_manifest_v3_with_a_popup():
    m = manifest()
    assert m["manifest_version"] == 3
    assert m["action"]["default_popup"] == "popup.html"
    assert m["background"]["service_worker"] == "background.js"


def test_it_asks_for_the_least_it_needs():
    m = manifest()
    assert sorted(m["permissions"]) == ["activeTab", "scripting", "storage"]
    # the app on loopback, and the pages the button has to appear on: nothing else
    assert m["host_permissions"] == ["http://127.0.0.1/*", "http://*/*", "https://*/*"]
    assert "web_accessible_resources" not in m
    assert "tabs" not in m["permissions"]      # activeTab is enough for the open tab


def test_the_button_runs_in_every_frame_of_every_page():
    """The price of a button on any site, said out loud: one script, all frames, http and https."""
    m = manifest()
    scripts = m["content_scripts"]
    assert len(scripts) == 1
    one = scripts[0]
    assert one["js"] == ["strings.js", "panel.js", "content.js"]   # the words, the panel, the button
    assert one["matches"] == ["http://*/*", "https://*/*"]
    assert one["all_frames"] is True           # a video inside an iframe gets the button too
    assert one["match_about_blank"] is True
    assert one["run_at"] == "document_idle"    # the page's own player is already there


def test_the_description_reads_in_one_direction():
    """Chrome draws the description on its own page, in the browser's direction, not the app's.

    A Latin word between Arabic words there is reordered by the browser's bidi algorithm: the
    first version read "بضغطة VidGrab نزّل الفيديو..." on chrome://extensions. The strings now
    come from _locales, and the Arabic one is Arabic only, with no bracket to make a neutral
    boundary."""
    assert manifest()["description"] == "__MSG_appDesc__"      # per browser language, not frozen
    ar = json.loads((EXT / "_locales" / "ar" / "messages.json").read_text(encoding="utf-8"))
    en = json.loads((EXT / "_locales" / "en" / "messages.json").read_text(encoding="utf-8"))
    d = ar["appDesc"]["message"]
    assert not re.search(r"[A-Za-z]", d), d
    assert not re.search(r"[()\[\]<>]", d), d
    assert d.endswith(".") and len(d) < 132          # Chrome cuts the store line at 132
    assert en["appDesc"]["message"].endswith(".")
    assert ar["appName"]["message"] == en["appName"]["message"] == "VidGrab"


def test_no_remote_code_and_no_unsafe_policy():
    m = manifest()
    csp = m["content_security_policy"]["extension_pages"]
    assert "unsafe-eval" not in csp and "unsafe-inline" not in csp
    for path in EXT.rglob("*"):
        if path.is_file() and path.suffix in (".js", ".html", ".json"):
            text = path.read_text(encoding="utf-8")
            assert "eval(" not in text, path
            assert "document.write" not in text, path
            assert not re.search(r"<script[^>]+src=[\"']https?:", text), path


def test_every_file_it_names_exists():
    m = manifest()
    names = ["popup.html", "popup.css", "popup.js", "background.js",
             "bridge-client.js", "content.js", "panel.js", "README-AR.md"]
    names += list(m["icons"].values())
    names += list(m["action"]["default_icon"].values())
    for name in names:
        assert (EXT / name).is_file(), name


def test_it_only_ever_talks_to_the_local_app():
    js = bridge_js()
    assert 'const HOST = "127.0.0.1";' in js
    # every address it builds uses that host, and no other origin appears in the code at all
    assert re.findall(r"https?://[^\s`'\"]+", js) == ["http://${HOST}:${port}${path}"]
    assert "https://" not in js
    assert "X-VidGrab-Token" in js                 # the token rides in a header, never a URL
    assert "chrome.storage.local" in js            # and it is kept in extension storage


def test_the_conversation_with_the_app_exists_once():
    """The popup, the worker and the page script share one client, not three copies of it."""
    assert "fetch(" not in popup_js()
    assert "fetch(" not in content_js()
    assert "127.0.0.1" not in popup_js()
    assert "globalThis.VidGrabBridge" in popup_js()
    worker = (EXT / "background.js").read_text(encoding="utf-8")
    assert "importScripts" in worker and "bridge-client.js" in worker


def test_the_button_never_asks_the_app_until_it_is_pointed_at():
    """A probe is a network job in the app: the page script may only ask when the button itself
    is hovered for a moment or clicked, never because a video merely appeared."""
    js = content_js()
    for sink in ("fetch(", "XMLHttpRequest", "new WebSocket", "navigator.sendBeacon"):
        assert sink not in js, sink
    assert js.count('"vg-probe"') == 1             # one place, shared by the hover and the click
    assert "DWELL" in js                           # the hover waits before it asks
    assert "chrome.runtime.sendMessage" in js


def test_an_answer_is_remembered_so_a_second_click_costs_nothing():
    js = background_js()
    assert "const TTL = 10 * 60 * 1000;" in js     # ten minutes, said in one place
    assert "cache.set(url" in js and "cache.delete" in js
    assert "cache.size > 20" in js                 # and it cannot grow without a bound
    assert "setInterval" not in js and "chrome.alarms" not in js


def test_the_overlay_can_be_turned_off_and_it_stays_off():
    js = content_js()
    assert 'chrome.storage.sync.get({ overlay: true })' in js
    assert 'chrome.storage.sync.set({ overlay: false })' in js
    popup = popup_js()
    assert "chrome.storage.sync.get({ overlay: true })" in popup
    assert "chrome.storage.sync.set({ overlay: OVERLAY.checked })" in popup
    assert 'id="overlay"' in (EXT / "popup.html").read_text(encoding="utf-8")


def test_the_overlay_handles_the_cases_that_bite():
    js = content_js()
    assert "MutationObserver" in js                # a page that swaps its video without reloading
    assert "fullscreenchange" in js                # fullscreen keeps the button
    assert "vg-page-url" in js                     # an iframe cannot read the top page itself
    assert "MAX_VIDEOS" in js                      # a page with many videos stays cheap
    assert "ResizeObserver" in js
    assert "elementFromPoint" in js                # and it keeps off the player's own buttons
    for phrase in ("مش قادر أنزّل الفيديو ده", "مش قادر أقرا الفيديو ده", "مش مربوط", "VidGrab مقفول"):
        assert phrase in js, phrase


def test_the_overlay_never_builds_markup_from_a_website():
    for name in ("content.js", "panel.js"):
        js = (EXT / name).read_text(encoding="utf-8")
        # no markup is parsed at all, not even the icon: it is built node by node
        for sink in (r"\.innerHTML\s*=", r"\.outerHTML\s*=", r"insertAdjacentHTML\s*\(",
                     r"document\.write\s*\(", r"createElement\(\s*['\"]script"):
            assert not re.search(sink, js), (name, sink)
        assert "textContent" in js, name           # a title from a site goes in as text


def test_the_popup_never_builds_markup_from_a_website():
    js = popup_js()
    for sink in (r"\.innerHTML\s*=", r"\.outerHTML\s*=", r"insertAdjacentHTML\s*\(",
                 r"document\.write\s*\(", r"document\.createElement\(\s*['\"]script"):
        assert not re.search(sink, js), sink
    assert "textContent" in js                     # a title from a site goes in as text


def test_it_carries_no_second_engine():
    for path in EXT.rglob("*"):
        if path.is_file() and path.suffix in (".js", ".json", ".html"):
            text = code_only(path.read_text(encoding="utf-8")).lower()
            assert "yt_dlp" not in text and "yt-dlp" not in text, path
            assert "ffmpeg" not in text, path
            assert "extractor" not in text, path


def test_the_popup_is_arabic_and_right_to_left():
    html = (EXT / "popup.html").read_text(encoding="utf-8")
    assert 'lang="ar"' in html and 'dir="rtl"' in html
    js = "".join((EXT / n).read_text(encoding="utf-8") for n in ("popup.js", "panel.js"))
    for phrase in ("اربط المتصفح", "تنزيل", "اتضاف للتحميل", "VidGrab مقفول"):
        assert phrase in js, phrase


def test_it_handles_the_cases_that_would_otherwise_lie_to_the_user():
    js = popup_js()
    assert "blob:" in js                    # says so instead of pretending
    assert "renderAppClosed" in js          # app not running
    assert "wrong_code" in js and "locked" in js
    assert "busy" in js
    assert "renderCandidates" in js         # pages the app cannot read on its own


def test_the_readme_has_the_install_steps():
    text = (EXT / "README-AR.md").read_text(encoding="utf-8")
    assert "chrome://extensions" in text and "edge://extensions" in text
    assert "وضع المطوّر" in text
    assert "تحميل غير مضغوط" in text
