"""Phase 2: the engine and the six signals."""
import unittest

from sentinel_scanner.clock import MarketCalendar, format_ts_ns, parse_ts_ns
from sentinel_scanner.config import Settings
from sentinel_scanner.latency import Histogram

from helpers import Bench, at, trade


class Timestamps(unittest.TestCase):
    def test_nanoseconds_survive(self):
        s = "2026-11-30T14:30:00.123456789Z"
        self.assertEqual(format_ts_ns(parse_ts_ns(s)), s)
        self.assertEqual(parse_ts_ns("2026-11-30T14:30:00Z") + 5_000_000, parse_ts_ns("2026-11-30T14:30:00.005Z"))
        self.assertEqual(parse_ts_ns("2026-11-30T09:30:00-05:00"), parse_ts_ns("2026-11-30T14:30:00Z"))


class Calendar(unittest.TestCase):
    def test_days(self):
        cal = MarketCalendar("builtin")
        self.assertEqual(cal.session_for(at("10:00:00")).phase(at("10:00:00")), "regular")
        self.assertEqual(cal.session_for(at("08:00:00")).phase(at("08:00:00")), "pre")
        self.assertEqual(cal.session_for(at("03:00:00")).phase(at("03:00:00")), "closed")
        import datetime as dt
        self.assertFalse(cal.session_on(dt.date(2026, 11, 26)).trading)      # Thanksgiving
        self.assertFalse(cal.session_on(dt.date(2026, 11, 29)).trading)      # Sunday
        early = cal.session_on(dt.date(2026, 11, 27))
        self.assertEqual(early.phase(at("13:30:00", dt.date(2026, 11, 27))), "post")

    def test_alpaca_days_mark_holidays(self):
        import datetime as dt
        cal = MarketCalendar("alpaca", {"2026-11-27": ("09:30", "13:00"), "2026-11-30": ("09:30", "16:00")})
        self.assertFalse(cal.session_on(dt.date(2026, 11, 28)).trading)
        self.assertTrue(cal.session_on(dt.date(2026, 11, 30)).trading)


class Latency(unittest.TestCase):
    def test_percentiles_are_close(self):
        h = Histogram()
        for i in range(1, 1001):
            h.add_ns(i * 1_000_000)           # 1..1000 ms
        self.assertAlmostEqual(h.percentile_ms(50), 500, delta=30)
        self.assertAlmostEqual(h.percentile_ms(95), 950, delta=50)
        h.add_ns(-5)
        self.assertEqual(h.negatives, 1)


class Signals(unittest.TestCase):
    def setUp(self):
        self.b = Bench(now=at("09:00:00"))
        self.b.seed("ABC", prev_close=10.0, baseline={"38": 1000.0, "39": 1000.0, "40": 1000.0})

    def test_gap_on_first_regular_trade(self):
        b = self.b
        self.assertEqual(b.send(trade("ABC", 10.9, 100, at("09:10:00"))), [])   # pre-market: no rules
        self.assertEqual(b.send(trade("ABC", 10.5, 100, at("09:30:01"))), ["gap_up"])
        self.assertEqual(b.send(trade("ABC", 10.6, 100, at("09:30:02"))), [])   # only once

    def test_new_high_after_warmup(self):
        b = self.b
        b.send(trade("ABC", 10.0, 100, at("09:30:01")))
        self.assertEqual(b.send(trade("ABC", 10.2, 100, at("09:32:00"))), [])   # warm-up
        self.assertEqual(b.send(trade("ABC", 10.3, 100, at("09:36:00"))), ["new_high"])
        self.assertEqual(b.send(trade("ABC", 10.25, 100, at("09:36:01"))), [])

    def test_out_of_sequence_print_does_not_count(self):
        b = self.b
        b.send(trade("ABC", 10.0, 100, at("09:30:01")))
        self.assertEqual(b.send(trade("ABC", 11.0, 100, at("09:36:00"), ["Z"])), [])
        self.assertEqual(b.engine.states["ABC"].high, 10.0)

    def test_volume_spike_and_rearm(self):
        b = self.b
        b.send(trade("ABC", 10.0, 100, at("09:40:00")))
        self.assertEqual(b.send(trade("ABC", 10.0, 6000, at("09:40:30"))), ["volume_spike"])
        self.assertEqual(b.send(trade("ABC", 10.0, 6000, at("09:40:40"))), [])   # still in the burst
        b.send(trade("ABC", 10.0, 10, at("09:43:00")))                          # quiet again: re-arms
        self.assertEqual(b.send(trade("ABC", 10.0, 9000, at("09:43:10"))), ["volume_spike"])

    def test_change_from_open_steps(self):
        b = self.b
        b.send(trade("ABC", 10.0, 100, at("09:30:01")))
        self.assertIn("open_up", b.send(trade("ABC", 10.55, 100, at("09:31:00"))))
        self.assertNotIn("open_up", b.send(trade("ABC", 10.6, 100, at("09:31:01"))))
        self.assertIn("open_up", b.send(trade("ABC", 11.05, 100, at("09:32:00"))))   # 10% step
        self.assertIn("open_down", b.send(trade("ABC", 9.45, 100, at("09:33:00"))))

    def test_vwap_reclaim(self):
        b = self.b
        b.send(trade("ABC", 10.0, 1000, at("09:30:01")))
        b.send(trade("ABC", 9.80, 100, at("09:36:00")))          # clearly below VWAP: armed
        kinds = b.send(trade("ABC", 10.01, 100, at("09:37:00")))
        self.assertIn("vwap_reclaim", kinds)

    def test_halt_suppresses_and_resume(self):
        b = self.b
        b.send(trade("ABC", 10.0, 100, at("09:30:01")))
        halt = {"T": "s", "S": "ABC", "sc": "H", "sm": "Trading Halt", "t": trade("ABC", 0, 0, at("09:40:00"))["t"]}
        self.assertEqual(b.send(halt), ["halt"])
        self.assertEqual(b.send(trade("ABC", 12.0, 100, at("09:40:30"))), [])     # suppressed while halted
        resume = dict(halt, sc="T", sm="Trading Resumption", t=trade("ABC", 0, 0, at("09:45:00"))["t"])
        self.assertEqual(b.send(resume), ["resume"])

    def test_joining_mid_session_without_seed_is_not_trusted(self):
        b = Bench(now=at("11:00:00"))
        b.send(trade("XYZ", 5.0, 100, at("11:00:00")))
        self.assertEqual(b.send(trade("XYZ", 5.5, 100, at("11:00:01"))), [])     # no fake "new high"
        b.seed("XYZ", prev_close=4.0, open=4.8, high=5.6, vwap=5.1, volume=100000)
        self.assertIn("new_high", b.send(trade("XYZ", 5.7, 100, at("11:00:02"))))

    def test_latency_hops_recorded(self):
        b = self.b
        b.send(trade("ABC", 10.0, 100, at("09:30:01")), arrival=at("09:30:01") + 80_000_000)
        total = b.latency.total
        self.assertEqual(total["engine"].n, 1)
        self.assertAlmostEqual(total["exchange_to_arrival"].percentile_ms(50), 80, delta=5)

    def test_next_day_resets(self):
        import datetime as dt
        b = self.b
        b.send(trade("ABC", 10.0, 100, at("09:30:01")))
        b.send(trade("ABC", 11.0, 100, at("15:59:00")))
        tue = dt.date(2026, 12, 1)
        b.send(trade("ABC", 11.1, 100, at("08:00:00", tue)))
        st = b.engine.states["ABC"]
        self.assertEqual(st.prev_close, 11.0)
        self.assertEqual(st.high, 0.0)
        self.assertTrue(st.watched_before_open)


class Settings_(unittest.TestCase):
    def test_checks(self):
        s = Settings()
        s.stream.universe = "all"
        self.assertTrue(any("sip" in p for p in s.check()))
        s.stream.feed = "sip"
        self.assertEqual(s.check(), [])


if __name__ == "__main__":
    unittest.main()
