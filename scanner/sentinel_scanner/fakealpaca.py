"""A stand-in for Alpaca's stream server, for testing with no keys.

It speaks the same protocol (connected -> auth -> subscribe/unsubscribe),
enforces the symbol cap (error 405) and the one-connection limit (error 406),
and plays a recording to whichever client is logged in, sending only the
symbols that client subscribed to. ``drop_every`` closes the connection on
a timer, to prove reconnect-and-resubscribe works.

    python -m sentinel_scanner fake-alpaca data/demo_session.jsonl.gz --port 8766
    # then in scanner.toml:  [stream] url = "ws://localhost:8766"
"""
from __future__ import annotations

import asyncio
import json
import logging

from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

from .replay import ReplayFeed

log = logging.getLogger(__name__)


class FakeAlpaca:
    def __init__(self, recording: str, speed: float = 1.0, max_symbols: int = 30,
                 drop_every: float = 0.0, loop_forever: bool = False):
        self.recording = recording
        self.speed = speed
        self.max_symbols = max_symbols
        self.drop_every = drop_every
        self.loop_forever = loop_forever
        self.client = None            # the one logged-in connection
        self.subs: set[str] = set()
        self.statuses: set[str] = set()
        self.sent_trades = 0
        self.connections = 0
        self.finished = asyncio.Event()
        self.subscribed = asyncio.Event()
        self.feed: ReplayFeed | None = None
        self.on_start = None          # called with the feed when playback starts

    async def handler(self, ws) -> None:
        self.connections += 1
        await ws.send(json.dumps([{"T": "success", "msg": "connected"}]))
        authed = False
        try:
            async for raw in ws:
                try:
                    m = json.loads(raw)
                except ValueError:
                    await ws.send(json.dumps([{"T": "error", "code": 400, "msg": "invalid syntax"}]))
                    continue
                action = m.get("action")
                if action == "auth":
                    if m.get("key") == "bad":
                        await ws.send(json.dumps([{"T": "error", "code": 402, "msg": "auth failed"}]))
                        return
                    if self.client is not None and self.client is not ws:
                        await ws.send(json.dumps([{"T": "error", "code": 406, "msg": "connection limit exceeded"}]))
                        return
                    self.client, authed = ws, True
                    self.subs, self.statuses = set(), set()
                    await ws.send(json.dumps([{"T": "success", "msg": "authenticated"}]))
                elif not authed:
                    await ws.send(json.dumps([{"T": "error", "code": 401, "msg": "not authenticated"}]))
                elif action in ("subscribe", "unsubscribe"):
                    trades = set(m.get("trades") or [])
                    statuses = set(m.get("statuses") or [])
                    if action == "subscribe":
                        if len(self.subs | trades) > self.max_symbols:
                            await ws.send(json.dumps([{"T": "error", "code": 405, "msg": "symbol limit exceeded"}]))
                            continue
                        self.subs |= trades
                        self.statuses |= statuses
                        self.subscribed.set()
                    else:
                        self.subs -= trades
                        self.statuses -= statuses
                    await ws.send(json.dumps([{"T": "subscription", "trades": sorted(self.subs), "quotes": [],
                                               "bars": [], "statuses": sorted(self.statuses)}]))
        except ConnectionClosed:
            pass
        finally:
            if self.client is ws:
                self.client = None

    async def player(self) -> None:
        await self.subscribed.wait()      # start the recording once someone is listening
        while True:
            feed = ReplayFeed(self.recording, self.speed)
            feed.clock.start()
            self.feed = feed
            if self.on_start:
                self.on_start(feed)
            async for text, _, msgs in feed.batches():
                ws = self.client
                if ws is None or text is None:
                    continue
                every = "*" in self.subs
                out = [m for m in msgs if (m.get("T") == "t" and (every or m["S"] in self.subs))
                       or (m.get("T") == "s" and ("*" in self.statuses or m["S"] in self.statuses))]
                if not out:
                    continue
                try:
                    await ws.send(json.dumps(out, separators=(",", ":")))
                    self.sent_trades += sum(1 for m in out if m["T"] == "t")
                except Exception:  # noqa: BLE001 - client went away; keep playing
                    pass
            self.finished.set()
            if not self.loop_forever:
                return

    async def dropper(self) -> None:
        while True:
            await asyncio.sleep(self.drop_every)
            if self.client is not None:
                log.info("fake server: dropping the connection on purpose")
                await self.client.close()

    async def serve(self, host: str = "127.0.0.1", port: int = 8766, ready: asyncio.Event | None = None) -> None:
        async with serve(self.handler, host, port, max_size=None):
            if ready:
                ready.set()
            tasks = [asyncio.create_task(self.player())]
            if self.drop_every:
                tasks.append(asyncio.create_task(self.dropper()))
            try:
                await asyncio.Event().wait()
            finally:
                for t in tasks:
                    t.cancel()
