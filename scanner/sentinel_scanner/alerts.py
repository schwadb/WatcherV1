"""Phase 5: alerts out.

The alert bus applies cooldowns, numbers each alert and fans it out:

* dashboard  - pushed at once over the open browser connection
* SQLite     - logged with all its timings (background thread)
* Telegram   - sent in the background; its speed is outside the target
* news tag   - looked up on Finnhub AFTER the alert fires, so it never delays it
* paper link - hands the alert to SentinelBot's paper trader; OFF by default

Nothing here can place an order.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import time
from collections import deque
from pathlib import Path
from typing import Callable

from .clock import NS, et_datetime
from .config import Settings
from .health import Health
from .latency import LatencyMonitor
from .models import Signal
from .rest import http_json

log = logging.getLogger(__name__)


class AlertBus:
    def __init__(self, settings: Settings, health: Health, latency: LatencyMonitor,
                 store=None, mode: str = "live", first_id: int = 1):
        self.settings = settings
        self.health = health
        self.latency = latency
        self.store = store
        self.mode = mode
        self.cooldown_ns = int(settings.alerts.cooldown_seconds * NS)
        self.next_id = first_id
        self.last: dict[tuple[str, str], int] = {}
        self.recent: deque[Signal] = deque(maxlen=200)
        self.by_id: dict[int, Signal] = {}
        self.push: list[Callable[[Signal], None]] = []          # instant, non-blocking (dashboard)
        self.updates: list[Callable[[Signal, str], None]] = []  # an alert gained news etc.
        self.sinks: list["BackgroundSink"] = []
        self.counts = {"published": 0, "cooldown": 0, "paused": 0}
        self.by_kind: dict[str, int] = {}

    def publish(self, sig: Signal) -> bool:
        """Called by the engine for every rule that fires. Must stay fast."""
        if self.health.paused:
            self.health.suppressed += 1
            self.counts["paused"] += 1
            return False
        key = (sig.symbol, sig.kind)
        if sig.kind not in ("halt", "resume"):
            last = self.last.get(key)
            if last is not None and 0 <= sig.session_ns - last < self.cooldown_ns:
                self.counts["cooldown"] += 1
                return False
        self.last[key] = sig.session_ns
        sig.id = self.next_id
        self.next_id += 1
        self.counts["published"] += 1
        self.by_kind[sig.kind] = self.by_kind.get(sig.kind, 0) + 1
        self.recent.append(sig)
        self.by_id[sig.id] = sig
        if len(self.by_id) > 2000:
            for old in list(self.by_id)[:500]:
                del self.by_id[old]
        for fn in self.push:
            fn(sig)
        if self.store:
            self.store.add_alert(sig, et_datetime(sig.session_ns).date().isoformat(),
                                 self.settings.stream.feed, self.mode)
        for sink in self.sinks:
            sink.offer(sig)
        return True

    # called by the dashboard when the alert has been written to a browser
    def mark_dashboard(self, sig: Signal, sent_ns: int) -> None:
        if sig.dashboard_ns:
            return
        sig.dashboard_ns = sent_ns
        self.latency.add("dashboard_push", sent_ns - sig.signal_ns)
        self.latency.add("trade_to_dashboard", sent_ns - sig.trade_ns)
        if self.store:
            self.store.set_alert(sig.id, dashboard_ns=sent_ns)

    def update(self, sig: Signal, what: str) -> None:
        for fn in self.updates:
            fn(sig, what)

    def start(self) -> list[asyncio.Task]:
        return [asyncio.create_task(s.run(), name=type(s).__name__) for s in self.sinks]


class BackgroundSink:
    """A queue and a worker. ``offer`` never blocks; ``handle`` runs in a thread."""

    def __init__(self, maxsize: int = 500):
        self.queue: asyncio.Queue = asyncio.Queue(maxsize)
        self.dropped = 0

    def offer(self, item) -> None:
        try:
            self.queue.put_nowait(item)
        except asyncio.QueueFull:
            self.dropped += 1

    async def run(self) -> None:
        while True:
            item = await self.queue.get()
            try:
                await asyncio.to_thread(self.handle, item)
            except Exception as exc:  # noqa: BLE001
                log.warning("%s failed: %s", type(self).__name__, exc)

    def handle(self, item) -> None:
        raise NotImplementedError


def fmt_alert(sig: Signal) -> str:
    when = et_datetime(sig.session_ns).strftime("%H:%M:%S")
    flags = []
    if sig.late:
        flags.append("LATE")
    if sig.data_gap:
        flags.append("data gap")
    tail = f" [{', '.join(flags)}]" if flags else ""
    return (f"{sig.symbol} {sig.label} ${sig.price:,.2f} - {sig.detail}\n"
            f"{when} ET - {sig.trade_to_signal_ms:.0f} ms trade to signal{tail}")


class TelegramSink(BackgroundSink):
    def __init__(self, token: str, chat_id: str, bus: AlertBus):
        super().__init__()
        self.url = f"https://api.telegram.org/bot{token}/sendMessage"
        self.chat_id = chat_id
        self.bus = bus
        self.last_send = 0.0

    def handle(self, item) -> None:
        text = ("Scanner: " + item) if isinstance(item, str) else fmt_alert(item)
        wait = 1.0 - (time.monotonic() - self.last_send)     # Telegram allows ~1 message/s per chat
        if wait > 0:
            time.sleep(wait)
        http_json(self.url, data={"chat_id": self.chat_id, "text": text, "disable_web_page_preview": True})
        self.last_send = time.monotonic()
        if isinstance(item, Signal):
            item.telegram_ns = time.time_ns()
            if self.bus.store:
                self.bus.store.set_alert(item.id, telegram_ns=item.telegram_ns)

    def health_listener(self, event: str, level: str, text: str) -> None:
        if level != "info" or event in ("reconnected", "fresh", "recovered"):
            self.offer(f"{event}: {text}")


class NewsTagger(BackgroundSink):
    """Attaches the latest Finnhub headline after an alert fires."""

    def __init__(self, key: str, bus: AlertBus, loop: asyncio.AbstractEventLoop | None = None):
        super().__init__()
        self.key = key
        self.bus = bus
        self.cache: dict[str, tuple[float, str]] = {}
        self.loop = loop

    def headline(self, symbol: str) -> str:
        hit = self.cache.get(symbol)
        if hit and time.monotonic() - hit[0] < 300:
            return hit[1]
        today = dt.date.today()
        rows = http_json("https://finnhub.io/api/v1/company-news", {
            "symbol": symbol, "from": (today - dt.timedelta(days=1)).isoformat(),
            "to": today.isoformat(), "token": self.key}) or []
        rows = sorted(rows, key=lambda r: r.get("datetime", 0), reverse=True)
        text = ""
        if rows and time.time() - rows[0].get("datetime", 0) < 24 * 3600:
            r = rows[0]
            text = f"{r.get('headline', '').strip()} ({r.get('source', '')})"
        self.cache[symbol] = (time.monotonic(), text)
        return text

    def handle(self, sig: Signal) -> None:
        text = self.headline(sig.symbol)
        if not text:
            return
        sig.news = text
        if self.bus.store:
            self.bus.store.set_alert(sig.id, news=text)
        loop = self.loop or asyncio.get_event_loop()
        loop.call_soon_threadsafe(self.bus.update, sig, "news")


class PaperTraderLink(BackgroundSink):
    """Hands alerts to SentinelBot's existing loop, which keeps every one of
    its own rules (paper-only automation, Telegram confirmation for live
    trades, kill switch). Writes one JSON line per alert to an outbox file,
    and optionally POSTs it to a local webhook."""

    def __init__(self, outbox: Path, webhook: str = ""):
        super().__init__()
        self.outbox = outbox
        self.webhook = webhook
        outbox.parent.mkdir(parents=True, exist_ok=True)

    def handle(self, sig: Signal) -> None:
        row = sig.to_dict() | {"direction": sig.direction, "source": "scanner"}
        with open(self.outbox, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
        if self.webhook:
            http_json(self.webhook, data=row, timeout=5)
