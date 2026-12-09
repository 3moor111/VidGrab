"""One link per site, checked the same way the app checks a link: OK or the real reason.

    python tools/canary.py                 # reads tools/canary-links.txt
    python tools/canary.py my-links.txt    # or a file you name

The file: one link per line, blank lines and lines starting with # ignored. Exit code 1 when a
site that worked before now fails, so a daily GitHub Action can tell you before a user does.
"""
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from vidgrab import config, engine  # noqa: E402


def main(argv):
    path = pathlib.Path(argv[1]) if len(argv) > 1 else HERE / "canary-links.txt"
    if not path.is_file():
        print(f"No links file: {path}")
        return 2
    links = [ln.strip() for ln in path.read_text(encoding="utf-8").splitlines()
             if ln.strip() and not ln.strip().startswith("#")]
    settings = dict(config.DEFAULTS)
    failed = 0
    for url in links:
        try:
            info = engine.probe(url, settings)
            site = info.get("site") or info.get("domain") or "?"
            heights = ", ".join(str(h) for h in info.get("heights") or []) or "no qualities"
            print(f"OK   {site:12} {heights:24} {url}")
        except Exception as e:      # noqa: BLE001 - the point is to report it, not to crash
            failed += 1
            print(f"FAIL {'':12} {engine.clean_error(e)[:160]}\n     {url}")
    print(f"\n{len(links) - failed}/{len(links)} links worked")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
