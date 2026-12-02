"""Phase 4: discovery and the shortlist.

The slow lane. Every few seconds it polls Alpaca's movers and most-actives
(and the TradingView screener, if installed), ranks the candidates and keeps
the best 30 subscribed on the fast stream. A minimum hold time stops symbols
flickering in and out.

When a symbol joins, its seed (prior close, usual volume by time of day, and
today's open/high/VWAP so far) is fetched in the background and handed to
the engine before its numbers are trusted.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import re
import time
from dataclasses import dataclass, field

from .clock import ET, NS, MarketCalendar, et_datetime
from .config import Settings
from .models import SEED

log = logging.getLogger(__name__)
SYMBOL_RE = re.compile(r"^[A-Z]{1,5}$")
SOURCE_WEIGHTS = {"movers": 1.0, "actives": 0.8, "tradingview": 0.8, "watch": 100.0}


@dataclass
class Candidate:
    symbol: str
    points: dict = field(default_factory=dict)   # source -> points from its latest poll
    price: float | None = None
    change_pct: float | None = None
    seen_ns: int = 0

    @property
    def score(self) -> float:
        return sum(self.points.values())

    @property
    def sources(self) -> str:
        return "+".join(sorted(k for k, v in self.points.items() if v > 0))


@dataclass
class Member:
    symbol: str
    since_ns: int
    source: str = ""


# ---------------------------------------------------------------- parsing helpers

def rank_points(symbols: list[str], weight: float) -> dict[str, float]:
    n = len(symbols)
    return {s: weight * (n - i) / n for i, s in enumerate(symbols)} if n else {}


def parse_movers(data: dict) -> list[tuple[str, float | None, float | None]]:
    """Alpaca /v1beta1/screener/stocks/movers -> [(symbol, price, change%)], biggest moves first."""
    rows = []
    for r in (data.get("gainers") or []) + (data.get("losers") or []):
        rows.append((r.get("symbol", ""), r.get("price"), r.get("percent_change")))
    rows.sort(key=lambda r: -abs(r[2] or 0))
    return rows


def parse_actives(data: dict) -> list[str]:
    return [r.get("symbol", "") for r in data.get("most_actives") or []]


def seed_from_snapshot(snap: dict, today: dt.date) -> dict:
    """Turn an Alpaca snapshot into an engine seed for ``today`` (ET)."""
    seed: dict = {}
    daily = snap.get("dailyBar") or {}
    prev = snap.get("prevDailyBar") or {}
    daily_date = _bar_date(daily)
    if daily and daily_date == today:
        if prev.get("c"):
            seed["prev_close"] = prev["c"]
        seed.update(open=daily.get("o"), high=daily.get("h"), vwap=daily.get("vw"), volume=daily.get("v"))
    elif daily.get("c"):
        seed["prev_close"] = daily["c"]          # before the open, the latest daily bar IS yesterday
    trade = snap.get("latestTrade") or {}
    if trade.get("p"):
        seed["last"] = trade["p"]
    return {k: v for k, v in seed.items() if v}


def _bar_date(bar: dict) -> dt.date | None:
    t = bar.get("t")
    if not t:
        return None
    when = dt.datetime.fromisoformat(t.replace("Z", "+00:00"))
    return when.astimezone(ET).date()


def baseline_from_bars(bars: list[dict], days: int) -> tuple[dict[int, float], int]:
    """Usual shares per minute in each 15-minute slot of the ET day, averaged
    over the last ``days`` sessions that appear in ``bars``."""
    by_date: dict[dt.date, list[tuple[int, float]]] = {}
    for b in bars:
        when = dt.datetime.fromisoformat(b["t"].replace("Z", "+00:00")).astimezone(ET)
        bucket = (when.hour * 60 + when.minute) // 15
        by_date.setdefault(when.date(), []).append((bucket, b.get("v", 0)))
    dates = sorted(by_date)[-days:]
    totals: dict[int, float] = {}
    for d in dates:
        for bucket, v in by_date[d]:
            totals[bucket] = totals.get(bucket, 0.0) + v
    n = len(dates)
    return ({b: v / (n * 15) for b, v in totals.items()} if n else {}), n


# ---------------------------------------------------------------- the manager

class Discovery:
    def __init__(self, settings: Settings, calendar: MarketCalendar, queue: asyncio.Queue,
                 set_desired, rest=None, store=None, bus=None, recorder=None,
                 session_ns=lambda ns: ns):
        self.settings = settings
        self.cfg = settings.discovery
        self.calendar = calendar
        self.queue = queue
        self.set_desired = set_desired
        self.rest = rest
        self.store = store
        self.bus = bus
        self.recorder = recorder
        self.session_ns = session_ns
        self.max = settings.max_symbols
        self.hold_ns = int(self.cfg.hold_minutes * 60 * NS)
        self.cands: dict[str, Candidate] = {}
        self.members: dict[str, Member] = {}
        self.order: list[str] = []
        self.tv_ok = self.cfg.tradingview
        self.polls = 0
        self.errors = 0
        self._seeding: set[str] = set()
        for sym in self.cfg.always_watch:
            self.cands[sym] = Candidate(sym, {"watch": SOURCE_WEIGHTS["watch"]})

    # ------------------------------------------------------------ candidates
    def eligible(self, c: Candidate) -> bool:
        if c.points.get("watch"):
            return True
        if not SYMBOL_RE.match(c.symbol):
            return False
        if c.price is not None and not (self.cfg.min_price <= c.price <= self.cfg.max_price):
            return False
        return c.score > 0

    def update_source(self, source: str, rows: list[tuple[str, float | None, float | None]], now: int) -> None:
        """Replace one source's points with its latest list (best first)."""
        rows = [r for r in rows if r[0]]
        points = rank_points([r[0] for r in rows], SOURCE_WEIGHTS[source])
        for c in self.cands.values():
            if source in c.points:
                c.points[source] = 0.0
        for sym, price, chg in rows:
            c = self.cands.setdefault(sym, Candidate(sym))
            c.points[source] = points[sym]
            c.price = price if price is not None else c.price
            c.change_pct = chg if chg is not None else c.change_pct
            c.seen_ns = now
        # forget candidates nobody mentions any more and we are not streaming
        for sym in [s for s, c in self.cands.items() if c.score <= 0 and s not in self.members]:
            del self.cands[sym]

    def recently_alerted(self, sym: str, now_session: int) -> bool:
        if not self.bus:
            return False
        return any(k[0] == sym and 0 <= now_session - t < self.hold_ns for k, t in self.bus.last.items())

    def rebalance(self, now: int | None = None) -> tuple[list[str], list[str]]:
        """Pick the symbols to stream. Returns (added, removed)."""
        now = now or time.time_ns()
        score = lambda s: self.cands[s].score if s in self.cands else 0.0  # noqa: E731
        ranked = sorted((c for c in self.cands.values() if self.eligible(c)), key=lambda c: -c.score)
        pinned = [c.symbol for c in ranked if c.points.get("watch")]
        # symbols that just fired an alert are never dropped
        protected = set(pinned) | {s for s in self.members if self.recently_alerted(s, self.session_ns(now))}
        # inside the hold time a member only gives way to a much stronger candidate
        held = [s for s, m in self.members.items()
                if s not in protected and now - m.since_ns < self.hold_ns]
        held.sort(key=lambda s: -score(s))
        chosen = list(dict.fromkeys(pinned + sorted(protected - set(pinned), key=lambda s: -score(s)) + held))
        chosen = chosen[: self.max]
        for c in ranked:
            if c.symbol in chosen:
                continue
            if len(chosen) < self.max:
                chosen.append(c.symbol)
                continue
            weakest = min((s for s in chosen if s not in protected), key=score, default=None)
            if weakest is None or c.score <= 1.5 * score(weakest):
                break                     # ranked is sorted, so nobody further down wins either
            chosen[chosen.index(weakest)] = c.symbol
        old = set(self.members)
        added = [s for s in chosen if s not in old]
        removed = [s for s in old if s not in chosen]
        for s in removed:
            del self.members[s]
        for s in added:
            c = self.cands.get(s)
            self.members[s] = Member(s, now, c.sources if c else "")
        for s in chosen:
            if s in self.cands:
                self.members[s].source = self.cands[s].sources
        self.order = chosen
        if added or removed:
            log.info("shortlist: +%s -%s", ",".join(added) or "none", ",".join(removed) or "none")
            self.set_desired(chosen)
            if added:
                self.seed_later(added)
        return added, removed

    # ------------------------------------------------------------ seeds
    def seed_later(self, symbols: list[str]) -> None:
        todo = [s for s in symbols if s not in self._seeding]
        if not todo or not self.rest:
            return
        self._seeding.update(todo)
        asyncio.get_running_loop().create_task(self._seed(todo))

    async def _seed(self, symbols: list[str]) -> None:
        try:
            seeds = await asyncio.to_thread(self.fetch_seeds, symbols)
            for sym, seed in seeds.items():
                seed["source"] = self.members[sym].source if sym in self.members else ""
                self.queue.put_nowait((SEED, sym, seed))
                if self.recorder:
                    self.recorder.add_seed(sym, seed)
        except Exception as exc:  # noqa: BLE001
            log.warning("could not fetch seeds for %s: %s", ",".join(symbols), exc)
        finally:
            self._seeding.difference_update(symbols)

    def fetch_seeds(self, symbols: list[str]) -> dict[str, dict]:
        """Runs in a background thread."""
        feed = "iex" if self.settings.stream.feed == "test" else self.settings.stream.feed
        today = et_datetime(time.time_ns()).date()
        snaps = self.rest.data_get("/v2/stocks/snapshots", {"symbols": ",".join(symbols), "feed": feed}) or {}
        seeds = {s: seed_from_snapshot(snaps.get(s) or {}, today) for s in symbols}
        need = []
        for s in symbols:
            cached = self.store.load_baseline(s, feed, today.isoformat()) if self.store else None
            if cached:
                seeds[s]["baseline"] = cached
            else:
                need.append(s)
        if need:
            start = (today - dt.timedelta(days=self.cfg.baseline_days * 2 + 3)).isoformat()
            bars = self.rest.data_get_all("/v2/stocks/bars", {
                "symbols": ",".join(need), "timeframe": "5Min", "start": start,
                "end": today.isoformat(), "feed": feed, "limit": 10000, "adjustment": "raw"}, "bars")
            for s in need:
                per_min, days = baseline_from_bars(bars.get(s, []), self.cfg.baseline_days)
                if per_min:
                    seeds[s]["baseline"] = per_min
                    if self.store:
                        self.store.save_baseline(s, feed, per_min, days, today.isoformat())
        return seeds

    # ------------------------------------------------------------ polling
    def poll_alpaca(self) -> tuple[list, list]:
        movers = self.rest.data_get("/v1beta1/screener/stocks/movers", {"top": self.cfg.movers_top}) or {}
        actives = self.rest.data_get("/v1beta1/screener/stocks/most-actives",
                                     {"by": "volume", "top": self.cfg.actives_top}) or {}
        return parse_movers(movers), [(s, None, None) for s in parse_actives(actives)]

    def poll_tradingview(self, premarket: bool) -> list:
        from tradingview_screener import Query, col  # optional dependency
        sort = "premarket_change" if premarket else "change"
        _, df = (Query()
                 .select("name", "close", "volume", "change", "premarket_change")
                 .where(col("type") == "stock", col("close").between(self.cfg.min_price, self.cfg.max_price))
                 .order_by(sort, ascending=False)
                 .limit(50)
                 .get_scanner_data())
        rows = []
        for _, r in df.iterrows():
            sym = str(r.get("name") or str(r.get("ticker", "")).split(":")[-1])
            rows.append((sym, float(r["close"]) if r.get("close") is not None else None, r.get(sort)))
        return rows

    def phase(self) -> str:
        ns = self.session_ns(time.time_ns())
        return self.calendar.session_for(ns).phase(ns)

    async def run(self) -> None:
        if self.settings.stream.feed == "test":
            self.order = ["FAKEPACA"]
            self.members["FAKEPACA"] = Member("FAKEPACA", time.time_ns(), "test")
            self.set_desired(self.order)
            return
        self.rebalance()                  # always-watch symbols right away
        tasks = [asyncio.create_task(self._alpaca_loop())]
        if self.tv_ok:
            tasks.append(asyncio.create_task(self._tv_loop()))
        await asyncio.gather(*tasks)

    async def _alpaca_loop(self) -> None:
        while True:
            phase = self.phase()
            # movers and most-actives still show yesterday's lists before the open
            if self.rest and phase == "regular":
                try:
                    movers, actives = await asyncio.to_thread(self.poll_alpaca)
                    now = time.time_ns()
                    self.update_source("movers", movers, now)
                    self.update_source("actives", actives, now)
                    self.polls += 1
                except Exception as exc:  # noqa: BLE001
                    self.errors += 1
                    log.warning("movers poll failed: %s", exc)
            self.rebalance()
            await asyncio.sleep(self.cfg.poll_seconds)

    async def _tv_loop(self) -> None:
        failures = 0
        while self.tv_ok:
            phase = self.phase()
            if phase in ("pre", "regular"):
                try:
                    rows = await asyncio.to_thread(self.poll_tradingview, phase == "pre")
                    self.update_source("tradingview", rows, time.time_ns())
                    self.rebalance()
                    failures = 0
                except ImportError:
                    log.info("tradingview-screener is not installed; pre-market discovery uses always_watch only")
                    self.tv_ok = False
                    return
                except Exception as exc:  # noqa: BLE001
                    failures += 1
                    log.warning("TradingView screener failed (%s)", exc)
                    if failures >= 10:
                        log.warning("TradingView screener disabled after 10 failures in a row")
                        self.tv_ok = False
                        return
            await asyncio.sleep(self.cfg.tradingview_poll_seconds)

    def to_rows(self) -> list[dict]:
        now = time.time_ns()
        return [{"symbol": s, "source": self.members[s].source if s in self.members else "",
                 "held_s": round((now - self.members[s].since_ns) / NS) if s in self.members else 0}
                for s in self.order]
