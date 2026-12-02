"""Wires the parts together and runs them in one asyncio event loop.

    stream / replay -> queue -> engine -> alert bus -> dashboard, SQLite, Telegram, news, paper link
                                  ^
    discovery (slow lane) --------+ seeds, and which 30 symbols to stream
"""
from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

from .alerts import AlertBus, NewsTagger, PaperTraderLink, TelegramSink
from .clock import NS, MarketCalendar, et_datetime, load_alpaca_calendar
from .config import Settings
from .dashboard import DashboardServer
from .discovery import Discovery
from .engine import Engine
from .health import Health
from .latency import HOPS, LatencyMonitor
from .models import SEED, SIGNAL_KINDS
from .replay import Recorder, ReplayFeed
from .rest import AlpacaREST
from .store import Store

log = logging.getLogger(__name__)


class Scanner:
    def __init__(self, settings: Settings, replay: str | Path | None = None, speed: float = 10.0,
                 record: str | Path | None = None, dashboard: bool = True, use_store: bool = True,
                 linger: bool = False, fake: str | Path | None = None, fake_drop_every: float = 0.0):
        problems = settings.check()
        if problems:
            raise SystemExit("Settings problem:\n  " + "\n  ".join(problems))
        self.settings = settings
        self.mode = "replay" if replay else "live"
        self.speed = speed
        self.linger = linger
        self.feed = ReplayFeed(replay, speed) if replay else None
        # --fake: play a recording through a local copy of Alpaca's stream server,
        # so the real websocket client is exercised with no keys.
        self.fake = None
        if fake:
            from .fakealpaca import FakeAlpaca
            from .replay import read_recording
            self.fake = FakeAlpaca(str(fake), speed, settings.max_symbols, fake_drop_every)
            self.fake_header, _ = read_recording(fake)
            settings.stream.url = f"ws://127.0.0.1:{settings.dashboard.port + 1}"
            settings.secrets.alpaca_key = settings.secrets.alpaca_key or "fake"
            settings.secrets.alpaca_secret = settings.secrets.alpaca_secret or "fake"
            self.mode = "fake"
        if self.feed:
            self.session_ns = self.feed.clock.session_ns
        elif self.fake:
            # market time follows the recording being played by the fake server
            fk, first = self.fake, self.fake_header["start_ns"]

            def session_ns(ns: int) -> int:
                return fk.feed.clock.session_ns(ns) if fk.feed else first
            self.session_ns = session_ns
        else:
            self.session_ns = lambda ns: ns
        self.rest = AlpacaREST(settings.secrets) if settings.secrets.has_alpaca and not fake else None
        self.calendar = self._calendar()
        self.health = Health(settings.health, self.calendar, self.session_ns)
        self.latency = LatencyMonitor()
        self.store = Store(settings.path(settings.storage.db_path)) if use_store else None
        self.bus = AlertBus(settings, self.health, self.latency, self.store, self.mode,
                            first_id=self.store.next_alert_id() if self.store else 1)
        self.engine = Engine(settings, self.calendar, self.health, self.latency,
                             self.bus.publish, self.session_ns)
        self.queue: asyncio.Queue | None = None
        self.recorder = Recorder(record) if record else None
        self.stream = None
        self.discovery = None
        self.dashboard = None
        self.want_dashboard = dashboard
        self.started_ns = 0
        self._minute_start = 0

    def _calendar(self) -> MarketCalendar:
        mode = self.settings.health.calendar
        if self.feed or self.fake:
            return MarketCalendar("builtin")
        if mode == "always-open":
            return MarketCalendar("always-open")
        if mode == "alpaca" and self.rest:
            cal = load_alpaca_calendar(self.rest, et_datetime(time.time_ns()).date())
            if cal:
                return cal
        return MarketCalendar("builtin")

    # ------------------------------------------------------------ status for the dashboard
    def status(self) -> dict:
        now = self.session_ns(time.time_ns())
        sess = self.calendar.session_for(now)
        if self.feed or self.fake:
            symbols = self.feed.symbols if self.feed else self.fake_header.get("symbols", [])
            sources = {}
        elif self.discovery:
            symbols = self.discovery.order
            sources = {s: m.source for s, m in self.discovery.members.items()}
        else:
            symbols = list(self.stream.desired) if self.stream else []
            sources = {}
        rows = self.engine.snapshot(symbols)
        for r in rows:
            r["source"] = sources.get(r["symbol"]) or r.get("source") or ""
        return {
            "mode": self.mode,
            "feed": self.settings.stream.feed,
            "universe": self.settings.stream.universe,
            "market": {"phase": sess.phase(now), "time": et_datetime(now).strftime("%H:%M:%S"),
                       "date": sess.date.isoformat()},
            "health": self.health.to_dict(),
            "latency": self.latency.report(),
            "shortlist": rows,
            "counts": dict(self.bus.counts),
            "engine_max_ms": self.engine.engine_ns_max / 1e6,
        }

    # ------------------------------------------------------------ background loops
    async def _watchdog(self) -> None:
        while True:
            await asyncio.sleep(1.0)
            self.health.check()

    async def _minutes(self) -> None:
        period = 60.0 / (self.speed if (self.feed or self.fake) else 1.0)
        while True:
            self._minute_start = self.session_ns(time.time_ns())
            await asyncio.sleep(period)
            self._save_minute()

    def _save_minute(self) -> None:
        """Log the finished minute's latency summary (for the soak review)."""
        finished = self.latency.roll_minute()
        if self.store and self._minute_start:
            minute = self._minute_start - self._minute_start % (60 * NS)
            for hop, h in finished.items():
                if h.n:
                    self.store.add_latency_minute(minute, hop, h.summary(), self.mode)

    # ------------------------------------------------------------ run
    async def run(self, duration: float | None = None) -> dict:
        s = self.settings
        self.queue = asyncio.Queue(s.stream.queue_size)
        self.started_ns = time.time_ns()
        if self.store:
            self.health.listeners.append(
                lambda e, lvl, txt: self.store.add_event(time.time_ns(), e, lvl, txt, self.mode))

        if s.alerts.telegram and s.secrets.telegram_token and s.secrets.telegram_chat_id:
            tg = TelegramSink(s.secrets.telegram_token, s.secrets.telegram_chat_id, self.bus)
            self.bus.sinks.append(tg)
            self.health.listeners.append(tg.health_listener)
        if s.alerts.finnhub_news and s.secrets.finnhub_key:
            self.bus.sinks.append(NewsTagger(s.secrets.finnhub_key, self.bus, asyncio.get_running_loop()))
        if s.alerts.paper_trader_link:
            self.bus.sinks.append(PaperTraderLink(s.path(s.alerts.paper_trader_outbox),
                                                  s.alerts.paper_trader_webhook))
            log.warning("paper-trader link is ON: alerts are handed to SentinelBot's paper trader")

        tasks = [asyncio.create_task(self.engine.run(self.queue), name="engine"),
                 asyncio.create_task(self._watchdog(), name="watchdog"),
                 asyncio.create_task(self._minutes(), name="minutes")]
        tasks += self.bus.start()
        if self.want_dashboard:
            self.dashboard = DashboardServer(s.dashboard.host, s.dashboard.port, self.bus, self.status)
            await self.dashboard.start()

        main: asyncio.Task
        if self.feed:
            main = asyncio.create_task(self.feed.play(self.queue, self.health), name="replay")
        else:
            from .stream import AlpacaStream
            if not s.secrets.has_alpaca:
                raise SystemExit("Live mode needs APCA_API_KEY_ID and APCA_API_SECRET_KEY "
                                 "(environment variables or a .env file next to the settings file).")
            self.stream = AlpacaStream(s, self.health, self.queue, self.recorder)
            self.engine.on_control = self.stream.on_control
            if self.fake:
                ready = asyncio.Event()
                tasks.append(asyncio.create_task(self.fake.serve(port=s.dashboard.port + 1, ready=ready)))
                await ready.wait()
                seeds = self.fake_header.get("seeds", {})

                def on_start(feed, q=self.queue):
                    for sym, seed in seeds.items():
                        q.put_nowait((SEED, sym, dict(seed, source="fake")))
                self.fake.on_start = on_start
                self.stream.set_desired(self.fake_header.get("symbols", []))
            else:
                self.discovery = Discovery(s, self.calendar, self.queue, self.stream.set_desired, self.rest,
                                           self.store, self.bus, self.recorder, self.session_ns)
                tasks.append(asyncio.create_task(self.discovery.run(), name="discovery"))
            main = asyncio.create_task(self.stream.run(), name="stream")

        try:
            if self.fake:
                waits = [main, asyncio.ensure_future(self.fake.finished.wait())]
                await asyncio.wait(waits, timeout=duration, return_when=asyncio.FIRST_COMPLETED)
                if main.done():
                    main.result()           # surface a fatal stream error
            elif duration:
                done, _ = await asyncio.wait([main], timeout=duration)
            else:
                await main
            if self.fake and not self.fake.finished.is_set():
                await self.fake.finished.wait()
            if self.feed or self.fake:
                await self._drain()
                if self.linger:
                    log.info("replay finished; dashboard stays open (Ctrl+C to quit)")
                    await asyncio.Event().wait()
        finally:
            main.cancel()
            await asyncio.sleep(0.2)          # let the dashboard push the last alerts
            for t in tasks:
                t.cancel()
            if self.dashboard:
                await self.dashboard.stop()
            if self.recorder:
                self.recorder.close()
            self._save_minute()
            if self.store:
                self.store.flush()
            self.health.connection, self.health.connection_detail = "finished", ""
        return self.summary()

    async def _drain(self) -> None:
        while not self.queue.empty():
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.1)

    def summary(self) -> dict:
        kinds = dict(self.bus.by_kind)
        out = {
            "mode": self.mode,
            "trades_processed": self.engine.processed_trades,
            "queue_drops": self.health.queue_drops,
            "alerts": dict(self.bus.counts),
            "alerts_by_kind": kinds,
            "latency": {r["hop"]: r["total"] for r in self.latency.report()},
            "engine_max_ms": self.engine.engine_ns_max / 1e6,
        }
        if self.feed:
            out["trades_sent"] = self.feed.sent_trades
            out["speed"] = self.speed
        if self.fake:
            out["trades_sent"] = self.fake.sent_trades
            out["speed"] = self.speed
            out["reconnects"] = self.health.reconnects
        return out


def print_summary(summary: dict) -> bool:
    """Print a readable summary; return True if the phase 1-2 checks pass."""
    print()
    print(f"Mode: {summary['mode']}" + (f" at {summary.get('speed'):g}x" if summary.get("speed") else ""))
    if "trades_sent" in summary:
        print(f"Trades sent {summary['trades_sent']:,}, processed {summary['trades_processed']:,}, "
              f"dropped messages {summary['queue_drops']}")
    print(f"Alerts: {summary['alerts']['published']} sent, {summary['alerts']['cooldown']} held by cooldown, "
          f"{summary['alerts']['paused']} paused")
    for kind, n in sorted(summary["alerts_by_kind"].items()):
        print(f"  {SIGNAL_KINDS.get(kind, (kind,))[0]:<18} {n}")
    print()
    print(f"{'Hop':<28}{'target':>9}{'p50':>10}{'p95':>10}{'p99':>10}{'max':>10}{'count':>10}")
    for hop, t in summary["latency"].items():
        def f(v):
            return "-" if v is None else f"{v:.2f}"
        print(f"{hop:<28}{HOPS[hop]:>9.0f}{f(t['p50_ms']):>10}{f(t['p95_ms']):>10}"
              f"{f(t['p99_ms']):>10}{f(t['max_ms']):>10}{t['count']:>10,}")
    eng = summary["latency"]["engine"]["p95_ms"] or 0
    ok = eng < 5 and summary["queue_drops"] == 0 and summary.get("trades_sent", summary["trades_processed"]) == summary["trades_processed"]
    print()
    print(f"Engine time p95 {eng:.3f} ms (target under 5 ms), dropped messages {summary['queue_drops']}: "
          + ("PASS" if ok else "FAIL"))
    return ok
