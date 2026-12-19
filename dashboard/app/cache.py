"""A tiny in-memory cache per data source, plus the background refresh loop."""
from __future__ import annotations

import asyncio
import itertools
import json
import logging
import os
import re
import socket
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

log = logging.getLogger("dashboard")

# ---- "is the internet down?" ----------------------------------------------------------------
OFFLINE_HINTS = ("name resolution", "name or service not known", "nodename nor servname", "network is unreachable",
                 "no route to host", "all connection attempts failed", "connecterror", "connecttimeout", "gaierror",
                 "temporarily unavailable", "no address associated")
OFFLINE_MESSAGE = "no internet connection yet (retrying)"
PROBE_HOST = "api.open-meteo.com"
_online_since: float | None = None


_URL = re.compile(r"(https?://)([^/\s'\"<>?#]*)[^\s'\"<>]*", re.IGNORECASE)


def scrub(text: str) -> str:
    """Cut every web address in an error message down to its site name.

    Calendar links and API addresses carry private keys, and error text is shown on the settings page and in the log.
    """
    return _URL.sub(lambda m: m.group(1) + m.group(2).rsplit("@", 1)[-1] + "/…", text)


def describe(exc: BaseException) -> str:
    """str(exc) with web addresses shortened, or the exception's type name when the message is empty (httpx connect errors often are)."""
    text = str(exc).strip().split("\nFor more information check:")[0]  # httpx adds a link to a web page about the status code
    return scrub(text) or type(exc).__name__


def is_offline_error(exc: BaseException) -> bool:
    text = f"{type(exc).__name__}: {exc}".lower()
    return isinstance(exc, (socket.gaierror, ConnectionError)) or any(h in text for h in OFFLINE_HINTS)


async def network_up() -> bool:
    try:
        await asyncio.get_running_loop().getaddrinfo(PROBE_HOST, 443)
        return True
    except (socket.gaierror, OSError):
        return False


async def wait_for_network(timeout: float = 120.0) -> bool:
    """Block until DNS answers (Wi-Fi often comes up after this service at boot). True when online."""
    global _online_since
    if _online_since is not None and time.time() - _online_since < 60:
        return True
    started = time.time()
    logged = False
    while True:
        if await network_up():
            _online_since = time.time()
            if logged:
                log.info("network is up after %.0fs", time.time() - started)
            return True
        if time.time() - started >= timeout:
            return False
        if not logged:
            log.info("waiting for the network before the first fetch...")
            logged = True
        await asyncio.sleep(3)

_TMP_COUNT = itertools.count()

FetchFn = Callable[[], Awaitable[Any]]
IntervalFn = Callable[[], float]
FALLBACK_INTERVAL = 300.0   # used when a source's own timing sum goes wrong
MAX_RATE_WAIT = 6 * 3600.0  # never wait longer than this on a service's say-so


class RateLimited(RuntimeError):
    """A service said "too many requests". retry_after is how long it asked us to wait (seconds), when it said."""

    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


def retry_after_seconds(value: Any, now: float | None = None) -> float | None:
    """Read a Retry-After header: a number of seconds, or a date. None when it is missing or unreadable."""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return max(0.0, min(MAX_RATE_WAIT, float(text)))
    except ValueError:
        pass
    try:
        from email.utils import parsedate_to_datetime

        when = parsedate_to_datetime(text)
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return max(0.0, min(MAX_RATE_WAIT, when.timestamp() - (now if now is not None else time.time())))
    except (TypeError, ValueError, OverflowError):
        return None


def rate_limit_of(exc: BaseException) -> tuple[bool, float | None]:
    """(was this "slow down"?, how long the service asked us to wait)."""
    if isinstance(exc, RateLimited):
        return True, exc.retry_after
    response = getattr(exc, "response", None)  # httpx.HTTPStatusError
    status = getattr(response, "status_code", None)
    if status == 429:
        return True, retry_after_seconds(response.headers.get("Retry-After"))
    if status == 503:
        wait = retry_after_seconds(response.headers.get("Retry-After"))
        return wait is not None, wait
    return False, None


@dataclass
class SourceCache:
    name: str
    interval: IntervalFn            # returns the refresh interval in seconds
    data: Any = None
    fetched_at: float | None = None  # unix time of last successful fetch
    error: str | None = None
    failures: int = 0
    offline: bool = False            # the last failure looked like "no internet", not a bad API answer
    last_attempt: float | None = None
    rate_limited: bool = False       # the last failure was the service saying "too many requests"
    retry_after: float | None = None  # ...and this is how long it asked us to wait
    persist_path: Path | None = None  # where the last good data is kept across restarts (None = don't)
    max_age: IntervalFn | None = None  # how old the data may be before it counts as stale (None = 3 x interval)
    live: Callable[[Any], Any] | None = None  # tidies the data each time it is served (e.g. drops what has expired)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)
    _interval_warned: bool = field(default=False, repr=False)

    # ---- state changes ----------------------------------------------------
    def set(self, data: Any) -> None:
        self.data = data
        self.fetched_at = time.time()
        self.error = None
        self.failures = 0
        self.offline = False
        self.rate_limited, self.retry_after = False, None
        self.persist()

    def fail(self, exc: BaseException) -> None:
        self.offline = is_offline_error(exc)
        self.rate_limited, self.retry_after = rate_limit_of(exc)
        self.error = OFFLINE_MESSAGE if self.offline else f"{type(exc).__name__}: {describe(exc)}"[:300]
        self.failures += 1

    # ---- remember the last good data across restarts ----------------------
    def persist(self) -> None:
        if not self.persist_path or self.data is None:
            return
        try:
            self.persist_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.persist_path.with_name(f"{self.persist_path.name}.{os.getpid()}.{next(_TMP_COUNT)}.tmp")
            tmp.write_text(json.dumps({"fetched_at": self.fetched_at, "data": self.data}), encoding="utf-8")
            os.replace(tmp, self.persist_path)
        except (OSError, TypeError, ValueError) as exc:
            log.debug("%s: could not save cache: %s", self.name, exc)

    def load_persisted(self, max_age: float = 3 * 86400) -> bool:
        """Seed from the saved file when it is recent enough. The page then shows 'updated N h ago' instead of 'no data'."""
        if not self.persist_path or not self.persist_path.exists():
            return False
        try:
            saved = json.loads(self.persist_path.read_text(encoding="utf-8"))
            fetched_at = float(saved.get("fetched_at") or 0)
            if saved.get("data") is None or time.time() - fetched_at > max_age:
                return False
            self.data, self.fetched_at = saved["data"], fetched_at
            return True
        except (OSError, ValueError, TypeError):
            return False

    # ---- output -----------------------------------------------------------
    @property
    def ok(self) -> bool:
        return self.data is not None

    @property
    def age_seconds(self) -> float | None:
        return None if self.fetched_at is None else round(time.time() - self.fetched_at)

    def safe_interval(self) -> float:
        """The refresh interval, or a plain five minutes when working it out goes wrong (a hand-edited setting, say)."""
        try:
            value = float(self.interval())
            if value != value or value <= 0:  # NaN or nonsense
                raise ValueError(f"bad interval {value!r}")
            return value
        except Exception as exc:  # noqa: BLE001 - a bad number must never stop the refreshing
            if not self._interval_warned:
                self._interval_warned = True
                log.warning("%s: could not work out the refresh time (%s); using %d minutes", self.name, describe(exc), FALLBACK_INTERVAL // 60)
            return FALLBACK_INTERVAL

    @property
    def stale(self) -> bool:
        age = self.age_seconds
        if age is None:
            return False
        try:
            limit = float(self.max_age()) if self.max_age else 3 * self.safe_interval()
        except Exception:  # noqa: BLE001 - the health check must always answer
            limit = 3 * self.safe_interval()
        return age > limit

    def envelope(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "source": self.name,
            "fetched_at": (
                datetime.fromtimestamp(self.fetched_at, tz=timezone.utc).isoformat() if self.fetched_at else None
            ),
            "age_seconds": self.age_seconds,
            "stale": self.stale,
            "error": self.error,
            "data": self.served(),
        }

    def served(self) -> Any:
        """The data as it should be shown right now."""
        if self.data is None or self.live is None:
            return self.data
        try:
            return self.live(self.data)
        except Exception as exc:  # noqa: BLE001 - never lose the screen over tidying
            log.debug("%s: could not tidy the data: %s", self.name, exc)
            return self.data

    def summary(self) -> dict[str, Any]:
        return {"ok": self.ok, "age_seconds": self.age_seconds, "stale": self.stale, "error": self.error}


async def refresh_once(cache: SourceCache, fetch: FetchFn) -> None:
    """Run one fetch; on failure keep the last good data and record the error."""
    async with cache._lock:
        cache.last_attempt = time.time()
        try:
            data = await fetch()
            cache.set(data)
            log.info("%s: refreshed", cache.name)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - one bad source must never take down the rest
            cache.fail(exc)
            log.warning("%s: fetch failed (%d in a row): %s%s", cache.name, cache.failures, cache.error,
                        f" [{type(exc).__name__}: {describe(exc)[:200]}]" if cache.offline else "")


def next_interval(cache: SourceCache) -> float:
    """Seconds until the next attempt.

    Normally the source's own interval. While offline: a short fixed retry, to notice the internet coming back.
    After "too many requests": longer and longer waits (never shorter than the service asked for).
    After any other error: a quick retry that backs off to the normal interval.
    """
    interval = cache.safe_interval()
    if cache.error and cache.offline:
        interval = min(interval, 10.0 if cache.failures < 4 else 30.0)
    elif cache.error and cache.rate_limited:
        step = max(60.0, min(interval, 300.0)) * (2 ** min(max(cache.failures, 1) - 1, 6))  # 1-5 min, doubling
        interval = min(MAX_RATE_WAIT, max(cache.retry_after or 0.0, min(3600.0, max(step, interval))))
    elif cache.error:
        interval = min(interval, 10 * (2 ** min(cache.failures - 1, 5)))  # 10s, 20s, 40s ... up to ~5 min
    return max(5.0, interval)


def first_wait(cache: SourceCache, now: float | None = None) -> float:
    """How long a restarted poller may sit on the data it already has before fetching again."""
    if cache.data is None or cache.error or cache.fetched_at is None:
        return 0.0
    age = (now if now is not None else time.time()) - cache.fetched_at
    return max(0.0, cache.safe_interval() - max(0.0, age))


async def run_poller(cache: SourceCache, fetch: FetchFn, wait_network: bool = True, first_delay: float = 0.0) -> None:
    """Refresh forever. Waits for the network before the very first fetch; retries fast while offline.

    first_delay: wait this long before the first fetch (used after a settings save, when this source's
    settings did not change and its data is still fresh, so saving one card does not re-ask every service).
    """
    if first_delay > 0:
        await asyncio.sleep(first_delay)
    if wait_network:
        await wait_for_network()
    while True:
        await refresh_once(cache, fetch)
        try:
            pause = next_interval(cache)
        except Exception as exc:  # noqa: BLE001 - this loop must outlive any one bad sum
            log.warning("%s: could not work out the next refresh (%s); trying again in 5 minutes", cache.name, describe(exc))
            pause = FALLBACK_INTERVAL
        await asyncio.sleep(pause)
