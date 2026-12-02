"""The latency monitor.

Every trade is timed at each hop. Recording a value is O(1) (a log-scale
histogram bucket), so measuring costs the fast path almost nothing.
"""
from __future__ import annotations

import math

# Hop name -> target in milliseconds for 95% of trades (from the build plan).
HOPS = {
    "exchange_to_arrival": 300.0,
    "queue_wait": 50.0,
    "engine": 5.0,
    "dashboard_push": 100.0,
    "trade_to_signal": 500.0,
    "trade_to_dashboard": 1000.0,
}
LABELS = {
    "exchange_to_arrival": "Exchange to Mac mini",
    "queue_wait": "Waiting in the queue",
    "engine": "Update state and run rules",
    "dashboard_push": "Push to dashboard",
    "trade_to_signal": "Trade to signal",
    "trade_to_dashboard": "Trade to dashboard",
}

_RATIO = 1.05
_LOG_RATIO = math.log(_RATIO)
_MIN_US = 1.0
_NBUCKETS = int(math.log(1e8 / _MIN_US) / _LOG_RATIO) + 2   # 1 µs .. 100 s


class Histogram:
    __slots__ = ("counts", "n", "total_us", "max_us", "negatives")

    def __init__(self) -> None:
        self.counts = [0] * _NBUCKETS
        self.n = 0
        self.total_us = 0.0
        self.max_us = 0.0
        self.negatives = 0

    def add_ns(self, ns: int) -> None:
        if ns < 0:
            self.negatives += 1
            ns = 0
        us = ns / 1000.0
        if us <= _MIN_US:
            i = 0
        else:
            i = int(math.log(us / _MIN_US) / _LOG_RATIO) + 1
            if i >= _NBUCKETS:
                i = _NBUCKETS - 1
        self.counts[i] += 1
        self.n += 1
        self.total_us += us
        if us > self.max_us:
            self.max_us = us

    def merge(self, other: "Histogram") -> None:
        for i, c in enumerate(other.counts):
            self.counts[i] += c
        self.n += other.n
        self.total_us += other.total_us
        self.max_us = max(self.max_us, other.max_us)
        self.negatives += other.negatives

    def percentile_ms(self, p: float) -> float | None:
        if not self.n:
            return None
        rank = math.ceil(self.n * p / 100.0)
        seen = 0
        for i, c in enumerate(self.counts):
            seen += c
            if seen >= rank:
                upper_us = _MIN_US * (_RATIO ** i)   # upper edge of bucket i
                return min(upper_us, self.max_us) / 1000.0
        return self.max_us / 1000.0

    def summary(self) -> dict:
        return {
            "count": self.n,
            "p50_ms": self.percentile_ms(50),
            "p95_ms": self.percentile_ms(95),
            "p99_ms": self.percentile_ms(99),
            "max_ms": self.max_us / 1000.0 if self.n else None,
            "mean_ms": (self.total_us / self.n / 1000.0) if self.n else None,
            "negatives": self.negatives,
        }


class LatencyMonitor:
    """Keeps, per hop: everything since start, the current minute and the
    previous minute. ``roll_minute`` is called once a minute by the app."""

    def __init__(self) -> None:
        self.total = {h: Histogram() for h in HOPS}
        self.minute = {h: Histogram() for h in HOPS}
        self.last_minute = {h: Histogram() for h in HOPS}

    def add(self, hop: str, ns: int) -> None:
        self.total[hop].add_ns(ns)
        self.minute[hop].add_ns(ns)

    def roll_minute(self) -> dict[str, Histogram]:
        finished = self.minute
        self.last_minute = finished
        self.minute = {h: Histogram() for h in HOPS}
        return finished

    def report(self) -> list[dict]:
        rows = []
        for hop, target in HOPS.items():
            t = self.total[hop].summary()
            recent = self.last_minute[hop].summary()
            p95 = t["p95_ms"]
            rows.append({
                "hop": hop,
                "label": LABELS[hop],
                "target_ms": target,
                "total": t,
                "last_minute": recent,
                "ok": None if p95 is None else p95 <= target,
            })
        return rows

    @property
    def clock_skew(self) -> int:
        return self.total["exchange_to_arrival"].negatives
