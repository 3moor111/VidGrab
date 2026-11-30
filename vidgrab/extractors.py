"""Extra extractors for hosts yt-dlp no longer supports, plus a generic page scanner.

These are best-effort: file hosts like DoodStream change their pages often, so
expect to update the regexes here when one stops working.
"""
import json
import random
import re
import string
import time

from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.utils import ExtractorError, decode_packed_codes, urljoin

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

    def _info_from_page(self, webpage, page_url, video_id):
        media = self._find_media_urls(webpage, page_url)
        if not media:
            return None
        headers = {"Referer": page_url, "Origin": re.match(r"https?://[^/]+", page_url).group(0)}
        formats = []
        for url in media[:4]:
            if ".m3u8" in url:
                found = self._extract_m3u8_formats(
                    url, video_id, "mp4", m3u8_id="hls", headers=headers, fatal=False)
                # If the playlist can't be read now, hand it to the downloader anyway:
                # it retries, and a real failure then reports the actual reason.
                formats.extend(found or [{"url": url, "ext": "mp4", "protocol": "m3u8_native",
                                          "format_id": "hls"}])
            else:
                formats.append({"url": url, "ext": "mp4", "format_id": f"http-{len(formats)}"})
            if formats:
                break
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
            if not frame:
                raise ExtractorError("Video not found or removed (no player on the page)", expected=True)
            webpage, urlh = self._download_webpage_handle(
                urljoin(urlh.url, frame), video_id, "Opening player",
                headers={**_UA_PAGE_HEADERS, "Referer": urlh.url}, impersonate=True)
        base = urlh.url
        if "pass_md5" not in webpage:
            raise ExtractorError("Video not found or removed (no player on the page)", expected=True)

        pass_md5 = self._search_regex(r"""(/pass_md5/[^'"\s]+)""", webpage, "pass_md5 path")
        token = self._search_regex(r"""[?&]token=([a-zA-Z0-9]+)""", webpage, "token")
        headers = {"Referer": base}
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
        r"https?://(?:www\.)?(?P<host>(?:lulu[a-z]*|lplaygo?)\.[a-z]{2,6})/(?:e/|d/|v/)?"
        r"(?P<id>[a-zA-Z0-9]{8,16})(?=[/?#.]|$)"
    )

    def _real_extract(self, url):
        host, video_id = self._match_valid_url(url).group("host", "id")
        # LuluStream serves the same file codes from mirror domains; some networks block one of them.
        for i, h in enumerate(dict.fromkeys([host, *self._MIRRORS])):
            try:
                webpage, urlh = self._download_webpage_handle(
                    f"https://{h}/e/{video_id}", video_id, f"Opening player on {h}",
                    headers={**_UA_PAGE_HEADERS, "Referer": f"https://{h}/"}, impersonate=True)
                host = h
                break
            except ExtractorError:
                if i == len(self._MIRRORS):
                    raise
        info = self._info_from_page(webpage, urlh.url, video_id)   # the page after mirror redirects
        if not info:
            raise ExtractorError("No video source found; the file may be removed or the site changed",
                                 expected=True)
        # The download page has the real title and the file's size ("464x848, 34.7 MB").
        page = self._download_webpage(f"https://{host}/d/{video_id}", video_id, "Fetching details",
                                      fatal=False, impersonate=True) or ""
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
        return info


class VidaraIE(InfoExtractor):
    """vidara.to: the player page fetches the stream from a JSON API, so no link is in the HTML."""
    IE_NAME = "Vidara"
    _VALID_URL = r"https?://(?:www\.)?(?P<host>vidara\.[a-z]{2,6})/(?:e|v|d|embed)/(?P<id>[a-zA-Z0-9]+)"

    def _real_extract(self, url):
        host, video_id = self._match_valid_url(url).group("host", "id")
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
        play_headers = {"Referer": f"https://{host}/", "Origin": f"https://{host}"}
        formats = self._extract_m3u8_formats(stream, video_id, "mp4", m3u8_id="hls",
                                             headers=play_headers, fatal=False)
        if not formats:
            formats = [{"url": stream, "ext": "mp4", "protocol": "m3u8_native", "format_id": "hls"}]
        return {
            "id": video_id,
            "title": (data.get("title") or video_id).strip(),
            "thumbnail": data.get("thumbnail"),
            "formats": formats,
            "http_headers": play_headers,
        }


class PageScannerIE(_ScannerMixin, InfoExtractor):
    """Fallback for sites yt-dlp doesn't know: scans the page (and one level of iframes)."""

    IE_NAME = "PageScanner"
    _VALID_URL = r"https?://.+"

    def _real_extract(self, url):
        video_id = self._generic_id(url)
        webpage, urlh = self._download_webpage_handle(url, video_id, headers=_UA_PAGE_HEADERS, impersonate=True)
        page_url = urlh.url
        info = self._info_from_page(webpage, page_url, video_id)
        if info:
            return info

        iframes = re.findall(r"""<iframe[^>]+src=["']([^"']+)""", webpage)
        for src in iframes[:5]:
            frame_url = urljoin(page_url, src)
            if not frame_url or not frame_url.startswith("http"):
                continue
            for ie in (DoodStreamIE, LuluStreamIE, VidaraIE):
                if ie.suitable(frame_url):
                    return self.url_result(frame_url, ie.ie_key())
            if self._downloader and any(
                    ie.suitable(frame_url) for ie in self._downloader._ies.values()
                    if ie.ie_key() not in ("Generic", "PageScanner")):
                return self.url_result(frame_url)
            frame = self._download_webpage(
                frame_url, video_id, "Scanning embedded player", fatal=False,
                headers={**_UA_PAGE_HEADERS, "Referer": page_url})
            if frame:
                info = self._info_from_page(frame, frame_url, video_id)
                if info:
                    info.setdefault("title", self._title_from(webpage, video_id))
                    return info
        raise ExtractorError("No downloadable video found on this page", expected=True)


CUSTOM_IES = (DoodStreamIE, LuluStreamIE, VidaraIE, PageScannerIE)


def register(ydl):
    for ie in CUSTOM_IES:
        ydl.add_info_extractor(ie())


def match(url: str):
    """ie_key to force for URLs that need one of our extractors, else None."""
    for ie in (DoodStreamIE, LuluStreamIE, VidaraIE):
        if ie.suitable(url):
            return ie.ie_key()
    return None
