"""Phase 3: the live stream.

One websocket connection to Alpaca's market-data stream: log in, subscribe,
and put every message on the engine queue with its arrival time. Nothing
else happens on this path, so the reader never falls behind and Alpaca never
disconnects us as a slow client.

Reconnects automatically with growing delays and resubscribes. Most Alpaca
accounts get ONE connection per feed, so the scanner owns it; any other part
of SentinelBot that wants live prices should read them from the scanner.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import time

from .config import Settings
from .health import Health
from .models import RAW

log = logging.getLogger(__name__)

try:
    import websockets
    from websockets.asyncio.client import connect as ws_connect
except ImportError:  # pragma: no cover - explained at start-up
    websockets = None
    ws_connect = None


class FatalStreamError(Exception):
    """A problem that retrying will not fix (bad keys, feed not in your plan)."""


ERRORS = {
    401: "not authenticated",
    402: "auth failed: check APCA_API_KEY_ID and APCA_API_SECRET_KEY",
    403: "already authenticated",
    404: "auth timeout",
    405: "symbol limit exceeded",
    406: "connection limit exceeded: another program is already using this account's "
         "stream connection. If SentinelBot opens its own market-data stream, move it into "
         "the scanner (or stop it) so the scanner can own the one connection",
    407: "slow client: the scanner read messages too slowly and Alpaca disconnected it",
    409: "insufficient subscription: your Alpaca plan does not include this feed",
    410: "invalid subscribe action for this feed",
}
FATAL = {402, 409}


class AlpacaStream:
    def __init__(self, settings: Settings, health: Health, queue: asyncio.Queue, recorder=None):
        if ws_connect is None:
            raise RuntimeError("the live stream needs the 'websockets' package: pip install -r requirements.txt")
        self.settings = settings
        self.health = health
        self.queue = queue
        self.recorder = recorder
        self.url = settings.stream_url
        self.max_symbols = settings.max_symbols
        self.all_symbols = settings.stream.universe == "all"
        self.statuses = settings.stream.statuses
        self.desired: list[str] = ["FAKEPACA"] if settings.stream.feed == "test" else []
        self.confirmed: set[str] = set()
        self.ws = None
        self.lock = asyncio.Lock()
        self.last_error = ""
        self.connects = 0

    # ------------------------------------------------------------ subscriptions
    def set_desired(self, symbols: list[str]) -> None:
        """Called by the shortlist manager. Best symbols first."""
        if self.settings.stream.feed == "test":
            symbols = ["FAKEPACA"]
        self.desired = list(dict.fromkeys(symbols))[: self.max_symbols]
        if self.ws is not None:
            asyncio.get_running_loop().create_task(self.sync())

    async def sync(self) -> None:
        async with self.lock:
            ws = self.ws
            if ws is None:
                return
            want = {"*"} if self.all_symbols else set(self.desired)
            remove = sorted(self.confirmed - want)
            add = sorted(want - self.confirmed)
            try:
                # unsubscribe first so we never ask for more than the cap
                if remove:
                    await ws.send(json.dumps(self._action("unsubscribe", remove)))
                if add:
                    await ws.send(json.dumps(self._action("subscribe", add)))
            except Exception as exc:  # noqa: BLE001 - the reader loop handles reconnects
                log.debug("subscription update failed: %s", exc)
                return
            self.confirmed = (self.confirmed - set(remove)) | set(add)

    def _action(self, action: str, symbols: list[str]) -> dict:
        msg = {"action": action, "trades": symbols}
        if self.statuses:
            msg["statuses"] = symbols
        return msg

    def on_control(self, m: dict) -> None:
        """Engine forwards non-trade messages here."""
        t = m.get("T")
        if t == "subscription":
            self.confirmed = set(m.get("trades") or [])
            log.info("subscribed to %d symbols", len(self.confirmed))
        elif t == "error":
            code = m.get("code")
            text = ERRORS.get(code, m.get("msg", "unknown error"))
            self.last_error = f"{code} {text}"
            if code == 405:
                # the server keeps the old subscriptions; trim our wish list and resync
                self.max_symbols = max(1, min(self.max_symbols, len(self.confirmed) or 1))
                self.desired = self.desired[: self.max_symbols]
            elif code == 410 and self.statuses:
                self.statuses = False
                log.warning("feed rejected the statuses channel; continuing with trades only")
                asyncio.get_running_loop().create_task(self.sync())
            self.health.emit("stream_error", "warn", f"Alpaca stream error {code}: {text}")

    # ------------------------------------------------------------ connection
    async def _recv_json(self, ws, timeout: float = 10.0) -> list:
        raw = await asyncio.wait_for(ws.recv(), timeout)
        data = json.loads(raw)
        return data if isinstance(data, list) else [data]

    async def _handshake(self, ws) -> None:
        for m in await self._recv_json(ws):             # [{"T":"success","msg":"connected"}]
            if m.get("T") == "error":
                self._raise(m)
        s = self.settings.secrets
        await ws.send(json.dumps({"action": "auth", "key": s.alpaca_key, "secret": s.alpaca_secret}))
        while True:
            for m in await self._recv_json(ws):
                if m.get("T") == "error":
                    self._raise(m)
                if m.get("T") == "success" and m.get("msg") == "authenticated":
                    return

    def _raise(self, m: dict) -> None:
        code = m.get("code")
        text = f"{code} {ERRORS.get(code, m.get('msg', ''))}"
        if code in FATAL:
            raise FatalStreamError(text)
        raise ConnectionError(text)

    async def run(self) -> None:
        delay = 1.0
        while True:
            detail = ""
            self.health.set_connection("connecting" if not self.connects else "reconnecting", self.last_error)
            try:
                local = self.url.startswith("ws://localhost") or self.url.startswith("ws://127.")
                async with ws_connect(self.url, proxy=None if local else True, ping_interval=20,
                                      ping_timeout=20, max_size=None, open_timeout=15) as ws:
                    await self._handshake(ws)
                    self.connects += 1
                    self.confirmed = set()
                    self.ws = ws
                    self.last_error = ""
                    self.health.set_connection("connected", self.url.rsplit("/", 1)[-1])
                    delay = 1.0
                    await self.sync()
                    await self._read(ws)
            except FatalStreamError as exc:
                self.ws = None
                self.health.set_connection("stopped", str(exc))
                raise
            except asyncio.CancelledError:
                self.ws = None
                raise
            except Exception as exc:  # noqa: BLE001 - any network failure means reconnect
                detail = str(exc) or type(exc).__name__
            self.ws = None
            if "406" in detail or "406" in self.last_error:
                delay = max(delay, 30.0)       # someone else holds the connection; do not hammer
            self.last_error = detail or self.last_error or "connection closed"
            self.health.set_connection("reconnecting", self.last_error)
            await asyncio.sleep(delay * random.uniform(0.8, 1.2))
            delay = min(delay * 2, self.settings.stream.reconnect_max_seconds)

    async def _read(self, ws) -> None:
        put = self.queue.put_nowait
        rec = self.recorder
        health = self.health
        async for raw in ws:
            arrival = time.time_ns()
            try:
                put((RAW, raw, arrival))
            except asyncio.QueueFull:
                health.note_drop()
            if rec is not None:
                rec.offer(raw, arrival)
