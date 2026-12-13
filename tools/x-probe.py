"""TEMPORARY: why yt-dlp can't read an X post. Prints only the shape of the answers
(types, keys, counts), never text, names or addresses. Link comes from X_LINK."""
import json, os, re, sys
import yt_dlp
from yt_dlp.extractor.twitter import TwitterIE

link = os.environ["X_LINK"].strip()
twid = re.search(r"/status(?:es)?/(\d+)", link).group(1)
plain = re.sub(r"(/status/\d+).*", r"\1", link)


def shape(obj, depth=0, maxd=3):
    if isinstance(obj, dict):
        if depth >= maxd:
            return f"{{{len(obj)} keys}}"
        return {k: shape(v, depth + 1, maxd) for k, v in obj.items()}
    if isinstance(obj, list):
        return [shape(obj[0], depth + 1, maxd), f"x{len(obj)}"] if obj else []
    return type(obj).__name__


def run(url, **args):
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "extractor_args": {"twitter": args} if args else {}}
    try:
        with yt_dlp.YoutubeDL(opts) as y:
            info = y.extract_info(url, download=False)
        ents = info.get("entries") or [info]
        return f"OK entries={len(list(ents))} formats={[len(e.get('formats') or []) for e in ents]}"
    except Exception as e:  # noqa
        return re.sub(r"\d{6,}|https?://\S+", "…", f"{type(e).__name__}: {e}")[:200]


print("yt-dlp", yt_dlp.version.__version__)
for label, url in (("with /video/N", link), ("plain status", plain)):
    for api in ("graphql", "syndication", "legacy"):
        print(f"[{label}] api={api}:", run(url, api=[api]))

ydl = yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True})
ie = TwitterIE(ydl)
ie._real_initialize() if hasattr(ie, "_real_initialize") else None
try:
    data = ie._call_graphql_api(ie._GRAPHQL_ENDPOINT, twid)
    res = (data.get("tweetResult") or {}).get("result") or {}
    print("graphql typename:", res.get("__typename"), "reason:", res.get("reason"))
    print("graphql result keys:", sorted(res))
    inner = res.get("tweet") or res
    leg = inner.get("legacy") or {}
    print("legacy keys:", sorted(leg))
    print("extended_entities media types:", [m.get("type") for m in (leg.get("extended_entities") or {}).get("media") or []])
    print("entities media types:", [m.get("type") for m in (leg.get("entities") or {}).get("media") or []])
    print("card:", shape((inner.get("card") or {}).get("legacy") or {}, maxd=2) if inner.get("card") else None)
    print("quoted:", bool(inner.get("quoted_status_result")), "retweet:", bool(leg.get("retweeted_status_result")))
    print("possibly_sensitive:", leg.get("possibly_sensitive"), "mediaVisibility:", inner.get("mediaVisibilityResults") is not None)
    for k in ("tombstone", "tweetInterstitial", "mediaVisibilityResults", "limitedActionResults"):
        if k in res or k in inner:
            print(k, json.dumps(shape(res.get(k) or inner.get(k), maxd=4))[:600])
except Exception as e:  # noqa
    print("graphql call failed:", re.sub(r"https?://\S+", "…", str(e))[:200])

try:
    syn = ie._download_json("https://cdn.syndication.twimg.com/tweet-result", twid, headers={"User-Agent": "Googlebot"},
                            query={"id": twid, "token": ie._generate_syndication_token(twid)})
    print("syndication typename:", syn.get("__typename"), "keys:", sorted(syn)[:40])
    print("syndication mediaDetails:", [(m.get("type"), len((m.get("video_info") or {}).get("variants") or [])) for m in syn.get("mediaDetails") or []])
    print("syndication video:", shape(syn.get("video"), maxd=2) if syn.get("video") else None)
    print("syndication card:", sorted((syn.get("card") or {})) or None, "quoted:", bool(syn.get("quoted_tweet")),
          "sensitive:", syn.get("possibly_sensitive"))
except Exception as e:  # noqa
    print("syndication failed:", re.sub(r"https?://\S+", "…", str(e))[:200])
