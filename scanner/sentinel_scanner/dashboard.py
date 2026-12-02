"""The live scanner tab.

A tiny web server (Python's built-in asyncio, no framework). The browser
opens ONE connection to /events and the scanner pushes alerts down it the
moment they fire (Server-Sent Events), instead of the page refreshing on a
timer. Once a second it also pushes a status update: health, latency per
hop and the shortlist.

Routes:  /  (the page)   /events  (the push stream)   /api/status   /api/alerts
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from importlib import resources
from typing import Callable

from .alerts import AlertBus
from .models import Signal

log = logging.getLogger(__name__)


class Client:
    def __init__(self, writer: asyncio.StreamWriter):
        self.writer = writer
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=1000)


class DashboardServer:
    def __init__(self, host: str, port: int, bus: AlertBus, status: Callable[[], dict]):
        self.host, self.port = host, port
        self.bus = bus
        self.status = status
        self.clients: set[Client] = set()
        self.server: asyncio.base_events.Server | None = None
        self.page = resources.files(__package__).joinpath("static/scanner.html").read_bytes()
        bus.push.append(self.push_alert)
        bus.updates.append(self.push_update)

    # ------------------------------------------------------------ pushing
    def _broadcast(self, item) -> None:
        for c in list(self.clients):
            try:
                c.queue.put_nowait(item)
            except asyncio.QueueFull:          # a stuck browser tab must not grow memory
                self._drop(c)

    def push_alert(self, sig: Signal) -> None:
        self._broadcast(("alert", sig))

    def push_update(self, sig: Signal, what: str) -> None:
        self._broadcast(("update", sig))

    def _drop(self, c: Client) -> None:
        self.clients.discard(c)
        try:
            c.writer.close()
        except Exception:  # noqa: BLE001
            pass

    async def _status_loop(self) -> None:
        while True:
            await asyncio.sleep(1.0)
            if self.clients:
                try:
                    self._broadcast(("status", self.status()))
                except Exception:  # noqa: BLE001
                    log.exception("status snapshot failed")

    # ------------------------------------------------------------ server
    async def start(self) -> None:
        self.server = await asyncio.start_server(self._handle, self.host, self.port)
        self._task = asyncio.create_task(self._status_loop())
        log.info("scanner dashboard on http://%s:%s", self.host, self.port)

    async def stop(self) -> None:
        for c in list(self.clients):
            self._drop(c)
        if self.server:
            self.server.close()
        self._task.cancel()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError):
            writer.close()
            return
        line = head.split(b"\r\n", 1)[0].decode("latin-1")
        parts = line.split()
        path = parts[1].split("?", 1)[0] if len(parts) >= 2 else "/"
        try:
            if path == "/events":
                await self._events(writer)
                return
            if path == "/":
                await self._send(writer, 200, "text/html; charset=utf-8", self.page)
            elif path == "/api/status":
                await self._send_json(writer, self.status())
            elif path == "/api/alerts":
                await self._send_json(writer, [s.to_dict() for s in self.bus.recent])
            else:
                await self._send(writer, 404, "text/plain", b"not found")
        except ConnectionError:
            pass
        finally:
            if path != "/events":
                writer.close()

    async def _send(self, writer, code: int, ctype: str, body: bytes) -> None:
        reason = {200: "OK", 404: "Not Found"}.get(code, "OK")
        writer.write(f"HTTP/1.1 {code} {reason}\r\nContent-Type: {ctype}\r\n"
                     f"Content-Length: {len(body)}\r\nCache-Control: no-store\r\n"
                     f"Connection: close\r\n\r\n".encode() + body)
        await writer.drain()

    async def _send_json(self, writer, data) -> None:
        await self._send(writer, 200, "application/json", json.dumps(data).encode())

    async def _events(self, writer: asyncio.StreamWriter) -> None:
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
                     b"Cache-Control: no-store\r\nConnection: keep-alive\r\n"
                     b"X-Accel-Buffering: no\r\n\r\n")
        client = Client(writer)
        # catch the page up: status and the most recent alerts
        hello = {"status": self.status(), "alerts": [s.to_dict() for s in self.bus.recent]}
        writer.write(_frame("hello", hello))
        await writer.drain()
        self.clients.add(client)
        try:
            while True:
                try:
                    kind, item = await asyncio.wait_for(client.queue.get(), 15)
                except asyncio.TimeoutError:
                    writer.write(b": keep-alive\n\n")
                    await writer.drain()
                    continue
                if kind == "alert":
                    writer.write(_frame("alert", item.to_dict()))
                    await writer.drain()
                    self.bus.mark_dashboard(item, time.time_ns())
                elif kind == "update":
                    writer.write(_frame("update", item.to_dict()))
                    await writer.drain()
                else:
                    writer.write(_frame(kind, item))
                    await writer.drain()
        except (ConnectionError, asyncio.CancelledError, RuntimeError):
            pass
        finally:
            self._drop(client)


def _frame(event: str, data) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n".encode()
