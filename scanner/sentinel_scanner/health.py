"""Scanner health: stale data, reconnects, falling behind, clock problems.

A fast scanner that silently stalls is worse than a slow one, so every
change here is announced to listeners (dashboard, Telegram, SQLite log).
"""
from __future__ import annotations

import logging
import time
from typing import Callable

from .clock import NS, MarketCalendar
from .config import HealthSettings

log = logging.getLogger(__name__)
GAP_NS = 60 * NS          # alerts within 60 s of a gap in the data are flagged
RECOVER_NS = 10 * NS      # queue wait must stay low this long to clear "degraded"


class Health:
    def __init__(self, cfg: HealthSettings, calendar: MarketCalendar,
                 session_ns: Callable[[int], int] = lambda ns: ns):
        self.cfg = cfg
        self.calendar = calendar
        self.session_ns = session_ns
        self.connection = "starting"      # starting / connecting / connected / reconnecting / replay / stopped
        self.connection_detail = ""
        self.stale = False
        self.degraded = False
        self.degraded_since = 0
        self._low_since = 0
        self.gap_until = 0
        self.last_msg_ns = 0
        self.queue_drops = 0
        self.reconnects = 0
        self.suppressed = 0
        self.messages = 0
        self.trades = 0
        self.listeners: list[Callable[[str, str, str], None]] = []   # (event, level, text)
        self._clock_warned = False

    # ------------------------------------------------------------ events
    def emit(self, event: str, level: str, text: str) -> None:
        log.log(logging.WARNING if level != "info" else logging.INFO, "%s: %s", event, text)
        for fn in self.listeners:
            try:
                fn(event, level, text)
            except Exception:  # noqa: BLE001
                log.exception("health listener failed")

    @property
    def paused(self) -> bool:
        """Signals are held back while the data cannot be trusted."""
        return self.stale or self.connection not in ("connected", "replay")

    def in_gap(self, now: int) -> bool:
        return now < self.gap_until

    def mark_gap(self, now: int | None = None) -> None:
        self.gap_until = (now or time.time_ns()) + GAP_NS

    # ------------------------------------------------------------ connection
    def set_connection(self, state: str, detail: str = "") -> None:
        if state == self.connection and detail == self.connection_detail:
            return
        before = self.connection
        self.connection, self.connection_detail = state, detail
        if state == "reconnecting" and before == "connected":
            self.reconnects += 1
            self.mark_gap()
            self.emit("reconnecting", "warn", f"stream lost, reconnecting ({detail})" if detail else "stream lost, reconnecting")
        elif state == "connected" and before in ("reconnecting", "connecting") and self.reconnects:
            self.emit("reconnected", "info", "stream back; trades during the gap may be missing")
        elif state == "stopped":
            self.emit("stopped", "error", detail or "stream stopped")

    # ------------------------------------------------------------ queue
    def note_drop(self) -> None:
        self.queue_drops += 1
        self.mark_gap()
        if not self.degraded:
            self._set_degraded(True, time.time_ns(), "queue full, messages dropped")

    def note_queue_wait(self, wait_ns: int, now: int) -> None:
        if wait_ns > self.cfg.degraded_ms * 1e6:
            self._low_since = 0
            if not self.degraded:
                self._set_degraded(True, now, f"queue wait {wait_ns / 1e6:.0f} ms")
        elif self.degraded:
            if wait_ns < 200e6:
                if not self._low_since:
                    self._low_since = now
                elif now - self._low_since >= RECOVER_NS:
                    self._set_degraded(False, now, "caught up")
            else:
                self._low_since = 0

    def _set_degraded(self, on: bool, now: int, why: str) -> None:
        self.degraded = on
        self._low_since = 0
        if on:
            self.degraded_since = now
            self.emit("degraded", "warn", f"scanner is falling behind: {why}; alerts are labelled late")
        else:
            self.emit("recovered", "info", f"scanner {why}")

    def note_clock_skew(self, ms: float) -> None:
        if not self._clock_warned:
            self._clock_warned = True
            self.emit("clock", "warn",
                      f"a trade arrived {abs(ms):.0f} ms before its own timestamp: "
                      "this Mac's clock is off. Turn on 'Set time automatically'.")

    # ------------------------------------------------------------ watchdog
    def check(self, now: int | None = None) -> None:
        """Called once a second. Flags stale data during market hours."""
        now = now or time.time_ns()
        sess_now = self.session_ns(now)
        phase = self.calendar.session_for(sess_now).phase(sess_now)
        watching = phase == "regular" or (self.cfg.extended_hours and phase in ("pre", "post"))
        if self.connection not in ("connected", "replay") or not watching:
            if self.stale:
                self.stale = False
            return
        quiet = (now - self.last_msg_ns) / NS if self.last_msg_ns else 0
        if not self.stale and self.last_msg_ns and quiet >= self.cfg.stale_seconds:
            self.stale = True
            self.emit("stale", "warn", f"no market data for {quiet:.0f} s; signals paused")
        elif self.stale and quiet < self.cfg.stale_seconds:
            self.stale = False
            self.mark_gap(now)
            self.emit("fresh", "info", "market data flowing again; signals resumed")

    def to_dict(self) -> dict:
        return {
            "connection": self.connection,
            "detail": self.connection_detail,
            "stale": self.stale,
            "degraded": self.degraded,
            "paused": self.paused,
            "queue_drops": self.queue_drops,
            "reconnects": self.reconnects,
            "suppressed": self.suppressed,
            "messages": self.messages,
            "trades": self.trades,
            "data_gap": self.in_gap(time.time_ns()),
        }
