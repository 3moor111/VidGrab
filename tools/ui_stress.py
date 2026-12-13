"""Drive the real window through the interactions that used to lag, freeze or fail, and print
what each one cost and every error it raised.

    python tools/ui_stress.py                 # needs a display (on Linux: xvfb-run -a python ...)
    python tools/ui_stress.py --rows 120

Nothing is downloaded and nothing leaves the computer: the link check and the download engine
are replaced by stand-ins, and settings/history go to a throwaway folder (APPDATA is pointed at
a temporary directory before VidGrab is imported). Timings are for this computer and this
display server; on Windows the absolute numbers differ, the comparisons hold.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="vidgrab-stress-")


class _Errors(logging.Handler):
    def __init__(self):
        super().__init__(logging.ERROR)
        self.records = []

    def emit(self, record):
        self.records.append(record)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, default=80, help="rows added one by one, then cleared")
    args = ap.parse_args()

    from vidgrab import engine, ui
    import tkinter as tk

    errors = _Errors()
    logging.getLogger("vidgrab").addHandler(errors)
    tk_errors = []
    orig_report = tk.Tk.report_callback_exception

    def report(self, exc, val, tb):
        tk_errors.append(f"{exc.__name__}: {val}")
        orig_report(self, exc, val, tb)
    tk.Tk.report_callback_exception = report
    if hasattr(ui.App, "report_callback_exception") and ui.App.report_callback_exception is not orig_report:
        own = ui.App.report_callback_exception

        def report_app(self, exc, val, tb):
            tk_errors.append(f"{exc.__name__}: {val}")
            own(self, exc, val, tb)
        ui.App.report_callback_exception = report_app

    # stand-ins: a link check that takes 0.6 s and finds a title, no thumbnail fetch, no downloads
    def fake_probe(url, settings):
        time.sleep(0.6)
        return {"title": "Test video", "domain": "example.com", "duration": 61, "formats": []}
    engine.probe = fake_probe
    engine.cached_info = lambda url, settings: None

    t0 = time.perf_counter()
    app = ui.App()
    app.manager.submit = lambda job: None
    results = []

    def pump(seconds):
        end = time.perf_counter() + seconds
        worst = 0.0
        last = time.perf_counter()
        while time.perf_counter() < end:
            app.update()
            now = time.perf_counter()
            worst = max(worst, now - last)
            last = now
            time.sleep(0.002)
        return worst * 1000

    def wait_ready(limit=20):
        end = time.perf_counter() + limit
        while getattr(app, "intro", None) is not None or not hasattr(app, "url_entry"):
            app.update()
            if time.perf_counter() > end:
                break
            time.sleep(0.005)

    def scenario(name, fn):
        before_tk, before_log = len(tk_errors), len(errors.records)
        t = time.perf_counter()
        try:
            note = fn() or ""
        except Exception as e:      # the scenario itself broke: that is a result too
            note = f"raised {type(e).__name__}: {e}"
        ms = (time.perf_counter() - t) * 1000
        new = tk_errors[before_tk:] + [r.getMessage() for r in errors.records[before_log:]]
        results.append((name, ms, note, new))

    wait_ready()
    results.append(("startup to usable window", (time.perf_counter() - t0) * 1000, "", list(tk_errors)))
    pump(0.5)

    def download_before_check():
        app.url_entry.delete(0, "end")
        app.url_entry.insert(0, "https://example.com/watch?v=abc123")
        app._auto_preview()             # what a paste does
        app.update()
        app._start_downloads()          # pressed while the check is still running
        pump(0.3)
        added = [r for r in app.board.rows if "abc123" in r.job.url]
        kept = app.url_entry.get() != ""
        pump(1.0)                        # the check finishes while the card stays
        app._start_downloads()           # a second press must not queue it twice
        twice = len([r for r in app.board.rows if "abc123" in r.job.url])
        return f"row added: {bool(added)}, link and card kept: {kept}, rows after a second press: {twice}"
    scenario("Download pressed before the link check finished", download_before_check)

    def watch_card(seconds):
        """Frames the card's height changed in, and the longest wait between two of them."""
        end = time.perf_counter() + seconds
        heights, gaps, last = [], [], None
        while time.perf_counter() < end:
            app.update()
            h = app.stub_wrap.winfo_height() if app.stub_wrap.winfo_manager() else 0
            now = time.perf_counter()
            if not heights or h != heights[-1]:
                if last is not None:
                    gaps.append((now - last) * 1000)
                last = now
                heights.append(h)
            time.sleep(0.001)
        return len(heights), (max(gaps) if gaps else 0.0)

    def preview_open_close():
        app._clear_link()
        watch_card(0.6)
        app.url_entry.insert(0, "https://example.com/watch?v=card1")
        app._auto_preview()
        n_open, g_open = watch_card(1.6)
        app._clear_link()
        n_close, g_close = watch_card(0.9)
        return (f"open: {n_open} frames, longest gap {g_open:.0f} ms; "
                f"close: {n_close} frames, longest gap {g_close:.0f} ms")
    scenario("Preview card opens and closes", preview_open_close)

    def add_rows():
        worst = 0.0
        for i in range(args.rows):
            t = time.perf_counter()
            job = engine.Job(url=f"https://example.com/v{i}", mode="video", quality="best",
                             playlist=False, out_dir=tempfile.gettempdir(), title=f"Video {i}")
            job.status = "done"
            app.board.add(job, "MP4")
            app.update_idletasks()
            worst = max(worst, (time.perf_counter() - t) * 1000)
        pump(0.3)
        return f"{args.rows} rows, slowest single add {worst:.1f} ms"
    scenario("Add rows one by one", add_rows)

    def clear_finished():
        t = time.perf_counter()
        app.board.clear_finished()
        call = (time.perf_counter() - t) * 1000
        worst = pump(0.8)
        return f"call {call:.0f} ms, longest frame after it {worst:.0f} ms"
    scenario("Clear finished", clear_finished)

    def tab_storm():
        names = list(app.views)
        for i in range(60):
            app.show(names[i % len(names)])
            app.update()
        app.show("Download")
        app.update()
        app.show("Settings")             # leave on Settings right after Download
        pump(0.4)
        focus = app.focus_get()
        on_link = focus is not None and str(focus).startswith(str(app.url_entry))
        return f"keyboard focus on the hidden link box: {on_link}"
    scenario("Rapid tab switching", tab_storm)
    app.show("Download")
    pump(0.3)

    def notice_ok():
        app._confirm("Notice", "Just so you know.", "OK", "", None)
        pump(0.1)
        ask = app._ask
        ask._ok()
        pump(0.2)
        return f"card closed: {not ask.winfo_exists()}"
    scenario("Notice card OK button", notice_ok)

    def update_card_fails_mid_progress():
        class Rel:
            version, notes = "9.9.9", ""
        card = ui.UpdateCard(app, Rel(), lambda: None, lambda: None)
        pump(0.3)
        card.progress(0.6)
        app.update()
        card.failed("Network error")
        pump(0.4)
        card.destroy()
        return ""
    scenario("Update fails while its bar is moving", update_card_fails_mid_progress)

    app._quit()

    print(f"{'scenario':<50} {'time':>9}  result")
    bad = 0
    for name, ms, note, errs in results:
        print(f"{name:<50} {ms:7.0f} ms  {note}")
        for e in errs:
            bad += 1
            print(f"{'':<50} {'':>9}  ERROR {e}")
    print(f"\n{bad} error(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
