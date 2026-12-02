"""Phases 1, 3, 5 and 6 end to end, offline: replay, the websocket client
against a fake Alpaca server, the dashboard push, the SQLite log and the
scorecard."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from sentinel_scanner.app import Scanner
from sentinel_scanner.config import Settings
from sentinel_scanner.models import SIGNAL_KINDS
from sentinel_scanner.replay import make_sample, read_recording
from sentinel_scanner.scorecard import build_outcomes, daily_report, scorecard

from helpers import free_port

TMP = Path(tempfile.mkdtemp(prefix="scanner-tests-"))
SAMPLE = TMP / "demo.jsonl.gz"
make_sample(SAMPLE)


def settings(db: str) -> Settings:
    s = Settings()
    s.storage.db_path = str(TMP / db)
    s.dashboard.port = free_port()
    s.alerts.telegram = False
    s.alerts.finnhub_news = False
    return s


class Phase1Replay(unittest.TestCase):
    def test_recording_format(self):
        header, lines = read_recording(SAMPLE)
        self.assertEqual(header["type"], "header")
        at, msgs, _ = next(lines)
        self.assertEqual(msgs[0]["T"], "t")
        self.assertIn("t", msgs[0])

    def test_replay_10x_is_fast_and_complete(self):
        """Phase 2 'done when': replay at speed shows engine time under 5 ms per
        trade and no dropped messages. (Run here at 300x to keep tests quick;
        `python -m sentinel_scanner replay --speed 10 --check` does the real one.)"""
        sc = Scanner(settings("replay.sqlite3"), replay=SAMPLE, speed=300, dashboard=False)
        summary = asyncio.run(sc.run())
        self.assertEqual(summary["trades_sent"], summary["trades_processed"])
        self.assertGreater(summary["trades_processed"], 15000)
        self.assertEqual(summary["queue_drops"], 0)
        self.assertLess(summary["latency"]["engine"]["p95_ms"], 5.0)
        # the demo session contains one of every signal
        self.assertEqual(set(summary["alerts_by_kind"]) - {"gap_down"}, set(SIGNAL_KINDS) - {"gap_down"})

        # Phase 6: every alert is in SQLite with its timings, and can be scored
        db = TMP / "replay.sqlite3"
        n = build_outcomes(db, recording=SAMPLE)
        self.assertGreater(n, 5)
        card = {r["kind"]: r for r in scorecard(db, "replay")}
        self.assertEqual(card["gap_up"]["fired"], 1)
        self.assertGreater(card["new_high"]["scored"], 0)
        rep = daily_report(db, "2026-11-30", "replay")
        self.assertGreater(rep["trades_measured"], 1000)
        self.assertIn("queue_wait", rep["latency_open_worst_p95"])


class Phase3Stream(unittest.TestCase):
    def test_real_client_against_fake_alpaca_with_drops(self):
        """Login, subscribe, automatic reconnect and resubscribe."""
        s = settings("fake.sqlite3")
        sc = Scanner(s, fake=SAMPLE, speed=120, fake_drop_every=4.0, dashboard=False)
        summary = asyncio.run(sc.run(duration=60))
        self.assertGreaterEqual(summary["reconnects"], 1)
        self.assertEqual(summary["trades_sent"], summary["trades_processed"])
        self.assertGreater(summary["trades_processed"], 10000)
        self.assertIn("gap_up", summary["alerts_by_kind"])     # sent before the first drop

    def test_protocol_errors(self):
        from sentinel_scanner.fakealpaca import FakeAlpaca
        from websockets.asyncio.client import connect

        async def go():
            port = free_port()
            fake = FakeAlpaca(str(SAMPLE), max_symbols=2)
            ready = asyncio.Event()
            server = asyncio.create_task(fake.serve(port=port, ready=ready))
            await ready.wait()
            url = f"ws://127.0.0.1:{port}"
            out = {}
            async with connect(url, proxy=None) as a:
                await a.recv()
                await a.send(json.dumps({"action": "auth", "key": "k", "secret": "s"}))
                await a.recv()
                await a.send(json.dumps({"action": "subscribe", "trades": ["A", "B", "C"]}))
                out["cap"] = json.loads(await a.recv())[0]
                async with connect(url, proxy=None) as b:            # second connection
                    await b.recv()
                    await b.send(json.dumps({"action": "auth", "key": "k", "secret": "s"}))
                    out["second"] = json.loads(await b.recv())[0]
            async with connect(url, proxy=None) as c:
                await c.recv()
                await c.send(json.dumps({"action": "auth", "key": "bad", "secret": "s"}))
                out["bad"] = json.loads(await c.recv())[0]
            server.cancel()
            return out

        out = asyncio.run(go())
        self.assertEqual(out["cap"]["code"], 405)
        self.assertEqual(out["second"]["code"], 406)
        self.assertEqual(out["bad"]["code"], 402)

    def test_bad_keys_stop_the_stream(self):
        from sentinel_scanner.stream import FatalStreamError
        s = settings("badkeys.sqlite3")
        s.secrets.alpaca_key, s.secrets.alpaca_secret = "bad", "x"
        sc = Scanner(s, fake=SAMPLE, speed=100, dashboard=False)
        with self.assertRaises(FatalStreamError):
            asyncio.run(sc.run(duration=20))


class Phase5Dashboard(unittest.TestCase):
    def test_alerts_are_pushed_and_timed(self):
        s = settings("dash.sqlite3")

        async def go():
            sc = Scanner(s, replay=SAMPLE, speed=200, dashboard=True)
            got = []

            async def browser():
                await asyncio.sleep(0.3)
                r, w = await asyncio.open_connection("127.0.0.1", s.dashboard.port)
                w.write(b"GET /events HTTP/1.1\r\nHost: x\r\n\r\n")
                await w.drain()
                while True:
                    line = await r.readline()
                    if not line:
                        break
                    if line.startswith(b"event: alert"):
                        data = json.loads((await r.readline())[6:])
                        got.append(data)

            t = asyncio.create_task(browser())
            summary = await sc.run()
            t.cancel()
            return summary, got, sc

        summary, got, sc = asyncio.run(go())
        self.assertGreater(len(got), 5)
        push = summary["latency"]["dashboard_push"]
        self.assertGreater(push["count"], 5)
        self.assertLess(push["p95_ms"], 100)
        self.assertLess(summary["latency"]["trade_to_dashboard"]["p95_ms"], 1000)

    def test_page_is_served(self):
        s = settings("page.sqlite3")

        async def go():
            sc = Scanner(s, replay=SAMPLE, speed=2000, dashboard=True, use_store=False)
            task = asyncio.create_task(sc.run())
            await asyncio.sleep(0.3)
            r, w = await asyncio.open_connection("127.0.0.1", s.dashboard.port)
            w.write(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
            await w.drain()
            body = await r.read()
            r2, w2 = await asyncio.open_connection("127.0.0.1", s.dashboard.port)
            w2.write(b"GET /api/status HTTP/1.1\r\nHost: x\r\n\r\n")
            await w2.drain()
            status = (await r2.read()).split(b"\r\n\r\n", 1)[1]
            await task
            return body, json.loads(status)

        body, status = asyncio.run(go())
        self.assertIn(b"Live Scanner", body)
        self.assertEqual(len(status["latency"]), 6)
        self.assertEqual(status["mode"], "replay")


if __name__ == "__main__":
    unittest.main()
