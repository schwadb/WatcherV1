"""Markets page: stocks, ETFs, indexes, commodity futures and crypto, from Yahoo Finance (free, no key).

A snapshot is taken at set times (by default before the US market opens, at noon and after the
close), so the page shows a steady picture with the time it was taken instead of ticking numbers.
Each snapshot asks Yahoo for one batch quote (price, day range, volume, market cap, P/E, dividend,
earnings date, analyst rating, pre/after-hours price) plus a year of daily closes per symbol (for
the 3-month chart and the 1W/1M/3M/YTD/1Y changes) and, if wanted, the latest headline.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx

from ..cache import describe
from ..config import Settings

NY = ZoneInfo("America/New_York")
MAX_SYMBOLS = 50
QUOTE_API = "https://query2.finance.yahoo.com/v7/finance/quote"
CHART_API = "https://query2.finance.yahoo.com/v8/finance/chart/"
SEARCH_API = "https://query2.finance.yahoo.com/v1/finance/search"
CRUMB_API = "https://query2.finance.yahoo.com/v1/test/getcrumb"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
JSON_HEADERS = {"User-Agent": UA, "Accept": "application/json"}
SYMBOL_RE = re.compile(r"^[A-Z0-9^][A-Z0-9.\-=^]{0,19}$")
TYPE_LABELS = {"EQUITY": "Stock", "ETF": "ETF", "INDEX": "Index", "FUTURE": "Commodity", "CRYPTOCURRENCY": "Crypto",
               "MUTUALFUND": "Fund", "CURRENCY": "Currency", "OPTION": "Option"}
# What one unit of a futures price is, by contract root (shown after the price).
FUTURE_UNITS = {"ZC": "/bu", "ZS": "/bu", "ZW": "/bu", "KE": "/bu", "ZO": "/bu", "ZM": "/ton", "ZL": "/lb", "LE": "/lb", "GF": "/lb",
                "HE": "/lb", "DC": "/cwt", "CL": "/bbl", "BZ": "/bbl", "HO": "/gal", "RB": "/gal", "NG": "/MMBtu", "GC": "/oz",
                "SI": "/oz", "PL": "/oz", "PA": "/oz", "HG": "/lb", "KC": "/lb", "CC": "/t", "SB": "/lb", "CT": "/lb", "OJ": "/lb"}
# Starter groups for the settings page ("tap to add").
PRESETS = [
    {"group": "Indexes", "items": [["^GSPC", "S&P 500"], ["^DJI", "Dow Jones"], ["^IXIC", "Nasdaq"], ["^RUT", "Russell 2000"], ["^VIX", "Volatility (VIX)"]]},
    {"group": "Farm", "items": [["ZC=F", "Corn"], ["ZS=F", "Soybeans"], ["ZW=F", "Wheat"], ["KE=F", "KC wheat"], ["LE=F", "Live cattle"], ["GF=F", "Feeder cattle"], ["HE=F", "Lean hogs"], ["ZM=F", "Soybean meal"]]},
    {"group": "Energy & metals", "items": [["CL=F", "Crude oil"], ["NG=F", "Natural gas"], ["HO=F", "Diesel (heating oil)"], ["RB=F", "Gasoline"], ["GC=F", "Gold"], ["SI=F", "Silver"], ["HG=F", "Copper"]]},
    {"group": "Crypto", "items": [["BTC-USD", "Bitcoin"], ["ETH-USD", "Ethereum"], ["SOL-USD", "Solana"], ["XRP-USD", "XRP"], ["DOGE-USD", "Dogecoin"]]},
    {"group": "Rates & dollar", "items": [["^TNX", "10-year Treasury yield"], ["DX-Y.NYB", "US dollar index"]]},
    {"group": "Big stocks", "items": [["AAPL", "Apple"], ["MSFT", "Microsoft"], ["NVDA", "Nvidia"], ["AMZN", "Amazon"], ["GOOGL", "Alphabet"], ["META", "Meta"], ["TSLA", "Tesla"], ["BRK-B", "Berkshire Hathaway"]]},
]


# ---- schedule ------------------------------------------------------------------------------
def symbols(settings: Settings) -> list[dict[str, str]]:
    out, seen = [], set()
    for row in (settings.cfg.get("markets") or {}).get("symbols") or []:
        sym = str(row.get("symbol") if isinstance(row, dict) else row).strip().upper()
        if sym and sym not in seen and SYMBOL_RE.match(sym):
            seen.add(sym)
            out.append({"symbol": sym, "name": str(row.get("name") or "").strip() if isinstance(row, dict) else ""})
    return out[:MAX_SYMBOLS]


def auto_times(tz: str, day: date | None = None) -> list[str]:
    """Before the open (9:00 New York), noon here, after the close (4:30 New York), in local time."""
    day = day or datetime.now(ZoneInfo(tz)).date()
    local = ZoneInfo(tz)
    pre = datetime.combine(day, dtime(9, 0), NY).astimezone(local).strftime("%H:%M")
    post = datetime.combine(day, dtime(16, 30), NY).astimezone(local).strftime("%H:%M")
    return sorted({pre, "12:00", post})


def times(settings: Settings) -> list[str]:
    chosen = [str(t) for t in ((settings.cfg.get("markets") or {}).get("times") or []) if re.match(r"^\d{2}:\d{2}$", str(t))]
    return sorted(set(chosen)) or auto_times(settings.timezone)


def _slots(settings: Settings, now: datetime) -> list[datetime]:
    tz = ZoneInfo(settings.timezone)
    out = []
    for d in (now.date() - timedelta(days=1), now.date(), now.date() + timedelta(days=1)):
        for t in times(settings):
            h, m = (int(x) for x in t.split(":"))
            out.append(datetime.combine(d, dtime(h, m), tz))
    return sorted(out)


def next_slot(settings: Settings, now: datetime | None = None) -> datetime:
    now = now or datetime.now(ZoneInfo(settings.timezone))
    return next(s for s in _slots(settings, now) if s > now)


def last_slot(settings: Settings, now: datetime | None = None) -> datetime:
    now = now or datetime.now(ZoneInfo(settings.timezone))
    return [s for s in _slots(settings, now) if s <= now][-1]


def interval_seconds(settings: Settings) -> float:
    """Sleep until the next snapshot time (a few seconds after it, so the data has settled)."""
    return max(60.0, (next_slot(settings) - datetime.now(ZoneInfo(settings.timezone))).total_seconds() + 5)


FETCH_GRACE = 15 * 60  # how long after a snapshot time the old snapshot still counts as current


def max_age_seconds(settings: Settings, now: datetime | None = None) -> float:
    """How old a snapshot may be before it is out of date: it only has to be newer than the last snapshot time.

    (The wait until the next snapshot says nothing about this: at 11:00 the 08:00 snapshot is exactly
    what should be on the screen.)
    """
    now = now or datetime.now(ZoneInfo(settings.timezone))
    since = (now - last_slot(settings, now)).total_seconds()
    return float("inf") if since <= FETCH_GRACE else since


def phase(now: datetime | None = None) -> tuple[str, str]:
    """Where the US stock market is in its day: pre / open / post / weekend, with a label."""
    ny = (now or datetime.now(NY)).astimezone(NY)
    if ny.weekday() >= 5:
        return "weekend", "Weekend"
    if ny.time() < dtime(9, 30):
        return "pre", "Before the open"
    if ny.time() < dtime(16, 0):
        return "open", "During trading"
    return "post", "After the close"


# ---- Yahoo ----------------------------------------------------------------------------------
_session: dict[str, Any] = {"crumb": None, "at": 0.0}


async def _crumb(client: httpx.AsyncClient, fresh: bool = False) -> str | None:
    """Yahoo's batch quote needs a session token. Asked for as plain text: with a JSON Accept header Yahoo refuses."""
    if not fresh and _session["crumb"] and time.time() - _session["at"] < 6 * 3600:
        return _session["crumb"]
    try:
        await client.get("https://fc.yahoo.com", headers={"User-Agent": UA}, timeout=10, follow_redirects=True)
    except httpx.HTTPError:
        pass  # it answers 404 but sets the cookie; a network error just means we try without
    try:
        resp = await client.get(CRUMB_API, headers={"User-Agent": UA}, timeout=10)
        text = resp.text.strip()
    except httpx.HTTPError:
        return None
    if resp.status_code != 200 or not text or "{" in text or len(text) > 40:
        return None
    _session.update(crumb=text, at=time.time())
    return text


async def quote_batch(client: httpx.AsyncClient, syms: list[str]) -> dict[str, dict[str, Any]]:
    for attempt in (0, 1):
        crumb = await _crumb(client, fresh=attempt == 1)
        if not crumb:
            return {}
        resp = await client.get(QUOTE_API, params={"symbols": ",".join(syms), "crumb": crumb}, headers=JSON_HEADERS, timeout=20)
        if resp.status_code in (401, 403) and attempt == 0:
            continue
        resp.raise_for_status()
        rows = (resp.json().get("quoteResponse") or {}).get("result") or []
        return {str(r.get("symbol")).upper(): r for r in rows}
    return {}


async def chart(client: httpx.AsyncClient, sym: str) -> dict[str, Any]:
    resp = await client.get(CHART_API + quote(sym, safe=""), params={"range": "1y", "interval": "1d"}, headers=JSON_HEADERS, timeout=20)
    if resp.status_code == 404:
        raise LookupError(f"Yahoo doesn't know {sym}")
    resp.raise_for_status()
    result = ((resp.json().get("chart") or {}).get("result") or [None])[0]
    if not result:
        raise LookupError(f"no prices for {sym}")
    return result


async def headline(client: httpx.AsyncClient, sym: str) -> dict[str, Any] | None:
    resp = await client.get(SEARCH_API, params={"q": sym, "quotesCount": 0, "newsCount": 3}, headers=JSON_HEADERS, timeout=15)
    resp.raise_for_status()
    return parse_headline(resp.json(), sym)


def parse_headline(raw: dict[str, Any], sym: str) -> dict[str, Any] | None:
    news = raw.get("news") or []
    tagged = [n for n in news if sym in (n.get("relatedTickers") or [])]
    for n in tagged or news:
        if n.get("title"):
            ts = n.get("providerPublishTime")
            return {"title": str(n["title"]).strip(), "publisher": str(n.get("publisher") or ""), "link": n.get("link"),
                    "time": datetime.fromtimestamp(int(ts), timezone.utc).isoformat() if ts else None}
    return None


async def search(client: httpx.AsyncClient, q: str) -> list[dict[str, str]]:
    resp = await client.get(SEARCH_API, params={"q": q, "quotesCount": 10, "newsCount": 0}, headers=JSON_HEADERS, timeout=15)
    resp.raise_for_status()
    return parse_search(resp.json())


def parse_search(raw: dict[str, Any]) -> list[dict[str, str]]:
    out = []
    for r in raw.get("quotes") or []:
        sym = str(r.get("symbol") or "").upper()
        if not sym or not SYMBOL_RE.match(sym):
            continue
        qt = str(r.get("quoteType") or "")
        out.append({"symbol": sym, "name": nice_name(str(r.get("shortname") or r.get("longname") or sym))[0],
                    "type": TYPE_LABELS.get(qt, qt.title() or "Other"), "exchange": str(r.get("exchDisp") or "")})
    return out


# ---- building one symbol's card ----------------------------------------------------------------
def nice_name(name: str) -> tuple[str, str]:
    """'Corn Futures,Mar-2027' -> ('Corn', 'Mar 2027'); everything else unchanged."""
    m = re.match(r"^(.*?)\s*Futures?\s*,\s*([A-Za-z]{3})-(\d{4})$", name.strip())
    if m:
        return m.group(1).strip(), f"{m.group(2)} {m.group(3)}"
    m = re.match(r"^(.*?)\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+(\d{2})$", name.strip())
    if m:
        return m.group(1).strip(), f"{m.group(2)} 20{m.group(3)}"
    return name.strip(), ""


def _num(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f else f  # NaN


def _closes(ch: dict[str, Any]) -> list[tuple[int, float]]:
    ts = ch.get("timestamp") or []
    closes = (((ch.get("indicators") or {}).get("quote") or [{}])[0]).get("close") or []
    return [(int(t), float(c)) for t, c in zip(ts, closes) if c is not None]


def _close_before(series: list[tuple[int, float]], ts: float) -> float | None:
    best = None
    for t, c in series:
        if t <= ts:
            best = c
        else:
            break
    return best


def _pct(now: float | None, then: float | None) -> float | None:
    if now is None or not then:
        return None
    return round((now / then - 1) * 100, 2)


def build_item(sym: str, name: str, q: dict[str, Any] | None, ch: dict[str, Any] | None, news: dict[str, Any] | None, now: datetime | None = None) -> dict[str, Any]:
    q = q or {}
    meta = (ch or {}).get("meta") or {}
    series = _closes(ch or {})
    price = _num(q.get("regularMarketPrice")) or _num(meta.get("regularMarketPrice")) or (series[-1][1] if series else None)
    if price is None:
        raise LookupError(f"no price for {sym}")
    prev = _num(q.get("regularMarketPreviousClose"))
    if prev is None and len(series) >= 2:
        prev = series[-2][1]
    change = _num(q.get("regularMarketChange"))
    if change is None and prev:
        change = price - prev
    change_pct = _num(q.get("regularMarketChangePercent"))
    if change_pct is None and prev:
        change_pct = (price / prev - 1) * 100
    qtype = str(q.get("quoteType") or meta.get("instrumentType") or "")
    short, long_ = str(q.get("shortName") or meta.get("shortName") or ""), str(q.get("longName") or meta.get("longName") or "")
    # Yahoo cuts short names at 32 characters ("…S&P 500 ETF T"); the long name is better then, if it isn't huge.
    raw_name = long_ if long_ and (not short or (len(short) >= 30 and len(long_) <= 44)) else (short or long_ or sym)
    raw_name = re.sub(r"\s+USD$", "", raw_name) if qtype == "CRYPTOCURRENCY" else raw_name
    auto_name, contract = nice_name(raw_name)
    now_ts = (now or datetime.now(timezone.utc)).timestamp()
    last_ts = series[-1][0] if series else now_ts
    year_start = datetime(datetime.fromtimestamp(last_ts, NY).year, 1, 1, tzinfo=NY).timestamp()
    perf = {
        "1W": _pct(price, _close_before(series, last_ts - 7 * 86400)),
        "1M": _pct(price, _close_before(series, last_ts - 30 * 86400)),
        "3M": _pct(price, _close_before(series, last_ts - 91 * 86400)),
        "YTD": _pct(price, _close_before(series, year_start - 1)),
        "1Y": _pct(price, series[0][1] if series and last_ts - series[0][0] > 300 * 86400 else None),
    }
    spark_src = [c for t, c in series if t >= last_ts - 92 * 86400]
    step = max(1, len(spark_src) // 90)
    spark = [round(c, 6) for c in spark_src[::step]]
    if spark and spark[-1] != round(price, 6):
        spark.append(round(price, 6))
    ext = None
    state = str(q.get("marketState") or "")
    if state.startswith("PRE") and _num(q.get("preMarketPrice")):
        ext = {"label": "Pre-market", "price": _num(q.get("preMarketPrice")), "change_pct": _num(q.get("preMarketChangePercent"))}
    elif state in ("POST", "POSTPOST", "CLOSED", "PREPRE") and _num(q.get("postMarketPrice")):
        ext = {"label": "After hours", "price": _num(q.get("postMarketPrice")), "change_pct": _num(q.get("postMarketChangePercent"))}
    earnings = None
    for key in ("earningsTimestamp", "earningsTimestampStart"):
        ts = _num(q.get(key))
        if ts and ts > now_ts - 86400:
            earnings = datetime.fromtimestamp(ts, NY).date().isoformat()
            break
    rating = None
    m = re.match(r"^\s*([\d.]+)\s*-\s*(.+?)\s*$", str(q.get("averageAnalystRating") or ""))
    if m:
        rating = {"score": float(m.group(1)), "label": m.group(2)}
    currency = str(q.get("currency") or meta.get("currency") or "USD")
    root = re.sub(r"=F$", "", sym) if sym.endswith("=F") else ""
    vol, avg_vol = _num(q.get("regularMarketVolume") or meta.get("regularMarketVolume")), _num(q.get("averageDailyVolume3Month"))
    return {
        "symbol": sym, "name": name or auto_name, "given_name": name, "full_name": raw_name, "contract": contract,
        "type": qtype, "type_label": TYPE_LABELS.get(qtype, qtype.title() or "Other"),
        "exchange": str(q.get("fullExchangeName") or q.get("exchange") or ""),
        "currency": currency, "unit": FUTURE_UNITS.get(root, ""),
        "price": price, "change": change, "change_pct": None if change_pct is None else round(change_pct, 2), "prev_close": prev,
        "open": _num(q.get("regularMarketOpen")),
        "day_low": _num(q.get("regularMarketDayLow") or meta.get("regularMarketDayLow")),
        "day_high": _num(q.get("regularMarketDayHigh") or meta.get("regularMarketDayHigh")),
        "w52_low": _num(q.get("fiftyTwoWeekLow") or meta.get("fiftyTwoWeekLow")),
        "w52_high": _num(q.get("fiftyTwoWeekHigh") or meta.get("fiftyTwoWeekHigh")),
        "ma50": _num(q.get("fiftyDayAverage")), "ma200": _num(q.get("twoHundredDayAverage")),
        "volume": vol, "avg_volume": avg_vol,
        "market_cap": _num(q.get("marketCap")), "pe": _num(q.get("trailingPE")), "forward_pe": _num(q.get("forwardPE")),
        "eps": _num(q.get("epsTrailingTwelveMonths")), "dividend_yield": _num(q.get("dividendYield")),
        "earnings": earnings, "rating": rating, "ext": ext, "market_state": state,
        "perf": perf, "spark": spark, "headline": news,
        "as_of": datetime.fromtimestamp(int(_num(q.get("regularMarketTime")) or meta.get("regularMarketTime") or last_ts), timezone.utc).isoformat(),
    }


# ---- one snapshot -------------------------------------------------------------------------------
def _reusable(cache: Any, wanted: list[dict[str, str]], settings: Settings) -> bool:
    """After a restart or a settings save, keep the snapshot if it has the same list and is newer than the latest scheduled time."""
    data, at = getattr(cache, "data", None), getattr(cache, "fetched_at", None)
    if not data or not at:
        return False
    had = {i["symbol"]: i.get("given_name", "") for i in data.get("items", [])}
    had.update({e["symbol"]: e.get("name", "") for e in data.get("missing", [])})
    return had == {w["symbol"]: w["name"] for w in wanted} and at >= last_slot(settings).timestamp()


async def fetch(client: httpx.AsyncClient, settings: Settings, cache: Any = None, force: bool = False) -> dict[str, Any]:
    wanted = symbols(settings)
    if not wanted:
        raise RuntimeError("no symbols on the Markets page yet (Settings → Markets page)")
    if not force and _reusable(cache, wanted, settings):
        return cache.data
    syms = [w["symbol"] for w in wanted]
    try:
        quotes = await quote_batch(client, syms)
    except (httpx.HTTPError, ValueError):
        quotes = {}  # prices still come from the charts
    sem = asyncio.Semaphore(4)

    async def one(w: dict[str, str]) -> dict[str, Any]:
        async with sem:
            ch = await chart(client, w["symbol"])
            news = None
            if (settings.cfg.get("markets") or {}).get("headlines", True):
                try:
                    news = await headline(client, w["symbol"])
                except (httpx.HTTPError, ValueError):
                    news = None
            await asyncio.sleep(0.2)  # be gentle with Yahoo
            return build_item(w["symbol"], w["name"], quotes.get(w["symbol"]), ch, news)

    results = await asyncio.gather(*(one(w) for w in wanted), return_exceptions=True)
    return snapshot(settings, wanted, results, quotes_ok=bool(quotes))


def snapshot(settings: Settings, wanted: list[dict[str, str]], results: list[Any], quotes_ok: bool = True, now: datetime | None = None) -> dict[str, Any]:
    items, missing, errors = [], [], []
    for w, r in zip(wanted, results):
        if isinstance(r, BaseException):
            missing.append({"symbol": w["symbol"], "name": w["name"], "error": describe(r)})
            errors.append(f"{w['symbol']}: {describe(r)}")
        else:
            items.append(r)
    if not items:
        raise RuntimeError("; ".join(errors[:5]) or "no market data")
    now = now or datetime.now(ZoneInfo(settings.timezone))
    ph, label = phase(now)
    return {"taken_at": now.isoformat(), "phase": ph, "phase_label": label, "next_at": next_slot(settings, now).isoformat(),
            "times": times(settings), "items": items, "missing": missing, "errors": errors,
            "details": quotes_ok}  # False: Yahoo's batch quote was unavailable, so fundamentals are missing


# ---- offline (mock mode and checks) --------------------------------------------------------------
async def mock_fetch(settings: Settings, fixtures: Path, cache: Any = None, force: bool = False) -> dict[str, Any]:
    wanted = symbols(settings)
    if not wanted:
        raise RuntimeError("no symbols on the Markets page yet (Settings → Markets page)")
    quotes = {r["symbol"]: r for r in json.loads((fixtures / "quote.json").read_text())["quoteResponse"]["result"]}
    charts = json.loads((fixtures / "charts.json").read_text())
    news = json.loads((fixtures / "news_aapl.json").read_text())
    now = datetime.fromtimestamp(max(c["chart"]["result"][0]["timestamp"][-1] for c in charts.values()), timezone.utc)
    results = []
    for i, w in enumerate(wanted):
        sym = w["symbol"]
        if sym.startswith("BAD"):
            results.append(LookupError(f"Yahoo doesn't know {sym}"))
            continue
        ch = charts.get(sym)
        q = quotes.get(sym)
        if ch is None:  # any other symbol: SPY's year, scaled, so long lists can be tried offline
            base = json.loads(json.dumps(charts["SPY"]["chart"]["result"][0]))
            k = 0.2 + (sum(map(ord, sym)) % 37) / 9
            wiggle = ((sum(map(ord, sym)) % 11) - 5) / 400
            closes = base["indicators"]["quote"][0]["close"]
            base["indicators"]["quote"][0]["close"] = [None if c is None else round(c * k * (1 + wiggle * (j % 7 - 3)), 4) for j, c in enumerate(closes)]
            base["meta"] = {"symbol": sym, "currency": "USD", "instrumentType": "EQUITY", "shortName": f"{sym} Inc."}
            ch = base
            q = None
        else:
            ch = ch["chart"]["result"][0]
        results.append(build_item(sym, w["name"], q, ch, parse_headline(news, "AAPL") if sym == "AAPL" else None, now))
    return snapshot(settings, wanted, results, quotes_ok=True, now=datetime.now(ZoneInfo(settings.timezone)))
