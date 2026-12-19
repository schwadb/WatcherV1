"""Headlines from RSS feeds, merged newest-first."""
from __future__ import annotations

import asyncio
import calendar as _cal
import html
import re
from datetime import datetime, timezone
from typing import Any

import feedparser
import httpx

from ..cache import describe
from ..config import Settings

_TAGS = re.compile(r"<[^>]+>")
_SPACES = re.compile(r"\s+")


def clean(text: str) -> str:
    return _SPACES.sub(" ", html.unescape(_TAGS.sub("", text or ""))).strip()


_SUFFIX = re.compile(r"\s+[-|–—]\s+([A-Z][\w.&'\- ]{1,40})$")
MAX_HEADLINE = 140


def headline(title: str, source: str = "") -> str:
    """A clean, short headline: no HTML, no trailing publisher name, cut at a sentence end past 110 chars."""
    text = clean(title)
    m = _SUFFIX.search(text)
    if m and (not source or m.group(1).lower() in source.lower() or source.lower() in m.group(1).lower() or len(m.group(1).split()) <= 3):
        text = text[: m.start()].rstrip()
    if len(text) > MAX_HEADLINE:
        cut = text[:MAX_HEADLINE]
        end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
        text = (cut[: end + 1] if end >= 80 else cut.rsplit(" ", 1)[0] + "…")
    return text


_IMG_SRC = re.compile(r"<img[^>]+src=[\"']([^\"']+)", re.I)
_OG_IMAGE = re.compile(r"<meta[^>]+(?:property|name)=[\"'](?:og:image|twitter:image)(?::src)?[\"'][^>]+content=[\"']([^\"']+)|<meta[^>]+content=[\"']([^\"']+)[\"'][^>]+(?:property|name)=[\"'](?:og:image|twitter:image)", re.I)
MAX_SUMMARY = 220


def entry_image(entry: Any) -> str:
    """The picture a feed entry carries, if any: media thumbnail, media content, an image enclosure, or an <img> in the text."""
    for m in entry.get("media_thumbnail") or []:
        if m.get("url"):
            return str(m["url"])
    for m in entry.get("media_content") or []:
        kind = str(m.get("type") or m.get("medium") or "")
        if m.get("url") and ("image" in kind or kind == ""):
            return str(m["url"])
    for enc in entry.get("enclosures") or []:
        if str(enc.get("type") or "").startswith("image/") and enc.get("href"):
            return str(enc["href"])
    for field in ("summary", "description"):
        m = _IMG_SRC.search(str(entry.get(field) or ""))
        if m:
            return m.group(1)
    for c in entry.get("content") or []:
        m = _IMG_SRC.search(str(c.get("value") or ""))
        if m:
            return m.group(1)
    return ""


def entry_video(entry: Any) -> str:
    """A direct video the entry carries (HLS or MP4), when the feed offers one."""
    for m in entry.get("media_content") or []:
        if "video" in str(m.get("type") or m.get("medium") or "") and m.get("url"):
            return str(m["url"])
    for enc in entry.get("enclosures") or []:
        if str(enc.get("type") or "").startswith("video/") and enc.get("href"):
            return str(enc["href"])
    return ""


def og_image(html_text: str) -> str:
    m = _OG_IMAGE.search(html_text or "")
    return (m.group(1) or m.group(2)).strip() if m else ""


def parse_feed(name: str, content: bytes) -> list[dict[str, Any]]:
    parsed = feedparser.parse(content)
    if parsed.bozo and not parsed.entries:
        raise ValueError(f"{name}: could not parse feed ({parsed.bozo_exception})")
    source = name or clean(parsed.feed.get("title", "")) or "News"
    items = []
    for entry in parsed.entries:
        title = headline(entry.get("title", ""), source)
        if not title or len(title) < 8:
            continue
        stamp = entry.get("published_parsed") or entry.get("updated_parsed")
        published = (
            datetime.fromtimestamp(_cal.timegm(stamp), tz=timezone.utc).isoformat() if stamp else None
        )
        summary = clean(entry.get("summary") or entry.get("description") or "")
        if summary.lower().startswith(title.lower()[:40]):
            summary = ""
        if len(summary) > MAX_SUMMARY:
            summary = summary[:MAX_SUMMARY].rsplit(" ", 1)[0] + "…"
        items.append({"title": title, "source": source, "published": published, "link": entry.get("link"), "kind": "news",
                      "image": entry_image(entry), "video": entry_video(entry), "summary": summary})
    return items


_og_cache: dict[str, str] = {}


async def add_article_images(client: httpx.AsyncClient, items: list[dict[str, Any]], limit: int = 12) -> None:
    """For headlines whose feed sent no picture, read the article page's own preview image (og:image); cached by link."""
    todo = [h for h in items if h.get("kind") == "news" and not h.get("image") and h.get("link")][:limit]

    async def one(h: dict[str, Any]) -> None:
        link = str(h["link"])
        if link in _og_cache:
            h["image"] = _og_cache[link]
            return
        try:
            resp = await client.get(link, timeout=10, follow_redirects=True, headers=FIND_HEADERS)
            img = og_image(resp.text[:200000]) if resp.status_code == 200 else ""
        except Exception:  # noqa: BLE001 - a picture is a nicety
            img = ""
        if len(_og_cache) > 400:
            _og_cache.clear()
        _og_cache[link] = img
        h["image"] = img

    await asyncio.gather(*(one(h) for h in todo))


def merge(all_items: list[list[dict[str, Any]]], limit: int) -> list[dict[str, Any]]:
    """Newest-first within each feed, then round-robin across feeds so the ticker mixes sources."""
    seen: set[str] = set()
    queues = [sorted(items, key=lambda i: i["published"] or "", reverse=True) for items in all_items]
    merged: list[dict[str, Any]] = []
    while len(merged) < limit and any(queues):
        for queue in queues:
            while queue:
                item = queue.pop(0)
                key = re.sub(r"[^a-z0-9]", "", item["title"].lower())[:80]
                if key in seen:
                    continue
                seen.add(key)
                merged.append(item)
                break
            if len(merged) >= limit:
                break
    return merged


async def fetch(client: httpx.AsyncClient, settings: Settings) -> dict[str, Any]:
    feeds = settings.cfg["news"].get("feeds") or []
    if not feeds:
        raise RuntimeError("no news feeds configured in config.yaml")
    limit = int(settings.cfg["news"]["max_headlines"])

    async def one(feed: dict[str, Any]) -> list[dict[str, Any]]:
        name = str(feed.get("name") or "")
        resp = await client.get(str(feed["url"]), timeout=20, follow_redirects=True)
        resp.raise_for_status()
        return await asyncio.to_thread(parse_feed, name, resp.content)

    results = await asyncio.gather(*(one(f) for f in feeds), return_exceptions=True)
    good, errors = [], []
    for feed, result in zip(feeds, results):
        if isinstance(result, BaseException):
            errors.append(f"{feed.get('name') or feed.get('url')}: {describe(result)}")
        else:
            good.append(result)
    if not good:
        raise RuntimeError("; ".join(errors))
    merged = merge(good, limit)
    if settings.cfg["news"].get("page_images", True):
        await add_article_images(client, merged)
    return {"headlines": with_quotes(merged, settings), "errors": errors}


# ---- finding feeds (used by the settings page) ---------------------------------------------
# Checked live when this list was written; the settings page lets the user add any of them with one tap.
FEED_CATALOG: list[dict[str, Any]] = [
    {"group": "National", "feeds": [
        {"name": "NPR", "url": "https://feeds.npr.org/1001/rss.xml"},
        {"name": "BBC World", "url": "https://feeds.bbci.co.uk/news/world/rss.xml"},
        {"name": "CBS News", "url": "https://www.cbsnews.com/latest/rss/main"},
        {"name": "ABC News", "url": "https://abcnews.go.com/abcnews/topstories"},
        {"name": "NBC News", "url": "https://feeds.nbcnews.com/nbcnews/public/news"},
        {"name": "CNN", "url": "http://rss.cnn.com/rss/cnn_topstories.rss"},
        {"name": "Fox News", "url": "https://moxie.foxnews.com/google-publisher/latest.xml"},
        {"name": "New York Times", "url": "https://rss.nytimes.com/services/xml/rss/nyt/HomePage.xml"},
        {"name": "Wall Street Journal", "url": "https://feeds.a.dj.com/rss/RSSWorldNews.xml"},
        {"name": "Washington Post", "url": "https://feeds.washingtonpost.com/rss/national"},
        {"name": "PBS NewsHour", "url": "https://www.pbs.org/newshour/feeds/rss/headlines"},
        {"name": "The Hill", "url": "https://thehill.com/feed/"},
        {"name": "Politico", "url": "https://rss.politico.com/politics-news.xml"},
        {"name": "BBC top stories", "url": "https://feeds.bbci.co.uk/news/rss.xml"},
        {"name": "Google News (top stories)", "url": "https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en"},
        {"name": "AP News (via Google News)", "url": "https://news.google.com/rss/search?q=site:apnews.com&hl=en-US&gl=US&ceid=US:en"},
        {"name": "Reuters (via Google News)", "url": "https://news.google.com/rss/search?q=site:reuters.com&hl=en-US&gl=US&ceid=US:en"},
    ]},
    {"group": "Nebraska", "feeds": [
        {"name": "Omaha World-Herald", "url": "https://omaha.com/search/?f=rss&t=article&l=50&s=start_time&sd=desc"},
        {"name": "Lincoln Journal Star", "url": "https://journalstar.com/search/?f=rss&t=article&l=50&s=start_time&sd=desc"},
        {"name": "KETV Omaha", "url": "https://www.ketv.com/topstories-rss"},
        {"name": "WOWT Omaha", "url": "https://www.wowt.com/arc/outboundfeeds/rss/?outputType=xml"},
        {"name": "10/11 Now Lincoln", "url": "https://www.1011now.com/arc/outboundfeeds/rss/?outputType=xml"},
        {"name": "Nebraska Examiner", "url": "https://nebraskaexaminer.com/feed/"},
        {"name": "Flatwater Free Press", "url": "https://flatwaterfreepress.org/feed/"},
        {"name": "KLKN Lincoln", "url": "https://www.klkntv.com/feed/"},
        {"name": "Grand Island Independent", "url": "https://theindependent.com/search/?f=rss&t=article&l=50&s=start_time&sd=desc"},
        {"name": "Daily Nebraskan", "url": "https://www.dailynebraskan.com/search/?f=rss&t=article&l=50&s=start_time&sd=desc"},
        {"name": "Nebraska in the news (Google News)", "url": "https://news.google.com/rss/search?q=Nebraska&hl=en-US&gl=US&ceid=US:en"},
    ]},
    {"group": "Business", "feeds": [
        {"name": "MarketWatch", "url": "https://feeds.content.dowjones.io/public/rss/mw_topstories"},
        {"name": "Yahoo Finance", "url": "https://finance.yahoo.com/news/rssindex"},
        {"name": "Bloomberg Markets", "url": "https://feeds.bloomberg.com/markets/news.rss"},
        {"name": "Fortune", "url": "https://fortune.com/feed/"},
        {"name": "NPR Business", "url": "https://feeds.npr.org/1006/rss.xml"},
    ]},
    {"group": "Sports", "feeds": [
        {"name": "ESPN", "url": "https://www.espn.com/espn/rss/news"},
        {"name": "ESPN College Football", "url": "https://www.espn.com/espn/rss/ncf/news"},
        {"name": "ESPN NFL", "url": "https://www.espn.com/espn/rss/nfl/news"},
        {"name": "Huskers.com", "url": "https://huskers.com/rss"},
        {"name": "CBS Sports", "url": "https://www.cbssports.com/rss/headlines/"},
        {"name": "Yahoo Sports", "url": "https://sports.yahoo.com/rss/"},
        {"name": "Corn Nation (Huskers)", "url": "https://www.cornnation.com/rss/index.xml"},
        {"name": "ESPN NBA", "url": "https://www.espn.com/espn/rss/nba/news"},
        {"name": "ESPN MLB", "url": "https://www.espn.com/espn/rss/mlb/news"},
        {"name": "ESPN NHL", "url": "https://www.espn.com/espn/rss/nhl/news"},
        {"name": "ESPN College Basketball", "url": "https://www.espn.com/espn/rss/ncb/news"},
        {"name": "MLB.com", "url": "https://www.mlb.com/feeds/news/rss.xml"},
        {"name": "BBC Sport", "url": "https://feeds.bbci.co.uk/sport/rss.xml"},
    ]},
    {"group": "Good news & fun", "feeds": [
        {"name": "Good News Network", "url": "https://www.goodnewsnetwork.org/feed/"},
        {"name": "Reasons to be Cheerful", "url": "https://reasonstobecheerful.world/feed/"},
        {"name": "Atlas Obscura", "url": "https://www.atlasobscura.com/feeds/latest"},
        {"name": "Mental Floss", "url": "https://www.mentalfloss.com/feed"},
        {"name": "Smithsonian Magazine", "url": "https://www.smithsonianmag.com/rss/latest_articles/"},
        {"name": "Lifehacker", "url": "https://lifehacker.com/feed/rss"},
        {"name": "The Onion (satire)", "url": "https://theonion.com/feed/"},
    ]},
    {"group": "Entertainment", "feeds": [
        {"name": "Variety", "url": "https://variety.com/feed/"},
        {"name": "Rolling Stone", "url": "https://www.rollingstone.com/feed/"},
        {"name": "Hollywood Reporter", "url": "https://www.hollywoodreporter.com/feed/"},
    ]},
    {"group": "Weather, space & radio", "feeds": [
        {"name": "NWS alerts for Nebraska", "url": "https://api.weather.gov/alerts/active.atom?area=NE"},
        {"name": "ARRL News (ham radio)", "url": "https://www.arrl.org/news/rss"},
        {"name": "NASA", "url": "https://www.nasa.gov/news-release/feed/"},
    ]},
    {"group": "Tech & science", "feeds": [
        {"name": "Ars Technica", "url": "https://feeds.arstechnica.com/arstechnica/index"},
        {"name": "The Verge", "url": "https://www.theverge.com/rss/index.xml"},
        {"name": "TechCrunch", "url": "https://techcrunch.com/feed/"},
        {"name": "Wired", "url": "https://www.wired.com/feed/rss"},
        {"name": "Hacker News", "url": "https://hnrss.org/frontpage"},
        {"name": "Science Daily", "url": "https://www.sciencedaily.com/rss/top.xml"},
        {"name": "Scientific American", "url": "https://www.scientificamerican.com/platform/syndication/rss/"},
        {"name": "Quanta Magazine", "url": "https://api.quantamagazine.org/feed/"},
        {"name": "Space.com", "url": "https://www.space.com/feeds/all"},
        {"name": "Popular Science", "url": "https://www.popsci.com/feed/"},
        {"name": "NPR Science", "url": "https://feeds.npr.org/1007/rss.xml"},
        {"name": "NPR Health", "url": "https://feeds.npr.org/1128/rss.xml"},
    ]},
]

FIND_HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) WatcherDashboard/1.0", "Accept": "*/*"}
COMMON_FEED_PATHS = ("/feed", "/feed/", "/rss", "/rss.xml", "/feed.xml", "/index.xml", "/atom.xml", "/feeds/posts/default")
_LINK_TAG = re.compile(r"<link\b[^>]*>", re.I)
_ATTR = re.compile(r"""([a-zA-Z:-]+)\s*=\s*("([^"]*)"|'([^']*)'|([^\s>]+))""")


def feed_links_in_html(html_text: str, base_url: str) -> list[str]:
    """Feed addresses advertised by a web page (<link rel="alternate" type="application/rss+xml">)."""
    from urllib.parse import urljoin

    out: list[str] = []
    for tag in _LINK_TAG.findall(html_text):
        attrs = {m.group(1).lower(): (m.group(3) or m.group(4) or m.group(5) or "") for m in _ATTR.finditer(tag)}
        rel = attrs.get("rel", "").lower()
        typ = attrs.get("type", "").lower()
        href = attrs.get("href", "")
        if href and "alternate" in rel and ("rss" in typ or "atom" in typ or "xml" in typ):
            out.append(urljoin(base_url, href))
    return out


def feed_summary(content: bytes) -> dict[str, Any] | None:
    """{'title', 'sample'} when the bytes parse as a feed with at least one entry, else None."""
    parsed = feedparser.parse(content)
    if parsed.bozo and not parsed.entries:
        return None
    if not parsed.entries:
        return None
    return {"title": clean(parsed.feed.get("title", "")), "sample": clean(parsed.entries[0].get("title", ""))}


async def on_the_internet(url: str, resolve=None) -> bool:
    """True when the address is a public website, not this computer or something on the home network.

    The feed finder shows what it fetched, so it must not be usable to read the router or other devices at home.
    """
    import ipaddress
    from urllib.parse import urlsplit

    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    try:
        found = await (resolve or asyncio.get_running_loop().getaddrinfo)(parts.hostname, None)
        return bool(found) and all(ipaddress.ip_address(info[4][0].split("%")[0]).is_global for info in found)
    except (OSError, ValueError):
        return False


async def find_feed(client: httpx.AsyncClient, url: str, home_network: bool = False) -> dict[str, Any]:
    """Turn any website or feed address into {'name', 'url', 'sample'}; raises LookupError when none is found.

    home_network=True (demo mode only) also allows addresses on this computer, for the built-in checks.
    """
    from urllib.parse import urlsplit

    url = url.strip()
    starts = [url] if url.startswith(("http://", "https://")) else ["https://" + url, "http://" + url]  # no scheme typed: try both
    tried: list[str] = []

    async def get(u: str) -> httpx.Response | None:
        tried.append(u)
        try:
            for _ in range(6):  # follow redirects by hand so every stop is checked
                if not home_network and not await on_the_internet(u):
                    return None
                resp = await client.get(u, headers=FIND_HEADERS, timeout=12, follow_redirects=False)
                if resp.is_redirect and resp.headers.get("location"):
                    u = str(resp.url.join(resp.headers["location"]))
                    continue
                return resp if resp.status_code == 200 else None
            return None
        except Exception:
            return None

    first = None
    for url in starts:
        first = await get(url)
        if first is not None:
            break
    if first is not None:
        summary = feed_summary(first.content)
        if summary:  # it already is a feed
            return {"name": summary["title"], "url": str(first.url), "sample": summary["sample"]}
        candidates = feed_links_in_html(first.text[:400_000], str(first.url))
    else:
        candidates = []
    parts = urlsplit(url)
    root = f"{parts.scheme}://{parts.netloc}"
    for path in COMMON_FEED_PATHS:
        if root + path not in candidates:
            candidates.append(root + path)
    for cand in candidates[:12]:
        resp = await get(cand)
        if resp is None:
            continue
        summary = feed_summary(resp.content)
        if summary:
            return {"name": summary["title"], "url": str(resp.url), "sample": summary["sample"]}
    raise LookupError("No news feed found on that site. Try searching for \"<site name> RSS\" and paste the feed address instead.")


_quote_offset = 0


def with_quotes(headlines: list[dict[str, Any]], settings: Settings) -> list[dict[str, Any]]:
    """Slip a famous quote in after every `news.quote_every` headlines (Settings -> News)."""
    global _quote_offset
    cfg = settings.cfg.get("news") or {}
    if not cfg.get("quotes", True) or not headlines:
        return headlines
    from ..quotes import pick

    every = max(1, int(cfg.get("quote_every", 4) or 4))
    n = max(1, len(headlines) // every)
    quotes = pick(n, offset=_quote_offset)
    _quote_offset += n  # each refresh moves on to the next quotes in today's rotation
    out: list[dict[str, Any]] = []
    qi = 0
    for i, h in enumerate(headlines, 1):
        out.append(h)
        if i % every == 0 and qi < len(quotes):
            q = quotes[qi]; qi += 1
            out.append({"title": f"\u201c{q['text']}\u201d \u2014 {q['author']}", "source": "Quote", "published": None, "link": None, "kind": "quote"})
    return out
