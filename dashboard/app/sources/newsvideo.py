"""Find the live video behind a free 24/7 news channel on YouTube, for the News page.

YouTube's old "embed the channel's live stream" link (embed/live_stream?channel=…) now answers
"This video is unavailable", so instead we read the channel's /live page, take the id of the
video that is live right now, and the TV embeds that video. Results are cached; channels that
aren't live are skipped and the next one in the list is used.
"""
from __future__ import annotations

import asyncio
import re
import time
from typing import Any

import httpx

# key -> (name shown on the TV, YouTube channel id). The first entry after the chosen one that is
# live is used when the chosen channel isn't streaming.
CHANNELS: dict[str, tuple[str, str]] = {
    "abc": ("ABC News Live", "UCBi2mrWuNuyYy4gbM6fU18Q"),
    "nbc": ("NBC News NOW", "UCeY0bbntWzzVIaj2z3QigXg"),
    "cbs": ("CBS News 24/7", "UC8p1vwvWtl6T73JiExfWs1g"),
    "livenow": ("LiveNOW from FOX", "UCJg9wBPyKMNA5sRDnvzmkdg"),
    "sky": ("Sky News", "UCoMdktPbSTixAyNGwb-UYkQ"),
    "bloomberg": ("Bloomberg TV", "UCIALMKvObZNtJ6AmdCLP7Lg"),
    "aljazeera": ("Al Jazeera English", "UCNye-wNBqNL5ZzHSJj3l8Bg"),
    "dw": ("DW News", "UCknLrEdhRCp1aegoMqRaCZg"),
    "france24": ("FRANCE 24 English", "UCQfwfsi5VrQ8yKZ-UWmAEFg"),
    # Nebraska's own network: live on YouTube a few times a month (headline news, weather and sports
    # shows, the State Fair, election night…); when it isn't live the next live channel plays instead.
    "ncn": ("News Channel Nebraska", "UCI3_BqPJuHdaKB4j6dNOk5g"),
    # NCN's high school sports channel: live during games, mostly evenings and weekends in season.
    "ncnsports": ("NCN Sports Now", "UC8lveaEjb5SYfjL-0UjTm_w"),
}
HEADERS = {  # YouTube only sends the full page (with the live video's id) to a browser
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.8",
    "Cookie": "CONSENT=YES+1",
}
LIVE_TTL = 20 * 60      # a live stream's id rarely changes; look again every 20 minutes
MISS_TTL = 5 * 60       # a channel that isn't live is checked again after 5 minutes
FALLBACKS = 3           # how many other live channels to offer the TV if the chosen one fails

_ID = r"([A-Za-z0-9_-]{11})"
_cache: dict[str, tuple[float, str | None]] = {}


def parse_live(html: str) -> str | None:
    """The id of the video live on a channel's /live page, or None (not live, or only scheduled)."""
    if '"status":"LIVE_STREAM_OFFLINE"' in html or '"isUpcoming":true' in html:
        return None
    m = re.search(r'"videoDetails":\{"videoId":"' + _ID + '"', html)
    if m and ('"isLive":true' in html or '"isLiveContent":true' in html):
        return m.group(1)
    # When YouTube asks the server to prove it isn't a bot it leaves out videoDetails, but the
    # page still points at the live video it would have played.
    m = re.search(r'"currentVideoEndpoint":\{[^{}]*"commandMetadata":\{"webCommandMetadata":\{"url":"/watch\?v=' + _ID, html)
    if m:
        return m.group(1)
    m = re.search(r'<link rel="canonical" href="https://www\.youtube\.com/watch\?v=' + _ID, html)
    return m.group(1) if m else None


async def live_id(client: httpx.AsyncClient, key: str) -> str | None:
    hit = _cache.get(key)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    _name, channel = CHANNELS[key]
    try:
        resp = await client.get(f"https://www.youtube.com/channel/{channel}/live", headers=HEADERS, timeout=15, follow_redirects=True)
        vid = parse_live(resp.text) if resp.status_code == 200 else None
    except httpx.HTTPError:
        vid = None
    _cache[key] = (time.monotonic() + (LIVE_TTL if vid else MISS_TTL), vid)
    return vid


async def streams(client: httpx.AsyncClient, preferred: str) -> list[dict[str, Any]]:
    """The chosen channel first (if live), then up to FALLBACKS other live channels, in list order."""
    order = [preferred] + [k for k in CHANNELS if k != preferred] if preferred in CHANNELS else list(CHANNELS)
    ids = await asyncio.gather(*(live_id(client, k) for k in order))
    out = []
    for key, vid in zip(order, ids):
        if vid:
            out.append({"key": key, "name": CHANNELS[key][0], "video_id": vid})
        if len(out) > FALLBACKS:
            break
    return out


def mock_streams(preferred: str) -> list[dict[str, Any]]:
    """Offline stand-in for the checks: YouTube's own sample video, under the chosen channel's name."""
    key = preferred if preferred in CHANNELS else "abc"
    return [{"key": key, "name": CHANNELS[key][0], "video_id": "M7lc1UVf-VE"},
            {"key": "nbc" if key != "nbc" else "abc", "name": CHANNELS["nbc" if key != "nbc" else "abc"][0], "video_id": "aqz-KE-bpKQ"}]
