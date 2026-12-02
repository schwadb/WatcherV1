"""Phase 4 (discovery and the shortlist) and the alert bus rules."""
import asyncio
import datetime as dt
import unittest

from sentinel_scanner.alerts import AlertBus, PaperTraderLink
from sentinel_scanner.clock import NS, MarketCalendar
from sentinel_scanner.config import Settings
from sentinel_scanner.discovery import (Discovery, baseline_from_bars, parse_actives, parse_movers,
                                        seed_from_snapshot)
from sentinel_scanner.health import Health
from sentinel_scanner.latency import LatencyMonitor
from sentinel_scanner.models import Signal

MIN = 60 * NS


def make_discovery(max_symbols=30, hold_minutes=10.0, watch=()):
    s = Settings()
    s.stream.max_symbols = max_symbols
    s.discovery.hold_minutes = hold_minutes
    s.discovery.always_watch = list(watch)
    calls = []
    d = Discovery(s, MarketCalendar("builtin"), asyncio.Queue(), calls.append)
    return d, calls


def names(n):
    return ["X" + chr(65 + i // 26) + chr(65 + i % 26) for i in range(n)]


def movers(syms, price=10.0):
    return [(s, price, 10.0 - i * 0.1) for i, s in enumerate(syms)]


class Shortlist(unittest.TestCase):
    def test_new_mover_streams_within_one_poll(self):
        d, calls = make_discovery()
        t0 = 1_000 * MIN
        d.update_source("movers", movers([f"S{chr(65 + i)}" for i in range(10)]), t0)
        d.rebalance(t0)
        self.assertEqual(len(d.order), 10)
        d.update_source("movers", movers(["NEW"] + [f"S{chr(65 + i)}" for i in range(10)]), t0 + MIN)
        added, removed = d.rebalance(t0 + MIN)
        self.assertEqual(added, ["NEW"])
        self.assertIn("NEW", calls[-1])

    def test_cap_and_strong_newcomer_displaces_during_hold(self):
        d, calls = make_discovery(max_symbols=30)
        t0 = 1_000 * MIN
        ns = names(40)
        d.update_source("movers", movers(ns), t0)
        d.rebalance(t0)
        self.assertEqual(len(d.order), 30)
        # a brand-new #1 mover beats the weakest held member even inside the hold time
        d.update_source("movers", movers(["TOP"] + ns), t0 + MIN)
        added, removed = d.rebalance(t0 + MIN)
        self.assertEqual(added, ["TOP"])
        self.assertEqual(len(d.order), 30)
        self.assertEqual(len(removed), 1)

    def test_hold_time_stops_flicker(self):
        d, _ = make_discovery(max_symbols=30, hold_minutes=10)
        t0 = 1_000 * MIN
        ns = names(40)
        d.update_source("movers", movers(ns), t0)
        d.rebalance(t0)
        last_in, first_out = ns[29], ns[30]
        swapped = ns[:29] + [first_out, last_in] + ns[31:]
        # #31 edges just ahead of #30: inside the hold time, nothing changes
        d.update_source("movers", movers(swapped), t0 + MIN)
        self.assertEqual(d.rebalance(t0 + MIN), ([], []))
        # after the hold time the better-ranked symbol takes the slot
        d.update_source("movers", movers(swapped), t0 + 11 * MIN)
        added, removed = d.rebalance(t0 + 11 * MIN)
        self.assertEqual((added, removed), ([first_out], [last_in]))

    def test_filters_and_always_watch(self):
        d, _ = make_discovery(max_symbols=5, watch=["SPY"])
        t0 = 1_000 * MIN
        d.update_source("movers", [("PENNY", 0.5, 50.0), ("ABCD.W", 5.0, 40.0), ("GOOD", 20.0, 9.0)], t0)
        d.rebalance(t0)
        self.assertEqual(d.order, ["SPY", "GOOD"])


class Parsing(unittest.TestCase):
    def test_movers_and_actives(self):
        data = {"gainers": [{"symbol": "UP", "percent_change": 12.0, "price": 5.0}],
                "losers": [{"symbol": "DN", "percent_change": -20.0, "price": 3.0}]}
        self.assertEqual([r[0] for r in parse_movers(data)], ["DN", "UP"])
        self.assertEqual(parse_actives({"most_actives": [{"symbol": "X", "volume": 1}]}), ["X"])

    def test_seed_before_and_after_open(self):
        today = dt.date(2026, 12, 1)
        snap_pre = {"dailyBar": {"t": "2026-11-30T05:00:00Z", "c": 10.0, "o": 9.0, "h": 11.0},
                    "prevDailyBar": {"t": "2026-11-27T05:00:00Z", "c": 8.0}}
        self.assertEqual(seed_from_snapshot(snap_pre, today), {"prev_close": 10.0})
        snap_mid = {"dailyBar": {"t": "2026-12-01T05:00:00Z", "o": 10.5, "h": 11.2, "vw": 10.9, "v": 50000, "c": 11},
                    "prevDailyBar": {"t": "2026-11-30T05:00:00Z", "c": 10.0},
                    "latestTrade": {"p": 11.05}}
        seed = seed_from_snapshot(snap_mid, today)
        self.assertEqual(seed["prev_close"], 10.0)
        self.assertEqual(seed["open"], 10.5)
        self.assertEqual(seed["high"], 11.2)
        self.assertEqual(seed["last"], 11.05)

    def test_baseline(self):
        bars = []
        for day in ("2026-11-26", "2026-11-27"):
            # 9:30 ET = 14:30 UTC; three 5-minute bars in the 9:30-9:45 slot
            for minute in (30, 35, 40):
                bars.append({"t": f"{day}T14:{minute}:00Z", "v": 1500})
        per_min, days = baseline_from_bars(bars, 10)
        self.assertEqual(days, 2)
        self.assertAlmostEqual(per_min[38], 300.0)     # 4500 shares / 15 minutes


class Bus(unittest.TestCase):
    def sig(self, kind="new_high", t=0, sym="ABC"):
        return Signal(sym, kind, 10.0, "x", t, t, t, t, t)

    def bus(self):
        s = Settings()
        h = Health(s.health, MarketCalendar("builtin"))
        h.connection = "connected"
        return AlertBus(s, h, LatencyMonitor()), h

    def test_cooldown(self):
        b, _ = self.bus()
        self.assertTrue(b.publish(self.sig(t=0)))
        self.assertFalse(b.publish(self.sig(t=60 * NS)))
        self.assertTrue(b.publish(self.sig(kind="volume_spike", t=60 * NS)))
        self.assertTrue(b.publish(self.sig(t=301 * NS)))
        self.assertEqual(b.counts["cooldown"], 1)

    def test_paused_when_stale_or_disconnected(self):
        b, h = self.bus()
        h.stale = True
        self.assertFalse(b.publish(self.sig()))
        h.stale = False
        h.connection = "reconnecting"
        self.assertFalse(b.publish(self.sig()))
        self.assertEqual(h.suppressed, 2)

    def test_paper_link_is_off_by_default_and_writes_outbox(self):
        self.assertFalse(Settings().alerts.paper_trader_link)
        import json
        import tempfile
        from pathlib import Path
        out = Path(tempfile.mkdtemp()) / "outbox.jsonl"
        link = PaperTraderLink(out)
        link.handle(self.sig())
        row = json.loads(out.read_text())
        self.assertEqual(row["symbol"], "ABC")
        self.assertEqual(row["direction"], 1)


class Watchdog(unittest.TestCase):
    def test_stale_data_only_in_market_hours(self):
        from helpers import at
        s = Settings()
        h = Health(s.health, MarketCalendar("builtin"))
        h.connection = "connected"
        h.last_msg_ns = at("10:00:00")
        h.check(at("10:00:40"))
        self.assertTrue(h.stale)
        self.assertTrue(h.paused)
        h.last_msg_ns = at("10:00:41")
        h.check(at("10:00:42"))
        self.assertFalse(h.stale)
        h2 = Health(s.health, MarketCalendar("builtin"))
        h2.connection = "connected"
        h2.last_msg_ns = at("17:00:00")
        h2.check(at("17:30:00"))                    # after hours: quiet is normal
        self.assertFalse(h2.stale)

    def test_degraded_and_recovery(self):
        s = Settings()
        h = Health(s.health, MarketCalendar("builtin"))
        h.note_queue_wait(int(1.5e9), 0)
        self.assertTrue(h.degraded)
        h.note_queue_wait(int(10e6), 1 * NS)
        h.note_queue_wait(int(10e6), 12 * NS)
        self.assertFalse(h.degraded)


if __name__ == "__main__":
    unittest.main()


class FakeRest:
    def __init__(self):
        self.calls = []

    def data_get(self, path, params=None):
        self.calls.append(path)
        if path.endswith("snapshots"):
            return {s: {"dailyBar": {"t": "2020-01-01T05:00:00Z", "c": 7.0}} for s in params["symbols"].split(",")}
        if path.endswith("movers"):
            return {"gainers": [{"symbol": "UPP", "percent_change": 30.0, "price": 4.0}], "losers": []}
        if path.endswith("most-actives"):
            return {"most_actives": [{"symbol": "BIG", "volume": 9}]}
        return {}

    def data_get_all(self, path, params, key):
        self.calls.append(path)
        return {s: [{"t": "2020-01-02T14:30:00Z", "v": 1500}] for s in params["symbols"].split(",")}


class Seeds(unittest.TestCase):
    def test_fetch_seeds_caches_baselines(self):
        import tempfile
        from pathlib import Path
        from sentinel_scanner.store import Store
        store = Store(Path(tempfile.mkdtemp()) / "t.sqlite3")
        s = Settings()
        rest = FakeRest()
        d = Discovery(s, MarketCalendar("builtin"), asyncio.Queue(), lambda x: None, rest, store)
        seeds = d.fetch_seeds(["AAA", "BBB"])
        self.assertEqual(seeds["AAA"]["prev_close"], 7.0)
        self.assertIn(38, seeds["AAA"]["baseline"])
        store.flush()
        rest.calls.clear()
        d.fetch_seeds(["AAA"])
        self.assertNotIn("/v2/stocks/bars", rest.calls)      # baseline came from SQLite
        store.close()

    def test_poll_feeds_the_shortlist(self):
        d = Discovery(Settings(), MarketCalendar("builtin"), asyncio.Queue(), lambda x: None, FakeRest())
        mv, act = d.poll_alpaca()
        d.update_source("movers", mv, 1)
        d.update_source("actives", act, 1)
        d.members = {}
        d.seed_later = lambda syms: None
        d.rebalance(1)
        self.assertEqual(set(d.order), {"UPP", "BIG"})
