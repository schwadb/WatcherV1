"""Small data types shared by the parts of the scanner."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

# Kinds of items that travel through the engine queue.
RAW = 0      # (RAW, text, arrival_ns)          - a message array from the stream
SEED = 1     # (SEED, symbol, dict)             - prior close, baseline, today's numbers so far
CALL = 2     # (CALL, function)                 - run a function inside the engine task

SIGNAL_KINDS = {
    "new_high": ("New high of day", 1),
    "volume_spike": ("Volume spike", 0),
    "gap_up": ("Gap up", 1),
    "gap_down": ("Gap down", -1),
    "open_up": ("Up from open", 1),
    "open_down": ("Down from open", -1),
    "vwap_reclaim": ("VWAP reclaim", 1),
    "halt": ("Halted", 0),
    "resume": ("Resumed", 0),
}


@dataclass
class Signal:
    symbol: str
    kind: str
    price: float
    detail: str
    trade_ns: int          # the trade's own timestamp (exchange time)
    arrival_ns: int        # when the message reached this machine
    dequeue_ns: int        # when the engine picked it up
    signal_ns: int         # when the rule fired
    session_ns: int        # market time of the trade (differs from trade_ns only in replay)
    late: bool = False     # trade-to-signal over the "degraded" limit
    data_gap: bool = False # fired soon after a reconnect or dropped messages
    id: int = 0
    dashboard_ns: int = 0
    telegram_ns: int = 0
    news: str = ""

    @property
    def label(self) -> str:
        return SIGNAL_KINDS.get(self.kind, (self.kind, 0))[0]

    @property
    def direction(self) -> int:
        return SIGNAL_KINDS.get(self.kind, (self.kind, 0))[1]

    @property
    def trade_to_signal_ms(self) -> float:
        return (self.signal_ns - self.trade_ns) / 1e6

    def to_dict(self) -> dict:
        return {
            "id": self.id, "symbol": self.symbol, "kind": self.kind, "label": self.label,
            "price": self.price, "detail": self.detail, "trade_ns": self.trade_ns,
            "session_ns": self.session_ns, "signal_ns": self.signal_ns,
            "trade_to_signal_ms": round(self.trade_to_signal_ms, 2),
            "late": self.late, "data_gap": self.data_gap, "news": self.news,
        }


@dataclass(eq=False)
class SymbolState:
    """Everything the engine remembers about one symbol, updated one trade at
    a time with running totals. No pandas, no history scans."""
    symbol: str
    session_day: int = 0           # day_start of the session these numbers belong to
    last_price: float = 0.0
    last_ns: int = 0
    trades: int = 0
    day_volume: int = 0
    prev_close: float = 0.0
    open_price: float = 0.0
    high: float = 0.0
    high_ns: int = 0
    vwap_num: float = 0.0
    vwap_den: float = 0.0
    roll: deque = field(default_factory=deque)   # (session_ns, size) inside the last 60 s
    roll_sum: int = 0
    baseline: dict = field(default_factory=dict)  # 15-minute bucket -> usual shares per minute
    halted: bool = False
    status: str = ""
    seeded: bool = False
    watched_before_open: bool = False
    saw_regular: bool = False
    gap_done: bool = False
    open_step_up: int = 0
    open_step_down: int = 0
    vwap_armed: bool = False
    spike_armed: bool = True
    source: str = ""

    @property
    def vwap(self) -> float:
        return self.vwap_num / self.vwap_den if self.vwap_den else 0.0

    def expected_60s(self, bucket: int, minutes_since_open: float) -> float:
        per_min = self.baseline.get(bucket)
        if per_min:
            return per_min
        # No stored baseline yet: fall back to today's own pace, once there
        # are at least ten minutes of it.
        if minutes_since_open >= 10 and self.day_volume:
            return self.day_volume / minutes_since_open
        return 0.0

    def snapshot(self) -> dict:
        chg = (self.last_price / self.prev_close - 1) * 100 if self.prev_close and self.last_price else None
        vw = self.vwap
        return {
            "symbol": self.symbol,
            "last": self.last_price or None,
            "change_pct": None if chg is None else round(chg, 2),
            "vs_vwap_pct": round((self.last_price / vw - 1) * 100, 2) if vw and self.last_price else None,
            "high": self.high or None,
            "vol_60s": self.roll_sum,
            "trades": self.trades,
            "halted": self.halted,
            "source": self.source,
        }
