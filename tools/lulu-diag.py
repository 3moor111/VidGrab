"""Which requests does a LuluStream player behind another page answer? Prints only modes and
status codes (no addresses, titles or hosts), for links passed in VG_PRIVATE_LINKS."""
import os, re, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import urllib.request, urllib.error
from urllib.parse import urljoin
from vidgrab import extractors
from yt_dlp import YoutubeDL
from yt_dlp.utils.networking import std_headers

try:
    from curl_cffi import requests as creq
except ImportError:
    creq = None

STD_UA = std_headers["User-Agent"]
LANG = {"Accept-Language": "en-US,en;q=0.9"}
chrome = creq.Session(impersonate="chrome") if creq else None
CHROME_UA = None


def plain(url, headers, ua):
    h = dict(headers, **{"User-Agent": ua})
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=30) as r:
            return r.status, r.read(400000)
    except urllib.error.HTTPError as e:
        return e.code, b""
    except Exception as e:
        return type(e).__name__, b""


def imp(url, headers):
    global CHROME_UA
    try:
        r = chrome.get(url, headers=headers, timeout=30)
        try:
            CHROME_UA = CHROME_UA or r.request.headers.get("User-Agent")
        except Exception:
            pass
        return r.status_code, r.content[:400000]
    except Exception as e:
        return type(e).__name__, b""


def main():
    ydl = YoutubeDL({"quiet": True})
    ie = extractors.LuluStreamIE(ydl)
    links = (os.environ.get("VG_PRIVATE_LINKS") or "").split()
    for n, link in enumerate(links, 1):
        print(f"== link {n}")
        frames = []
        for label, get in (("plain", lambda u: plain(u, LANG, STD_UA)), ("chrome", lambda u: imp(u, LANG))):
            if label == "chrome" and not chrome:
                continue
            st, body = get(link)
            srcs = re.findall(r"""<iframe[^>]+src=["']([^"']+)""", body.decode("utf-8", "replace"))
            lulu = [urljoin(link, s) for s in srcs if extractors.LuluStreamIE.suitable(urljoin(link, s))]
            print(f"outer page {label}: {st}, frames {len(srcs)}, lulu {len(lulu)}")
            frames = frames or lulu
        if not frames:
            continue
        host, vid = extractors.LuluStreamIE._match_valid_url(frames[0]).group("host", "id")
        embed = f"https://{host}/e/{vid}"
        page_modes = [("plain", lambda: plain(embed, dict(LANG, Referer=f"https://{host}/"), STD_UA))]
        if chrome:
            page_modes.append(("chrome", lambda: imp(embed, dict(LANG, Referer=f"https://{host}/"))))
        for pm, fetch in page_modes:
            st, body = fetch()
            page = body.decode("utf-8", "replace")
            media = ie._find_media_urls(page, embed) if page else []
            m3u8 = next((u for u in media if ".m3u8" in u), None)
            print(f"player page {pm}: {st}, media {len(media)}, hls {bool(m3u8)}")
            if not m3u8:
                continue
            origin = re.match(r"https?://[^/]+", embed).group(0)
            hh = dict(LANG, Referer=embed, Origin=origin)
            modes = [("plain yt-dlp UA", lambda u: plain(u, hh, STD_UA)),
                     ("plain, no Accept-Language", lambda u: plain(u, {"Referer": embed, "Origin": origin}, STD_UA))]
            if chrome:
                modes.append(("chrome", lambda u: imp(u, hh)))
                if CHROME_UA:
                    modes.append(("plain Chrome UA", lambda u: plain(u, hh, CHROME_UA)))
            for mm, get in modes:
                st, body = get(m3u8)
                text = body.decode("utf-8", "replace")
                ok = text.startswith("#EXTM3U")
                line = f"  playlist {mm}: {st}, m3u8 {ok}"
                if ok:
                    uris = [l for l in text.splitlines() if l and not l.startswith("#")]
                    if uris:
                        st2, b2 = get(urljoin(m3u8, uris[0]))
                        t2 = b2.decode("utf-8", "replace")
                        line += f"; next {st2}"
                        if t2.startswith("#EXTM3U"):
                            segs = [l for l in t2.splitlines() if l and not l.startswith("#")]
                            if segs:
                                st3, b3 = get(urljoin(urljoin(m3u8, uris[0]), segs[0]))
                                line += f"; segment {st3} {len(b3)} bytes"
                print(line)


main()
