"""The engine: the fast path.

It takes message arrays off one queue, updates each symbol's in-memory state
one trade at a time, runs the rules and hands signals to the alert bus.

Rules that keep it fast: nothing slow in here. No network calls, no disk
writes, no LLM calls, no pandas. Everything slow happens on background
queues that the alert bus feeds.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Callable

from .clock import NS, MarketCalendar, Session, parse_ts_ns
from .config import Settings
from .health import Health
from .latency import LatencyMonitor
from .models import CALL, RAW, SEED, Signal, SymbolState
from .rules import Rules

log = logging.getLogger(__name__)
WINDOW = 60 * NS


class Engine:
    def __init__(self, settings: Settings, calendar: MarketCalendar, health: Health,
                 latency: LatencyMonitor, on_signal: Callable[[Signal], None],
                 session_ns: Callable[[int], int] = lambda ns: ns):
        self.settings = settings
        self.calendar = calendar
        self.health = health
        self.latency = latency
        self.on_signal = on_signal
        self.session_ns = session_ns           # trade time -> market time (identity unless replaying)
        self.rules = Rules(settings.rules)
        self.ignore = frozenset(settings.rules.ignore_price_conditions)
        self.late_ns = int(settings.health.degraded_ms * 1e6)
        self.states: dict[str, SymbolState] = {}
        self.session: Session = calendar.session_for(session_ns(time.time_ns()))
        self.on_control: Callable[[dict], None] = lambda m: None
        self.processed_trades = 0
        self.engine_ns_max = 0
        self._out: list = []

    # ------------------------------------------------------------ main loop
    async def run(self, queue: asyncio.Queue) -> None:
        get = queue.get
        while True:
            item = await get()
            self.process(item)

    def process(self, item: tuple) -> None:
        kind = item[0]
        if kind == RAW:
            self._raw(item[1], item[2])
        elif kind == SEED:
            self.apply_seed(item[1], item[2])
        elif kind == CALL:
            item[1]()

    def _raw(self, text: str | bytes, arrival: int) -> None:
        deq = time.time_ns()
        wait = deq - arrival
        health = self.health
        health.last_msg_ns = arrival
        health.messages += 1
        health.note_queue_wait(wait, deq)
        try:
            msgs = json.loads(text)
        except ValueError:
            log.warning("bad message from stream: %r", text[:200])
            return
        if isinstance(msgs, dict):
            msgs = [msgs]
        for m in msgs:
            t = m.get("T")
            if t == "t":
                self._trade(m, arrival, deq, wait)
            elif t == "s":
                self._status(m, arrival, deq)
            else:
                self.on_control(m)

    # ------------------------------------------------------------ session
    def _session(self, ts: int) -> Session:
        s = self.session
        if not (s.day_start <= ts < s.day_end):
            s = self.session = self.calendar.session_for(ts)
        return s

    def _roll_day(self, st: SymbolState, sess: Session, ts: int) -> SymbolState:
        """First trade of a new day for this symbol: keep yesterday's last
        price as the prior close, reset everything else."""
        prev = st.last_price or st.prev_close
        fresh = SymbolState(st.symbol, source=st.source, baseline=st.baseline)
        fresh.prev_close = prev
        fresh.session_day = sess.day_start
        fresh.watched_before_open = sess.trading and ts < sess.open
        self.states[st.symbol] = fresh
        return fresh

    def state(self, symbol: str, ts: int | None = None) -> SymbolState:
        st = self.states.get(symbol)
        if st is None:
            ts = ts if ts is not None else self.session_ns(time.time_ns())
            sess = self._session(ts)
            st = SymbolState(symbol, session_day=sess.day_start,
                             watched_before_open=sess.trading and ts < sess.open)
            self.states[symbol] = st
        return st

    # ------------------------------------------------------------ trades
    def _trade(self, m: dict, arrival: int, deq: int, wait: int) -> None:
        t0 = time.perf_counter_ns()
        trade_ns = parse_ts_ns(m["t"])
        ts = self.session_ns(trade_ns)
        sess = self._session(ts)
        sym = m["S"]
        st = self.states.get(sym)
        if st is None:
            st = self.state(sym, ts)
        if st.session_day != sess.day_start:
            st = self._roll_day(st, sess, ts)
        price = m["p"]
        size = m.get("s", 0)
        phase = sess.phase(ts)

        # rolling 60-second volume, kept as a running total
        roll = st.roll
        roll.append((ts, size))
        st.roll_sum += size
        cutoff = ts - WINDOW
        while roll and roll[0][0] <= cutoff:
            st.roll_sum -= roll.popleft()[1]
        if phase == "regular":
            st.day_volume += size
        st.trades += 1

        conds = m.get("c")
        price_ok = not conds or self.ignore.isdisjoint(conds)

        out = self._out
        self.rules.on_trade(st, price, price_ok, sess, phase, ts, out)

        # update price state after the rules, so they compare with the old values
        if price_ok:
            st.last_price = price
            st.last_ns = ts
            if phase == "regular":
                if not st.open_price:
                    st.open_price = price
                if price > st.high:
                    st.high = price
                    st.high_ns = ts
                st.vwap_num += price * size
                st.vwap_den += size

        if out:
            self._fire(st, out, price, trade_ns, ts, arrival, deq)

        eng = time.perf_counter_ns() - t0
        e2a = arrival - trade_ns
        lat = self.latency
        lat.add("exchange_to_arrival", e2a)
        lat.add("queue_wait", wait)
        lat.add("engine", eng)
        lat.add("trade_to_signal", e2a + wait + eng)
        if e2a < -50_000_000:
            self.health.note_clock_skew(e2a / 1e6)
        if eng > self.engine_ns_max:
            self.engine_ns_max = eng
        self.processed_trades += 1
        self.health.trades += 1

    def _status(self, m: dict, arrival: int, deq: int) -> None:
        sym = m.get("S", "")
        trade_ns = parse_ts_ns(m["t"]) if m.get("t") else arrival
        ts = self.session_ns(trade_ns)
        st = self.state(sym, ts)
        out = self._out
        Rules.on_status(st, m.get("sc", ""), m.get("sm", "") or m.get("rm", ""), out)
        if out:
            self._fire(st, out, st.last_price, trade_ns, ts, arrival, deq)

    def _fire(self, st: SymbolState, out: list, price: float, trade_ns: int, ts: int,
              arrival: int, deq: int) -> None:
        now = time.time_ns()
        gap = self.health.in_gap(now)
        for kind, detail in out:
            sig = Signal(st.symbol, kind, price, detail, trade_ns, arrival, deq, now, ts,
                         late=(now - trade_ns) > self.late_ns, data_gap=gap)
            try:
                self.on_signal(sig)
            except Exception:  # noqa: BLE001 - a broken listener must never stop the engine
                log.exception("alert bus failed on %s", sig)
        out.clear()

    # ------------------------------------------------------------ seeds
    def apply_seed(self, symbol: str, seed: dict, now: int | None = None) -> None:
        """Load the numbers a symbol needs before its first trade: prior close,
        usual volume pace, and (when it joins mid-session) today's open, high
        and VWAP so far. Resets anything stale from an earlier subscription."""
        now = self.session_ns(time.time_ns()) if now is None else now
        sess = self._session(now)
        old = self.states.get(symbol)
        st = SymbolState(symbol, session_day=sess.day_start)
        if old is not None and old.session_day == sess.day_start and not seed.get("reset", True):
            st = old
        st.watched_before_open = sess.trading and now < sess.open
        st.prev_close = seed.get("prev_close") or (old.prev_close if old else 0.0)
        if seed.get("baseline"):
            st.baseline = {int(k): float(v) for k, v in seed["baseline"].items()}
        elif old is not None:
            st.baseline = old.baseline
        if seed.get("open"):
            st.open_price = seed["open"]
            st.saw_regular = True
            st.gap_done = True
        if seed.get("high"):
            st.high = seed["high"]
        if seed.get("vwap") and seed.get("volume"):
            st.vwap_num = seed["vwap"] * seed["volume"]
            st.vwap_den = float(seed["volume"])
            st.day_volume = int(seed["volume"])
        if seed.get("last"):
            st.last_price = seed["last"]
        st.source = seed.get("source", st.source or (old.source if old else ""))
        st.seeded = bool(st.watched_before_open or seed.get("open"))
        self.states[symbol] = st

    def forget(self, symbol: str) -> None:
        self.states.pop(symbol, None)

    def snapshot(self, symbols) -> list[dict]:
        rows = []
        for sym in symbols:
            st = self.states.get(sym)
            rows.append(st.snapshot() if st else {"symbol": sym})
        return rows
