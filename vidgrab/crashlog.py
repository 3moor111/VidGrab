"""What is left behind when the app closes by itself.

Before this, a crash left nothing: app.log only had what Python logged, and a fault inside
WebView2, mpv or .NET ended the process with no line at all, so "it closed on its own" could
not be told apart from a normal quit, let alone explained.

Now:
- every run writes logs/running-<pid>.txt and removes it on a normal close. A file left over
  from a run that is no longer alive means that run ended without closing normally; the next
  start says so in app.log, with when it started and its version.
- for such a run, Windows' own record of the crash (Application Error, .NET Runtime and Windows
  Error Reporting entries in the Application event log) is copied into app.log, so the faulting
  module and exception code are on record.
- uncaught errors in Python threads and .NET's unhandled exceptions go to app.log as they happen.

No faulthandler: on Windows it fires on the exceptions libmpv's Lua scripts raise and catch
themselves, and its walk over the Python threads from that thread crashed the app in testing.
"""
import logging
import os
import subprocess
import sys
import threading
import time
import traceback

from . import config

log = logging.getLogger("vidgrab.crash")

_marker = ""


def _folder():
    folder = os.path.join(config.app_data_dir(), "logs")
    os.makedirs(folder, exist_ok=True)
    return folder


def _alive(pid: int) -> bool:
    if pid == os.getpid():
        return True
    if sys.platform == "win32":
        import ctypes
        k = ctypes.windll.kernel32
        k.OpenProcess.restype = ctypes.c_void_p
        h = k.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            ok = k.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
            return bool(ok) and code.value == 259     # STILL_ACTIVE
        finally:
            k.CloseHandle(ctypes.c_void_p(h))
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return True


def _read_marker(path):
    data = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                k, _, v = line.partition("=")
                data[k.strip()] = v.strip()
    except OSError:
        pass
    return data


def _windows_events(since: float) -> str:
    """Windows' own entries about a program that crashed since `since`, for this app's program."""
    if sys.platform != "win32":
        return ""
    ms = max(60_000, int((time.time() - since) * 1000) + 60_000)
    query = ("*[System[(Provider[@Name='Application Error'] or Provider[@Name='.NET Runtime'] "
             "or Provider[@Name='Windows Error Reporting']) and TimeCreated[timediff(@SystemTime) <= %d]]]" % ms)
    try:
        out = subprocess.run(["wevtutil", "qe", "Application", "/q:" + query, "/f:text", "/c:20", "/rd:true"],
                             capture_output=True, text=True, timeout=20, errors="replace",
                             creationflags=0x08000000)           # CREATE_NO_WINDOW
    except (OSError, subprocess.SubprocessError) as e:
        return f"(could not read the Windows event log: {e})"
    exe = os.path.basename(sys.executable).lower()
    events = [e for e in out.stdout.split("Event[") if exe in e.lower()]
    return "\n".join("Event[" + "\n".join(e.strip().splitlines()[:40]) for e in events[:4])


def _report(path, data):
    try:
        started = float(data.get("started") or 0)
    except ValueError:
        started = 0
    when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(started)) if started else "an unknown time"
    log.error("The VidGrab run started at %s (version %s, pid %s) ended without closing normally.",
              when, data.get("version", "?"), data.get("pid", "?"))
    events = _windows_events(started or time.time() - 3 * 86400)
    if events:
        log.error("Windows' record of that crash:\n%s", events)
    else:
        log.error("Windows has no crash record for it (the computer may have shut down or the "
                  "process was ended from outside).")
    try:
        os.remove(path)
    except OSError:
        pass


def start(version: str = ""):
    """Call once at start, after logging is set up."""
    global _marker
    try:
        folder = _folder()
        earlier = []
        for name in os.listdir(folder):
            if name.startswith("running-") and name.endswith(".txt"):
                path = os.path.join(folder, name)
                data = _read_marker(path)
                try:
                    pid = int(data.get("pid") or name[8:-4])
                except ValueError:
                    pid = -1
                if pid != os.getpid() and not _alive(pid):
                    earlier.append((path, data))
        _marker = os.path.join(folder, f"running-{os.getpid()}.txt")
        with open(_marker, "w", encoding="utf-8") as f:
            f.write(f"pid={os.getpid()}\nstarted={time.time():.0f}\nversion={version}\n")
        if earlier:
            # reading the event log can take a second: not on the way to the window
            threading.Thread(target=lambda: [_report(p, d) for p, d in earlier],
                             name="crash-report", daemon=True).start()
    except Exception:
        log.warning("crash record: could not write the running marker", exc_info=True)
    _hook_python()
    _hook_dotnet()


def stop():
    """Call on a normal close."""
    if _marker:
        try:
            os.remove(_marker)
        except OSError:
            pass


def _hook_python():
    old = threading.excepthook

    def thread_hook(a):
        text = "".join(traceback.format_exception(a.exc_type, a.exc_value, a.exc_traceback))
        log.error("Uncaught error in thread %s:\n%s", getattr(a.thread, "name", "?"), text)
        old(a)
    threading.excepthook = thread_hook

    old_main = sys.excepthook

    def main_hook(t, v, tb):
        log.error("Uncaught error:\n%s", "".join(traceback.format_exception(t, v, tb)))
        old_main(t, v, tb)
    sys.excepthook = main_hook


def _hook_dotnet():
    if sys.platform != "win32":
        return
    try:
        import clr  # noqa: F401
        from System import AppDomain, UnhandledExceptionEventHandler

        def on_unhandled(sender, e):
            log.error(".NET unhandled exception (closing the app: %s): %s", e.IsTerminating, e.ExceptionObject)
        AppDomain.CurrentDomain.UnhandledException += UnhandledExceptionEventHandler(on_unhandled)
    except Exception:
        log.warning("crash record: .NET hook not set", exc_info=True)
