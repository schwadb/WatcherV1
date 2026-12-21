"""Time helpers and the market calendar.

All times inside the scanner are integers: nanoseconds since 1970 (UTC),
the same unit Alpaca uses for trade timestamps.
"""
from __future__ import annotations

import datetime as dt
import logging
import time
from dataclasses import dataclass
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
NS = 1_000_000_000
log = logging.getLogger(__name__)

# ---------------------------------------------------------------- timestamps

_ts_cache_key = ""
_ts_cache_val = 0


def parse_ts_ns(s: str) -> int:
    """Parse an RFC 3339 timestamp such as ``2026-12-01T14:30:00.123456789Z``
    into integer nanoseconds. Fast path: the whole-seconds part is cached,
    because consecutive trades nearly always share it."""
    global _ts_cache_key, _ts_cache_val
    dot = s.find(".", 19)
    if dot == -1:
        base, frac, tz = s[:19], "", s[19:]
    else:
        end = dot + 1
        n = len(s)
        while end < n and s[end].isdigit():
            end += 1
        base, frac, tz = s[:19], s[dot + 1:end], s[end:]
    key = base + tz
    if key != _ts_cache_key:
        tzs = "+00:00" if tz in ("Z", "z", "") else tz
        _ts_cache_val = int(dt.datetime.fromisoformat(base + tzs).timestamp()) * NS
        _ts_cache_key = key
    if frac:
        return _ts_cache_val + int((frac + "000000000")[:9])
    return _ts_cache_val


def format_ts_ns(ns: int) -> str:
    """Nanoseconds -> RFC 3339 string with nanoseconds, like Alpaca sends."""
    secs, rem = divmod(ns, NS)
    base = dt.datetime.fromtimestamp(secs, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    return f"{base}.{rem:09d}Z"


def et_datetime(ns: int) -> dt.datetime:
    return dt.datetime.fromtimestamp(ns / NS, ET)


def ns_of(d: dt.date, hhmm: str) -> int:
    h, m = int(hhmm[:2]), int(hhmm[-2:])
    return int(dt.datetime(d.year, d.month, d.day, h, m, tzinfo=ET).timestamp()) * NS


# ---------------------------------------------------------------- calendar

# NYSE full-day holidays and 1:00 PM early closes. Check these against
# https://www.nyse.com/markets/hours-calendars each year; when Alpaca keys
# are set the scanner uses Alpaca's calendar instead.
HOLIDAYS = {
    "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25",
    "2026-06-19", "2026-07-03", "2026-09-07", "2026-11-26", "2026-12-25",
    "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31",
    "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24",
}
EARLY_CLOSES = {"2026-11-27", "2026-12-24", "2027-11-26"}


@dataclass(frozen=True)
class Session:
    """One trading day. ``None`` fields mean the market is closed that day."""
    date: dt.date
    pre_open: int | None      # 4:00 ET
    open: int | None          # 9:30 ET
    close: int | None         # 16:00 ET (13:00 on early closes)
    post_close: int | None    # 20:00 ET (17:00 on early closes)
    day_start: int = 0        # midnight ET
    day_end: int = 0          # next midnight ET

    @property
    def trading(self) -> bool:
        return self.open is not None

    def phase(self, ns: int) -> str:
        """"closed", "pre", "regular" or "post"."""
        if not self.trading:
            return "closed"
        if self.open <= ns < self.close:
            return "regular"
        if self.pre_open <= ns < self.open:
            return "pre"
        if self.close <= ns < self.post_close:
            return "post"
        return "closed"


class MarketCalendar:
    def __init__(self, mode: str = "builtin", days: dict[str, tuple[str, str]] | None = None):
        # mode: "builtin" / "alpaca" (days filled from Alpaca) / "always-open"
        self.mode = mode
        self.days = days or {}       # "YYYY-MM-DD" -> (open "HH:MM", close "HH:MM")
        self._cache: dict[dt.date, Session] = {}

    def session_for(self, ns: int) -> Session:
        return self.session_on(et_datetime(ns).date())

    def session_on(self, d: dt.date) -> Session:
        s = self._cache.get(d)
        if s is None:
            s = self._build(d)
            self._cache[d] = s
        return s

    def _build(self, d: dt.date) -> Session:
        start = ns_of(d, "00:00")
        end = ns_of(d + dt.timedelta(days=1), "00:00")
        if self.mode == "always-open":
            return Session(d, start, start, end, end, start, end)
        key = d.isoformat()
        if key in self.days:
            o, c = self.days[key]
        elif self.days and self.mode == "alpaca" and min(self.days) <= key <= max(self.days):
            o = c = None  # inside Alpaca's range but not listed: a holiday
        elif d.weekday() >= 5 or key in HOLIDAYS:
            o = c = None
        else:
            o, c = "09:30", ("13:00" if key in EARLY_CLOSES else "16:00")
        if o is None:
            return Session(d, None, None, None, None, start, end)
        close = ns_of(d, c)
        return Session(d, ns_of(d, "04:00"), ns_of(d, o), close, close + 4 * 3600 * NS, start, end)

    def next_open_after(self, ns: int) -> int | None:
        d = et_datetime(ns).date()
        for _ in range(10):
            s = self.session_on(d)
            if s.trading and s.open > ns:
                return s.open
            d += dt.timedelta(days=1)
        return None


def load_alpaca_calendar(rest, today: dt.date) -> MarketCalendar | None:
    """Ask Alpaca's trading API for the calendar; None if that fails."""
    try:
        rows = rest.trading_get("/v2/calendar", {
            "start": (today - dt.timedelta(days=40)).isoformat(),
            "end": (today + dt.timedelta(days=60)).isoformat(),
        })
        days = {r["date"]: (r["open"], r["close"]) for r in rows}
        if days:
            return MarketCalendar("alpaca", days)
    except Exception as exc:  # noqa: BLE001 - fall back on any failure
        log.warning("Alpaca calendar unavailable (%s); using the built-in calendar", exc)
    return None


def now_ns() -> int:
    return time.time_ns()
