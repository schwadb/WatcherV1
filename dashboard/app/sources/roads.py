"""Winter road conditions near home, for the radar map (free, no key, central US).

Nebraska 511 has no public data feed of its own. Its road reports are republished every ten minutes in
winter (15 October to 15 April, and as needed the rest of the year) on an open map layer the Iowa DOT
runs for the whole region: Nebraska, Kansas, Missouri, South Dakota, North Dakota, Minnesota, Wisconsin
and Illinois. Licence: Creative Commons Attribution 4.0, so the credit line on the map is required.
https://www.arcgis.com/home/item.html?id=c8475c490fd24aee8bdbbe5b2c0392c4
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from typing import Any

import httpx

from ..config import Settings

API = "https://services.arcgis.com/8lRhdTsQyJpO52F1/arcgis/rest/services/Midwest_Winter_Road_Conditions_View/FeatureServer/0/query"
HEADERS = {"User-Agent": "WatcherDashboard/1.0 (home dashboard)"}
FIELDS = "ROUTE_NAME,SEGMENT_NAME,HEADLINE,DESCRIPTION,ROAD_CONDITION,STATUS,SOURCE,REPORT_UPDATED,FMEDATA_READ"
SHOW = ("all", "trouble", "off")
DEFAULT_MILES, MIN_MILES, MAX_MILES = 100, 10, 200
REFRESH_MINUTES = 10
STALE_HOURS = 3          # the layer stopped being refreshed: showing old snow as current would be worse than showing nothing
MAX_PAGES = 4            # 2,000 road sections a page; 200 miles around a city is about 2,000
NEAREST = 6

# The colours are the 511 map's own key, a little lighter where the original is too dark for a dark map.
LEVELS: dict[int, dict[str, str]] = {
    1: {"key": "normal", "label": "Normal", "color": "#33cc00"},
    2: {"key": "partly", "label": "Partly covered", "color": "#1ea7ff"},
    3: {"key": "covered", "label": "Completely covered", "color": "#ff40ff"},
    4: {"key": "no_travel", "label": "Travel not advised", "color": "#b36bff"},
    5: {"key": "closed", "label": "Closed", "color": "#ff3030"},
}
STATES = {"Nebraska": "NE", "Kansas": "KS", "Missouri": "MO", "South Dakota": "SD", "North Dakota": "ND", "Minnesota": "MN", "Wisconsin": "WI", "Illinois": "IL", "Iowa": "IA"}
_CLOSED = re.compile(r"\b(closed|impassable)\b", re.I)
_NO_TRAVEL = re.compile(r"\b(travel not advised|no travel)\b", re.I)


def show(settings: Settings) -> str:
    value = str((settings.cfg.get("roads") or {}).get("show", "all")).lower()
    return value if value in SHOW else "all"


def miles(settings: Settings) -> int:
    try:
        value = int(float((settings.cfg.get("roads") or {}).get("miles", DEFAULT_MILES)))
    except (TypeError, ValueError):
        value = DEFAULT_MILES
    return max(MIN_MILES, min(MAX_MILES, value))


def level_of(code: Any, headline: str) -> int:
    """1 normal … 5 closed, 0 = no report. The words win over the number: a closed road is filed under 0."""
    if _CLOSED.search(headline or ""):
        return 5
    if _NO_TRAVEL.search(headline or ""):
        return 4
    try:
        n = int(code)
    except (TypeError, ValueError):
        return 0
    return n if n in LEVELS else 0


def sentence(text: str) -> str:
    """"Partially Covered With Mixed Snow Ice Or Slush" → "Partly covered with mixed snow, ice or slush"."""
    s = re.sub(r"\s*,\s*", ", ", " ".join(str(text or "").split())).strip(" ,")
    if not s:
        return ""
    s = s[0].upper() + s[1:].lower()
    s = s.replace("Partially covered", "Partly covered").replace("mixed snow ice or slush", "mixed snow, ice or slush")
    return s[:160]


def short_name(route: str, segment: str) -> str:
    """A name short enough to read from the sofa: "US 77, Beatrice to 4 miles south of Cortland"."""
    route = " ".join(str(route or "").split())[:40]
    places = [re.sub(r"^near\s+", "", p.strip(), flags=re.I) for p in re.findall(r"\(([^()]{2,60})\)", str(segment or ""))]
    places = [p for i, p in enumerate(places) if p and p not in places[:i]]
    if not route:
        return " ".join(str(segment or "").split())[:80] or "Road"
    if len(places) >= 2:
        return f"{route}, {places[0]} to {places[-1]}"
    if places:
        return f"{route}, {places[0]}" if re.match(r"\d", places[0]) else f"{route} near {places[0]}"
    return route


def _miles_between(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 3958.8 * 2 * math.asin(min(1.0, math.sqrt(h)))


def _miles_to_line(home: tuple[float, float], line: list[list[float]]) -> float:
    """Shortest distance from home to a road line (flat-map maths, good to a few hundred feet at this range)."""
    kx = 69.172 * math.cos(math.radians(home[0]))
    pts = [((p[1] - home[1]) * kx, (p[0] - home[0]) * 69.0) for p in line]
    best = min(math.hypot(x, y) for x, y in pts)
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        dx, dy = x2 - x1, y2 - y1
        span = dx * dx + dy * dy
        if span:
            t = max(0.0, min(1.0, -(x1 * dx + y1 * dy) / span))
            best = min(best, math.hypot(x1 + t * dx, y1 + t * dy))
    return best


def _lines(geometry: dict[str, Any] | None) -> list[list[list[float]]]:
    """GeoJSON lines as [[lat, lon], …] parts, the way the map wants them."""
    if not isinstance(geometry, dict):
        return []
    coords = geometry.get("coordinates") or []
    parts = [coords] if geometry.get("type") == "LineString" else coords if geometry.get("type") == "MultiLineString" else []
    out = []
    for part in parts:
        try:
            line = [[round(float(p[1]), 4), round(float(p[0]), 4)] for p in part]
        except (TypeError, ValueError, IndexError):
            continue
        if len(line) >= 2 and all(-90 <= la <= 90 and -180 <= lo <= 180 for la, lo in line):
            out.append(line)
    return out


def _when(ms: Any) -> datetime | None:
    try:
        return datetime.fromtimestamp(float(ms) / 1000, timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def parse(raw: dict[str, Any], settings: Settings, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    loc = settings.cfg["location"]
    home = (float(loc["lat"]), float(loc["lon"]))
    segments: list[dict[str, Any]] = []
    newest: datetime | None = None
    states: list[str] = []
    for feature in raw.get("features") or []:
        p = feature.get("properties") or {}
        lines = _lines(feature.get("geometry"))
        level = level_of(p.get("ROAD_CONDITION"), str(p.get("HEADLINE") or ""))
        if not lines or not level:
            continue
        read = _when(p.get("FMEDATA_READ")) or _when(p.get("REPORT_UPDATED"))
        if read and (newest is None or read > newest):
            newest = read
        state = re.sub(r"\s+DOT$", "", str(p.get("SOURCE") or "").strip())[:30]
        state = STATES.get(state, state)
        if state and state not in states:
            states.append(state)
        detail = max((str(p.get("DESCRIPTION") or ""), str(p.get("HEADLINE") or "")), key=len)
        segments.append({
            "name": short_name(p.get("ROUTE_NAME"), p.get("SEGMENT_NAME")),
            "level": level,
            "text": sentence(detail) or LEVELS[level]["label"],
            "miles_away": round(min(_miles_to_line(home, line) for line in lines), 1),
            "length": sum(_miles_between(tuple(a), tuple(b)) for line in lines for a, b in zip(line, line[1:])),
            "lines": lines,
        })
    stale = newest is None or (now - newest).total_seconds() > STALE_HOURS * 3600
    if stale:  # also the answer for a home outside the eight states: nothing to draw, and no false "roads normal"
        segments = []
    trouble = sorted((s for s in segments if s["level"] > 1), key=lambda s: (s["miles_away"], -s["level"]))
    levels = []
    for n, info in LEVELS.items():
        mine = [s for s in segments if s["level"] == n]
        if mine:
            levels.append({"level": n, **info, "sections": len(mine), "miles": round(sum(s["length"] for s in mine))})
    for s in segments:
        s.pop("length")
    nearest = [{k: s[k] for k in ("name", "level", "text", "miles_away")} for s in trouble[:NEAREST]]
    return {
        "covered": bool(segments),
        "stale": stale and bool(raw.get("features")),
        "radius_miles": miles(settings),
        "updated": newest.isoformat() if newest else None,
        "worst": max((s["level"] for s in segments), default=0),
        "levels": levels,
        "sections": len(segments),
        "trouble": len(trouble),
        "nearest": nearest,
        "headline": _headline(len(segments), trouble, miles(settings)),
        "colors": {str(n): info["color"] for n, info in LEVELS.items()},
        "segments": segments,
        "attribution": "Roads: " + (", ".join(sorted(states, key=lambda x: (x != "NE", x))[:4]) + " 511" if states else "511") + " via Iowa DOT",
    }


def current(data: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    """The saved answer as it should be shown now: nothing at all once it is too old to trust."""
    now = now or datetime.now(timezone.utc)
    try:
        updated = datetime.fromisoformat(str(data.get("updated")))
    except ValueError:
        updated = None
    if updated and (now - updated).total_seconds() <= STALE_HOURS * 3600:
        return data
    return {**data, "covered": False, "stale": True, "worst": 0, "levels": [], "sections": 0, "trouble": 0, "nearest": [], "headline": "", "segments": []}


def _headline(total: int, trouble: list[dict[str, Any]], radius: int) -> str:
    """One line for the news ticker, or nothing while the roads are normal."""
    if not trouble:
        return ""
    count = {n: sum(1 for s in trouble if s["level"] == n) for n in (3, 4, 5)}
    extra = "".join(f", {count[n]} {words}" for n, words in ((5, "closed"), (4, "with travel not advised"), (3, "completely covered")) if count[n])
    near = trouble[0]
    away = "under a mile away" if near["miles_away"] < 1 else f"{round(near['miles_away'])} mi away"
    return f"Snow or ice on {len(trouble)} of {total} highway sections within {radius} miles{extra}. Nearest: {near['name']} ({away}): {near['text'].lower()}."[:320]


def _query(settings: Settings, offset: int = 0) -> dict[str, str]:
    loc = settings.cfg["location"]
    return {
        "where": "1=1",
        "geometry": f"{float(loc['lon']):.4f},{float(loc['lat']):.4f}",
        "geometryType": "esriGeometryPoint",
        "inSR": "4326",
        "spatialRel": "esriSpatialRelIntersects",
        "distance": str(miles(settings)),
        "units": "esriSRUnit_StatuteMile",
        "outFields": FIELDS,
        "outSR": "4326",
        "geometryPrecision": "4",
        "maxAllowableOffset": "0.001",  # about 100 yards: plenty for lines on a regional map, and a fifth of the download
        "orderByFields": "OBJECTID",
        "resultOffset": str(offset),
        "f": "geojson",
    }


async def fetch(client: httpx.AsyncClient, settings: Settings) -> dict[str, Any]:
    features: list[dict[str, Any]] = []
    for _ in range(MAX_PAGES):
        resp = await client.get(API, params=_query(settings, len(features)), headers=HEADERS)
        resp.raise_for_status()
        raw = resp.json()
        if not isinstance(raw, dict) or raw.get("error"):  # this service reports its own errors inside a 200 answer
            raise RuntimeError("the road conditions service answered with an error")
        page = raw.get("features") or []
        features.extend(page)
        more = raw.get("exceededTransferLimit") or (raw.get("properties") or {}).get("exceededTransferLimit")
        if not page or not more:
            break
    return parse({"features": features}, settings)
