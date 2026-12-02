"""Shared test helpers: build trades and run the engine without a network."""
from __future__ import annotations

import datetime as dt
import json
import socket

from sentinel_scanner.clock import ET, NS, MarketCalendar, format_ts_ns
from sentinel_scanner.config import Settings
from sentinel_scanner.engine import Engine
from sentinel_scanner.health import Health
from sentinel_scanner.latency import LatencyMonitor
from sentinel_scanner.models import RAW

DAY = dt.date(2026, 11, 30)        # a Monday


def at(hhmmss: str, day: dt.date = DAY) -> int:
    h, m, s = (int(x) for x in hhmmss.split(":"))
    return int(dt.datetime(day.year, day.month, day.day, h, m, s, tzinfo=ET).timestamp()) * NS


def trade(sym: str, price: float, size: int, ts: int, cond=None) -> dict:
    m = {"T": "t", "S": sym, "i": 1, "x": "V", "p": price, "s": size, "t": format_ts_ns(ts), "z": "C"}
    if cond:
        m["c"] = cond
    return m


class Bench:
    """An engine whose clock is pinned to market time we choose."""

    def __init__(self, settings: Settings | None = None, now: int | None = None):
        self.settings = settings or Settings()
        self.settings.health.degraded_ms = 1e15     # test trades are "old"; do not flag queue wait
        self.now = now or at("09:00:00")
        self.cal = MarketCalendar("builtin")
        self.health = Health(self.settings.health, self.cal)
        self.health.connection = "replay"
        self.latency = LatencyMonitor()
        self.signals = []
        self.engine = Engine(self.settings, self.cal, self.health, self.latency, self.signals.append)

    def seed(self, sym: str, **seed) -> None:
        self.engine.apply_seed(sym, seed, now=self.now)

    def send(self, *msgs, arrival: int | None = None) -> list:
        before = len(self.signals)
        text = json.dumps(list(msgs))
        ts = max((m_ts(m) for m in msgs), default=self.now)
        self.engine.process((RAW, text, arrival or ts + 20_000_000))
        return [s.kind for s in self.signals[before:]]


def m_ts(m: dict) -> int:
    from sentinel_scanner.clock import parse_ts_ns
    return parse_ts_ns(m["t"]) if "t" in m else 0


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
