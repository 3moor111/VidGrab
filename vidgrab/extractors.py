"""Extra extractors for hosts yt-dlp no longer supports, plus a generic page scanner.

These are best-effort: file hosts like DoodStream change their pages often, so
expect to update the regexes here when one stops working.
"""
import contextlib
import json
import random
import re
import string
import time
from urllib.parse import urlparse

from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.utils import ExtractorError, decode_packed_codes, int_or_none, urljoin

from .i18n import tr

# Sent with every page request, and with the video requests that follow: file hosts like LuluStream
# sign the stream link with the page request's Accept-Language and refuse (403) a video request
# whose Accept-Language differs (yt-dlp's own default is "en-us,en;q=0.5").
_UA_PAGE_HEADERS = {"Accept-Language": "en-US,en;q=0.9"}


class _ScannerMixin:
    """Finds HLS/MP4 sources in a player page, including p.a.c.k.e.r-packed JS."""

    _MEDIA_PATTERNS = (
        r"""sources\s*:\s*\[\s*\{\s*["']?file["']?\s*:\s*["']([^"']+)""",
        r"""["']?file["']?\s*:\s*["'](https?:[^"']+\.(?:m3u8|mp4)[^"']*)""",
        r"""["']hls\d*["']\s*:\s*["']([^"']+)""",
        r"""<source[^>]+src=["']([^"']+)""",
        r"""["'](https?:\\?/\\?/[^"'\s<>]+?\.m3u8(?:\?[^"'\s<>]*)?)""",
        r"""["'](https?:\\?/\\?/[^"'\s<>]+?\.mp4(?:\?[^"'\s<>]*)?)""",
    )

    def _page_texts(self, webpage):
        texts = [webpage]
        for m in re.finditer(r"eval\(function\(p,a,c,k,e,[rd]\)", webpage):
            try:
                texts.append(decode_packed_codes(webpage[m.start():]))
            except Exception:
                pass
        return texts

    def _find_media_urls(self, webpage, base_url):
        found = []
        for text in self._page_texts(webpage):
            for pattern in self._MEDIA_PATTERNS:
                for m in re.finditer(pattern, text):
                    url = urljoin(base_url, m.group(1).replace("\\/", "/"))
                    if url and url.startswith("http") and url not in found:
                        found.append(url)
        # HLS first: it usually carries every quality
        return sorted(found, key=lambda u: 0 if ".m3u8" in u else 1)

    def _title_from(self, webpage, video_id):
        title = (
            self._html_search_meta(("og:title", "twitter:title"), webpage, default=None)
            or self._html_extract_title(webpage, default=None)
            or video_id
        )
        return re.sub(r"\s*[-|]\s*(?:DoodStream|LuluStream|Watch.*)$", "", title, flags=re.I).strip() or video_id

    def _info_from_page(self, webpage, page_url, video_id, impersonate=False):
        """impersonate: the page was fetched as a browser. These hosts sign the stream link for
        the client that opened the page, so the playlist is fetched the same way."""
        media = self._find_media_urls(webpage, page_url)
        if not media:
            return None
        headers = {**_UA_PAGE_HEADERS, "Referer": page_url,
                   "Origin": re.match(r"https?://[^/]+", page_url).group(0)}
        # Try every link on the page, not just the first: the first .m3u8 on these pages is
        # often a decoy (an ad, a dead preview) and it made a working video look deleted.
        formats, unparsed = [], []
        for url in media[:8]:
            if ".m3u8" in url:
                if impersonate:
                    doc = self._download_webpage(url, video_id, "Downloading m3u8 information",
                                                 headers=headers, fatal=False, impersonate=True)
                    found = self._parse_m3u8_formats_and_subtitles(
                        doc, url, "mp4", m3u8_id="hls", headers=headers, video_id=video_id)[0] \
                        if doc and doc.startswith("#EXTM3U") else []
                else:
                    found = self._extract_m3u8_formats(
                        url, video_id, "mp4", m3u8_id="hls", headers=headers, fatal=False)
                if found:
                    formats = found
                    break
                # Note it and keep looking; if nothing parses, hand this one to the downloader
                # so a real failure reports the actual reason instead of "no video".
                unparsed.append({"url": url, "ext": "mp4", "protocol": "m3u8_native",
                                 "format_id": "hls"})
            else:
                formats = [{"url": url, "ext": "mp4", "format_id": "http-0"}]
                break
        if not formats:
            formats = unparsed[:1]
        if not formats:
            return None
        texts = "\n".join(self._page_texts(webpage))
        # player setups (JW Player and friends) carry the length and poster image
        duration = self._search_regex(r"""\bduration["']?\s*:\s*["']?(\d+(?:\.\d+)?)""", texts,
                                      "duration", default=None)
        thumb = (self._html_search_meta(("og:image", "twitter:image"), webpage, default=None)
                 or self._search_regex(r"""\b(?:image|poster)["']?\s*:\s*["'](https?://[^"']+)""", texts,
                                       "thumbnail", default=None))
        return {
            "id": video_id,
            "title": self._title_from(webpage, video_id),
            "thumbnail": thumb,
            "duration": float(duration) if duration else None,
            "formats": formats,
            "http_headers": headers,
        }


class DoodStreamIE(_ScannerMixin, InfoExtractor):
    IE_NAME = "DoodStream"
    _VALID_URL = (
        r"https?://(?:www\.)?(?P<host>(?:d[o0]+d(?:stream|s)?|ds2(?:play|video)|vide0|myvidplay|playmogo"
        r"|dooodster|doodcdn)\.[a-z]{2,10})/(?P<kind>[edf])/(?P<id>[a-zA-Z0-9]+)"
    )

    def _real_extract(self, url):
        host, kind, video_id = self._match_valid_url(url).group("host", "kind", "id")
        headers = {**_UA_PAGE_HEADERS, "Referer": f"https://{host}/"}
        webpage, urlh = self._download_webpage_handle(
            f"https://{host}/{kind}/{video_id}", video_id, headers=headers, impersonate=True)
        title = self._title_from(webpage, video_id)
        if "pass_md5" not in webpage:
            # A /d/ download page (often after a redirect to a mirror) embeds the player in an iframe.
            frame = self._search_regex(r"""<iframe[^>]+src=["']([^"']*/e/[^"']+)""", webpage,
                                       "player", default=None)
            if frame:
                webpage, urlh = self._download_webpage_handle(
                    urljoin(urlh.url, frame), video_id, "Opening player",
                    headers={**_UA_PAGE_HEADERS, "Referer": urlh.url}, impersonate=True)
        base = urlh.url
        if "pass_md5" not in webpage:
            # No pass_md5 path: the page may have changed, but a player may still be on it.
            info = self._info_from_page(webpage, base, video_id)
            if info:
                if info.get("title") == video_id:
                    info["title"] = title
                return info
            raise ExtractorError(
                tr("DoodStream didn't serve a readable player page. The link may be gone, or the "
                   "site changed and VidGrab needs an update to read it."), expected=True)

        pass_md5 = self._search_regex(r"""(/pass_md5/[^'"\s]+)""", webpage, "pass_md5 path")
        token = self._search_regex(r"""[?&]token=([a-zA-Z0-9]+)""", webpage, "token")
        headers = {**_UA_PAGE_HEADERS, "Referer": base}
        prefix = self._download_webpage(
            urljoin(base, pass_md5), video_id, "Requesting download link", headers=headers, impersonate=True).strip()
        if not prefix.startswith("http"):
            raise ExtractorError("DoodStream returned an unexpected response; the site may have changed",
                                 expected=True)
        suffix = "".join(random.choices(string.ascii_letters + string.digits, k=10))
        if title == video_id:
            title = self._title_from(webpage, video_id)
        return {
            "id": video_id,
            "title": title,
            "url": f"{prefix}{suffix}?token={token}&expiry={int(time.time() * 1000)}",
            "ext": "mp4",
            "thumbnail": self._html_search_meta("og:image", webpage, default=None),
            "http_headers": headers,
        }


class LuluStreamIE(_ScannerMixin, InfoExtractor):
    IE_NAME = "LuluStream"
    _MIRRORS = ("lplaygo.com", "luluvdo.com")
    _VALID_URL = (
        # lulustream.com, luluvdo.com, lplaygo.com, luplaylu.com, ...: the mirrors keep changing
        r"https?://(?:www\.)?(?P<host>(?:lulu[a-z]*|lu[a-z]{0,8}lu|lplaygo?)\.[a-z]{2,6})/(?:e/|d/|v/)?"
        r"(?P<id>[a-zA-Z0-9]{8,16})(?=[/?#.]|$)"
    )

    def _real_extract(self, url):
        host, video_id = self._match_valid_url(url).group("host", "id")
        # LuluStream serves the same file codes from mirror domains; some networks block one of them.
        # It signs the stream link for the client that opened the player page: the playlist,
        # the preview and the download must then ask the same way, or they get 403. A plain
        # request comes first (yt-dlp's own downloads, the preview player and the phone all ask
        # plainly); a page that turns it away is opened as a browser, and the rest follows.
        # (For a LuluStream link itself the whole download already runs as a browser, so both
        # tries ask as one.)
        info, error = None, None
        for h in dict.fromkeys([host, *self._MIRRORS]):
            for as_browser in (False, True):
                try:
                    webpage, urlh = self._download_webpage_handle(
                        f"https://{h}/e/{video_id}", video_id, f"Opening player on {h}",
                        headers={**_UA_PAGE_HEADERS, "Referer": f"https://{h}/"},
                        impersonate=True if as_browser else None)
                except ExtractorError as e:
                    error = error or e
                    continue
                error = False          # a page opened: "no video" is the answer now
                # the page after mirror redirects
                info = self._info_from_page(webpage, urlh.url, video_id, impersonate=as_browser)
                if info:
                    break
            if info:
                host = h
                break
        if not info:
            if error:
                raise error
            raise ExtractorError(
                tr("No video source found; the file may be removed or the site changed"),
                expected=True)
        # The download page has the real title and the file's size ("464x848, 34.7 MB").
        page = self._download_webpage(f"https://{host}/d/{video_id}", video_id, "Fetching details",
                                      fatal=False, impersonate=True if as_browser else None) or ""
        if info["title"] in (video_id, "Loading..."):
            info["title"] = (self._og_search_title(page, default=None)
                             or self._html_search_regex(r"<h1[^>]*>([^<]+)", page, "title", default=None)
                             or video_id)
        size = re.search(r"(\d{2,5})x(\d{2,5}),\s*([\d.]+)\s*([KMG])B", page)
        if size and len(info["formats"]) == 1:
            w, h, num, unit = size.groups()
            info["formats"][0].setdefault("width", int(w))
            info["formats"][0].setdefault("height", int(h))
            info["formats"][0]["filesize_approx"] = int(float(num) * 1024 ** "KMG".index(unit) * 1024)
        if as_browser:
            # A LuluStream player inside another site's page is downloaded under that page's
            # link, which VidGrab doesn't know as a file host: the result says how to ask.
            info["impersonate"] = True
        return info


class VidaraIE(InfoExtractor):
    """vidara.to: the player page fetches the stream from a JSON API, so no link is in the HTML.

    Vidara also serves its player under unbranded mirror domains (oafsuwb.com, ...). Known ones
    are listed here; any other is recognised by PageScannerIE from the player page itself.
    """
    IE_NAME = "Vidara"
    _VALID_URL = (r"https?://(?:www\.)?(?P<host>vidara\.[a-z]{2,6}|oafsuwb\.com)"
                  r"/(?:e|v|d|embed)/(?P<id>[a-zA-Z0-9]+)")
    _PAGE_URL = re.compile(r"https?://(?P<host>[^/?#]+)/(?:e|v|d|embed)/(?P<id>[a-zA-Z0-9]+)")

    @staticmethod
    def is_player(webpage):
        return bool(webpage) and '"/api/stream"' in webpage and (
            'abouttext:"Vidara"' in webpage or "vidara." in webpage)

    def _real_extract(self, url):
        host, video_id = self._match_valid_url(url).group("host", "id")
        return VidaraIE._info_for(self, host, video_id)

    @staticmethod
    def _info_for(self, host, video_id):
        """Stream info from the player's API on `host`; `self` is the extractor doing the work."""
        page_url = f"https://{host}/e/{video_id}"
        headers = {**_UA_PAGE_HEADERS, "Referer": page_url, "Origin": f"https://{host}"}
        data = self._download_json(
            f"https://{host}/api/stream", video_id, "Requesting stream", headers=headers,
            data=json.dumps({"filecode": video_id, "device": "desktop", "codecs": []}).encode(),
            expected_status=(400, 403, 404))
        stream = (data or {}).get("streaming_url")
        if not stream:
            raise ExtractorError(
                (data or {}).get("message") or "Video not found or removed", expected=True)
        play_headers = {**_UA_PAGE_HEADERS, "Referer": f"https://{host}/", "Origin": f"https://{host}"}
        try:
            formats = self._extract_m3u8_formats(stream, video_id, "mp4", m3u8_id="hls",
                                                 headers=play_headers)
        except ExtractorError as e:
            # Each file sits on one video server. When that server can't be reached at all
            # (some networks block it), streaming and downloading both fail: say so now instead
            # of letting the preview spin and the download time out with a vaguer error.
            from yt_dlp.networking.exceptions import TransportError   # HTTP errors are not
            if isinstance(e.cause, TransportError):
                server = re.match(r"https?://([^/]+)", stream).group(1)
                raise ExtractorError(
                    f"Vidara's video server ({server}) isn't reachable from your connection. "
                    "It may be down, or blocked on your network (a VPN usually gets around that).",
                    expected=True)
            formats = []
        if not formats:
            formats = [{"url": stream, "ext": "mp4", "protocol": "m3u8_native", "format_id": "hls"}]
        return {
            "id": video_id,
            "title": (data.get("title") or video_id).strip(),
            "thumbnail": data.get("thumbnail"),
            "formats": formats,
            "http_headers": play_headers,
        }


class StreamtapeIE(_ScannerMixin, InfoExtractor):
    """streamtape.com and its mirrors. The page builds the video link in JS from string pieces
    (`'//streamtape.com/get_vid' + ('xcdeo?id=...').substring(1).substring(2)`), with decoy
    copies next to the real one, so neither yt-dlp nor the page scanner finds it."""
    IE_NAME = "Streamtape"
    _MIRRORS = ("streamtape.com", "streamtape.net", "streamtape.to")
    _VALID_URL = (
        r"https?://(?:www\.)?(?P<host>(?:streamtape|strtape|strcloud|streamta|stape|tapecontent|scloud"
        r"|streamadblock(?:plus|er)?|shavetape|adblocktape|antiadtape|tapeblocker|tapewithadblock"
        r"|tapeadvertisement|watchadsontape|streamtapeadblock)[a-z]*\.[a-z]{2,6})"
        r"/(?:e|v)/(?P<id>[a-zA-Z0-9]{8,20})"
    )

    _ASSIGN = re.compile(r"""getElementById\(\s*['"](?P<el>[\w-]+)['"]\s*\)\.innerHTML\s*=\s*(?P<expr>[^;\n]+)""")
    _PIECE = re.compile(r"""\(?\s*(['"])(?P<s>.*?)\1\s*\)?(?P<subs>(?:\s*\.\s*substring\(\s*\d+\s*\))*)""")

    @classmethod
    def _eval(cls, expr):
        """Evaluate a concatenation of quoted strings with chained .substring(n) calls."""
        out = []
        for m in cls._PIECE.finditer(expr):
            s = m.group("s")
            for n in re.findall(r"substring\(\s*(\d+)", m.group("subs")):
                s = s[int(n):]
            out.append(s)
        return "".join(out)

    def _real_extract(self, url):
        host, video_id = self._match_valid_url(url).group("host", "id")
        webpage = urlh = None
        for i, h in enumerate(dict.fromkeys([host, *self._MIRRORS])):
            webpage, urlh = self._download_webpage_handle(
                f"https://{h}/e/{video_id}", video_id, f"Opening player on {h}",
                headers={**_UA_PAGE_HEADERS, "Referer": f"https://{h}/"}, impersonate=True,
                fatal=False, expected_status=404) or (None, None)
            if webpage and "robotlink" in webpage:
                host = h
                break
        page_url = (urlh.url if urlh else None) or f"https://{host}/e/{video_id}"
        # The real link is the last 'robotlink' assignment; the others are decoys.
        link = None
        if webpage and "robotlink" in webpage:
            links = [self._eval(m.group("expr")) for m in self._ASSIGN.finditer(webpage)
                     if "get_video" in self._eval(m.group("expr"))]
            robot = [self._eval(m.group("expr")) for m in self._ASSIGN.finditer(webpage)
                     if m.group("el") == "robotlink"]
            link = next((x for x in reversed(robot) if "get_video" in x), None) or (links[-1] if links else None)
        if not link:
            # The page changed the way it builds that link: before calling the site broken, read
            # a media link straight off the page (the player often still carries one).
            info = self._info_from_page(webpage, page_url, video_id) if webpage else None
            if info:
                return info
            raise ExtractorError(
                tr("Streamtape didn't serve a readable player page. The link may be gone, or the "
                   "site changed and VidGrab needs an update to read it."), expected=True)
        link = urljoin("https://", link.strip())
        if "&stream=" not in link:
            link += "&stream=1"
        headers = {**_UA_PAGE_HEADERS, "Referer": page_url}
        # get_video redirects to the file on a tapecontent server; resolve it now so a dead link
        # fails here with a clear message instead of a stalled download.
        final, size = link, None
        resp = self._request_webpage(
            link, video_id, "Resolving video link", fatal=False, headers=headers, impersonate=True,
            expected_status=lambda s: s < 500)
        if resp:
            if resp.status >= 400:
                raise ExtractorError(f"Streamtape refused the video link (HTTP {resp.status})", expected=True)
            final = resp.url
            size = int_or_none(resp.headers.get("Content-Length"))
            resp.close()
        title = (self._html_search_meta(("og:title", "twitter:title"), webpage, default=None)
                 or self._html_search_regex(r"""<h2[^>]*>([^<]+)</h2>""", webpage, "title", default=None)
                 or video_id).strip()
        title = re.sub(r"\.(?:mp4|mkv|mov|avi|webm|m4v)$", "", title, flags=re.I) or video_id
        return {
            "id": video_id,
            "title": title,
            "url": final,
            "ext": "mp4",
            "filesize": size,
            "thumbnail": self._html_search_meta(("og:image", "twitter:image"), webpage, default=None),
            "http_headers": headers,
            "webpage_url": f"https://{host}/v/{video_id}",
        }


_ABYSS_DATA = re.compile(r"""\bdatas\s*=\s*["'][A-Za-z0-9+/=]{40,}["']""")
_CLOUDFLARE = ("just a moment", "cf-chl", "cf_chl", "checking your browser", "attention required")


class AbyssIE(InfoExtractor):
    """abyss.to (Hydrax) players. The video list and each file's start are encrypted:
    vidgrab.abyss reads, downloads and decrypts them."""
    IE_NAME = "Abyss"
    _VALID_URL = (
        r"https?://(?:www\.)?(?:"
        r"(?P<host>abysscdn\.com|playhydrax\.com|hydrax\.net|abyss\.to)/?\?(?:.*&)?v=(?P<id>[\w-]{5,})"
        r"|(?P<host2>(?:player\.)?abyssplayer\.com|short\.(?:icu|ink))/(?:e/)?(?P<id2>[\w-]{5,}))"
    )
    # Where the player is served today, most likely first. abysscdn.com and playhydrax.com answer a
    # Cloudflare check instead of the player now, so they go last: on a network where that check is
    # not served they still work, and one of them may come back.
    _PLAYERS = ("https://abyssplayer.com/e/{id}", "https://player.abyssplayer.com/{id}",
                "https://abysscdn.com/?v={id}", "https://playhydrax.com/?v={id}")

    def _real_extract(self, url):
        m = self._match_valid_url(url)
        video_id = m.group("id") or m.group("id2")
        # The address the user pasted first when it is a player address, then every known one:
        # a site that dies on one domain costs one attempt, not the whole site.
        candidates = [url] if m.group("host2") else []
        candidates += [p.format(id=video_id) for p in self._PLAYERS]
        tried = []
        for cand in dict.fromkeys(candidates):
            webpage, page_url, status = self._open_player(cand, video_id)
            if webpage and self.is_player(webpage):
                return self._info_from_player(self, webpage, page_url, video_id, url)
            tried.append((cand, status, webpage))
        raise ExtractorError(self._why(tried), expected=True)

    def _open_player(self, cand, video_id):
        """(page, final url, HTTP status) for one player address. Never raises: why a candidate
        failed is what the final message reports, so it must not stop the chain."""
        status = None
        try:
            # expected_status accepts every code, so a 403/503 (a Cloudflare check) comes back
            # with its page and its status instead of being swallowed as "nothing here".
            resp = self._request_webpage(
                cand, video_id, "Opening player", fatal=False,
                headers={**_UA_PAGE_HEADERS, "Referer": "https://abyss.to/"},
                impersonate=True, expected_status=lambda s: True)
        except ExtractorError as e:
            return None, None, getattr(e.cause, "status", None)
        if not resp:
            return None, None, status
        try:
            status = resp.status
            return self._webpage_read_content(resp, cand, video_id, fatal=False), resp.url, status
        except Exception:
            return None, None, status
        finally:
            resp.close()

    @staticmethod
    def _reason(status, webpage):
        """What went wrong on one address, in the user's language."""
        text = (webpage or "").lower()
        if any(mark in text for mark in _CLOUDFLARE):
            return tr("a Cloudflare check instead of the player")
        if status is None:
            return tr("no answer")
        if status in (404, 410):
            return tr("the video isn't there")
        if status >= 400:
            return tr("refused the request (HTTP {s})", s=status)
        if webpage and _ABYSS_DATA.search(webpage):
            return tr("a player VidGrab couldn't read")
        return tr("a page without the player on it")

    def _why(self, tried):
        """The honest reason every player address failed. The message the user sees says which of
        the three it is (blocked / changed / really gone); the per-address reasons go to the log
        (engine writes yt-dlp's warnings to %APPDATA%\\VidGrab\\logs\\vidgrab.log), because
        they are what a fix needs and they are too long to read in a download row."""
        detail = "; ".join(
            f"{re.sub(r'^https?://', '', c).split('?')[0].rstrip('/')}: {self._reason(s, w)}"
            for c, s, w in tried[:6])
        try:
            self.report_warning(f"Abyss, every address tried -> {detail}")
        except Exception:
            pass
        # The first address is the one that serves the player today (or the user's own link):
        # when it says "not found", the video is gone, and no update will bring it back.
        if tried and tried[0][1] in (404, 410):
            return tr("Abyss has no video at this link: its player answered \"not found\", so the "
                      "file was probably removed. If it still plays in your browser, the site has "
                      "changed and VidGrab needs an update.")
        if any(s in (403, 503) or any(m in (w or "").lower() for m in _CLOUDFLARE)
               for c, s, w in tried):
            return tr("Abyss is blocking VidGrab's request with a Cloudflare check, so it can't "
                      "read the video. That is the site, not a deleted video: VidGrab needs an "
                      "update to get past it.")
        return tr("Abyss didn't serve its player to VidGrab, so it can't read this video. The site "
                  "has probably changed: VidGrab needs an update to read it again.")

    @staticmethod
    def is_player(webpage: str) -> bool:
        """An Abyss player page, on any domain (uploaders can serve it from their own). Only the
        encrypted data blob is required: the names around it are decoration and change, the blob
        is the player."""
        return bool(webpage) and bool(_ABYSS_DATA.search(webpage)) and (
            "SoTrym" in webpage or "md5_id" in webpage or "abyss" in webpage.lower())

    @classmethod
    def _info_from_player(cls, ie, webpage, page_url, video_id, url):
        from . import abyss
        abyss.register_downloader()
        try:
            data = abyss.page_data(webpage)
        except abyss.AbyssError as e:
            raise ExtractorError(str(e), expected=True)
        mp4 = (data.get("media") or {}).get("mp4") or {}
        domains = [d for d in (mp4.get("domains") or []) if d]
        origin = re.match(r"https?://[^/]+", page_url).group(0)
        formats = []
        for s in mp4.get("sources") or []:
            if not s.get("size") or s.get("status") is False:
                continue
            if s.get("url") and s.get("path"):      # older pages: the file's own address, in parts
                base, part = f"{s['url'].rstrip('/')}/{s['path']}", int(s.get("partSize") or 0)
            else:                                   # newer pages: a server name; one address for the whole file
                base, part = abyss.stream_url(data, s), 0
                if not base:
                    continue
            height = int_or_none(re.sub(r"\D", "", s.get("label") or ""))
            codec = (s.get("codec") or "").lower()
            formats.append({
                "format_id": f"{s.get('label') or s.get('res_id')}-{codec or 'mp4'}",
                "url": base,
                "protocol": "abyss", "ext": "mp4",
                "height": height,
                "vcodec": "av01" if codec == "av1" else "avc1" if codec in ("h264", "") else codec,
                "acodec": "mp4a",
                "filesize": int(s["size"]),
                # AV1 decodes slowly without hardware support: rank it below H.264 at the same height
                "quality": -1 if codec == "av1" else 0,
                "http_headers": {"Referer": origin + "/"},
                "abyss_base": base,
                # The site lists the other video domains that carry the same file: when one stops
                # answering, the download moves to the next instead of failing. Older pages give
                # the file's own address in s["url"]; newer ones only a server name, so the host
                # is read off the address this format actually uses.
                "abyss_fallbacks": [d for d in domains if d != urlparse(base).hostname][:3],
                "abyss_part": part,
                "abyss_referer": origin + "/",
            })
        if not formats:
            if mp4.get("sources"):
                raise ExtractorError(
                    tr("Abyss lists this video's files, but none of them can be downloaded yet "
                       "(it is probably still processing there)."), expected=True)
            raise ExtractorError(
                tr("Abyss returned no video files for this link. The site has probably changed: "
                   "VidGrab needs an update to read it again."), expected=True)
        title = (ie._html_extract_title(webpage, default=None) or video_id).strip()
        title = re.sub(r"\.(?:mp4|mkv|mov|avi|webm|m4v)$", "", title, flags=re.I) or video_id
        thumbs = []
        if (data.get("config") or {}).get("poster"):
            thumbs.append({"url": f"https://img.freeimagecdn.net/image/{data.get('slug') or video_id}.jpg",
                           "http_headers": {"Referer": origin + "/"}})
        return {
            "id": video_id,
            "title": title,
            "thumbnails": thumbs,
            "duration": cls._duration(ie, formats, video_id),
            "formats": formats,
            "http_headers": {"Referer": origin + "/"},
            "webpage_url": url,
        }

    @staticmethod
    def _duration(ie, formats, video_id):
        """The length, from the smallest file's MP4 header (it sits in the file's first bytes)."""
        from . import abyss
        try:
            head = b"".join(abyss.read_range(min(formats, key=lambda f: f["filesize"]), 0, 8191))
            return abyss.mp4_duration(head)
        except Exception as e:
            ie.report_warning(f"Couldn't read the video length: {e}", video_id)
            return None


class MegaIE(InfoExtractor):
    """mega.nz file and folder links. Files are encrypted: vidgrab.mega downloads and decrypts them."""
    IE_NAME = "MEGA"
    _VALID_URL = r"https?://(?:www\.)?mega(?:\.co)?\.nz/.+"

    def _entry(self, handle, raw_key, name, size, page_url, folder=None):
        from . import mega
        ext = mega.ext_of(name)
        audio = ext in mega.AUDIO_EXTS
        return {
            "id": handle, "title": name.rsplit(".", 1)[0] if "." in name else name,
            "url": page_url, "protocol": "mega", "ext": ext or "mp4", "filesize": size or None,
            "vcodec": "none" if audio else None, "webpage_url": page_url,
            "mega_handle": handle, "mega_key": raw_key.hex(), "mega_folder": folder,
        }

    def _real_extract(self, url):
        from . import mega
        mega.register_downloader()
        parsed = mega.parse(url)
        if not parsed:
            raise ExtractorError("This MEGA link isn't complete. Copy the whole link, including the part after #.",
                                 expected=True)
        handle, raw, is_folder, node = parsed
        try:
            if not is_folder:
                f = mega.file_info(handle, raw)
                if mega.ext_of(f["name"]) not in mega.MEDIA_EXTS:
                    raise ExtractorError(f"\"{f['name']}\" isn't a video or audio file.", expected=True)
                return self._entry(handle, raw, f["name"], f["size"], url)
            files = [f for f in mega.folder_files(handle, raw) if mega.ext_of(f["name"]) in mega.MEDIA_EXTS]
            if node:
                files = [f for f in files if f["node"] == node]
            if not files:
                raise ExtractorError("No video or audio files in this MEGA folder.", expected=True)
            entries = [self._entry(f["node"], f["key"], f["name"], f["size"],
                                   f"https://mega.nz/folder/{handle}#{url.split('#', 1)[1].split('/')[0]}/file/{f['node']}",
                                   folder=handle) for f in files]
            if len(entries) == 1:
                return entries[0]
            return self.playlist_result(entries, handle, "MEGA folder")
        except mega.MegaError as e:
            raise ExtractorError(str(e), expected=True)


class PageScannerIE(_ScannerMixin, InfoExtractor):
    """Fallback for sites yt-dlp doesn't know: scans the page (and one level of iframes)."""

    IE_NAME = "PageScanner"
    _VALID_URL = r"https?://.+"

    def _real_extract(self, url):
        video_id = self._generic_id(url)
        # Ask as a plain client first: the stream links a page hands out are often signed for the
        # client that asked, and the download of a page found here is a plain request too (only
        # known file hosts are downloaded as a browser, engine.build_options). A page that refuses
        # plain clients (a browser check) is asked again as a browser.
        try:
            webpage, urlh = self._download_webpage_handle(url, video_id, headers=_UA_PAGE_HEADERS)
        except ExtractorError:
            webpage, urlh = self._download_webpage_handle(
                url, video_id, "Downloading webpage as a browser", headers=_UA_PAGE_HEADERS, impersonate=True)
        page_url = urlh.url
        if AbyssIE.is_player(webpage):
            return AbyssIE._info_from_player(self, webpage, page_url, video_id, url)
        vidara = VidaraIE._PAGE_URL.match(page_url)
        if vidara and VidaraIE.is_player(webpage):
            return VidaraIE._info_for(self, *vidara.group("host", "id"))
        info = self._info_from_page(webpage, page_url, video_id)
        if info:
            return info

        iframes = re.findall(r"""<iframe[^>]+src=["']([^"']+)""", webpage)
        for src in iframes[:5]:
            frame_url = urljoin(page_url, src)
            if not frame_url or not frame_url.startswith("http"):
                continue
            for ie in (DoodStreamIE, LuluStreamIE, StreamtapeIE, VidaraIE, AbyssIE):
                if ie.suitable(frame_url):
                    return self.url_result(frame_url, ie.ie_key())
            if self._downloader and any(
                    ie.suitable(frame_url) for ie in self._downloader._ies.values()
                    if ie.ie_key() not in ("Generic", "PageScanner")):
                return self.url_result(frame_url)
            frame = self._download_webpage(
                frame_url, video_id, "Scanning embedded player", fatal=False,
                headers={**_UA_PAGE_HEADERS, "Referer": page_url})
            if AbyssIE.is_player(frame):
                info = AbyssIE._info_from_player(self, frame, frame_url, video_id, url)
                if info["title"] == video_id:
                    info["title"] = self._title_from(webpage, video_id)
                return info
            vidara = VidaraIE._PAGE_URL.match(frame_url)
            if vidara and VidaraIE.is_player(frame):
                return VidaraIE._info_for(self, *vidara.group("host", "id"))
            if frame:
                info = self._info_from_page(frame, frame_url, video_id)
                if info:
                    info.setdefault("title", self._title_from(webpage, video_id))
                    return info
        raise ExtractorError(
            tr("No video was found on this page. If it plays in your browser, the site changed "
               "and VidGrab needs an update to read it."), expected=True)


from yt_dlp.extractor.twitter import TwitterIE as _TwitterIE  # noqa: E402


# engine.clean_error turns this into words for the user
RELAY_BUSY = "the X relay could not see the post"


class TwitterRelayIE(_TwitterIE):
    """X/Twitter posts, with a fallback for posts X hides from visitors who aren't signed in.

    X answers a logged-out request for many posts (sensitive accounts, borrowed media, guest-token
    limits) with an empty "tombstone", and its API changes often enough that yt-dlp's own
    extractor breaks between releases. So: ask X first, exactly as yt-dlp does (with the user's
    cookies when they imported some); only when that fails, ask public embed relays (FxTwitter),
    which read X with signed-in accounts of their own. The video itself still comes from X's CDN.

    The relay's plain answer for a hidden post turns to "unavailable" for anything from 15 seconds
    to some minutes and then comes back, while its thread and conversation answers for the same
    post still hold the video (measured Dec 2026). So one "unavailable" means nothing: every route
    is asked, again and again until _RELAY_WAIT is up.
    A saved sign-in X no longer accepts is set aside and never stands in the way.
    """
    IE_NAME = "twitter"
    _VALID_URL = _TwitterIE._VALID_URL
    _TESTS = []
    # FxTwitter's API. A relay that changes or dies only needs its entry here replaced.
    # Version 2 of it tells a post that is gone (no status) from one it can't see right now.
    # (api.fixupx.com, its other domain, stopped resolving in Dec 2026.)
    _RELAYS = ("https://api.fxtwitter.com/2/status/{id}",
               "https://api.fxtwitter.com/2/thread/{id}",
               "https://api.fxtwitter.com/2/conversation/{id}")
    _RELAY_WAIT = 45     # seconds to keep asking
    _RELAY_PAUSE = 3     # seconds between questions

    def _real_extract(self, url):
        try:
            return self._label(self._from_x(url))
        except ExtractorError:
            # if the relay has no video for it either, the user sees X's own answer
            twid, index = self._match_valid_url(url).group("id", "index")
            info = self._from_relay(twid, int_or_none(index), url)
            if info is None:
                raise
            return self._label(info)

    def _from_x(self, url):
        try:
            return super()._real_extract(url)
        except ExtractorError as e:
            if not self.is_logged_in or "while querying API" not in str(e):
                raise
            self.to_screen("X refused the saved sign-in; asking without it")
            with self._signed_out():
                return super()._real_extract(url)

    @contextlib.contextmanager
    def _signed_out(self):
        """X's session cookies out of the jar for a moment. They go back in afterwards: yt-dlp
        saves the jar into the user's own cookies.txt when they imported one."""
        jar = self._downloader.cookiejar
        held = [c for c in jar if c.name in ("auth_token", "ct0")
                and c.domain.lstrip(".") in ("x.com", "twitter.com")]
        for c in held:
            jar.clear(c.domain, c.path, c.name)
        try:
            yield
        finally:
            for c in held:
                jar.set_cookie(c)

    @staticmethod
    def _label(info):
        # show and log it as Twitter, whichever path found it
        if isinstance(info, dict):
            info.setdefault("extractor", "twitter")
            info.setdefault("extractor_key", "Twitter")
        return info

    def _ask_relays(self, twid):
        """The post as a relay tells it, or None when it is gone for good. Raises RELAY_BUSY
        when no relay could see it in time."""
        deadline = time.monotonic() + self._RELAY_WAIT
        while True:
            gone = 0
            for template in self._RELAYS:
                data = self._download_json(
                    template.format(id=twid), twid, "Asking a relay for the hidden post", fatal=False,
                    headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"},
                    expected_status=lambda s: s < 500)
                if not isinstance(data, dict) or "status" not in data:
                    continue                      # no answer, or a page that isn't the API's
                post = data["status"]
                if not post:
                    gone += 1
                elif not isinstance(post, dict):
                    continue
                elif post.get("type") != "tombstone":
                    return post
                elif post.get("reason") not in (None, "unavailable"):
                    gone += 1                     # a reason that waiting won't change (private…)
            if gone == len(self._RELAYS):
                return None
            if time.monotonic() + self._RELAY_PAUSE >= deadline:
                raise ExtractorError(RELAY_BUSY, expected=True)
            time.sleep(self._RELAY_PAUSE)

    def _from_relay(self, twid, index, url):
        tweet = self._ask_relays(twid)
        if tweet:
            videos = [m for m in ((tweet.get("media") or {}).get("all") or [])
                      if m.get("type") in ("video", "gif")]
            if not videos:
                return None   # the post really has no video
            author = tweet.get("author") or {}
            uploader = author.get("name") or author.get("screen_name")
            text = re.sub(r"\s*https?://t\.co/\S+", "", tweet.get("text") or "").strip()
            base = {
                "uploader": uploader,
                "uploader_id": author.get("screen_name"),
                "timestamp": int_or_none(tweet.get("created_timestamp")),
                "like_count": int_or_none(tweet.get("likes")),
                "repost_count": int_or_none(tweet.get("reposts")),
                "view_count": int_or_none(tweet.get("views")),
                "description": tweet.get("text"),
                "webpage_url": url,
                "age_limit": 18 if tweet.get("possibly_sensitive") else 0,
            }
            title = f"{uploader} - {text}" if uploader and text else (uploader or text or twid)
            entries = []
            for n, m in enumerate(videos, 1):
                formats = self._relay_formats(m, twid)
                if not formats:
                    continue
                entries.append({
                    **base, "id": f"{twid}_{n}" if len(videos) > 1 else twid,
                    "display_id": twid, "title": title[:200], "formats": formats,
                    "thumbnail": m.get("thumbnail_url"), "duration": m.get("duration"),
                })
            if not entries:
                return None
            if index:
                if index > len(entries):
                    return None
                return entries[index - 1]
            if len(entries) == 1 or not self._yes_playlist(twid, entries[0]["id"]):
                return entries[0]
            return self.playlist_result(entries, twid, title[:200])
        return None

    def _relay_formats(self, media, twid):
        formats = []
        for f in media.get("formats") or [{"url": media.get("url"), "container": media.get("format")}]:
            furl = f.get("url")
            if not furl:
                continue
            if f.get("container") == "m3u8" or ".m3u8" in furl:
                formats.extend(self._extract_m3u8_formats(
                    furl, twid, "mp4", m3u8_id="hls", fatal=False, note=False, errnote=False))
                continue
            size = re.search(r"/(\d+)x(\d+)/", furl)
            formats.append({
                "url": furl, "ext": "mp4", "format_id": f"http-{int_or_none(f.get('bitrate'), 1000) or len(formats)}",
                "tbr": int_or_none(f.get("bitrate"), 1000),
                "width": int(size.group(1)) if size else media.get("width"),
                "height": int(size.group(2)) if size else media.get("height"),
                "vcodec": "h264" if f.get("codec") == "h264" else None,
                "acodec": "aac" if f.get("codec") == "h264" else None,
            })
        return formats


CUSTOM_IES = (DoodStreamIE, LuluStreamIE, StreamtapeIE, VidaraIE, AbyssIE, MegaIE, TwitterRelayIE, PageScannerIE)


def register(ydl):
    # A plugin file in the user's plugins folder can carry a newer copy of a host extractor (see
    # engine._ytdlp): when one is already registered under the same key, it wins and the copy
    # bundled in the app is skipped. That is how a site fix lands without a new release.
    try:
        present = set(ydl._ies)
    except Exception:
        present = set()
    for ie in CUSTOM_IES:
        if ie.ie_key() not in present:
            ydl.add_info_extractor(ie())
    # the user's own X sign-in, when they made one (Settings): X shows some posts only to
    # signed-in people. Scoped to X's domains, so no other site sees it.
    try:
        from . import xlogin
        xlogin.load_into(ydl.cookiejar)
    except Exception:
        pass


def match(url: str):
    """ie_key of the file-host extractor for this URL (they get gentler, browser-like downloads), else None."""
    for ie in (DoodStreamIE, LuluStreamIE, StreamtapeIE, VidaraIE, AbyssIE, MegaIE):
        if ie.suitable(url):
            return ie.ie_key()
    return None


def ie_for(url: str):
    """ie_key to force when extracting this URL: a file host's, or ours in place of yt-dlp's own."""
    if TwitterRelayIE.suitable(url):
        return TwitterRelayIE.ie_key()
    return match(url)
