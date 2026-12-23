"""Mock mode (DASHBOARD_MOCK=1): every source is served from fixtures/, no internet or keys needed."""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from .config import Settings
from .sources import alerts as alerts_src
from .sources import calendar as calendar_src
from .sources import news as news_src
from .sources import radar as radar_src
from .sources import roads as roads_src
from .sources import sports as sports_src
from .sources import weather as weather_src


def _load(settings: Settings, name: str) -> Any:
    path = settings.fixtures_dir / name
    if name.endswith(".json"):
        return json.loads(path.read_text(encoding="utf-8"))
    return path.read_bytes()


async def weather(settings: Settings) -> dict[str, Any]:
    raw = _load(settings, "weather.json")
    # Shift the fixture's hourly block to "now" so the strip always shows upcoming hours.
    now = datetime.now()
    raw["current"]["time"] = now.strftime("%Y-%m-%dT%H:%M")
    hours = len(raw["hourly"]["time"])
    base = now.replace(minute=0, second=0, microsecond=0)
    raw["hourly"]["time"] = [(base.timestamp() + (i - weather_src.PRESSURE_TREND_HOURS) * 3600) for i in range(hours)]  # the first hours are the past, as the real API sends them
    raw["hourly"]["time"] = [datetime.fromtimestamp(t).strftime("%Y-%m-%dT%H:%M") for t in raw["hourly"]["time"]]
    # Daily block: today onwards, keeping the fixture's sunrise/sunset clock times.
    day0 = now.date()
    for i, _ in enumerate(raw["daily"]["time"]):
        d = day0 + timedelta(days=i)
        raw["daily"]["time"][i] = d.isoformat()
        raw["daily"]["sunrise"][i] = f"{d.isoformat()}T{raw['daily']['sunrise'][i][11:16]}"
        raw["daily"]["sunset"][i] = f"{d.isoformat()}T{raw['daily']['sunset'][i][11:16]}"
    # 15-minute nowcast: dry for two slots, then rain for 90 minutes (so the page says "Rain starts around …").
    slot = now.replace(minute=(now.minute // 15) * 15, second=0, microsecond=0)
    times = [(slot + timedelta(minutes=15 * i)).strftime("%Y-%m-%dT%H:%M") for i in range(48)]
    raw["minutely_15"] = {"time": times, "precipitation": [0.0, 0.0] + [0.03] * 6 + [0.0] * 40, "weather_code": [3, 3] + [61] * 6 + [3] * 40}
    return weather_src.parse(raw, settings, _load(settings, "air.json"))


async def alerts(settings: Settings) -> dict[str, Any]:
    # The fixture's Tornado Watch expires in 2099 (always active); its Wind Advisory is expired (always filtered).
    return alerts_src.parse(_load(settings, "alerts.json"), takeover_events=settings.cfg["weather"].get("takeover_events"))


async def roads(settings: Settings) -> dict[str, Any]:
    # The fixture is a real snowy morning; its clock is moved to "a few minutes ago" so it is never thrown out as old.
    raw = _load(settings, "roads.json")
    stamps = [f["properties"].get("FMEDATA_READ") or 0 for f in raw["features"]]
    shift = (time.time() - 240) * 1000 - max(stamps)
    for f in raw["features"]:
        for key in ("FMEDATA_READ", "REPORT_UPDATED"):
            if f["properties"].get(key):
                f["properties"][key] += shift
    return roads_src.parse(raw, settings)


async def radar(settings: Settings) -> dict[str, Any]:
    now = int(time.time())
    data = radar_src.parse_rainviewer(_load(settings, "radar.json"), settings)
    # Point every tile at a local placeholder so the map renders offline.
    n = len(data["frames"])
    data["frames"] = [{"time": now - (n - 1 - i) * 600, "path": f"/f{i}"} for i in range(n)]
    data["tile_template"] = "/static/mock/radar{path}.png?z={z}&x={x}&y={y}"
    data["basemap_template"] = "/static/mock/basemap.png?z={z}&x={x}&y={y}"
    data["labels_template"] = ""
    return data


async def stocks(settings: Settings) -> dict[str, Any]:
    data = _load(settings, "stocks.json")
    # A few more made-up quotes so the scrolling tile grid can be seen without a Finnhub key.
    extra = [("AAPL", "Apple", 231.55, 1.84), ("MSFT", "Microsoft", 512.10, -3.22), ("NVDA", "Nvidia", 187.42, 5.61), ("AMZN", "Amazon", 221.08, -0.95)]
    for sym, name, price, change in extra:
        data["quotes"].append({"symbol": sym, "name": name, "price": price, "change": change, "change_pct": round(change / (price - change) * 100, 3),
                               "prev_close": round(price - change, 2), "high": price + 1, "low": price - 2, "quote_time": data["quotes"][0]["quote_time"]})
    return data


async def calendar(settings: Settings) -> dict[str, Any]:
    cals = [
        {"name": "Work", "color": "#5aa9ff", "file": "calendar.ics"},
        {"name": "Family", "color": "#f5b942", "file": "calendar2.ics"},
    ]
    events = []
    for cal in cals:
        events.extend(calendar_src.events_from_ics(_load(settings, cal["file"]), settings, None, cal, wide=True))
    local, local_meta = calendar_src.added_here(settings, [c["color"] for c in cals])
    return {
        "days": calendar_src.group_by_day(events + local, settings),
        "count": calendar_src.count_listed(events + local, settings),
        "month": calendar_src.month_grid(events + local, settings),
        "calendars": [{"name": c["name"], "color": c["color"], "ok": True, "error": None} for c in cals] + ([local_meta] if local_meta else []),
        "errors": [],
    }


async def news(settings: Settings) -> dict[str, Any]:
    items = news_src.parse_feed("Sample News", _load(settings, "news.xml"))
    return {"headlines": news_src.with_quotes(news_src.merge([items], int(settings.cfg["news"]["max_headlines"])), settings), "errors": []}


async def nowplaying(settings: Settings) -> dict[str, Any]:
    data = _load(settings, "nowplaying.json")
    data["progress_ms"] = (int(time.time() * 1000) % data["duration_ms"])
    data["progress_pct"] = round(data["progress_ms"] / data["duration_ms"] * 100, 1)
    return data


async def sports(settings: Settings) -> dict[str, Any]:
    # Parse the saved ESPN responses as of the day they were captured so "next/last" stay meaningful.
    team = sports_src.parse_team(
        _load(settings, "sports/team.json"), _load(settings, "sports/schedule.json"),
        now=datetime(2026, 10, 1, tzinfo=timezone.utc),
    )
    team["league"] = "football/college-football"
    if team.get("next"):  # kick off a few hours from now, so the tile's countdown can be seen
        team["next"] = dict(team["next"], date=(datetime.now(timezone.utc) + timedelta(hours=3, minutes=17)).strftime("%Y-%m-%dT%H:%MZ"), time_tbd=False)
    # A second, made-up team so the rotating tile can be seen without network access.
    other = dict(team, name="Kansas City Chiefs", short="Chiefs", abbr="KC", color="#e31837", logo="", league="football/nfl",
                 record="3-1", standing="1st in AFC West",
                 next=dict(team["next"], opponent="Las Vegas Raiders", opp_abbr="LV", home=False, tv="CBS"),
                 live={"id": "401872976", "home": False, "opponent": "Raiders", "opp_abbr": "LV", "state": "in", "detail": "1:46 - 4th", "clock": "1:46 - 4th", "score_us": 30, "score_them": 27},
                 last=dict(team["last"], opponent="Baltimore Ravens", result="L 17-20", won=False))
    return {"teams": [team, other], "errors": []}
