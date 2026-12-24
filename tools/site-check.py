"""Every site in a links file, checked the way the app uses it: read, preview, download.

    python tools/site-check.py                      # reads tools/site-links.txt
    python tools/site-check.py my-links.txt --no-download

For each link, three separate answers, each with the real reason when it fails:

  read      engine.probe(): the title, the qualities and their sizes, exactly what the window
            and the browser extension show.
  preview   the app's own preview path: engine.cached_info -> player.sources -> the default
            source (720p or below), the relay for file hosts, the DRM check, then libmpv opens
            it with no window (vo=null, ao=null) and has to start playing. "no mpv" when libmpv
            is not installed on this machine.
  download  engine.DownloadManager runs a real Job at the smallest quality the site offers (MP3
            for sites with no video), into a temporary folder that is deleted afterwards. A file
            on disk with a size is a pass.

The links file: `Name | url` per line; blank lines and lines starting with # are ignored.
Writes a Markdown table to stdout (and to $GITHUB_STEP_SUMMARY when it is set) and the raw
results as JSON next to it with --json. With --strict, exit code 1 when any link fails to be read.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import shutil
import sys
import tempfile
import threading
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from vidgrab import config, engine, extractors, player, streamrelay  # noqa: E402


RAW = []     # the last failures as yt-dlp raised them, for --detail


def with_timeout(fn, seconds):
    """Run fn() on a thread; (result, None) or (None, reason). A stuck site cannot hang the run."""
    box = {}

    def run():
        try:
            box["ok"] = fn()
        except Exception as e:          # noqa: BLE001 - reported, not swallowed
            box["err"] = engine.clean_error(e) or type(e).__name__
            chain, cur = [], e
            while cur is not None and len(chain) < 4:
                chain.append(f"{type(cur).__name__}: {cur}")
                cur = cur.__cause__ or cur.__context__
            RAW.append(" <- ".join(chain)[:1500])
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(seconds)
    if t.is_alive():
        return None, f"no answer in {seconds} s"
    if "err" in box:
        return None, box["err"]
    return box.get("ok"), None


# --------------------------------------------------------------------------- read
def read(url, settings):
    info, err = with_timeout(lambda: engine.probe(url, settings), 120)
    if err:
        return None, {"ok": False, "why": err}
    vids = info.get("video_options") or []
    auds = info.get("audio_options") or []
    sized = sum(1 for o in vids if o.get("size")) + sum(1 for o in auds if o.get("size"))
    return info, {
        "ok": True,
        "site": info.get("site") or info.get("domain") or "",
        "title": (info.get("title") or "")[:60],
        "qualities": [o.get("label") or f"{o.get('res')}p" for o in vids],
        "audio": [o.get("kbps") for o in auds],
        "sized": sized,
        "options": len(vids) + len(auds),
        "playlist": bool(info.get("is_playlist")),
        "live": bool(info.get("is_live")),
    }


# --------------------------------------------------------------------------- preview
class HeadlessPlayer(player.Player):
    """The app's Player with no window: same open() (relay, headers, separate audio), but
    libmpv decodes into nothing. Only __init__ differs, so what is checked is the real path."""

    def __init__(self, on_event):        # noqa: D401 - mirrors Player.__init__ without a window
        import queue
        mpv = player.load()
        self._mpv = mpv
        self.said = []                       # mpv's own warnings and errors, for the report
        self.m = mpv.MPV(vo="null", ao="null", input_default_bindings=False, osc=False,
                         keep_open="yes", idle="yes", force_window="no", cache="yes",
                         ytdl=False, terminal=False, loglevel="warn",
                         log_handler=lambda lvl, comp, msg: self.said.append(f"{comp}: {msg.strip()}"))
        self.on_event = on_event
        self._jobs = queue.Queue()
        threading.Thread(target=self._work, daemon=True, name="mpv-commands").start()
        self._props = {}
        for name in player._WATCHED:
            self.m.observe_property(name.replace("_", "-"), self._observed)

        @self.m.event_callback("playback-restart")
        def _restart(_):
            on_event("playing")

        @self.m.event_callback("end-file")
        def _end(ev):
            if getattr(ev.data, "reason", None) == mpv.MpvEventEndFile.ERROR:
                on_event("error")


def preview(url, settings, info):
    if info.get("is_playlist"):
        return {"ok": None, "why": "playlist: the preview opens one video"}
    full = engine.cached_info(url, settings)
    srcs = player.sources(full) if full else []
    if not srcs:
        return {"ok": False, "why": "no playable source in the answer"}
    if extractors.match(url) or any(s["video"].get("protocol") in ("mega", "abyss") for s in srcs):
        for s in srcs:
            s["relay"] = True
    src = srcs[player.default_source(srcs)]
    if player.drm_locked(src):
        return {"ok": False, "why": "copy-protected (DRM): the app shows no preview", "label": src["label"]}
    if not player.available():
        return {"ok": None, "why": "no mpv on this machine", "label": src["label"]}
    events = []
    done = threading.Event()

    def on_event(name):
        events.append(name)
        if name in ("playing", "error"):
            done.set()
    try:
        p = HeadlessPlayer(on_event)
    except Exception as e:      # noqa: BLE001
        return {"ok": None, "why": f"mpv would not start: {e}", "label": src["label"]}
    try:
        p.open(src)
        t0 = time.monotonic()
        done.wait(60)
        # "playing" is mpv's playback-restart; insist the clock actually moves
        moved = False
        while "error" not in events and time.monotonic() - t0 < 75:
            if (p.get("time_pos", 0) or 0) > 0.5 or (p.get("demuxer_cache_time", 0) or 0) > 1:
                moved = True
                break
            time.sleep(0.25)
        took = round(time.monotonic() - t0, 1)
        if moved:
            return {"ok": True, "label": src["label"], "relay": bool(src.get("relay")), "secs": took}
        why = "mpv could not open the stream" if "error" in events else "it never started playing"
        said = [ln for ln in p.said if ln][-3:]
        v = src["video"]
        out = {"ok": False, "why": why + (": " + " / ".join(said) if said else ""), "label": src["label"],
               "relay": bool(src.get("relay")), "protocol": v.get("protocol"), "ext": v.get("ext"),
               "split_audio": bool(src.get("audio"))}
        if src.get("relay") and str(v.get("url", "")).startswith("http"):
            out["asked_with"] = which_headers(v["url"], src["headers"])
        return out
    finally:
        p.close()


def which_headers(url, headers):
    """When the relay is refused: the server's answer to the same link asked a few ways, so the
    report shows which request header the host now checks (status code per way)."""
    from curl_cffi import requests as creq
    relay = {k: v for k, v in headers.items() if k.lower() in ("referer", "origin", "cookie", "authorization")}
    pick = {k.lower(): v for k, v in headers.items()}
    ways = {
        "relay": relay,
        "+ua": {**relay, "User-Agent": pick.get("user-agent", "")},
        "+lang": {**relay, "Accept-Language": pick.get("accept-language", "")},
        "+ua+lang": {**relay, "User-Agent": pick.get("user-agent", ""),
                     "Accept-Language": pick.get("accept-language", "")},
        "all": dict(headers),
    }
    got = {}
    for name, h in ways.items():
        try:
            got[name] = creq.get(url, headers={k: v for k, v in h.items() if v},
                                 impersonate=streamrelay.browser_target(),
                                 timeout=15, stream=True).status_code
        except Exception as e:      # noqa: BLE001 - reported
            got[name] = type(e).__name__
    import urllib.request
    for name, h in (("urllib relay", relay), ("urllib all", dict(headers))):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=15) as r:
                got[name] = r.status
        except Exception as e:      # noqa: BLE001 - reported
            got[name] = getattr(e, "code", type(e).__name__)
    return got


# --------------------------------------------------------------------------- download
def download(url, settings, info):
    """The smallest quality first (quick); when that fails, 720p or the best below it, so the
    report can say whether the site fails or only that one quality does."""
    vids = info.get("video_options") or []
    if info.get("is_live"):
        return {"ok": None, "why": "live stream: not downloaded in a check"}
    if vids:
        smallest = min(vids, key=lambda o: o.get("res") or 99999)
        first = run_job(url, settings, "video", str(smallest.get("res") or "best"))
        if first["ok"]:
            return first
        second = run_job(url, settings, "video", "720")
        second["first_try"] = f"{first['quality']}: {first.get('why', '')}"
        second["first_log"] = first.get("log", [])
        return second
    first = run_job(url, settings, "video", "best")       # no sizes known: the app's "Best"
    if first["ok"]:
        return first
    second = run_job(url, settings, "audio", "128")
    second["first_try"] = f"video best: {first.get('why', '')}"
    return second


def log_tail(n=12):
    """The app's own log for the job that just failed (yt-dlp's warnings and errors)."""
    try:
        path = pathlib.Path(engine.app_data_dir()) / "logs" / "vidgrab.log"
        return path.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]
    except OSError:
        return []


def run_job(url, settings, mode, quality):
    out = tempfile.mkdtemp(prefix="vg-site-")
    done = threading.Event()

    def on_update(job):
        if job.finished:
            done.set()
    mgr = engine.DownloadManager(dict(settings, download_dir=out), on_update)
    job = engine.Job(url=url, mode=mode, quality=quality, playlist=False, out_dir=out)
    t0 = time.monotonic()
    mgr.submit(job)
    finished = done.wait(360)
    try:
        if not finished:
            mgr.cancel(job)
            done.wait(20)
            return {"ok": False, "why": "still downloading after 6 minutes", "mode": mode, "quality": quality}
        files = [p for p in pathlib.Path(out).rglob("*") if p.is_file()]
        size = sum(p.stat().st_size for p in files)
        if job.status == "done" and size > 0:
            return {"ok": True, "mode": mode, "quality": quality, "bytes": size,
                    "secs": round(time.monotonic() - t0, 1)}
        return {"ok": False, "why": engine.clean_error(job.detail) or job.status, "mode": mode,
                "quality": quality, "log": log_tail()}
    finally:
        shutil.rmtree(out, ignore_errors=True)


# --------------------------------------------------------------------------- report
def mark(r):
    return "—" if r is None or r.get("ok") is None else ("✅" if r["ok"] else "❌")


def table(rows):
    out = ["| Site | Read (qualities · sizes) | Preview | Download |", "|---|---|---|---|"]
    for row in rows:
        rd, pv, dl = row["read"], row.get("preview"), row.get("download")
        if rd["ok"]:
            q = ", ".join(rd["qualities"][:6]) or ("audio " + ", ".join(map(str, rd["audio"][:3])) if rd["audio"] else "one file")
            rtxt = f"✅ {q} · {rd['sized']}/{rd['options']} sized"
        else:
            rtxt = f"❌ {rd['why'][:90]}"
        ptxt = mark(pv) + (f" {pv.get('label', '')}" if pv and pv.get("ok") else "")
        if pv and not pv.get("ok"):
            ptxt += f" {pv.get('why', '')[:70]}"
        dtxt = mark(dl)
        if dl and dl.get("ok"):
            dtxt += f" {dl['quality']} {engine.fmt_bytes(dl['bytes'])}"
        elif dl:
            dtxt += f" {dl.get('why', '')[:70]}"
        if dl and dl.get("first_try"):
            dtxt += f" (first try {dl['first_try'][:60]})"
        out.append(f"| {row['name']} | {rtxt} | {ptxt} | {dtxt} |")
    return "\n".join(out)


def x_relays(url):
    """What X's public relays answer for a post the app couldn't read (for --detail)."""
    import urllib.error
    import urllib.request
    twid = extractors.TwitterRelayIE._match_valid_url(url).group("id")
    out = []
    templates = list(extractors.TwitterRelayIE._RELAYS) + [
        t for t in ("https://api.vxtwitter.com/i/status/{id}", "https://api.fxtwitter.com/i/status/{id}")
        if t not in extractors.TwitterRelayIE._RELAYS]
    for template in templates:
        host = re.sub(r"^https?://([^/]+).*", r"\1", template)
        req = urllib.request.Request(template.format(id=twid),
                                     headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                status, body = r.status, r.read()
        except urllib.error.HTTPError as e:
            status, body = e.code, e.read()
        except Exception as e:          # noqa: BLE001 - reported
            out.append(f"relay {host}: {type(e).__name__}: {e}")
            continue
        try:
            data = json.loads(body)
        except ValueError:
            out.append(f"relay {host}: HTTP {status}, not JSON: {body[:120]!r}")
            continue
        if isinstance(data, dict) and "media_extended" in data:          # vxtwitter's shape
            out.append(f"relay {host}: HTTP {status} keys={sorted(data)[:12]} "
                       f"media={[m.get('type') for m in data.get('media_extended') or []]} "
                       f"sensitive={data.get('possibly_sensitive')}")
            continue
        tweet = (data.get("tweet") or data.get("status")) if isinstance(data, dict) else None
        media = ((tweet or {}).get("media") or {})
        out.append(f"relay {host}: HTTP {status} code={data.get('code')} message={data.get('message') or data.get('error')!r} "
                   f"tweet={'yes' if tweet else 'no'} media keys={sorted(media)} "
                   f"all={[m.get('type') for m in media.get('all') or []]} "
                   f"videos={[m.get('type') for m in media.get('videos') or []]} "
                   f"sensitive={(tweet or {}).get('possibly_sensitive')}")
    return out


def secret_parts(urls):
    """What --private keeps out of the output: each whole link, and every piece of it that names
    the file (path parts, MEGA's key after #), longest first so a part never hides half a word."""
    parts = set()
    for u in urls:
        parts.add(u)
        rest = re.sub(r"^https?://[^/]+", "", u)
        parts.update(p for p in re.split(r"[/#?!&=]", rest) if len(p) >= 6)
    return sorted(parts, key=len, reverse=True)


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("links", nargs="?", default=str(HERE / "site-links.txt"))
    ap.add_argument("--no-download", action="store_true")
    ap.add_argument("--no-preview", action="store_true")
    ap.add_argument("--only", default="", help="only names containing this (case-insensitive)")
    ap.add_argument("--json", default="")
    ap.add_argument("--private", action="store_true",
                    help="links come from $VG_PRIVATE_LINKS (spaces between them) instead of a file, "
                         "and no link, file code or key is written anywhere: for links someone "
                         "sent that shouldn't end up in a public log")
    ap.add_argument("--detail", action="store_true",
                    help="also print which reader answered, each format's protocol and server, and "
                         "every failure as yt-dlp raised it (links stay hidden with --private)")
    ap.add_argument("--strict", action="store_true",
                    help="exit 1 when any link can't be read (off by default: sites that block data "
                         "centres would make every run red)")
    a = ap.parse_args(argv[1:])

    links = []
    lines = pathlib.Path(a.links).read_text(encoding="utf-8").splitlines() if not a.private else []
    if a.private:
        for n, u in enumerate(os.environ.get("VG_PRIVATE_LINKS", "").split(), 1):
            kind = (extractors.match(u) or "link").replace("IE", "")
            links.append((f"{kind} (link {n})", u))
    for ln in lines:
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        name, _, url = ln.partition("|")
        if not url:
            name, url = url or name, name
        links.append((name.strip(), url.strip()))
    if a.only:
        links = [(n, u) for n, u in links if a.only.lower() in n.lower()]

    hide = secret_parts([u for _, u in links]) if a.private else []

    def say(text):
        for part in hide:
            text = text.replace(part, "…")
        if a.private:   # a stream's own address is signed for this one file: keep it out too
            text = re.sub(r"https?://[^\s\"'<>]+", "<address>", text)
        return text

    settings = dict(config.DEFAULTS)
    rows = []
    for name, url in links:
        print(say(f"== {name}: {url}"), flush=True)
        RAW.clear()
        info, rd = read(url, settings)
        if a.detail and info is not None:
            full = engine.cached_info(url, settings) or {}
            print(say(f"   reader: {full.get('extractor_key')}  formats:"), flush=True)
            for f in (full.get("formats") or [])[-12:]:
                host = re.sub(r"^https?://([^/]+).*", r"\1", f.get("url") or "")
                print(say(f"     {f.get('format_id')} {f.get('protocol')} {f.get('ext')} "
                          f"{f.get('height') or ''} {f.get('vcodec')}/{f.get('acodec')} @ {host}"), flush=True)
        row = {"name": name, "url": url, "read": rd}
        if a.private and rd.get("title"):
            rd["title"] = "…"      # someone else's file: its name stays out of the log too
        if info is not None:
            if not a.no_preview:
                row["preview"], err = with_timeout(lambda: preview(url, settings, info), 150)
                if err:
                    row["preview"] = {"ok": False, "why": err}
            if not a.no_download:
                row["download"], err = with_timeout(lambda: download(url, settings, info), 420)
                if err:
                    row["download"] = {"ok": False, "why": err}
        print(say("   " + json.dumps({k: v for k, v in row.items() if k not in ("name", "url")},
                                       ensure_ascii=False)), flush=True)
        if a.detail:
            for r in RAW:
                print(say("   raised: " + r), flush=True)
            if not rd["ok"] and extractors.TwitterRelayIE.suitable(url):
                for line in x_relays(url):
                    print(say("   " + line), flush=True)
        rows.append(row)

    md = say(table(rows))
    read_ok = sum(1 for r in rows if r["read"]["ok"])
    pv_ok = sum(1 for r in rows if (r.get("preview") or {}).get("ok"))
    dl_ok = sum(1 for r in rows if (r.get("download") or {}).get("ok"))
    summary = (f"\n{read_ok}/{len(rows)} read, {pv_ok} previewed, {dl_ok} downloaded "
               f"(yt-dlp {engine.ytdlp_version()})\n")
    print("\n" + md + summary)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write("## Sites\n\n" + md + "\n" + summary)
    if a.json and not a.private:
        pathlib.Path(a.json).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return 1 if a.strict and read_ok < len(rows) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
