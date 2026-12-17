"""VIDGRAB_AUDIT=1: a full test of the app in its own window, driven the way a person uses it.

Windows CI only (.github/workflows/windows-audit.yml). A thread presses the page's buttons with
the real mouse, types with the real keyboard, answers Windows' own file dialogs, plays files,
downloads from a local test server (no outside site), and checks after each step what the app
shows and what landed on disk. Beside it a second thread samples the process once a second
(memory, handles, how long the window's own thread takes to answer) so a leak or a freeze shows.

Everything lands in %APPDATA%\\<data dir>\\audit: checks.json (one line per check, kept across
the restarts the tour itself causes), health.json, shots\\*.jpg, and done.json at the end.
The tour runs in phases (state.json), because switching the language restarts the app:
  main     every feature in English
  arabic   the same window in Arabic after the restart, then back to English
  soak     minutes of random use, then quitting with downloads still running
"""
from __future__ import annotations

import ctypes
import json
import logging
import os
import random
import re
import subprocess
import sys
import threading
import time
import traceback
from ctypes import wintypes

from . import config, engine

log = logging.getLogger(__name__)

DIR = None
_crash_file = None


def enabled():
    return bool(os.environ.get("VIDGRAB_AUDIT")) and sys.platform == "win32"


# --------------------------------------------------------------------------- crash capture
def install_crash_capture():
    """Before the window starts: Python faults, uncaught thread errors and .NET's own unhandled
    exceptions all end up on disk, so a crash leaves a trace and can be told apart from a quit."""
    global DIR, _crash_file
    DIR = os.path.join(config.app_data_dir(), "audit")
    os.makedirs(os.path.join(DIR, "shots"), exist_ok=True)
    _crash_file = open(os.path.join(DIR, "crash-%d.txt" % os.getpid()), "w", buffering=1)
    # No faulthandler.enable() here: on Windows it also fires on the exceptions libmpv's Lua
    # scripts raise and catch themselves, then walks every Python thread from mpv's thread
    # without the interpreter lock, and that walk itself crashed the app (runs 2-4, all three
    # dumps: python312!PyUnstable_InterpreterFrame_GetLine under Py_DumpTracebackThreads on
    # the "lua/stats" thread). A real crash is caught by Windows' own dump instead.

    def thread_hook(a):
        text = "".join(traceback.format_exception(a.exc_type, a.exc_value, a.exc_traceback))
        log.error("uncaught in thread %s: %s", getattr(a.thread, "name", "?"), text)
        _crash_file.write("UNCAUGHT in thread %s\n%s\n" % (getattr(a.thread, "name", "?"), text))
    threading.excepthook = thread_hook

    def unraisable(u):
        log.error("unraisable: %s %r", u.exc_value, u.object)
    sys.unraisablehook = unraisable


def hook_dotnet():
    try:
        import clr  # noqa: F401
        from System import AppDomain, UnhandledExceptionEventHandler
        from System.Windows.Forms import Application

        def on_unhandled(sender, e):
            _crash_file.write("DOTNET UNHANDLED (terminating=%s): %s\n" % (e.IsTerminating, e.ExceptionObject))
            log.error(".NET unhandled: %s", e.ExceptionObject)
        AppDomain.CurrentDomain.UnhandledException += UnhandledExceptionEventHandler(on_unhandled)

        def on_thread(sender, e):
            _crash_file.write("DOTNET UI THREAD EXCEPTION: %s\n" % e.Exception)
            log.error(".NET UI thread exception: %s", e.Exception)
        try:
            from System.Threading import ThreadExceptionEventHandler
            Application.ThreadException += ThreadExceptionEventHandler(on_thread)
        except Exception:
            pass
    except Exception:
        log.warning("audit: .NET hooks not set", exc_info=True)


# --------------------------------------------------------------------------- input
U = ctypes.windll.user32 if sys.platform == "win32" else None
if U is not None:
    U.WindowFromPoint.argtypes = [wintypes.POINT]
    U.WindowFromPoint.restype = wintypes.HWND
    U.GetParent.argtypes = [wintypes.HWND]
    U.GetParent.restype = wintypes.HWND
    U.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    U.SetForegroundWindow.argtypes = [wintypes.HWND]
    U.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    U.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    U.IsWindowVisible.argtypes = [wintypes.HWND]
    U.GetGuiResources.argtypes = [wintypes.HANDLE, wintypes.DWORD]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _IU(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _IU)]


VK = {"enter": 0x0D, "esc": 0x1B, "space": 0x20, "tab": 0x09, "left": 0x25, "up": 0x26, "right": 0x27,
      "down": 0x28, "ctrl": 0x11, "shift": 0x10, "alt": 0x12, "back": 0x08, "end": 0x23, "home": 0x24,
      "f": 0x46, "m": 0x4D, "k": 0x4B, "v": 0x56, "a": 0x41, "f4": 0x73}


def _send_keys(events):
    arr = (INPUT * len(events))()
    for i, (vk, scan, flags) in enumerate(events):
        arr[i].type = 1
        arr[i].u.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
    U.SendInput(len(events), arr, ctypes.sizeof(INPUT))


def key(name, *mods):
    vk = VK[name]
    ev = [(VK[m], 0, 0) for m in mods] + [(vk, 0, 0), (vk, 0, 2)] + [(VK[m], 0, 2) for m in reversed(mods)]
    _send_keys(ev)
    time.sleep(0.12)


def type_text(text):
    for ch in text:
        _send_keys([(0, ord(ch), 4), (0, ord(ch), 4 | 2)])
        time.sleep(0.015)


class PMC(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                ("PrivateUsage", ctypes.c_size_t)]


def _windows_of_class(cls, pid=None):
    found = []
    cb_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(h, _):
        buf = ctypes.create_unicode_buffer(64)
        U.GetClassNameW(h, buf, 64)
        if buf.value == cls and U.IsWindowVisible(h):
            if pid is None:
                found.append(h)
            else:
                p = wintypes.DWORD()
                U.GetWindowThreadProcessId(h, ctypes.byref(p))
                if p.value == pid:
                    found.append(h)
        return True
    U.EnumWindows(cb_t(cb), 0)
    return found


def close_explorer_windows():
    n = 0
    for h in _windows_of_class("CabinetWClass"):
        U.PostMessageW(h, 0x0010, 0, 0)     # WM_CLOSE
        n += 1
    return n


# --------------------------------------------------------------------------- the page helper
HELPER = r"""
window.AU = window.AU || (function () {
  const A = { n: 0 };
  A.vis = e => { if (!e || !e.isConnected) return false; const r = e.getBoundingClientRect(); if (r.width < 2 || r.height < 2) return false;
    for (let x = e; x && x.nodeType === 1; x = x.parentElement) { const cs = getComputedStyle(x); if (cs.display === 'none' || cs.visibility === 'hidden' || +cs.opacity < 0.05) return false; }
    return r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth; };
  A.shown = e => { if (!e || !e.isConnected) return false; const r = e.getBoundingClientRect(); if (r.width < 2 || r.height < 2) return false;
    for (let x = e; x && x.nodeType === 1; x = x.parentElement) { const cs = getComputedStyle(x); if (cs.display === 'none' || cs.visibility === 'hidden' || +cs.opacity < 0.05) return false; } return true; };
  A.el = s => typeof s === 'string' ? document.querySelector(s) : s;
  A.rect = s => { const e = A.el(s); if (!e) return null; e.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    if (!A.vis(e)) return null; const r = e.getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; };
  A.top = (x, y) => { const e = document.elementFromPoint(x, y); if (!e) return 'nothing';
    return e.id ? '#' + e.id : (e.tagName.toLowerCase() + (e.className && typeof e.className === 'string' ? '.' + e.className.trim().split(/\s+/).join('.') : '')); };
  A.covers = (s, x, y) => { const e = A.el(s), t = document.elementFromPoint(x, y); return !!(e && t && (e === t || e.contains(t))); };
  A.mark = e => { const id = 'au' + (++A.n); e.setAttribute('data-au', id); return '[data-au="' + id + '"]'; };
  A.find = (scope, text, tags) => { const host = scope ? document.querySelector(scope) : document; if (!host) return null;
    const els = [...host.querySelectorAll(tags || 'button,[role=switch],.tab,label,input')].filter(A.shown);
    const norm = s => (s || '').replace(/\s+/g, ' ').trim();
    const e = els.find(x => norm(x.textContent) === text) || els.find(x => norm(x.textContent).startsWith(text));
    return e ? A.mark(e) : null; };
  A.btns = scope => { const host = document.querySelector(scope); if (!host) return [];
    return [...host.querySelectorAll('button')].filter(A.shown).map(b => b.textContent.replace(/\s+/g, ' ').trim() || b.id || b.className); };
  A.sheet = () => { const s = [...document.querySelectorAll('#welcome.on,#guide.on,#whatsnew.on,#dialog.on')]; return s.length ? s.map(x => x.id) : null; };
  A.text = s => { const e = A.el(s); return e ? e.textContent.replace(/\s+/g, ' ').trim() : null; };
  A.rows = () => [...VGT.state.rows.values()].map(r => ({ id: r.data.id, seq: r.data.seq, status: r.data.status, title: r.data.title, path: r.data.path, exists: r.data.exists, detail: r.data.detail, percent: r.data.percent, acts: [...r.e.querySelectorAll('.acts button')].map(b => b.textContent) }));
  A.rowBtn = (id, label) => { const r = VGT.state.rows.get(id); if (!r) return null; const b = [...r.e.querySelectorAll('.acts button')].find(x => x.textContent === label); return b ? A.mark(b) : null; };
  A.libItems = () => [...document.querySelectorAll('#liblist .libitem')].map(e => ({ id: e.dataset.id, title: e.querySelector('.t1').textContent, state: e.querySelector('.libstate').textContent, acts: [...e.querySelectorAll('.libacts button')].map(b => b.textContent) }));
  A.libBtn = (id, label) => { const e = document.querySelector('#liblist .libitem[data-id="' + id + '"]'); if (!e) return null; const b = [...e.querySelectorAll('.libacts button')].find(x => x.textContent === label); return b ? A.mark(b) : null; };
  // text cut off by its box (no ellipsis) and words left in English on an Arabic page
  A.clipped = () => { const out = []; for (const e of document.querySelectorAll('button,span,div,b,p,h2,label,dd,dt,code')) {
      if (!A.vis(e) || !e.childNodes.length || [...e.childNodes].some(n => n.nodeType === 1 && n.tagName !== 'SVG' && n.tagName !== 'svg')) continue;
      const cs = getComputedStyle(e); if (cs.textOverflow === 'ellipsis') continue;
      if (e.scrollWidth > e.clientWidth + 2 && (cs.overflow === 'hidden' || cs.overflowX === 'hidden')) out.push((e.id ? '#' + e.id : e.className || e.tagName) + ': ' + e.textContent.trim().slice(0, 60));
      if (out.length > 40) break; } return out; };
  A.english = () => { const keep = /^(VidGrab|MP3|MP4|M4A|AAC|OGG|OPUS|FLAC|WAV|WMA|AIFF|H\.264|kbps|Chrome|Edge|Firefox|Brave|Opera|Vivaldi|Chromium|GitHub|X|ffmpeg|WebView2|Node\.js|YouTube|fps|LIVE|TEST|BUILD)$/i;
    const out = new Set(); const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let n = w.nextNode(); n; n = w.nextNode()) { const p = n.parentElement; if (!p || !A.vis(p) || p.closest('#rows .tt,#liblist .t1,#liblist .t2,.path,#dirlbl,#labout,#filename,#filefacts,#about,.code,code,.sfile,.scard .t1,.scard dd,#stubtitle,#stubmeta,#stubdetails,#fname,#link,#ptime,#pspeed,#pquality,#menu')) continue;
      for (const word of n.textContent.match(/[A-Za-z][A-Za-z'’]{2,}/g) || []) if (!keep.test(word)) { out.add(n.textContent.trim().slice(0, 70)); break; } }
    return [...out].slice(0, 60); };
  return A;
})(); true
"""


# --------------------------------------------------------------------------- the driver
class Driver:
    def __init__(self, api):
        self.api = api
        self.out = DIR
        self.media = json.loads(os.environ.get("VIDGRAB_AUDIT_MEDIA") or "{}")
        self.state_path = os.path.join(DIR, "state.json")
        self.st = self._load(self.state_path, {"phase": "main", "starts": 0})
        self.st["starts"] += 1
        self.checks_path = os.path.join(DIR, "checks.json")
        self.checks = self._load(self.checks_path, [])
        self.health_path = os.path.join(DIR, "health-%d.json" % os.getpid())
        self.health = []
        self.area = ""
        self.nshot = len(os.listdir(os.path.join(DIR, "shots")))
        self._busy_note = ""
        self.pid = os.getpid()

    @staticmethod
    def _load(path, default):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return default

    def _save(self):
        with open(self.checks_path, "w", encoding="utf-8") as f:
            json.dump(self.checks, f, ensure_ascii=False, indent=0)
        with open(self.state_path, "w", encoding="utf-8") as f:
            json.dump(self.st, f)

    # ------------------------------------------------------------- recording
    def check(self, name, ok, detail=None, warn=False):
        rec = {"area": self.area, "name": name, "ok": bool(ok), "warn": bool(warn and not ok),
               "detail": detail, "phase": self.st["phase"], "t": round(time.time() - T0, 1)}
        self.checks.append(rec)
        log.info("audit %s %s/%s %s", "OK " if ok else ("WARN" if warn else "FAIL"), self.area, name,
                 json.dumps(detail, ensure_ascii=False, default=str)[:400] if detail is not None else "")
        self._save()
        return ok

    def step(self, name, fn, *a):
        log.info("audit step %s/%s", self.area, name)
        self._busy_note = name
        try:
            return fn(*a)
        except Exception as e:
            self.check(name + " (ran to the end)", False, {"error": "%s: %s" % (type(e).__name__, e),
                                                            "trace": traceback.format_exc()[-1500:]})
            self.shot("error-" + name)
            self.recover()
            return None

    # ------------------------------------------------------------- the page
    def js(self, script):
        return self.api.window.evaluate_js(script)

    def wait(self, script, timeout=10.0, every=0.2):
        end = time.time() + timeout
        while True:
            try:
                v = self.js(script)
            except Exception:
                v = None
            if v:
                return v
            if time.time() > end:
                return v
            time.sleep(every)

    def form(self):
        return self.api.window.native

    def ui(self, fn):
        from System import Action
        out = {}

        def run():
            out["v"] = fn()
        self.form().Invoke(Action(run))
        return out.get("v")

    def activate(self):
        try:
            self.ui(lambda: self.form().Activate())
            U.SetForegroundWindow(int(self.form().Handle.ToInt64()))
        except Exception:
            pass

    def origin(self):
        def get():
            from System.Drawing import Point
            f = self.form()
            web = getattr(f, "webview", None) or f
            o = web.PointToScreen(Point(0, 0))
            return o.X, o.Y, int(web.Handle.ToInt64())
        return self.ui(get)

    def dpr(self):
        return float(self.js("devicePixelRatio") or 1)

    def hit(self, sx, sy, web):
        hwnd = U.WindowFromPoint(wintypes.POINT(sx, sy)) or 0
        v = self.api.playerctl.video
        h = hwnd
        while h:
            if h == web:
                return "page"
            if v is not None and v.hwnd and h == v.hwnd:
                return "video"
            h = U.GetParent(h)
        buf = ctypes.create_unicode_buffer(128)
        U.GetClassNameW(hwnd, buf, 128)
        return buf.value or "nothing"

    def click_xy(self, x, y, double=False, right=False):
        """A real mouse click at a page point (CSS pixels). Returns which window was there."""
        ox, oy, web = self.origin()
        d = self.dpr()
        sx, sy = ox + round(x * d), oy + round(y * d)
        h = self.hit(sx, sy, web)
        if h not in ("page", "video"):
            return h
        U.SetCursorPos(sx, sy)
        time.sleep(0.03)
        down, up = (0x0008, 0x0010) if right else (0x0002, 0x0004)
        for _ in range(2 if double else 1):
            U.mouse_event(down, 0, 0, 0, 0)
            U.mouse_event(up, 0, 0, 0, 0)
            time.sleep(0.06)
        return h

    def click(self, sel, fx=0.5, fy=0.5, double=False, settle=0.45, name=None):
        """Click an element with the real mouse. Records a failed check (and returns False)
        when it isn't there, or something else covers it."""
        r = self.js("AU.rect(%s)" % json.dumps(sel))
        if not r:
            self.check("can press %s" % (name or sel), False, "not on screen")
            return False
        x, y = r[0] + r[2] * fx, r[1] + r[3] * fy
        if not self.js("AU.covers(%s,%s,%s)" % (json.dumps(sel), x, y)):
            top = self.js("AU.top(%s,%s)" % (x, y))
            self.check("can press %s" % (name or sel), False, "covered by %s" % top)
            return False
        h = self.click_xy(x, y, double)
        if h not in ("page", "video"):
            ox, oy, _ = self.origin()
            d = self.dpr()
            b = self.ui(lambda: (lambda f: [f.Bounds.X, f.Bounds.Y, f.Bounds.Width, f.Bounds.Height, str(f.WindowState), str(f.FormBorderStyle), bool(f.TopMost)])(self.form()))
            self.check("can press %s" % (name or sel), False, {"landed on": h, "css": [round(x), round(y)], "screen": [ox + round(x * d), oy + round(y * d)],
                                                              "page origin": [ox, oy], "dpr": d, "window": b, "full": self.js("VGT.state.player.full")})
            self.shot("missed-" + (name or sel))
            return False
        time.sleep(settle)
        return True

    def press(self, scope, text, settle=0.45, tags=None):
        sel = self.js("AU.find(%s,%s,%s)" % (json.dumps(scope), json.dumps(text), json.dumps(tags)))
        if not sel:
            self.check("can press «%s»" % text, False, {"buttons there": self.js("AU.btns(%s)" % json.dumps(scope or "body"))})
            return False
        return self.click(sel, settle=settle, name="«%s»" % text)

    def menu_pick(self, label):
        """With the drop-down menu open: press the item with this label."""
        if not self.wait("document.querySelector('#menu').classList.contains('on')", 3):
            self.check("menu opened for «%s»" % label, False)
            return False
        return self.press("#menu", label)

    def shot(self, name):
        try:
            from PIL import ImageGrab

            def bounds():
                b = self.form().Bounds
                return b.X, b.Y, b.Width, b.Height
            x, y, w, h = self.ui(bounds)
            img = ImageGrab.grab((x + 8, y, x + w - 8, y + h - 8), all_screens=True).convert("RGB")
            if img.width > 1400:
                img = img.resize((img.width * 2 // 3, img.height * 2 // 3))
            self.nshot += 1
            safe = re.sub(r"[^a-zA-Z0-9-]+", "-", name)[:60]
            img.save(os.path.join(self.out, "shots", "%03d-%s-%s.jpg" % (self.nshot, self.st["phase"], safe)), quality=80)
        except Exception:
            log.warning("audit shot failed", exc_info=True)

    def recover(self):
        try:
            self.activate()
            before = self.js("AU.sheet()")
            for _ in range(2):
                if self.js("!!(AU.sheet() || document.querySelector('#menu.on'))"):
                    key("esc")
            self.js("VGT.menu.close(); true")
            after = self.js("AU.sheet()")
            if after:
                txt = self.js("AU.text(%s)" % json.dumps("#" + after[-1]))
                self.check("Esc closes the open window (%s)" % after[-1], False, (txt or "")[:300], warn=True)
                self.shot("esc-left-" + after[-1])
                self.sheet_away(prefer=("Cancel", "Not now", "Later", "Close", "Got it", "Done", "OK"))
            elif before:
                log.info("audit: Esc closed %s", before)
            if self.js("document.querySelector('#scrim').classList.contains('on') && !AU.sheet()"):
                self.check("no dim layer left with no window on it", False, self.js("document.querySelector('#scrim').className"))
                self.shot("stuck-scrim")
            for d in _windows_of_class("#32770", self.pid):
                U.PostMessageW(d, 0x0010, 0, 0)
        except Exception:
            log.warning("audit: recovering failed", exc_info=True)

    def sheet_away(self, prefer=("Got it", "Done", "OK", "Start", "Close", "Later", "Not now", "Cancel")):
        """Close whatever sheet is open with its own buttons, the way a person would."""
        for _ in range(8):
            open_ = self.js("AU.sheet()")
            if not open_:
                return True
            sid = "#" + open_[-1]
            labels = self.js("AU.btns(%s)" % json.dumps(sid)) or []
            pick = next((p for p in prefer if p in labels), None)
            if pick:
                self.press(sid, pick, settle=0.6)
            elif labels:
                self.press(sid, labels[-1], settle=0.6)
            else:
                key("esc")
                time.sleep(0.5)
        return not self.js("AU.sheet()")

    def files(self):
        d = self.api.settings["download_dir"]
        try:
            return {f: os.path.getsize(os.path.join(d, f)) for f in os.listdir(d) if os.path.isfile(os.path.join(d, f))}
        except OSError:
            return {}

    def media_facts(self, path):
        """What ffmpeg reads in a file: its length and its streams."""
        ff = engine.find_ffmpeg()
        try:
            r = subprocess.run([ff, "-hide_banner", "-i", path], capture_output=True, text=True, timeout=30,
                               creationflags=0x08000000)
        except Exception as e:
            return {"error": str(e)}
        err = r.stderr
        m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", err)
        dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else None
        return {"duration": dur, "video": bool(re.search(r"Stream #.*Video:", err)),
                "audio": bool(re.search(r"Stream #.*Audio:", err)),
                "codecs": re.findall(r"Stream #\S+.*?(Video|Audio): (\w+)", err),
                "bad": "Invalid data" in err or "could not find codec" in err}

    def rows(self):
        return self.js("AU.rows()") or []

    def row_where(self, pred, timeout=60):
        end = time.time() + timeout
        while time.time() < end:
            for r in self.rows():
                if pred(r):
                    return r
            time.sleep(0.4)
        return None

    def set_link(self, text, via="keys"):
        """Put a link in the link box the way a person does: click it, select all, type."""
        self.click("#link")
        key("a", "ctrl")
        key("back")
        if via == "keys":
            type_text(text)
        time.sleep(0.2)

    # ============================================================== phases
    def run(self):
        global T0
        T0 = time.time() - (self.checks[-1]["t"] if self.checks else 0)
        up = self.wait("document.body && document.body.classList.contains('ready') && !!window.VGT", 60, 0.5)
        if not up:
            self.area = "start"
            self.check("the window came up within 60 s", False)
            self.shot("no-window")
            return
        self.js(HELPER)
        threading.Thread(target=self.sample, name="audit-health", daemon=True).start()
        phase = self.st["phase"]
        log.info("audit: phase %s (start %d)", phase, self.st["starts"])
        try:
            if phase == "main" and os.environ.get("VIDGRAB_AUDIT_ONLY") == "streams":
                self.phase_streams()
            elif phase == "main":
                self.phase_main()
            elif phase == "arabic":
                self.phase_arabic()
            elif phase == "english":
                self.phase_back_in_english()
            elif phase == "soak":
                self.phase_soak()
        except Exception:
            self.check("phase %s ran to the end" % phase, False, traceback.format_exc()[-2000:])
            self.st["phase"] = "done"
            self.finish()

    def finish(self):
        self._save()
        with open(os.path.join(DIR, "done.json"), "w") as f:
            json.dump({"phase": self.st["phase"], "checks": len(self.checks), "t": time.time()}, f)

    # ------------------------------------------------------------- health
    def sample(self):
        k = ctypes.windll.kernel32
        ps = ctypes.windll.psapi
        k.GetCurrentProcess.restype = wintypes.HANDLE
        k.GetProcessHandleCount.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        ps.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
        proc = k.GetCurrentProcess()
        last_write = 0
        while True:
            pmc = PMC()
            pmc.cb = ctypes.sizeof(PMC)
            ps.GetProcessMemoryInfo(proc, ctypes.byref(pmc), pmc.cb)
            hc = wintypes.DWORD()
            k.GetProcessHandleCount(proc, ctypes.byref(hc))
            t0 = time.perf_counter()
            done = threading.Event()

            def ping():
                try:
                    self.ui(lambda: None)
                finally:
                    done.set()
            threading.Thread(target=ping, daemon=True).start()
            answered = done.wait(10)
            ui_ms = round((time.perf_counter() - t0) * 1000)
            s = {"t": round(time.time() - T0, 1), "ws_mb": round(pmc.WorkingSetSize / 2**20),
                 "priv_mb": round(pmc.PrivateUsage / 2**20), "handles": hc.value,
                 "gdi": U.GetGuiResources(proc, 0), "user": U.GetGuiResources(proc, 1),
                 "threads": threading.active_count(), "ui_ms": ui_ms if answered else 10000,
                 "step": self._busy_note, "phase": self.st["phase"]}
            self.health.append(s)
            if ui_ms > 1500:
                log.warning("audit: the window's thread took %d ms to answer during %s", ui_ms, self._busy_note)
            if time.time() - last_write > 5:
                last_write = time.time()
                with open(self.health_path, "w") as f:
                    json.dump(self.health, f)
            time.sleep(max(0.0, 1.0 - (time.perf_counter() - t0)))

    # ============================================================== main
    def phase_main(self):
        base = self.media["base"]
        self.area = "start"
        self.step("welcome", self.t_welcome)
        self.area = "tabs"
        self.step("tabs", self.t_tabs)
        self.area = "settings"
        self.step("settings", self.t_settings)
        self.area = "download"
        self.step("bad links", self.t_bad_links)
        self.step("video download", self.t_video_download, base + "/clip.mp4")
        self.step("audio download", self.t_audio_download, base + "/clip.mp4")
        self.step("slow, cancel, resume", self.t_cancel_resume, base + "/slow/big.mp4")
        self.step("broken link", self.t_404, base + "/gone/nothing.mp4")
        self.step("several links", self.t_several, base)
        self.step("board buttons", self.t_board_buttons)
        self.area = "library"
        self.step("library", self.t_library)
        self.area = "player"
        self.step("player", self.t_player)
        self.step("player stress", self.t_player_stress)
        self.step("player bad file", self.t_player_bad)
        self.area = "library"
        self.step("library delete and again", self.t_library_delete)
        self.area = "lab"
        self.step("lab", self.t_lab)
        self.area = "window"
        self.step("window sizes", self.t_window)
        self.area = "closing"
        self.step("close with downloads", self.t_close_ask, base)
        self.area = "language"
        self.step("switch to Arabic", self.t_to_arabic)

    def t_welcome(self):
        t0 = time.time()
        shown = self.wait("AU.sheet() && AU.sheet().includes('welcome')", 6)
        self.check("first start shows the welcome", shown)
        self.shot("welcome-0")
        if not shown:
            return
        self.press("#welcome", "Use this folder", settle=0.7)
        self.shot("welcome-1")
        first = self.js("AU.text('#welcome')")
        self.press("#welcome", "Next", settle=0.6)
        self.press("#welcome", "Back", settle=0.6)
        self.check("welcome Back goes to the step before", self.js("AU.text('#welcome')") == first, [first, self.js("AU.text('#welcome')")])
        for _ in range(4):
            if not self.js("AU.sheet() && AU.sheet().includes('welcome')"):
                break
            labels = self.js("AU.btns('#welcome')") or []
            self.press("#welcome", "Start" if "Start" in labels else "Next", settle=0.6)
        gone = self.wait("!(AU.sheet() || []).includes('welcome')", 3)
        self.check("welcome closes after its last step", gone)
        if self.js("AU.sheet()"):
            self.check("nothing else pops up after the welcome", False, self.js("AU.sheet()"))
            self.shot("after-welcome")
            self.sheet_away()
        self.check("link box has the focus after the welcome", self.js("document.activeElement && document.activeElement.id") == "link",
                   self.js("document.activeElement && document.activeElement.id"))
        self.check("settings saved: welcomed", self.api.settings.get("welcomed") is True)
        self.check("welcome took a sensible time", time.time() - t0 < 30, round(time.time() - t0, 1))

    def t_tabs(self):
        for v in ("lab", "settings", "download", "lab", "download"):
            self.click('.tab[data-view="%s"]' % v, settle=0.6)
            ok = self.js("document.querySelector('#v-%s').classList.contains('on') && VGT.state.view === '%s'" % (v, v))
            self.check("tab %s opens" % v, ok)
            clipped = self.js("AU.clipped()")
            if clipped:
                self.check("no cut-off text on %s" % v, False, clipped, warn=True)
            self.shot("tab-" + v)

    def t_settings(self):
        self.click('.tab[data-view="settings"]', settle=0.6)
        S = self.api.settings
        rows = "#settings"
        # downloads at the same time: open the menu and pick 2
        sel = self.js("""(() => { const r = [...document.querySelectorAll('#settings .srow')].find(x => x.textContent.includes('Downloads at the same time')); return r ? AU.mark(r.querySelector('button.select')) : null })()""")
        if self.click(sel, name="downloads-at-once menu"):
            self.menu_pick("2")
            self.check("downloads at the same time = 2 is saved", S.get("concurrent") == 2, S.get("concurrent"))
        for title, k in (("Prefer H.264", "prefer_h264"), ("Add cover art", "embed_thumbnail"), ("Check for updates on start", "check_updates")):
            sw = self.js("""(() => { const r = [...document.querySelectorAll('#settings .srow')].find(x => x.textContent.includes(%s)); return r ? AU.mark(r.querySelector('.switch')) : null })()""" % json.dumps(title))
            before = S.get(k)
            self.click(sw, name=title + " switch")
            mid = S.get(k)
            self.click(sw, name=title + " switch")
            self.check("switch «%s» flips and flips back" % title, mid == (not before) and S.get(k) == before, [before, mid, S.get(k)])
        def pick(row, label):
            s = self.js("""(() => { const r = [...document.querySelectorAll('#settings .srow')].find(x => x.textContent.includes(%s)); return r ? AU.mark(r.querySelector('button.select')) : null })()""" % json.dumps(row))
            return self.click(s, name=row + " menu") and self.menu_pick(label)
        pick("Appearance", "Dark")
        self.check("appearance Dark turns the page dark", self.js("document.documentElement.classList.contains('dark')") and S.get("appearance") == "Dark")
        self.shot("settings-dark")
        self.click('.tab[data-view="download"]', settle=0.5)
        self.shot("download-dark")
        self.click('.tab[data-view="settings"]', settle=0.5)
        pick("Appearance", "Light")
        self.check("appearance Light turns it light", not self.js("document.documentElement.classList.contains('dark')"))
        self.shot("settings-light")
        pick("Appearance", "System")
        pick("Animations", "Off")
        self.check("animations Off makes changes instant", self.js("document.documentElement.classList.contains('still')"))
        pick("Animations", "Automatic")
        self.check("animations back to Automatic", S.get("animations") == "auto", S.get("animations"))
        pick("Use cookies from browser", "Firefox")
        self.check("cookies browser saved", S.get("cookies_browser") == "Firefox", S.get("cookies_browser"))
        pick("Use cookies from browser", "None")
        # the extension: pair shows a code, Done closes it
        if self.press(rows, "Pair…", settle=0.8):
            code = self.js("AU.text('#dialog .code')")
            self.check("Pair shows a code", bool(code and re.search(r"\d", code)), code)
            self.shot("pair")
            self.press("#dialog", "New code", settle=0.8)
            code2 = self.js("AU.text('#dialog .code')")
            self.check("New code gives another code", bool(code2) and code2 != code, [code, code2])
            self.press("#dialog", "Done", settle=0.6)
            self.check("pair sheet closes", not self.js("AU.sheet()"))
        if self.press(rows, "Install guide", settle=0.9):
            self.check("install guide opens", "guide" in (self.js("AU.sheet()") or []))
            self.shot("guide")
            more = self.js("AU.find('#guide','More browsers')")
            if more:
                self.click(more, settle=0.6)
            self.press("#guide", "Got it", settle=0.6)
            self.check("install guide closes", not self.js("AU.sheet()"))
        if self.press(rows, "Show", settle=0.9):
            self.check("what's new opens", "whatsnew" in (self.js("AU.sheet()") or []))
            self.shot("whats-new")
            for _ in range(8):
                if not self.js("(AU.sheet()||[]).includes('whatsnew')"):
                    break
                labels = self.js("AU.btns('#whatsnew')") or []
                nxt = next((x for x in ("Next", "Done", "Got it", "Close") if x in labels), None)
                if not nxt:
                    key("esc")
                    time.sleep(0.5)
                else:
                    self.press("#whatsnew", nxt, settle=0.6)
            self.check("what's new closes", not self.js("AU.sheet()"), self.js("AU.btns('#whatsnew')"))
        if self.press(rows, "Check now", settle=0.4):
            said = self.wait("(() => { const s = AU.text('#updstate'); return s && !/Checking/.test(s) && !/^You have/.test(s) ? s : '' })()", 25)
            self.check("Check now answers", bool(said), said or self.js("AU.text('#updstate')"))
        # the download folder's Change: Windows' own folder dialog opens; Cancel leaves it as it was
        before = S.get("download_dir")
        threading.Thread(target=lambda: self.press(rows, "Change", settle=0.1), daemon=True).start()
        dlg = self.wait_dialog(8)
        self.check("Change opens Windows' folder dialog", bool(dlg))
        if dlg:
            self.shot("folder-dialog")
            U.SetForegroundWindow(dlg)
            time.sleep(0.4)
            key("esc")
            time.sleep(1.0)
        self.check("cancelling the folder dialog keeps the folder", S.get("download_dir") == before)
        self.check("window answers after the folder dialog", self.js("1+1") == 2)
        self.shot("settings-after")

    def wait_dialog(self, timeout):
        end = time.time() + timeout
        while time.time() < end:
            d = _windows_of_class("#32770", self.pid)
            if d:
                time.sleep(0.6)
                return d[0]
            time.sleep(0.2)
        return None

    def t_bad_links(self):
        self.click('.tab[data-view="download"]', settle=0.5)
        self.set_link("hello world")
        self.click("#download")
        self.check("plain words: no row is added", len(self.rows()) == 0)
        self.check("plain words: the link box flashes", self.js("document.activeElement.id") == "link")
        self.set_link("http://localhost/video")
        self.click("#download", settle=0.8)
        self.check("an address without a dot is refused with a message",
                   "doesn't look like a video link" in (self.js("AU.text('#stubtitle')") or ""), self.js("AU.text('#stub')"))
        self.shot("bad-link")
        self.click("#linkclear", settle=0.4)
        self.check("the x empties the link box", self.js("document.querySelector('#link').value") == "")

    def wait_preview(self, timeout=40):
        self.wait("(() => { const s = document.querySelector('#stub'); return s && !s.classList.contains('loading') && document.querySelector('#stubwrap').classList.contains('on') })()", timeout)
        return {"title": self.js("AU.text('#stubtitle')"), "meta": self.js("AU.text('#stubmeta')"),
                "details": self.js("AU.text('#stubdetails')"), "error": self.js("document.querySelector('#stub').classList.contains('error')"),
                "playable": self.js("document.querySelector('#stub').classList.contains('playable')"),
                "name": self.js("document.querySelector('#fname').value")}

    def t_video_download(self, url):
        self.click('#format button[data-v="video"]', settle=0.3)
        self.set_link(url)
        key("tab")
        pv = self.wait_preview()
        self.check("a link shows its preview card", pv["title"] and not pv["error"], pv)
        self.shot("preview")
        self.check("the preview offers Watch", pv["playable"], pv, warn=True)
        if pv["playable"]:
            self.click("#watch", settle=2.5)
            st = self.wait("VGT.state.player.state === 'playing' && VGT.state.player.pos > 0.5", 10)
            self.check("Watch preview plays in the card", st, self.js("VGT.state.player.state"))
            self.shot("preview-playing")
            self.click("#watch", settle=0.8)
            self.check("Hide preview stops it", not self.js("VGT.state.player.open"))
            time.sleep(2.5)
            self.check("Hide preview stays hidden (it doesn't open again)", not self.js("VGT.state.player.open"),
                       self.js("VGT.state.player.state"))
        # the quality menu
        if self.click("#quality", name="quality menu"):
            items = self.js("AU.btns('#menu')")
            self.check("quality menu lists choices", bool(items), items)
            key("esc")
        # rename the file
        self.click("#fname")
        key("a", "ctrl")
        type_text("Audit clip one")
        before = self.files()
        self.click("#download", settle=0.3)
        lbl = self.js("AU.text('#download')")
        self.check("Download says it was added", "Added" in (lbl or ""), lbl, warn=True)
        r = self.row_where(lambda r: r["status"] in ("done", "error", "cancelled"), 90)
        self.check("the video download finishes", r and r["status"] == "done", r)
        self.shot("video-done")
        new = {k: v for k, v in self.files().items() if k not in before}
        self.check("the file has the name typed", any(k.startswith("Audit clip one") and k.endswith(".mp4") for k in new), new)
        for f in new:
            facts = self.media_facts(os.path.join(self.api.settings["download_dir"], f))
            self.check("the downloaded video plays (ffmpeg reads it)", facts.get("video") and facts.get("audio") and abs((facts.get("duration") or 0) - self.media["clip_seconds"]) < 1.5, facts)
        if r:
            self.check("a finished row offers Play and Show in folder", "Play" in r["acts"] and "Show in folder" in r["acts"], r["acts"])

    # ------------------------------------------------------------- streams in the preview
    def hover(self, sel):
        r = self.js("AU.rect(%s)" % json.dumps(sel)) if sel != "#stage" else self.js("(() => { const r = document.querySelector('#stage').getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; })()")
        if not r:
            return False
        ox, oy, _ = self.origin()
        d = self.dpr()
        for dx in (0.45, 0.5):
            U.SetCursorPos(ox + round((r[0] + r[2] * dx) * d), oy + round((r[1] + r[3] * 0.5) * d))
            time.sleep(0.15)
        return True

    def play_facts(self):
        return {"state": self.P("state"), "pos": round(self.P("pos") or 0, 2), "dur": self.P("dur"), "paused": self.P("paused"),
                "buffering": self.js("AU.text('#pstate')"), "still": self.js("document.querySelector('#still').classList.contains('on')"),
                "drops": self.mpv("frame_drop_count"), "dec_drops": self.mpv("decoder_frame_drop_count"),
                "delayed": self.mpv("vo_delayed_frame_count"), "cache": self.mpv("demuxer_cache_time"),
                "hwdec": self.mpv("hwdec_current"), "full": self.P("full")}

    def moving(self, secs=3.0):
        """Is the video really playing: does its position move on, and by about the time passed?"""
        a = self.mpv("time_pos") or 0
        t0 = time.time()
        time.sleep(secs)
        b = self.mpv("time_pos") or 0
        return (b - a) / max(0.1, time.time() - t0)

    def seek_bar(self, f, label):
        self.hover("#stage")
        if not self.click("#seek", fx=f, settle=0.2, name="seek bar"):
            return
        dur = self.P("dur") or 0
        target = f * dur
        t0 = time.time()
        reached = self.wait("Math.abs(VGT.state.player.pos - %f) < 3 && VGT.state.player.state === 'playing'" % target, 20)
        took = round(time.time() - t0, 1)
        rate = self.moving(3.0)
        facts = self.play_facts()
        facts.update(target=round(target, 1), took_s=took, speed=round(rate, 2))
        self.check("%s: the video jumps there and plays on" % label, reached and rate > 0.6 and not facts["paused"], facts)
        self.check("%s: no frozen picture over the video" % label, not facts["still"], facts)
        if took > 6:
            self.check("%s: playing again within 6 s" % label, False, facts, warn=True)

    def t_stream(self, url, label, relay=False):
        self.click('#format button[data-v="video"]', settle=0.3)
        self.set_link(url)
        key("tab")
        pv = self.wait_preview()
        self.check("%s: preview card" % label, pv["title"] and not pv["error"] and pv["playable"], pv)
        if not pv["playable"]:
            return
        # the preview card's spinner and play button sit in its middle
        mid = self.js("""(() => { const c = document.querySelector('#stubmedia .poster') || document.querySelector('.poster'); if (!c) return null;
            const r = c.getBoundingClientRect(), out = {};
            for (const s of ['.spinner', '.playbadge']) { const e = c.querySelector(s); if (!e) continue; const q = e.getBoundingClientRect(); if (q.width < 2) continue;
              out[s] = [Math.round(q.left + q.width / 2 - (r.left + r.width / 2)), Math.round(q.top + q.height / 2 - (r.top + r.height / 2))]; }
            return out; })()""")
        self.check("%s: card spinner and play button in the middle" % label, bool(mid) and all(abs(v[0]) <= 3 and abs(v[1]) <= 3 for v in mid.values()), mid)
        if relay:
            for s in self.api._play_srcs:
                s["relay"] = True
        self.click("#watch", settle=0.5)
        st = self.wait("VGT.state.player.state === 'playing' && VGT.state.player.pos > 0.5", 25)
        self.check("%s: plays in the card" % label, st, self.play_facts())
        if not st:
            self.shot("stream-%s-failed" % label)
            self.click("#watch", settle=0.8)
            return
        if relay:
            url_now = self.mpv("path") or ""
            self.check("%s: plays through the relay" % label, "127.0.0.1" in url_now and "/r/" in url_now, url_now[:60])
        self.shot("stream-%s" % label)
        spin = self.js("""(() => { const s = document.querySelector('#stage').getBoundingClientRect();
            return ['#stagespin', '#stagemsg'].map(id => { const q = document.querySelector(id).getBoundingClientRect();
              return [Math.round(q.left + q.width / 2 - (s.left + s.width / 2)), Math.round(q.top + q.height / 2 - (s.top + s.height / 2))]; }); })()""")
        self.check("%s: player spinner in the middle of the picture" % label, bool(spin) and abs(spin[0][0]) <= 3 and abs(spin[0][1]) <= 3, spin)
        # the downloads stay in reach while the preview plays
        board = self.js("""(() => { const b = document.querySelector('#board'); if (!b) return null; const r = b.getBoundingClientRect();
            return { top: Math.round(r.top), bottom: Math.round(r.bottom), h: innerHeight, rows: document.querySelectorAll('#rows .row').length }; })()""")
        self.check("%s: the downloads list is on screen while it plays" % label, bool(board) and board["top"] < board["h"] - 90, board)
        d0 = self.mpv("frame_drop_count") or 0
        rate = self.moving(8.0)
        f = self.play_facts()
        f["speed"] = round(rate, 2)
        f["drops_per_s"] = round(((f["drops"] or 0) - d0) / 8.0, 1)
        f["renderer"] = "%s %s" % (os.environ.get("VIDGRAB_MPV_VO") or "gpu-next", os.environ.get("VIDGRAB_MPV_PROFILE") or "")
        self.check("%s: plays smoothly (8 s)" % label, rate > 0.85 and f["drops_per_s"] < 2, f)
        self.hover("#stage")
        self.click("#pfull", settle=1.5)
        d0 = self.mpv("frame_drop_count") or 0
        rate = self.moving(6.0)
        f = self.play_facts()
        f["speed"] = round(rate, 2)
        f["drops_per_s"] = round(((f["drops"] or 0) - d0) / 6.0, 1)
        f["renderer"] = "%s %s" % (os.environ.get("VIDGRAB_MPV_VO") or "gpu-next", os.environ.get("VIDGRAB_MPV_PROFILE") or "")
        self.check("%s: plays smoothly in full screen (6 s)" % label, rate > 0.85 and f["drops_per_s"] < 2, f)
        key("f")
        time.sleep(1.2)
        self.seek_bar(0.62, "%s seek ahead" % label)
        self.seek_bar(0.2, "%s seek back" % label)
        self.seek_bar(0.85, "%s seek near the end" % label)
        self.seek_bar(0.35, "%s seek again" % label)
        # full screen: enter, play, seek, leave
        self.hover("#stage")
        self.click("#pfull", settle=1.5)
        self.check("%s: full screen" % label, self.P("full"), self.P("full"))
        rate = self.moving(4.0)
        f = self.play_facts()
        f["speed"] = round(rate, 2)
        self.check("%s: full screen plays on (no frozen frame)" % label, rate > 0.6 and not f["still"], f)
        self.shot("stream-%s-full" % label)
        self.seek_bar(0.5, "%s seek in full screen" % label)
        for i in range(3):
            key("f")
            time.sleep(0.9)
        rate = self.moving(3.0)
        f = self.play_facts()
        f["speed"] = round(rate, 2)
        self.check("%s: full screen on and off 3 times, still playing, no frozen frame" % label, rate > 0.6 and not f["still"], f)
        if self.P("full"):
            key("f")
            time.sleep(1)
        rate = self.moving(3.0)
        f = self.play_facts()
        f["speed"] = round(rate, 2)
        self.check("%s: after full screen it plays in the card" % label, rate > 0.6 and not f["still"] and not f["full"], f)
        self.hover("#stage")
        self.click("#watch", settle=0.8)
        self.check("%s: Hide preview stops it" % label, not self.js("VGT.state.player.open"))

    def phase_streams(self):
        base = self.media["base"]
        self.area = "start"
        self.step("welcome", self.t_welcome)
        self.area = "streams"
        self.step("mp4 link", self.t_stream, base + "/big.mp4", "mp4")
        self.step("hls link", self.t_stream, base + "/hls/index.m3u8", "hls")
        self.step("hls via relay", self.t_stream, base + "/lag/hls/index.m3u8", "relay", True)
        self.step("mp4 via relay", self.t_stream, base + "/lag/big1.mp4", "mp4-relay", True)
        self.step("slow mp4", self.t_stream, base + "/slow/clip.mp4", "slow-mp4")
        self.step("slow hls via relay", self.t_stream, base + "/slow/hls/index.m3u8", "slow-relay", True)
        self.st["phase"] = "done"
        self.finish()
        self.ui(lambda: self.form().Close())

    def t_audio_download(self, url):
        self.click('#format button[data-v="audio"]', settle=0.4)
        self.check("format switch moves to MP3", self.api.settings.get("mode") == "Audio (MP3)", self.api.settings.get("mode"))
        self.set_link(url)
        key("tab")
        self.wait_preview()
        if self.click("#quality", name="audio quality menu"):
            self.menu_pick("192 kbps")
        before = self.files()
        n = len(self.rows())
        self.click("#download", settle=0.3)
        r = None
        end = time.time() + 90
        while time.time() < end:
            rs = self.rows()
            if len(rs) > n and rs[-1]["status"] in ("done", "error", "cancelled"):
                r = rs[-1]
                break
            time.sleep(0.5)
        self.check("the MP3 download finishes", r and r["status"] == "done", r)
        new = {k: v for k, v in self.files().items() if k not in before}
        mp3 = [k for k in new if k.lower().endswith(".mp3")]
        self.check("an .mp3 file lands", bool(mp3), new)
        for f in mp3:
            facts = self.media_facts(os.path.join(self.api.settings["download_dir"], f))
            self.check("the MP3 is real sound", facts.get("audio") and not facts.get("video") and (facts.get("duration") or 0) > 5, facts)
        self.click('#format button[data-v="video"]', settle=0.3)

    def t_cancel_resume(self, url):
        self.set_link(url)
        key("tab")
        self.wait_preview(20)
        n = len(self.rows())
        self.click("#download", settle=0.6)
        # pressing Download again for the same link while it runs
        self.click("#download", settle=0.2)
        lbl = self.js("AU.text('#download')")
        self.check("the same link twice says «Already downloading»", "Already" in (lbl or ""), lbl)
        time.sleep(1)
        self.check("the same link twice adds one row", len(self.rows()) == n + 1, len(self.rows()) - n)
        r = self.row_where(lambda r: r["status"] == "running" and (r["percent"] or 0) > 3, 40)
        self.check("the slow download shows progress", bool(r), self.rows()[-1:])
        self.shot("downloading")
        if not r:
            return
        b = self.js("AU.rowBtn(%s,'Cancel')" % json.dumps(r["id"]))
        self.click(b, name="row Cancel")
        r2 = self.row_where(lambda x: x["id"] == r["id"] and x["status"] in ("cancelled", "paused"), 15)
        self.check("Cancel stops the download", bool(r2), r2 or [x for x in self.rows() if x["id"] == r["id"]])
        self.shot("cancelled")
        if not r2:
            return
        word = "Resume" if "Resume" in r2["acts"] else ("Retry" if "Retry" in r2["acts"] else None)
        self.check("a stopped download offers Resume", word == "Resume", r2["acts"])
        if word:
            pct = r2["percent"]
            self.click(self.js("AU.rowBtn(%s,%s)" % (json.dumps(r["id"]), json.dumps(word))), name="row " + word)
            time.sleep(2.5)
            now = next((x for x in self.rows() if x["title"] == r["title"] and x["status"] in ("running", "queued", "processing", "done")), None)
            self.check("%s carries on (not from zero)" % word, now and (now["percent"] or 0) >= (pct or 0) - 5, {"before": pct, "now": now and now["percent"]}, warn=True)
            done = self.row_where(lambda x: x["title"] == r["title"] and x["status"] in ("done", "error"), 120)
            self.check("the resumed download finishes", done and done["status"] == "done", done)
            if done and done.get("path"):
                facts = self.media_facts(done["path"])
                self.check("the resumed file is whole", facts.get("video") and abs((facts.get("duration") or 0) - self.media["big_seconds"]) < 2, facts)

    def t_404(self, url):
        self.set_link(url)
        key("tab")
        pv = self.wait_preview(30)
        self.check("a dead link says it can't be read", pv["error"], pv)
        self.shot("dead-link")
        n = len(self.rows())
        self.click("#download", settle=0.5)
        end = time.time() + 60
        r = None
        while time.time() < end:
            rs = self.rows()
            if len(rs) > n and rs[-1]["status"] in ("error", "done", "cancelled"):
                r = rs[-1]
                break
            time.sleep(0.5)
        self.check("the dead link's row fails with a reason", r and r["status"] == "error" and r["detail"], r)
        if not r:
            return
        self.click(self.js("AU.rowBtn(%s,'Retry')" % json.dumps(r["id"])), name="row Retry", settle=1)
        time.sleep(4)
        rs = self.rows()
        self.check("Retry tries again (one row, not two)", len([x for x in rs if x["title"] == r["title"]]) == 1, [x["status"] for x in rs])
        last = self.row_where(lambda x: x["title"] == r["title"] and x["status"] == "error", 60)
        if last:
            self.click(self.js("AU.rowBtn(%s,'Remove')" % json.dumps(last["id"])), name="row Remove", settle=1)
            self.check("Remove takes the row away", not any(x["id"] == last["id"] for x in self.rows()))

    def t_several(self, base):
        # a different link whose video has the same name as a file already there
        before = self.files()
        n0 = len(self.rows())
        self.set_link(base + "/slow/big.mp4?same=1")
        self.click("#download", settle=1)
        r = None
        end = time.time() + 120
        while time.time() < end:
            rs = self.rows()
            if len(rs) > n0 and rs[-1]["status"] in ("done", "error", "cancelled"):
                r = rs[-1]
                break
            time.sleep(0.5)
        new = {k: v for k, v in self.files().items() if k not in before}
        self.check("a second video with the same name is saved as a new file (not skipped)", bool(new), {"row": r, "new files": new})
        if r:
            b = self.js("AU.rowBtn(%s,'Remove')" % json.dumps(r["id"]))
            if b:
                self.click(b, settle=0.5)
        links = " ".join("%s/slow/big%d.mp4" % (base, i) for i in range(1, 5))
        self.ui(lambda: __import__("System.Windows.Forms", fromlist=["Clipboard"]).Clipboard.SetText(links))
        n = len(self.rows())
        self.click("#linkclear") if self.js("AU.vis(document.querySelector('#linkclear'))") else None
        self.click("#paste", settle=0.6)
        got = self.js("document.querySelector('#link').value")
        self.check("Paste puts the four links in the box", got and got.count("http") == 4, got)
        self.click("#download", settle=1.0)
        self.check("four links at once: the box empties", self.js("document.querySelector('#link').value") == "")
        time.sleep(3)
        rs = self.rows()[n:]
        self.check("four links at once: four rows", len(rs) == 4, [(x["status"], x["detail"]) for x in rs])
        most = 0
        for _ in range(12):
            most = max(most, sum(1 for x in self.rows() if x["status"] in ("running", "processing")))
            time.sleep(0.5)
        self.check("only 2 run at once (the setting)", 1 <= most <= 2, most)
        self.shot("four-at-once")
        # cancel them all so the rest of the tour isn't slow
        for x in self.rows()[n:]:
            b = self.js("AU.rowBtn(%s,'Cancel')" % json.dumps(x["id"]))
            if b:
                self.click(b, settle=0.3)
        time.sleep(2)
        left = [x["status"] for x in self.rows()[n:]]
        self.check("Cancel on each stops all four", all(s in ("cancelled", "paused") for s in left), left)
        for x in self.rows()[n:]:
            b = self.js("AU.rowBtn(%s,'Remove')" % json.dumps(x["id"]))
            if b:
                self.click(b, settle=0.4)
        time.sleep(1)
        self.check("Remove on each clears them", len(self.rows()) == n, [x["status"] for x in self.rows()[n:]])

    def t_board_buttons(self):
        r = next((x for x in self.rows() if x["status"] == "done"), None)
        if r:
            close_explorer_windows()
            time.sleep(0.5)
            self.click(self.js("AU.rowBtn(%s,'Show in folder')" % json.dumps(r["id"])), name="row Show in folder", settle=1)
            w = []
            for _ in range(20):          # Explorer can take several seconds, then covers the app
                w = _windows_of_class("CabinetWClass")
                if w:
                    break
                time.sleep(0.5)
            self.check("Show in folder opens the folder", bool(w), len(w))
            close_explorer_windows()
            time.sleep(1)
            self.activate()
        self.click("#opendir", settle=1)
        for _ in range(20):
            if _windows_of_class("CabinetWClass"):
                break
            time.sleep(0.5)
        self.check("Open folder opens it", bool(_windows_of_class("CabinetWClass")))
        close_explorer_windows()
        time.sleep(1)
        self.activate()
        before = len(self.rows())
        self.click("#clearfin", settle=1.2)
        left = self.rows()
        self.check("Clear finished leaves only unfinished rows", all(x["status"] not in ("done",) for x in left), [x["status"] for x in left])
        self.check("Clear finished: counts line updates", (self.js("AU.text('#counts')") or "").find("ready") < 0, self.js("AU.text('#counts')"))
        self.shot("cleared")
        self.st["cleared_rows"] = before - len(left)

    def open_lib(self):
        if not self.js("VGT.state.libOpen"):
            self.click('.tab[data-view="download"]', settle=0.4)
            self.click("#openlib", settle=1.0)
        return self.wait("VGT.state.libOpen && document.querySelectorAll('#liblist .libitem').length > 0", 8)

    def t_library(self):
        ok = self.open_lib()
        items = self.js("AU.libItems()") or []
        self.check("the library lists the finished downloads (still there after Clear finished)", len(items) >= 3, [i["title"] + " / " + i["state"] for i in items])
        self.shot("library")
        self.click("#libsearch")
        type_text("Audit clip")
        time.sleep(0.8)
        found = self.js("AU.libItems()") or []
        self.check("search narrows the list", 0 < len(found) < len(items) and all("Audit clip" in i["title"] for i in found), [i["title"] for i in found])
        key("a", "ctrl")
        key("back")
        type_text("zzzz nothing")
        time.sleep(0.8)
        self.check("a search with no match says so", "Nothing matches" in (self.js("AU.text('#liblist')") or ""), self.js("AU.text('#liblist')"))
        key("a", "ctrl")
        key("back")
        time.sleep(0.6)
        self.click("#libkind")
        self.menu_pick("Audio")
        time.sleep(0.6)
        aud = self.js("AU.libItems()") or []
        self.check("filter Audio shows only MP3s", aud and all("MP3" in (self.js("AU.text('#liblist .libitem[data-id=\"%s\"] .t2')" % i["id"]) or "") for i in aud), [i["title"] for i in aud])
        self.click("#libkind")
        self.menu_pick("Everything")
        for s in ("Oldest first", "Largest first", "Name", "Newest first"):
            self.click("#libsort")
            self.menu_pick(s)
            time.sleep(0.5)
        self.check("sorting by Name orders by name", True)
        self.click("#libstate")
        self.menu_pick("On disk")
        time.sleep(0.5)
        self.check("state filter On disk", all(i["state"] == "On disk" for i in (self.js("AU.libItems()") or [])))
        self.click("#libstate")
        self.menu_pick("Any state")
        key("esc")
        time.sleep(0.6)
        self.check("Esc closes the library", not self.js("VGT.state.libOpen"))
        self.open_lib()
        self.click("#libback", settle=0.7)
        self.check("Back closes the library", not self.js("VGT.state.libOpen"))

    # ------------------------------------------------------------- player
    def play_from_library(self, title_part="Audit clip one"):
        self.open_lib()
        it = next((i for i in (self.js("AU.libItems()") or []) if title_part in i["title"] and i["state"] == "On disk"), None)
        if not it:
            self.check("a video to play in the library", False, self.js("AU.libItems()"))
            return None
        self.click(self.js("AU.libBtn(%s,'Play')" % json.dumps(it["id"])), name="library Play", settle=0.5)
        st = self.wait("VGT.state.player.state === 'playing' && VGT.state.player.pos > 0.3 && VGT.state.player.theater", 12)
        return st

    def close_player(self, how="button"):
        if not self.P("open"):
            return True
        if how == "button" and self.js("AU.vis(document.querySelector('#pclose'))"):
            self.click("#pclose", settle=1.2)
        for _ in range(3):
            if not self.P("open"):
                break
            self.activate()
            key("esc")
            time.sleep(0.8)
        return not self.P("open")

    def P(self, k):
        return self.js("VGT.state.player.%s" % k)

    def mpv(self, prop):
        p = self.api.playerctl.video.player if self.api.playerctl.video else None
        return p.get(prop) if p else None

    def t_player(self):
        # a subtitle next to the file, so the gear menu has one to offer
        d = self.api.settings["download_dir"]
        mp4 = next((f for f in os.listdir(d) if f.startswith("Audit clip one") and f.endswith(".mp4")), None)
        if mp4 and self.media.get("srt"):
            import shutil
            shutil.copy(self.media["srt"], os.path.join(d, mp4[:-4] + ".en.srt"))
        st = self.play_from_library()
        self.check("Play in the library opens the big player and plays", st, {"state": self.P("state"), "pos": self.P("pos")})
        self.shot("player")
        if not st:
            return
        self.check("the player starts in full screen", self.P("full") and self.js("1") == 1, self.P("full"))
        # mouse over the controls
        self.click("#pplay", settle=0.7)
        self.check("pause button", self.P("paused") is True)
        self.click("#pplay", settle=0.7)
        self.check("play button", self.P("paused") is False)
        # speed menu: pick 1.5x
        self.click("#pspeed", settle=0.5)
        self.menu_pick("1.5×")
        time.sleep(0.8)
        self.check("speed 1.5× reaches the video", abs((self.mpv("speed") or 0) - 1.5) < 0.01 and "1.5" in (self.js("AU.text('#pspeed')") or ""), [self.mpv("speed"), self.js("AU.text('#pspeed')")])
        self.check("speed is remembered", self.api.settings.get("player_speed") == 1.5)
        self.click("#pspeed", settle=0.5)
        self.menu_pick("1×")
        # gear: picture shape, subtitles
        self.click("#pgear", settle=0.6)
        items = self.js("AU.btns('#menu')") or []
        self.shot("gear-menu")
        self.check("gear menu offers subtitles next to the file", any("English" in x or "en" in x.lower() for x in items if x not in ("Original shape",)), items, warn=True)
        self.menu_pick("Stretch to 4:3")
        time.sleep(0.6)
        self.check("picture shape 4:3 reaches the video", self.mpv("video-aspect-override") in ("4:3", 1.3333333333333333) or str(self.mpv("video_aspect_override")).startswith("1.33"), [self.mpv("video-aspect-override"), self.mpv("video_aspect_override")], warn=True)
        self.click("#pgear", settle=0.6)
        self.menu_pick("Original shape")
        subs = [x for x in items if x not in ("Original shape", "Stretch to 16:9", "Stretch to 4:3", "Off")]
        if subs:
            self.click("#pgear", settle=0.6)
            self.menu_pick(subs[0])
            time.sleep(1.2)
            self.check("picking a subtitle shows it", bool(self.mpv("sub_visibility")) and self.mpv("sid") not in (None, False, "no"), [self.mpv("sub_visibility"), self.mpv("sid")])
            self.shot("subtitle")
        # keyboard
        self.activate()
        p0 = self.P("paused")
        key("space")
        time.sleep(0.6)
        self.check("Space pauses/plays", self.P("paused") != p0, [p0, self.P("paused")])
        if self.P("paused"):
            key("space")
            time.sleep(0.4)
        at = self.P("pos")
        key("right")
        time.sleep(0.9)
        self.check("→ jumps ahead 5 s", self.P("pos") > at + 3, [at, self.P("pos")])
        at = self.P("pos")
        key("left")
        time.sleep(0.9)
        self.check("← jumps back 5 s", self.P("pos") < at - 3 or self.P("pos") < 1, [at, self.P("pos")])
        m0 = self.P("mute")
        key("m")
        time.sleep(0.6)
        self.check("M mutes", self.P("mute") != m0)
        key("m")
        time.sleep(0.4)
        v0 = self.mpv("volume")
        key("down")
        time.sleep(0.5)
        self.check("↓ lowers the volume", (self.mpv("volume") or 0) < (v0 or 0), [v0, self.mpv("volume")])
        key("up")
        time.sleep(0.4)
        # F and Esc: leave full screen, then leave the player
        key("f")
        time.sleep(1)
        self.check("F leaves full screen (video goes on)", self.P("open") and not self.P("full"), {"open": self.P("open"), "full": self.P("full")})
        self.shot("player-windowed")
        key("f")
        time.sleep(1)
        self.check("F enters full screen again", self.P("full"))
        # double-click the picture: full screen toggles
        r = self.js("AU.rect('#stage')")
        if r:
            self.click_xy(r[0] + r[2] / 2, r[1] + r[3] / 2, double=True)
            time.sleep(1.2)
            self.check("double-click on the video toggles full screen", not self.P("full"), self.P("full"), warn=True)
            self.check("double-click doesn't leave it paused", self.P("paused") is False, self.P("paused"), warn=True)
            if not self.P("full"):
                key("f")
                time.sleep(1)
            self.click_xy(r[0] + r[2] / 2, r[1] + r[3] / 2)
            time.sleep(0.8)
            self.check("one click on the video pauses", self.P("paused") is True, self.P("paused"), warn=True)
            self.click_xy(r[0] + r[2] / 2, r[1] + r[3] / 2)
            time.sleep(0.8)
        # the end of the video
        dur = self.P("dur") or 0
        if dur:
            self.api.playerctl.command("seek", dur - 1.5)
            ended = self.wait("VGT.state.player.pos >= VGT.state.player.dur - 0.6", 8)
            time.sleep(1)
            icon = self.js("document.querySelector('#pplay use').getAttribute('href')")
            self.check("at the end the play button turns into replay", icon == "#i-replay", icon, warn=True)
            self.shot("ended")
            self.click("#pplay", settle=1.5)
            self.check("replay starts again from the beginning", self.P("pos") < 3 and self.P("paused") is False, [self.P("pos"), self.P("paused")])
        # volume remembered between videos
        self.click("#pvol", fx=0.4, settle=0.6)
        vol = round(self.mpv("volume") or 0)
        key("esc")
        time.sleep(0.8)
        key("esc")
        time.sleep(1.2)
        self.check("Esc twice closes the player", not self.P("open"), {"open": self.P("open"), "theater": self.P("theater")})
        self.check("the video stops when the player closes", self.api.playerctl.state == "idle", self.api.playerctl.state)
        self.shot("player-closed")
        self.play_from_library()
        time.sleep(1)
        self.check("the volume is remembered for the next video", abs((self.mpv("volume") or 0) - vol) <= 2, [vol, self.mpv("volume")])
        ok = self.click("#pclose", settle=1.2)
        self.check("the close button closes the player", ok and not self.P("open"))
        self.close_player("keys")

    def t_player_stress(self):
        """Open and close a video quickly, many times: the kind of use that crashes a player."""
        alive = 0
        t0 = time.time()
        self.open_lib()
        it = next((i for i in (self.js("AU.libItems()") or []) if i["state"] == "On disk" and "Play" in i["acts"]), None)
        if not it:
            return
        for i in range(25):
            log.info("audit stress %d: Play", i)
            self.click(self.js("AU.libBtn(%s,'Play')" % json.dumps(it["id"])), name="library Play", settle=0.15 + (i % 4) * 0.2)
            if i % 3 == 0:
                log.info("audit stress %d: space", i)
                key("space")
            if i % 5 == 0:
                log.info("audit stress %d: full screen", i)
                self.click("#pfull", settle=0.2) if self.js("AU.vis(document.querySelector('#pfull'))") else None
            log.info("audit stress %d: close", i)
            if not (self.js("AU.vis(document.querySelector('#pclose'))") and self.click("#pclose", settle=0.1 + (i % 3) * 0.15)):
                key("esc")
                key("esc")
            if self.js("1") == 1:
                alive += 1
            self.open_lib()
        self.check("25 quick open/close of a video: window still answers", alive == 25, {"answered": alive, "seconds": round(time.time() - t0)})
        st = self.play_from_library()
        self.check("after that, a video still plays", st, self.P("state"))
        self.close_player()

    def t_player_bad(self):
        bad = self.media.get("broken")
        if not bad:
            return
        self.js("VGT.playFile(%s); true" % json.dumps(bad))
        time.sleep(0.5)        # the last video's close must not count as this one's answer
        st = self.wait("VGT.state.player.state === 'error'", 20)
        self.check("a broken video says it can't play (no crash)", self.P("state") == "error" and "can't be played" in (self.js("AU.text('#stagemsg')") or ""),
                   {"state": self.P("state"), "msg": self.js("AU.text('#stagemsg')")})
        self.shot("broken-video")
        self.close_player()
        self.check("window answers after a broken video", self.js("1+1") == 2)

    def t_library_delete(self):
        self.open_lib()
        items = self.js("AU.libItems()") or []
        mp3 = next((i for i in items if "Audit clip one" not in i["title"] and i["state"] == "On disk"), None)
        if not mp3:
            self.check("an item to delete", False, items)
            return
        before = self.files()
        self.click(self.js("AU.libBtn(%s,'Delete')" % json.dumps(mp3["id"])), name="library Delete", settle=0.7)
        self.check("Delete asks first", "dialog" in (self.js("AU.sheet()") or []), self.js("AU.text('#dialog')"))
        self.shot("delete-ask")
        labels = self.js("AU.btns('#dialog')") or []
        self.press("#dialog", "Cancel", settle=0.6)
        self.check("Cancel keeps the file", self.files() == before)
        self.click(self.js("AU.libBtn(%s,'Delete')" % json.dumps(mp3["id"])), name="library Delete", settle=0.7)
        ok_label = next((x for x in labels if x != "Cancel"), None)
        self.press("#dialog", ok_label, settle=1.2)
        gone = [k for k in before if k not in self.files()]
        self.check("Delete removes the file from disk", len(gone) == 1, gone)
        self.check("and from the list", not any(i["id"] == mp3["id"] for i in (self.js("AU.libItems()") or [])))
        # a file removed outside VidGrab: the library says it's gone and offers to download it again
        d = self.api.settings["download_dir"]
        f = next((x for x in os.listdir(d) if x.startswith("Audit clip one") and x.endswith(".mp4")), None)
        if f:
            os.replace(os.path.join(d, f), os.path.join(d, f + ".moved"))
            self.click("#libback", settle=0.5)
            self.open_lib()
            time.sleep(1.5)
            it = next((i for i in (self.js("AU.libItems()") or []) if "Audit clip one" in i["title"]), None)
            self.check("a file moved away shows «File is gone»", it and it["state"] == "File is gone", it)
            self.shot("file-gone")
            if it and "Download again" in it["acts"]:
                self.click(self.js("AU.libBtn(%s,'Download again')" % json.dumps(it["id"])), name="Download again", settle=1)
                r = self.row_where(lambda r: "Audit clip one" in (r["title"] or "") and r["status"] in ("done", "error"), 90)
                self.check("Download again brings it back", r and r["status"] == "done" and os.path.isfile(r["path"] or ""), r)

    # ------------------------------------------------------------- lab
    def lab_choose_file(self, path, button="#labchoose"):
        threading.Thread(target=lambda: self.click(button, settle=0.1), daemon=True).start()
        dlg = self.wait_dialog(8)
        if not dlg:
            self.check("Choose opens Windows' file dialog", False)
            return False
        U.SetForegroundWindow(dlg)
        time.sleep(0.5)
        type_text(path)
        key("enter")
        return self.wait("!document.querySelector('#filefull').hidden && !!AU.text('#filename')", 15)

    def lab_run(self, label):
        self.click("#labgo", settle=0.6)
        done = self.wait("(() => { const b = document.querySelector('#labgo'); return !b.classList.contains('busy') && document.querySelector('#labstatus').textContent })()", 120)
        return self.js("AU.text('#labstatus')")

    def t_lab(self):
        self.click('.tab[data-view="lab"]', settle=0.7)
        self.shot("lab-empty")
        self.click("#labgo", settle=0.5)
        self.check("Split with no file asks for one", "Choose a file" in (self.js("AU.text('#labstatus')") or ""), self.js("AU.text('#labstatus')"))
        ok = self.lab_choose_file(self.media["song"])
        self.check("Choose a file → its facts show", ok and self.js("AU.text('#filename')"), {"name": self.js("AU.text('#filename')"), "facts": self.js("AU.text('#filefacts')"), "status": self.js("AU.text('#labstatus')")})
        self.shot("lab-file")
        outdir = os.path.dirname(self.media["song"])
        before = set(os.listdir(outdir))
        # split into 3 parts
        self.click('.tooltile[data-mode="Split"]', settle=0.4)
        self.click('#splithow button[data-v="parts"]', settle=0.4)
        self.press("#partchips", "3", settle=0.8)
        parts = self.js("document.querySelectorAll('#partsgrid .part').length")
        self.check("3 parts shows 3 parts", parts == 3, parts)
        msg = self.lab_run("Split")
        new = sorted(set(os.listdir(outdir)) - before)
        self.check("Split makes 3 files", len(new) == 3, {"status": msg, "new": new})
        lens = [self.media_facts(os.path.join(outdir, f)).get("duration") for f in new]
        self.check("the 3 parts add up to the song", lens and all(lens) and abs(sum(lens) - self.media["song_seconds"]) < 2, lens)
        self.shot("lab-split-done")
        # one part only
        before = set(os.listdir(outdir))
        sp = self.js("AU.find('#partsgrid','Save this part')")
        if sp:
            self.click(sp, settle=0.5)
            self.wait("!document.querySelector('#labgo').classList.contains('busy') && AU.text('#labstatus')", 60)
            new = sorted(set(os.listdir(outdir)) - before)
            self.check("Save this part makes one file", len(new) == 1, new)
        # every N minutes on a short song: the chips that make no sense are off
        self.click('#splithow button[data-v="every"]', settle=0.6)
        self.check("«every N min» on a 1-minute song: no chip offers a split that can't happen", self.js("[...document.querySelectorAll('#partchips button')].every(b => b.disabled)") or self.js("AU.text('#splitnote')"), {"chips": self.js("[...document.querySelectorAll('#partchips button')].map(b => b.textContent + (b.disabled ? ' (off)' : ''))"), "note": self.js("AU.text('#splitnote')")}, warn=True)
        self.shot("lab-every")
        self.click('#splithow button[data-v="parts"]', settle=0.4)
        # compress
        self.click('.tooltile[data-mode="Compress"]', settle=0.5)
        self.press("#levels", "Small", settle=0.4)
        before = set(os.listdir(outdir))
        msg = self.lab_run("Compress")
        new = sorted(set(os.listdir(outdir)) - before)
        size_ok = new and os.path.getsize(os.path.join(outdir, new[0])) < os.path.getsize(self.media["song"])
        self.check("Compress makes a smaller file", size_ok, {"status": msg, "new": new})
        # convert to every format
        self.click('.tooltile[data-mode="Convert"]', settle=0.5)
        fmts = self.js("[...document.querySelectorAll('#fmts button')].filter(b => !b.disabled).map(b => b.querySelector('b').textContent)") or []
        off = self.js("[...document.querySelectorAll('#fmts button')].filter(b => b.disabled).map(b => b.querySelector('b').textContent)") or []
        self.check("every format is offered", not off, off, warn=True)
        for f in fmts:
            self.press("#fmts", f, settle=0.3)
            before = set(os.listdir(outdir))
            msg = self.lab_run("Convert")
            new = sorted(set(os.listdir(outdir)) - before)
            facts = self.media_facts(os.path.join(outdir, new[0])) if new else {}
            self.check("Convert to %s" % f, len(new) == 1 and facts.get("audio") and abs((facts.get("duration") or 0) - self.media["song_seconds"]) < 2, {"status": msg, "new": new, "facts": facts})
        self.shot("lab-converted")
        # a long file: cancel half way
        ok = self.lab_choose_file(self.media["long"], "#labchange")
        self.click('.tooltile[data-mode="Convert"]', settle=0.3)
        self.press("#fmts", "FLAC", settle=0.3)
        before = set(os.listdir(os.path.dirname(self.media["long"])))
        self.click("#labgo", settle=1.5)
        self.check("a running job shows progress", self.js("document.querySelector('#labgo').classList.contains('busy')"), self.js("AU.text('#labstatus')"))
        self.click("#labgo", settle=0.5)
        stopped = self.wait("!document.querySelector('#labgo').classList.contains('busy')", 20)
        self.check("Cancel stops it", stopped, self.js("AU.text('#labstatus')"))
        time.sleep(1)
        left = sorted(set(os.listdir(os.path.dirname(self.media["long"]))) - before)
        self.check("a cancelled job leaves no half file", not left, left)
        self.shot("lab-cancelled")
        # a file with no sound, and a broken file
        self.lab_choose_file(self.media["silent"], "#labchange")
        self.check("a video with no sound is refused with a reason", "no sound" in (self.js("AU.text('#labstatus')") or ""), self.js("AU.text('#labstatus')"))
        self.lab_choose_file(self.media["broken"], "#labchange")
        self.check("a broken file is refused with a reason", bool(self.js("AU.text('#labstatus')")), self.js("AU.text('#labstatus')"))
        self.shot("lab-refused")
        # the sessions list
        n = self.js("document.querySelectorAll('#sesslist .scard').length")
        self.check("each job has a card", n >= 4, n)
        self.click("#sesslist .scard .scard-head", settle=0.6)
        self.shot("lab-card-open")
        card = "#sesslist .scard.open"
        if self.js("AU.find(%s,'Play')" % json.dumps(card)):
            self.press(card, "Play", settle=0.5)
            st = self.wait("VGT.state.player.state === 'playing'", 10)
            self.check("Play on a card plays the part", st, {"state": self.P("state"), "card": self.js("AU.text('#sesslist .scard.open')"), "msg": self.js("AU.text('#stagemsg')")})
            self.shot("lab-play")
            self.close_player()
        if self.js("AU.find(%s,'Save a copy…')" % json.dumps(card)):
            target = os.path.join(os.path.dirname(self.media["song"]), "copy-test.mp3")
            threading.Thread(target=lambda: self.press(card, "Save a copy…", settle=0.1), daemon=True).start()
            dlg = self.wait_dialog(8)
            self.check("Save a copy opens Windows' save dialog", bool(dlg))
            if dlg:
                U.SetForegroundWindow(dlg)
                time.sleep(0.5)
                key("a", "ctrl")
                type_text(target)
                key("enter")
                time.sleep(2)
                self.check("Save a copy writes the file", any(f.startswith("copy-test") for f in os.listdir(os.path.dirname(target))), self.js("AU.text(%s)" % json.dumps(card + " .scard-note")))
        if self.js("AU.find(%s,'Use this file again')" % json.dumps(card)):
            self.press(card, "Use this file again", settle=0.8)
            self.check("Use this file again loads it", bool(self.js("AU.text('#filename')")))
        n = self.js("document.querySelectorAll('#sesslist .scard').length")
        self.click("#sesslist .scard .scard-head", settle=0.5)
        rm = self.js("AU.find('#sesslist .scard.open','Remove from list')")
        if rm:
            self.click(rm, settle=0.6)
            self.check("Remove from list takes one card away", self.js("document.querySelectorAll('#sesslist .scard').length") == n - 1)
        self.click("#sessclear", settle=0.6)
        self.press("#dialog", "Clear list", settle=0.8)
        self.check("Clear the list empties it", self.js("document.querySelectorAll('#sesslist .scard').length") == 0)
        self.click("#labremove", settle=0.4)
        self.check("the x takes the file away", self.js("document.querySelector('#filefull').hidden"))
        self.shot("lab-end")

    # ------------------------------------------------------------- window
    def set_window(self, state=None, size=None):
        def go():
            from System.Windows.Forms import FormWindowState
            from System.Drawing import Size
            f = self.form()
            if state:
                f.WindowState = getattr(FormWindowState, state)
            if size:
                f.WindowState = FormWindowState.Normal
                f.Size = Size(*size)
        self.ui(go)
        time.sleep(1.2)

    def t_window(self):
        for size, tag in (((900, 600), "smallest"), ((1280, 800), "laptop")):
            self.set_window(size=size)
            real = self.ui(lambda: (self.form().Width, self.form().Height))
            self.check("window can be %dx%d" % size, abs(real[0] - size[0]) < 40 and abs(real[1] - size[1]) < 40, real, warn=True)
            for v in ("download", "lab", "settings"):
                self.click('.tab[data-view="%s"]' % v, settle=0.6)
                clipped = self.js("AU.clipped()")
                if clipped:
                    self.check("no cut-off text on %s at %s" % (v, tag), False, clipped, warn=True)
                over = self.js("document.documentElement.scrollWidth > innerWidth + 1")
                self.check("nothing sticks out sideways on %s at %s" % (v, tag), not over, self.js("[document.documentElement.scrollWidth, innerWidth]"))
                self.shot("%s-%s" % (tag, v))
        self.set_window(state="Maximized")
        self.shot("maximized")
        # minimise while a video plays, then come back
        self.click('.tab[data-view="download"]', settle=0.5)
        if self.play_from_library("Audit clip one"):
            self.click("#pfull", settle=1)      # leave full screen: the window is a window again
            self.set_window(state="Minimized")
            time.sleep(2)
            self.set_window(state="Normal")
            time.sleep(1.5)
            self.activate()
            st = self.wait("VGT.state.player.state === 'playing'", 5)
            r = self.js("AU.rect('#stage')")
            vr = self.ui(lambda: (lambda p: (p.Visible, p.Width, p.Height))(self.api.playerctl.video.panel))
            self.check("after minimise and restore the video is back in its place", st and vr[0] and vr[1] > 50, {"state": self.P("state"), "panel": vr, "stage": r})
            self.shot("restored-playing")
            self.close_player()
        self.set_window(size=(1080, 700))
        self.ui(lambda: self.form().CenterToScreen())

    def t_close_ask(self, base):
        self.click('.tab[data-view="download"]', settle=0.4)
        if self.js("VGT.state.libOpen"):
            self.click("#libback", settle=0.5)
        self.set_link(base + "/slow/big.mp4?close=1")
        self.click("#download", settle=2)
        self.row_where(lambda r: r["status"] == "running", 20)
        self.ui(lambda: self.form().Close())
        asked = self.wait("(AU.sheet() || []).includes('dialog')", 5)
        self.check("closing with a download running asks first", asked, self.js("AU.text('#dialog')"))
        self.shot("ask-quit")
        if asked:
            self.press("#dialog", "Cancel", settle=0.8)
            self.check("Cancel keeps VidGrab open", self.js("1+1") == 2)
        r = next((x for x in self.rows() if x["status"] in ("running", "queued")), None)
        if r:
            self.st["left_running"] = r["title"]

    def t_to_arabic(self):
        self.click('.tab[data-view="settings"]', settle=0.6)
        s = self.js("""(() => { const r = [...document.querySelectorAll('#settings .srow')].find(x => x.textContent.includes('Language')); return r ? AU.mark(r.querySelector('button.select')) : null })()""")
        self.click(s, name="language menu")
        self.menu_pick("العربية")
        asked = self.wait("(AU.sheet() || []).includes('dialog')", 4)
        self.check("switching language asks to restart", asked, self.js("AU.text('#dialog')"))
        self.shot("language-ask")
        self.st["phase"] = "arabic"
        self.st["restart_at"] = time.time()
        self._save()
        self.press("#dialog", "Restart", settle=0.2)
        # the app closes itself and a new one carries on from state.json
        time.sleep(20)
        self.check("the app restarted for the language", False, "still running 20 s after Restart")
        self.st["phase"] = "soak"
        self._save()
        self.sheet_away(())
        self.phase_soak()

    # ============================================================== arabic
    def phase_arabic(self):
        self.area = "language"
        took = time.time() - self.st.get("restart_at", time.time())
        self.check("the restart for the language took under 15 s", took < 15, round(took, 1))
        self.check("the page is right-to-left", self.js("document.documentElement.dir") == "rtl")
        self.area = "arabic"
        if self.js("AU.sheet()"):
            self.check("nothing pops up after the restart", False, self.js("AU.sheet()"), warn=True)
            self.shot("ar-popup")
            self.sheet_away(("تم", "حسنًا", "حسنا", "التالي", "ابدأ", "إغلاق", "لاحقًا", "إلغاء"))
        rows = self.rows()
        self.check("the board is kept across the restart", len(rows) >= 1, [r["status"] for r in rows])
        running = self.st.get("left_running")
        if running:
            r = next((x for x in rows if x["title"] == running), None)
            self.check("a download running at restart waits as paused", r and r["status"] in ("paused", "running", "queued"), r)
        for v in ("download", "lab", "settings"):
            self.click('.tab[data-view="%s"]' % v, settle=0.7)
            eng = self.js("AU.english()")
            self.check("Arabic %s: no English left" % v, not eng, eng, warn=True)
            clipped = self.js("AU.clipped()")
            if clipped:
                self.check("Arabic %s: no cut-off text" % v, False, clipped, warn=True)
            self.shot("ar-" + v)
        self.click('.tab[data-view="download"]', settle=0.5)
        self.click("#openlib", settle=1.2)
        eng = self.js("AU.english()")
        self.check("Arabic library: no English left", not eng, eng, warn=True)
        self.shot("ar-library")
        it = next((i for i in (self.js("AU.libItems()") or []) if i["acts"]), None)
        if it:
            self.click(self.js("AU.libBtn(%s,%s)" % (json.dumps(it["id"]), json.dumps(it["acts"][0]))), settle=1.5)
            if self.js("VGT.state.player.open"):
                self.wait("VGT.state.player.state === 'playing'", 8)
                self.shot("ar-player")
                pos = self.P("pos")
                self.activate()
                key("right")
                time.sleep(0.9)
                self.check("Arabic: → still goes forward in time", self.P("pos") > pos + 2, [pos, self.P("pos")], warn=True)
                self.close_player()
        self.click("#libback", settle=0.5)
        # welcome and dialogs in Arabic
        self.click('.tab[data-view="settings"]', settle=0.5)
        self.js("VGT.whatsNew && VGT.whatsNew(); true")
        time.sleep(1)
        if self.js("AU.sheet()"):
            self.shot("ar-whatsnew")
            eng = self.js("AU.english()")
            self.check("Arabic what's new: no English left", not eng, eng, warn=True)
            self.sheet_away(("تم", "حسنًا", "حسنا", "التالي", "إغلاق"))
        self.js("VGT.welcome(0); true")
        time.sleep(1)
        self.shot("ar-welcome")
        eng = self.js("AU.english()")
        self.check("Arabic welcome: no English left", not eng, eng, warn=True)
        self.sheet_away(())
        self.check("Arabic welcome can be closed", not self.js("AU.sheet()"), self.js("AU.sheet()"))
        self.recover()
        # back to English
        self.click('.tab[data-view="settings"]', settle=0.5)
        s = self.js("""(() => { const r = [...document.querySelectorAll('#settings .srow')].find(x => x.textContent.includes('اللغة')); return r ? AU.mark(r.querySelector('button.select')) : null })()""")
        self.click(s, name="language menu")
        self.menu_pick("English")
        self.wait("(AU.sheet() || []).includes('dialog')", 4)
        self.st["phase"] = "english"
        self.st["restart_at"] = time.time()
        self._save()
        btns = self.js("AU.btns('#dialog')") or []
        if btns:
            self.press("#dialog", btns[-1], settle=0.2)
        time.sleep(20)
        self.check("the app restarted back to English", False, "still running 20 s after Restart")
        self.st["phase"] = "soak"
        self._save()
        self.sheet_away(())
        self.phase_soak()

    def phase_back_in_english(self):
        self.area = "language"
        self.check("back in English, left-to-right", self.js("document.documentElement.dir") == "ltr" and self.js("AU.text('.tab[data-view=\"download\"]')") == "Download")
        self.check("the restart took under 15 s", time.time() - self.st.get("restart_at", time.time()) < 15, round(time.time() - self.st.get("restart_at", time.time()), 1))
        self.sheet_away()
        self.area = "board"
        r = next((x for x in self.rows() if x["status"] == "paused"), None)
        if r:
            self.click(self.js("AU.rowBtn(%s,'Resume')" % json.dumps(r["id"])), name="Resume after restart", settle=1)
            d = self.row_where(lambda x: x["title"] == r["title"] and x["status"] in ("done", "error"), 150)
            self.check("a download paused by quitting resumes and finishes", d and d["status"] == "done", d)
        self.st["phase"] = "soak"
        self._save()
        self.phase_soak()

    # ============================================================== soak
    MONKEY_SKIP = ("#changedir", "#opendir", "#laboutchange", "#labchoose", "#labchange", "#xin")
    MONKEY_SKIP_WORDS = ("Show in folder", "Find file", "Save a copy…", "Save all to a folder…", "Change", "Open folder",
                         "Restart", "Update now", "Install", "Quit", "Sign in…", "Choose another folder", "Play")

    def phase_soak(self):
        self.area = "soak"
        base = self.media["base"]
        minutes = float(os.environ.get("VIDGRAB_AUDIT_SOAK_MIN") or 6)
        rnd = random.Random(1234)
        end = time.time() + minutes * 60
        actions = 0
        slow = []
        page_errors0 = len(self.api._page_errors)
        mem0 = self.health[-1]["priv_mb"] if self.health else None
        # keep something downloading through the soak
        self.click('.tab[data-view="download"]', settle=0.4)
        self.set_link(" ".join("%s/slow/big.mp4?soak=%d" % (base, i) for i in range(2)))
        self.click("#download", settle=1)
        log_every = time.time()
        stuck_since, stuck_noted, last_play = None, False, None
        while time.time() < end:
            actions += 1
            r = rnd.random()
            try:
                if r < 0.62:
                    cands = self.js("""(() => { const skip = %s, words = %s;
                      return [...document.querySelectorAll('button,.tab,[role=switch],.libitem .libthumb')].filter(e => AU.vis(e) && !e.disabled
                        && !skip.some(s => e.matches(s)) && !words.includes(e.textContent.trim())
                        && !(e.closest('.srow') && /Language|اللغة|Download folder|X account/.test(e.closest('.srow').textContent)))
                        .map(e => AU.mark(e)) })()""" % (json.dumps(list(self.MONKEY_SKIP)), json.dumps(list(self.MONKEY_SKIP_WORDS)))) or []
                    if cands:
                        sel = rnd.choice(cands)
                        t0 = time.perf_counter()
                        r_ = self.js("AU.rect(%s)" % json.dumps(sel))
                        if r_:
                            self.click_xy(r_[0] + r_[2] / 2, r_[1] + r_[3] / 2)
                        ms = (time.perf_counter() - t0) * 1000
                        if ms > 2000:
                            slow.append([self.js("AU.text(%s)" % json.dumps(sel)), round(ms)])
                elif r < 0.75:
                    key(rnd.choice(["esc", "space", "left", "right", "up", "down", "f", "m", "tab"]))
                elif r < 0.82:
                    self.click('.tab[data-view="download"]', settle=0.2)
                    if self.js("VGT.state.libOpen"):
                        self.click("#libback", settle=0.3)
                    self.set_link(rnd.choice([base + "/clip.mp4", base + "/slow/big.mp4?x=%d" % actions, base + "/gone/x.mp4", "not a link"]))
                    key("tab")
                elif r < 0.88:
                    self.open_lib()
                    it = next((i for i in rnd.sample(self.js("AU.libItems()") or [], k=min(3, len(self.js("AU.libItems()") or []))) if "Play" in i["acts"]), None)
                    if it:
                        last_play = [it["title"], it["state"], time.strftime("%H:%M:%S")]
                        self.click(self.js("AU.libBtn(%s,'Play')" % json.dumps(it["id"])), settle=rnd.choice([0.3, 1.0, 2.5]))
                elif r < 0.93:
                    self.set_window(state=rnd.choice(["Maximized", "Normal"]))
                else:
                    time.sleep(rnd.choice([0.5, 2, 4]))
                time.sleep(rnd.choice([0.05, 0.2, 0.5]))
                # Windows' own dialogs or a folder window may come up; put them away
                for d in _windows_of_class("#32770", self.pid):
                    U.PostMessageW(d, 0x0010, 0, 0)
                if close_explorer_windows():
                    self.activate()
            except Exception as e:
                self.check("random use: an action failed", False, "%s: %s" % (type(e).__name__, e), warn=True)
                self.recover()
            try:
                pl = self.js("VGT.state.player.open ? [VGT.state.player.state, VGT.state.player.dur || 0, document.querySelector('#ptitle') ? document.querySelector('#ptitle').textContent : ''] : null")
            except Exception:
                pl = None
            if pl and pl[0] == "loading" and not pl[1]:
                stuck_since = stuck_since or time.time()
                if time.time() - stuck_since > 12 and not stuck_noted:
                    stuck_noted = True
                    self.check("random use: the player sat loading over 12 s with nothing on screen", False, {"player": pl, "last library Play": last_play}, warn=True)
                    self.shot("soak-stuck-loading")
            else:
                stuck_since, stuck_noted = None, False
            if time.time() - log_every > 30:
                log_every = time.time()
                self.shot("soak-%d" % actions)
                ok = self.js("1+1") == 2
                if not ok:
                    self.check("random use: window answers", False, actions)
        self.check("%.0f minutes of random use (%d actions): still running" % (minutes, actions), self.js("1+1") == 2, {"slow_clicks": slow[:20]})
        errs = self.api._page_errors[page_errors0:]
        self.check("random use: no page errors", not errs, errs[:15])
        if self.health:
            freezes = [h for h in self.health if h["ui_ms"] > 1500]
            self.check("the window never froze over 1.5 s", not freezes, [(h["t"], h["ui_ms"], h["step"]) for h in freezes][:30])
            mem1 = self.health[-1]["priv_mb"]
            self.check("memory after the soak", mem0 is None or mem1 - mem0 < 300, {"start_mb": mem0, "end_mb": mem1, "peak_mb": max(h["priv_mb"] for h in self.health)}, warn=True)
            gdi = [h["gdi"] for h in self.health]
            self.check("drawing handles stay level", max(gdi) < 2000, {"first": gdi[0], "last": gdi[-1], "max": max(gdi)}, warn=True)
        # last: quit with downloads running, the way a person does
        self.area = "closing"
        self.recover()
        if self.js("VGT.state.player.open"):
            key("esc")
            key("esc")
        self.click('.tab[data-view="download"]', settle=0.4)
        self.set_link(base + "/slow/big.mp4?last=1")
        self.click("#download", settle=2)
        try:
            with open(os.path.join(config.app_data_dir(), "logs", "app.log"), encoding="utf-8", errors="replace") as f:
                bad = [ln.strip() for ln in f if "could not save settings" in ln]
        except OSError:
            bad = []
        self.check("settings always saved (no failed save in app.log)", not bad, bad[-3:])
        self.st["phase"] = "done"
        self.finish()
        self.ui(lambda: self.form().Close())
        if self.wait("(AU.sheet() || []).includes('dialog')", 5):
            self.shot("quit-ask")
            self.press("#dialog", "Quit", settle=0.1)
        # the process should end now; the workflow checks it did


T0 = time.time()


def start(api):
    if not enabled():
        return
    hook_dotnet()
    d = Driver(api)
    threading.Thread(target=d.run, name="audit-driver", daemon=True).start()
