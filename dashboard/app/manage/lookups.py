"""Search boxes and pick-lists on the settings page: stocks, markets, news channels, scores and teams."""
from __future__ import annotations

import asyncio
import json
from functools import partial
import logging
import re
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request

from ..cache import refresh_once
from ..config import ROOT

from .common import _settings, require_pin

log = logging.getLogger("dashboard")
router = APIRouter()

STOCK_TYPES_FIRST = ("Common Stock", "ETP", "ETF")
MOCK_STOCKS = [("AAPL", "Apple Inc", "Common Stock"), ("MSFT", "Microsoft Corp", "Common Stock"), ("NVDA", "NVIDIA Corp", "Common Stock"),
               ("AMZN", "Amazon.com Inc", "Common Stock"), ("SPY", "SPDR S&P 500 ETF Trust", "ETP"), ("VTI", "Vanguard Total Stock Market ETF", "ETP")]


def short_company_name(name: str) -> str:
    """'Apple Inc' -> 'Apple', 'SPDR S&P 500 ETF Trust' -> 'SPDR S&P 500'. For the small tile label."""
    name = re.sub(r"\s*[,.]?\s*\b(Inc|Incorporated|Corp|Corporation|Co|Company|Ltd|Limited|plc|PLC|Holdings?|Group|ETF Trust|ETF|Trust|Fund|Class [A-C]|Common Stock|NV|SA|AG|SE)\b\.?", "", name, flags=re.I)
    return re.sub(r"\s+", " ", name).strip(" ,.-") or name


@router.get("/api/stocks/search")
async def stocks_search(request: Request, q: str = ""):
    """Finnhub symbol lookup, so the settings page can add a stock by company name."""
    require_pin(request)
    settings = _settings(request)
    q = q.strip()
    if len(q) < 1:
        return {"results": []}
    if settings.mock:
        rows = [(s, n, t) for s, n, t in MOCK_STOCKS if q.lower() in s.lower() or q.lower() in n.lower()]
        return {"results": [{"symbol": s, "name": short_company_name(n), "full_name": n, "type": t} for s, n, t in rows]}
    if not settings.finnhub_key:
        raise HTTPException(422, "Add your Finnhub key under Keys & links first (free at finnhub.io), then search.")
    client: httpx.AsyncClient = request.app.state.client
    resp = await client.get("https://finnhub.io/api/v1/search", params={"q": q, "token": settings.finnhub_key}, timeout=15)
    if resp.status_code in (401, 403):
        raise HTTPException(422, "Finnhub rejected the API key (check it under Keys & links)")
    resp.raise_for_status()
    rows = []
    for r in (resp.json().get("result") or []):
        sym = str(r.get("displaySymbol") or r.get("symbol") or "")
        if not sym or "." in sym and not re.fullmatch(r"[A-Z]+\.[A-B]", sym) or ":" in sym:
            continue  # skip foreign listings like 'AAPL.MX' and 'BINANCE:BTCUSDT'
        rows.append({"symbol": sym, "name": short_company_name(str(r.get("description") or sym).title()), "full_name": str(r.get("description") or "").title(), "type": str(r.get("type") or "")})
    rows.sort(key=lambda r: (r["type"] not in STOCK_TYPES_FIRST, len(r["symbol"])))
    return {"results": rows[:12]}


@router.get("/api/news/catalog")
async def news_catalog(request: Request):
    from ..sources.news import FEED_CATALOG

    return {"groups": FEED_CATALOG}


@router.get("/api/markets/presets")
async def markets_presets(request: Request):
    from ..sources.markets import MAX_SYMBOLS, PRESETS

    return {"groups": PRESETS, "max": MAX_SYMBOLS}


@router.get("/api/markets/search")
async def markets_search(request: Request, q: str = ""):
    """Company, commodity or coin name (or symbol) -> Yahoo symbols to add."""
    require_pin(request)
    from ..sources import markets

    q = q.strip()
    if len(q) < 1:
        raise HTTPException(422, "type a name or symbol")
    if _settings(request).mock:
        rows = markets.parse_search(json.loads((ROOT / "fixtures" / "markets" / "search.json").read_text()))
        exact = q.upper()
        if markets.SYMBOL_RE.match(exact) and all(r["symbol"] != exact for r in rows):
            rows.insert(0, {"symbol": exact, "name": exact, "type": "Stock", "exchange": ""})
        return {"results": rows}
    try:
        return {"results": await markets.search(request.app.state.client, q)}
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502, f"Yahoo search didn't answer ({exc.__class__.__name__}); try again, or type the exact symbol")


@router.post("/api/markets/update")
async def markets_update(request: Request):
    """Take a new snapshot now (the phone's "Update now")."""
    require_pin(request)
    sources = request.app.state.sources
    if "markets" not in sources:
        raise HTTPException(409, "Turn on the Markets page (Settings → Pages) and add at least one symbol first")
    cache, fetch = sources["markets"]
    await refresh_once(cache, partial(fetch, force=True))
    return cache.envelope()


@router.get("/api/news/live")
async def news_live(request: Request):
    """The live news videos the News page can play: the chosen channel first, then live backups."""
    from ..sources import newsvideo

    settings = _settings(request)
    preferred = str((settings.cfg.get("news") or {}).get("video", "abc"))
    if preferred == "off" or preferred not in newsvideo.CHANNELS:
        return {"preferred": preferred, "preferred_name": "", "streams": []}
    name = newsvideo.CHANNELS[preferred][0]
    if settings.mock:
        return {"preferred": preferred, "preferred_name": name, "streams": newsvideo.mock_streams(preferred)}
    return {"preferred": preferred, "preferred_name": name, "streams": await newsvideo.streams(request.app.state.client, preferred)}


@router.get("/api/news/find")
async def news_find(request: Request, url: str = ""):
    """Any website address -> its news feed (title, address, first headline)."""
    require_pin(request)
    from ..sources.news import find_feed

    url = url.strip()
    if len(url) < 4:
        raise HTTPException(422, "paste a website or feed address")
    try:
        return await find_feed(request.app.state.client, url, home_network=_settings(request).mock)
    except LookupError as exc:
        raise HTTPException(404, str(exc))


@router.get("/api/scores/leagues")
async def scores_leagues(request: Request):
    from ..sources import scores

    return {"leagues": scores.league_list(_settings(request)), "all": [{"key": k, "label": scores.label_for(k)} for k in scores.ALL_KEYS]}


@router.get("/api/scores")
async def scores_get(request: Request, league: str = "football/nfl"):
    """Every game today in one league, your teams first. Cached for 30 s while games are live."""
    from ..sources import scores

    settings = _settings(request)
    if league != "all" and league not in scores.ALL_KEYS:
        raise HTTPException(404, "unknown league")
    if settings.mock:
        import json as _json

        def mock_one(key: str) -> dict[str, Any]:
            if key in scores.NSAA_SPORTS:
                fx_name = "nsaa_vb.html" if key == "nsaa/vb" else "nsaa_fb.html"
                d = scores.parse_nsaa((settings.fixtures_dir / fx_name).read_text(encoding="utf-8"), scores.high_schools(settings) or ["Norris"])
            else:
                fx = _json.loads((settings.fixtures_dir / "scoreboard.json").read_text(encoding="utf-8"))["leagues"]
                d = scores.parse_scoreboard(fx.get(key) or {"events": []}, scores.mine_for(settings, key) | {"158", "NEB"})
            d.update(league=key, label=scores.label_for(key))
            return d
        if league != "all":
            return mock_one(league)
        keys = scores.enabled_leagues(settings)
        games, sections = [], []
        for k in keys:
            d = mock_one(k)
            sections.append({"key": k, "label": d["label"], "count": len(d["games"]), "live": d.get("live", 0)})
            games.extend({**g, "league": k, "league_label": d["label"]} for g in d["games"])
        games.sort(key=lambda g: (not g["mine"], {"in": 0, "pre": 1, "post": 2}.get(g["state"], 3), g["date"] or ""))
        return {"league": "all", "label": "All", "games": games, "sections": sections, "errors": [], "live": sum(1 for g in games if g["state"] == "in"), "week": None}
    try:
        if league == "all":
            return await scores.fetch_all(request.app.state.client, settings)
        return await scores.fetch_any(request.app.state.client, settings, league)
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"the scores site did not answer: {exc}")


@router.get("/api/sports/search")
async def sports_search(request: Request, q: str = ""):
    from ..sources.sports import HEADERS

    q = q.strip().lower()
    if len(q) < 2:
        return {"teams": []}
    leagues = ["football/nfl", "football/college-football", "basketball/nba", "basketball/wnba", "basketball/mens-college-basketball", "baseball/mlb", "hockey/nhl", "soccer/usa.1"]
    client: httpx.AsyncClient = request.app.state.client

    async def one(league: str):
        try:
            resp = await client.get(f"https://site.web.api.espn.com/apis/site/v2/sports/{league}/teams?limit=1000", headers=HEADERS, timeout=15)
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            log.warning("team search %s failed: %s", league, exc)
            return []
        hits = []
        for sport in data.get("sports", []):
            for lg in sport.get("leagues", []):
                for entry in lg.get("teams", []):
                    team = entry.get("team", {})
                    hay = f"{team.get('displayName', '')} {team.get('location', '')} {team.get('nickname', '')} {team.get('abbreviation', '')}".lower()
                    if q in hay:
                        sport_name, league_name = league.split("/", 1)
                        hits.append({"sport": sport_name, "league": league_name, "team": str(team.get("id")), "abbr": team.get("abbreviation"), "name": team.get("displayName"), "logo": (team.get("logos") or [{}])[0].get("href")})
        return hits

    results = await asyncio.gather(*(one(lg) for lg in leagues))
    teams = [t for group in results for t in group][:30]
    return {"teams": teams}
