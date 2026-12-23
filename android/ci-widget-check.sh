#!/usr/bin/env bash
# Emulator check for the glass widget and the download board's buttons (widget-check.yml).
# Pictures go into the job log as base64 JPEGs between "=====SHOT name=====" and "=====END=====".
set -u
PKG=app.vidgrab
BEFORE=${BEFORE_APK:?}; AFTER=${AFTER_APK:?}
mkdir -p /tmp/shots
adb wait-for-device
until [ "$(adb shell getprop sys.boot_completed | tr -d '\r')" = 1 ]; do sleep 2; done
adb shell input keyevent 82 || true
adb shell settings put global window_animation_scale 0 || true
adb shell settings put global transition_animation_scale 0 || true
adb shell settings put global animator_duration_scale 0 || true

shot() {   # shot NAME
  adb exec-out screencap -p > "/tmp/shots/$1.png"
  python3 - "$1" <<'PY'
import sys, base64, io
from PIL import Image
n = sys.argv[1]
im = Image.open(f"/tmp/shots/{n}.png").convert("RGB")
im = im.resize((540, int(im.height * 540 / im.width)), Image.LANCZOS)
b = io.BytesIO(); im.save(b, "JPEG", quality=78)
print(f"=====SHOT {n}=====")
s = base64.b64encode(b.getvalue()).decode()
for i in range(0, len(s), 4000): print(s[i:i+4000])
print("=====END=====")
PY
}
dump() { adb shell uiautomator dump /sdcard/ui.xml >/dev/null 2>&1; adb shell cat /sdcard/ui.xml > /tmp/ui.xml; }
tap() {    # tap "text or content-desc" (regex, first match)
  dump
  python3 - "$1" <<'PY' > /tmp/tap.txt
import sys, re
pat, xml = sys.argv[1], open("/tmp/ui.xml", encoding="utf-8", errors="replace").read()
for m in re.finditer(r'<node [^>]*>', xml):
    n = m.group(0)
    t = re.search(r' text="([^"]*)"', n).group(1); d = re.search(r'content-desc="([^"]*)"', n).group(1)
    if re.search(pat, t) or re.search(pat, d):
        b = list(map(int, re.findall(r'\d+', re.search(r'bounds="([^"]*)"', n).group(1))))
        print((b[0]+b[2])//2, (b[1]+b[3])//2); break
PY
  if [ -s /tmp/tap.txt ]; then adb shell input tap $(cat /tmp/tap.txt); echo "tapped $1 at $(cat /tmp/tap.txt)"; return 0; fi
  echo "no match for $1"; return 1
}

seed() {   # a board like Omar's phone: three finished downloads with files that exist
  cat > /tmp/settings.xml <<'X'
<?xml version='1.0' encoding='utf-8' standalone='yes' ?>
<map>
    <boolean name="welcomed" value="true" />
    <boolean name="check_updates" value="false" />
    <string name="language">en</string>
</map>
X
  python3 - <<'PY'
import json
F = "file:///data/user/0/app.vidgrab/files/fx/"
rows = [
  ("a1", 3, "MP3", "audio", "#Gtasanandreas #cj #gaming Gta San Andreas (2004) #viral", "a.mp3", "489 KB"),
  ("a2", 2, "MP4", "video", "#طب #fyp #القصر_العيني", "b.mp4", "358 KB"),
  ("a3", 1, "MP4", "video", "قابلت طير ملاك || ناصر الدسوقي × تمارا #ناصر_الدسوقي", "c.mp4", "738 KB"),
]
out = []
for i, seq, badge, mode, title, f, size in rows:
    out.append(dict(id=i, seq=seq, url="https://www.tiktok.com/@someone/video/1", mode=mode, quality="best",
        playlist=False, badge=badge, title=title, filename="", status="done", percent=100.0,
        detail=f"{title}.{f.split('.')[1]} · Download/VidGrab", sizeText=size, uris=[F + f], names=[f], thumb="", pending=[]))
json.dump(out, open("/tmp/board.json", "w"), ensure_ascii=False)
PY
  adb push /tmp/settings.xml /data/local/tmp/settings.xml >/dev/null
  adb push /tmp/board.json /data/local/tmp/board.json >/dev/null
  adb shell chmod 644 /data/local/tmp/settings.xml /data/local/tmp/board.json
  adb shell am force-stop $PKG
  adb shell run-as $PKG sh -c "'mkdir -p shared_prefs files/fx && cp /data/local/tmp/settings.xml shared_prefs/settings.xml && cp /data/local/tmp/board.json files/board.json && for f in a.mp3 b.mp4 c.mp4; do echo x > files/fx/\$f; done && ls -la files files/fx shared_prefs'"
}

board_shots() {   # board_shots PREFIX
  for cfg in "1.3 420" "1.3 480"; do
    set -- $cfg
    adb shell settings put system font_scale $1
    adb shell wm density $2
    adb shell am force-stop $PKG
    adb shell am start -n $PKG/.MainActivity >/dev/null; sleep 9
    shot "${PFX}-board-f$1-d$2"
    adb shell input swipe 540 1900 540 300 600; sleep 2
    shot "${PFX}-rows-f$1-d$2"
    tap "^Library$" && sleep 3 && shot "${PFX}-library-f$1-d$2"
  done
  adb shell settings put system font_scale 1.0
  adb shell wm density reset
}

echo "::group::before (main)"
adb install -r -g "$BEFORE"
seed; PFX=before; board_shots
echo "::endgroup::"

echo "::group::after (this branch)"
adb install -r -g "$AFTER"
seed; PFX=after; board_shots
echo "::endgroup::"

echo "::group::widget"
adb shell am start -n $PKG/.DebugActivity --es do wallpaper; sleep 3
adb shell input keyevent KEYCODE_HOME; sleep 2
adb shell am start -n $PKG/.DebugActivity --es do pin; sleep 4
shot pin-dialog
tap "(?i)^add( automatically| to home screen)?$" || tap "(?i)add"
sleep 3
adb shell input keyevent KEYCODE_HOME; sleep 2
shot home-widget
adb shell am start -n $PKG/.DebugActivity --es do show; sleep 3
shot widget-drawn
echo "::endgroup::"

echo "::group::glass window"
adb shell am start -n $PKG/.DebugActivity --es do clip --es text "http://10.0.2.2:8000/clip.mp4"; sleep 1
adb shell input keyevent KEYCODE_HOME; sleep 2
tap "Download the link you copied" || adb shell am start -n $PKG/.QuickGrabActivity
sleep 6
shot popup-ready
tap "^Download$" ; sleep 1
shot popup-started
sleep 25
adb shell run-as $PKG cat files/board.json | python3 -c "import sys,json; [print('ROW', r['title'], r['status'], r['detail'], r['sizeText']) for r in json.load(sys.stdin)]" || true
adb shell am start -n $PKG/.MainActivity >/dev/null; sleep 6
shot after-download
adb shell am start -n $PKG/.DebugActivity --es do clip --es text "just some words"; sleep 1
adb shell input keyevent KEYCODE_HOME; sleep 2
adb shell am start -n $PKG/.QuickGrabActivity; sleep 4
shot popup-nolink
adb shell input keyevent KEYCODE_BACK
echo "::endgroup::"

echo "::group::arabic"
adb shell am start -n $PKG/.DebugActivity --es do lang --es text ar; sleep 2
adb shell input keyevent KEYCODE_HOME; sleep 3
shot home-widget-ar
adb shell am start -n $PKG/.DebugActivity --es do clip --es text "http://10.0.2.2:8000/clip.mp4"; sleep 1
adb shell input keyevent KEYCODE_HOME; sleep 2
adb shell am start -n $PKG/.QuickGrabActivity; sleep 6
shot popup-ar
echo "::endgroup::"
adb logcat -d -t 400 '*:E' | grep -i -E "vidgrab|AndroidRuntime" | tail -40 || true
