"""The window's page is served by pywebview's own little web server, whose root is the page's
folder (vidgrab/webui). Anything the page names outside that folder (../assets/...) is a 404
in the real app even though it opens fine from disk. 0.2.5 shipped like that: none of the
Barlow fonts loaded, so titles fell back to Times New Roman."""
import os
import re

WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vidgrab", "webui")


def _refs():
    css = open(os.path.join(WEB, "style.css"), encoding="utf-8").read()
    html = open(os.path.join(WEB, "index.html"), encoding="utf-8").read()
    out = re.findall(r'url\("?([^")]+)"?\)', css)
    out += re.findall(r'(?:src|href)="([^"#][^"]*)"', html)
    return [r for r in out if not re.match(r"^(data:|https?:|blob:|#)", r)]


def test_every_file_the_page_names_is_inside_its_folder():
    refs = _refs()
    assert any("fonts/" in r for r in refs)
    for r in refs:
        path = os.path.normpath(os.path.join(WEB, r))
        assert path.startswith(WEB + os.sep), f"{r} is outside vidgrab/webui"
        assert os.path.isfile(path), f"{r} is missing"


def test_every_font_rule_has_a_fallback():
    css = open(os.path.join(WEB, "style.css"), encoding="utf-8").read()
    for line in css.splitlines():
        if "@font-face" in line:
            continue
        for decl in re.findall(r"font(?:-family)?:([^;}]*)", line):
            if '"' in decl or "Segoe" in decl:
                assert "sans-serif" in decl, f"no fallback: {decl.strip()}"
