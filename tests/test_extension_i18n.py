"""The extension says the same things in two languages, and nothing is left untranslated.

The whole point of `extension/strings.js` is that a missing translation fails here instead of
showing up as a blank label on somebody's video. So these tests are about coverage, not taste:
every word the page script and the popup can say has an English row, no Arabic is typed inline
any more, the manifest strings go through `_locales`, and the language order is
override -> app -> browser.
"""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

EXT = Path(__file__).resolve().parent.parent / "extension"
STRINGS = EXT / "strings.js"
SCRIPTS = ["content.js", "popup.js", "panel.js"]   # the files that say words to people

ARABIC = re.compile(r"[\u0600-\u06FF]")
T_CALL = re.compile(r'\bT\(\s*"((?:[^"\\]|\\.)*)"')


def table_block():
    """The `const VIDGRAB_STRINGS = {...}` literal, as text."""
    src = STRINGS.read_text(encoding="utf-8")
    start = src.index("const VIDGRAB_STRINGS = {") + len("const VIDGRAB_STRINGS = ")
    depth, i = 0, start
    while i < len(src):
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
            if depth == 0:
                return src[start:i + 1]
        i += 1
    raise AssertionError("strings.js has no closed VIDGRAB_STRINGS object")


def strip_comments(text):
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"(?m)^\s*//.*$", "", text)


def table():
    """The table as a dict, parsed the way the browser would see it."""
    raw = strip_comments(table_block())
    raw = re.sub(r",(\s*[}\]])", r"\1", raw)          # trailing commas are legal in JS, not JSON
    return json.loads(raw)


def keys_in_raw():
    return re.findall(r'"((?:[^"\\]|\\.)*)"\s*:', strip_comments(table_block()))


def code_only(name):
    """A script with its comments and its T("...") strings taken out: what is left is literal."""
    src = strip_comments((EXT / name).read_text(encoding="utf-8"))
    return re.sub(r'\bT\(\s*"(?:[^"\\]|\\.)*"\s*(?:,\s*\{[^}]*\}\s*)?\)', "T()", src)


class StringsTable(unittest.TestCase):
    def test_the_table_parses(self):
        self.assertGreater(len(table()), 40)

    def test_every_key_has_english(self):
        missing = [k for k, v in table().items()
                   if not isinstance(v, str) or not v.strip()]
        self.assertEqual(missing, [], f"no English for: {missing}")

    def test_no_english_is_just_the_arabic_again(self):
        # "English": "English" is fine (a language name); anything else is a copy-paste slip
        same = [k for k, v in table().items() if v == k and ARABIC.search(k)]
        self.assertEqual(same, [], f"untranslated rows: {same}")

    def test_no_duplicate_keys(self):
        seen, dupes = set(), []
        for k in keys_in_raw():
            if k in seen:
                dupes.append(k)
            seen.add(k)
        self.assertEqual(dupes, [], f"duplicate rows: {dupes}")

    def test_the_fields_in_the_text_are_the_fields_in_the_english(self):
        for k, v in table().items():
            self.assertEqual(sorted(re.findall(r"\{(\w+)\}", k)),
                             sorted(re.findall(r"\{(\w+)\}", v)),
                             f"field mismatch in {k!r} -> {v!r}")


class NothingInline(unittest.TestCase):
    def test_every_t_call_is_a_row(self):
        rows = table()
        missing = []
        for name in SCRIPTS:
            for key in T_CALL.findall((EXT / name).read_text(encoding="utf-8")):
                if key not in rows:
                    missing.append(f"{name}: {key}")
        self.assertEqual(missing, [], f"no row for: {missing}")

    def test_no_arabic_is_typed_outside_a_t_call(self):
        for name in SCRIPTS:
            left = ARABIC.findall(code_only(name))
            self.assertEqual(left, [], f"{name} still has Arabic outside T(): {left[:5]}")

    def test_every_row_is_used_somewhere(self):
        used = set()
        for name in SCRIPTS:
            used.update(T_CALL.findall((EXT / name).read_text(encoding="utf-8")))
        unused = [k for k in table() if k not in used]
        self.assertEqual(unused, [], f"rows nobody says: {unused}")

    def test_the_page_script_loads_the_table_first(self):
        one = [c for c in json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))
               ["content_scripts"] if "content.js" in c["js"]]
        self.assertEqual(len(one), 1)
        self.assertEqual(one[0]["js"], ["strings.js", "panel.js", "content.js"])
        html = (EXT / "popup.html").read_text(encoding="utf-8")
        self.assertLess(html.index("strings.js"), html.index("panel.js"))
        self.assertLess(html.index("panel.js"), html.index("popup.js"))


class ManifestStrings(unittest.TestCase):
    def setUp(self):
        self.manifest = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))

    def messages(self, lang):
        path = EXT / "_locales" / lang / "messages.json"
        self.assertTrue(path.exists(), f"missing {path}")
        return json.loads(path.read_text(encoding="utf-8"))

    def test_both_locales_exist_with_the_same_keys(self):
        en, ar = self.messages("en"), self.messages("ar")
        self.assertEqual(sorted(en), sorted(ar))
        for lang, rows in (("en", en), ("ar", ar)):
            for key, row in rows.items():
                self.assertTrue(row.get("message", "").strip(), f"{lang}/{key} is empty")

    def test_the_default_locale_is_english(self):
        self.assertEqual(self.manifest.get("default_locale"), "en")

    def test_the_visible_manifest_strings_are_localised(self):
        for field in ("name", "description"):
            self.assertRegex(self.manifest[field], r"^__MSG_\w+__$")
        self.assertRegex(self.manifest["action"]["default_title"], r"^__MSG_\w+__$")

    def test_every_msg_token_is_defined(self):
        text = (EXT / "manifest.json").read_text(encoding="utf-8")
        wanted = set(re.findall(r"__MSG_(\w+)__", text))
        self.assertTrue(wanted)
        for lang in ("en", "ar"):
            defined = set(self.messages(lang))
            self.assertEqual(wanted - defined, set(), f"{lang} is missing {wanted - defined}")

    def test_the_english_name_is_the_brand_in_both(self):
        self.assertEqual(self.messages("en")["appName"]["message"], "VidGrab")
        self.assertEqual(self.messages("ar")["appName"]["message"], "VidGrab")
        # the description is the one that may differ, and it is prose in both
        self.assertTrue(ARABIC.search(self.messages("ar")["appDesc"]["message"]))
        self.assertFalse(ARABIC.search(self.messages("en")["appDesc"]["message"]))


class ThePopupChoice(unittest.TestCase):
    def setUp(self):
        self.html = (EXT / "popup.html").read_text(encoding="utf-8")

    def test_the_popup_has_the_three_choices(self):
        self.assertRegex(self.html, r'<select id="lang"')
        select = self.html[self.html.index('id="lang"'):]
        select = select[:select.index("</select>")]
        for value in ('value="auto"', 'value="ar"', 'value="en"'):
            self.assertIn(value, select)

    def test_choosing_a_language_is_remembered(self):
        js = (EXT / "popup.js").read_text(encoding="utf-8")
        self.assertRegex(js, r'chrome\.storage\.sync\.set\(\{\s*language:')
        self.assertRegex(js, r'chrome\.storage\.sync\.get\(\{\s*language:\s*"auto"')

    def test_the_popup_turns_with_the_language(self):
        js = (EXT / "popup.js").read_text(encoding="utf-8")
        self.assertIn('document.documentElement.dir = LANG === "ar" ? "rtl" : "ltr"', js)

    def test_the_panel_does_not_inherit_the_pages_direction(self):
        css = (EXT / "content.js").read_text(encoding="utf-8")
        self.assertNotIn("direction: rtl;", css)          # it is set per language, not baked in
        self.assertIn('layer.dir = LANG === "ar" ? "rtl" : "ltr"', css)


@unittest.skipUnless(shutil.which("node"), "node is not here to run strings.js")
class TheLanguageOrder(unittest.TestCase):
    def pick(self, cases):
        script = STRINGS.read_text(encoding="utf-8") + """
const out = {};
for (const [name, args] of Object.entries(%s)) out[name] = globalThis.VidGrabStrings.pick(args);
process.stdout.write(JSON.stringify(out));
""" % json.dumps(cases)
        done = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_the_override_wins_over_everything(self):
        got = self.pick({"a": {"override": "en", "app": "ar", "ui": "ar-EG"},
                         "b": {"override": "ar", "app": "en", "ui": "en-US"}})
        self.assertEqual(got, {"a": "en", "b": "ar"})

    def test_the_app_wins_over_the_browser(self):
        got = self.pick({"a": {"override": "auto", "app": "en", "ui": "ar-EG"},
                         "b": {"override": "", "app": "ar", "ui": "en-GB"}})
        self.assertEqual(got, {"a": "en", "b": "ar"})

    def test_the_browser_is_the_last_resort(self):
        got = self.pick({"ar": {"override": "auto", "app": "", "ui": "ar-EG"},
                         "en": {"override": "auto", "app": "", "ui": "en-US"},
                         "none": {"override": "auto", "app": "", "ui": ""},
                         "junk": {"override": "fr", "app": "de", "ui": "ar"}})
        self.assertEqual(got, {"ar": "ar", "en": "en", "none": "en", "junk": "ar"})

    def test_a_missing_word_shows_its_source_not_a_blank(self):
        script = STRINGS.read_text(encoding="utf-8") + """
process.stdout.write(JSON.stringify({
  en: globalThis.VidGrabStrings.t("en", "تنزيل"),
  ar: globalThis.VidGrabStrings.t("ar", "تنزيل"),
  fields: globalThis.VidGrabStrings.t("en", "بلاي ليست فيها {n}", {n: 12}),
  unknown: globalThis.VidGrabStrings.t("en", "مفيش الكلمة دي"),
}));
"""
        done = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), {
            "en": "Download", "ar": "تنزيل",
            "fields": "Playlist of 12", "unknown": "مفيش الكلمة دي",
        })


if __name__ == "__main__":
    unittest.main()
