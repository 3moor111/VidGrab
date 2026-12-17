"""Prints what an audit run found (CI only): every check, crash notes, the app log's warnings,
how memory and the window's responsiveness went, and the screenshots as small contact sheets
(base64 JPEG lines starting with SHEET-JPEG-BASE64), because the run's files can't always be
downloaded.   python tools/audit_report.py <data dir>"""
import base64
import glob
import io
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
root = sys.argv[1]
a = os.path.join(root, "audit")
checks = json.load(open(os.path.join(a, "checks.json"), encoding="utf-8")) if os.path.isfile(os.path.join(a, "checks.json")) else []
print("== checks: %d, failed: %d, warnings: %d" % (len(checks), sum(not c["ok"] and not c["warn"] for c in checks), sum(c["warn"] for c in checks)))
for c in checks:
    d = json.dumps(c["detail"], ensure_ascii=False, default=str) if c["detail"] is not None else ""
    print("%s %6.1f [%s/%s] %s :: %s" % ("OK  " if c["ok"] else ("WARN" if c["warn"] else "FAIL"), c["t"], c["phase"], c["area"], c["name"], d[:700]))
for f in sorted(glob.glob(os.path.join(a, "crash-*.txt"))):
    t = open(f, encoding="utf-8", errors="replace").read()
    if t.strip():
        ls = t.splitlines()
        heads = [i for i, l in enumerate(ls) if l.startswith(("Windows fatal exception", "Fatal Python error"))]
        print("--- %s (%d bytes): %d notes: %s" % (os.path.basename(f), len(t), len(heads),
                                               sorted({ls[i] for i in heads})))
        print("    first lines:")
        print("\n".join(ls[:60]))
        if heads:
            print("    the LAST note (the one that ended the app if it closed):")
            print("\n".join(ls[heads[-1]:heads[-1] + 220]))
for f in sorted(glob.glob(os.path.join(a, "health-*.json"))):
    try:
        h = json.load(open(f))
    except Exception:
        continue
    if not h:
        continue
    print("--- %s: %d samples; private MB first/max/last %s/%s/%s; handles %s->%s; gdi max %s; user max %s; threads max %s"
          % (os.path.basename(f), len(h), h[0]["priv_mb"], max(x["priv_mb"] for x in h), h[-1]["priv_mb"], h[0]["handles"], h[-1]["handles"],
             max(x["gdi"] for x in h), max(x["user"] for x in h), max(x["threads"] for x in h)))
    slow = [x for x in h if x["ui_ms"] > 700]
    print("    window thread slow (>700 ms) %d times: %s" % (len(slow), [(x["t"], x["ui_ms"], x["step"]) for x in slow][:40]))
log = os.path.join(root, "logs", "app.log")
if os.path.isfile(log):
    print("--- app.log: WARNING/ERROR lines (audit lines left out)")
    lines = open(log, encoding="utf-8", errors="replace").read().splitlines()
    out = []
    for i, l in enumerate(lines):
        if "vidgrab.audit: audit " in l:
            continue
        if " WARNING " in l or " ERROR " in l or " CRITICAL " in l:
            out.append("\n".join(lines[i:i + 8])[:1500])
    print("\n".join(out[:120]))
    print("--- app.log: last 60 lines")
    print("\n".join(l[:400] for l in lines[-60:]))
shots = sorted(glob.glob(os.path.join(a, "shots", "*")))
print("== %d screenshots" % len(shots))
try:
    from PIL import Image, ImageDraw
except ImportError:
    sys.exit(0)
W, H, cols = 480, 300, 3
for start in range(0, len(shots), 9):
    group = shots[start:start + 9]
    sheet = Image.new("RGB", (W * cols, (H + 16) * ((len(group) + cols - 1) // cols)), "white")
    d = ImageDraw.Draw(sheet)
    for i, f in enumerate(group):
        try:
            im = Image.open(f).convert("RGB")
        except Exception:
            continue
        im.thumbnail((W, H))
        x, y = (i % cols) * W, (i // cols) * (H + 16)
        sheet.paste(im, (x, y + 16))
        d.text((x + 2, y + 2), os.path.basename(f)[:70], fill="black")
    buf = io.BytesIO()
    sheet.save(buf, "JPEG", quality=60)
    print("SHEET-JPEG-BASE64 %d %s" % (start // 9, base64.b64encode(buf.getvalue()).decode()))
