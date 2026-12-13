"""Print the first-run extension guide the way the window shows it, without a window.

    python3 tools/guide-preview.py            # Arabic, as he sees it
    python3 tools/guide-preview.py --en       # the source strings
    python3 tools/guide-preview.py --code 123456

Needs no display and no tkinter: it is the same install_guide.py the window uses.
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from vidgrab import i18n, install_guide as g   # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--en", action="store_true", help="the English source strings")
    ap.add_argument("--code", default="123456", help="the pairing code to print")
    args = ap.parse_args()
    i18n.set_language("en" if args.en else "ar")

    primary, rest = g.sections()
    print(i18n.tr("Install the browser extension"))
    print("  " + i18n.tr("Four steps, one time only. Then a download button appears on videos in your browser."))
    print()
    for key in primary + rest:
        b = g.BY_KEY[key]
        print(f"[{b['name']}]  {b['page']}")
        flds = g.fields_for(key, args.code, r"C:\Users\you\AppData\Roaming\VidGrab\extension")
        flds["dev"], flds["load"] = i18n.tr(flds["dev"]), i18n.tr(flds["load"])
        for i, step in enumerate(g.steps(key), 1):
            print(f"  {i}. {i18n.tr(step['title'], **flds)}")
            print(f"     {i18n.tr(step['body'], **flds)}")
        print()
    print(f"({i18n.tr('More browsers')}: {', '.join(g.BY_KEY[k]['name'] for k in rest)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
