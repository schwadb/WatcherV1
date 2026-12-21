"""Phase 1: the replay feed.

A recording is a JSON-lines file (optionally .gz):

    {"type": "header", "date": "2026-11-30", "start_ns": ..., "symbols": [...],
     "seeds": {"FAKEA": {"prev_close": 20.0, "baseline": {"38": 5200.0}}}}
    {"at": 1250000000, "msg": [{"T": "t", "S": "FAKEA", "p": 21.3, "s": 100, "t": "..."}]}

``at`` is nanoseconds after ``start_ns``; ``msg`` is exactly the array Alpaca
sends. The player re-sends those arrays at real speed (or 10x...), with each
trade's timestamp moved to "now", so every latency hop is measured for real.
No API keys needed.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import gzip
import json
import math
import queue
import random
import threading
import time
from pathlib import Path
from typing import Iterator

from .clock import ET, NS, format_ts_ns, parse_ts_ns
from .models import RAW, SEED


def open_text(path: Path, mode: str = "rt"):
    return gzip.open(path, mode, encoding="utf-8") if str(path).endswith(".gz") else open(path, mode, encoding="utf-8")


def read_recording(path: str | Path) -> tuple[dict, Iterator[tuple[int, list]]]:
    path = Path(path)
    f = open_text(path)
    header = json.loads(f.readline())
    if header.get("type") != "header":
        raise ValueError(f"{path} does not start with a header line")

    def lines():
        with f:
            for line in f:
                if line.strip():
                    row = json.loads(line)
                    yield row["at"], row.get("msg"), row.get("seed")
    return header, lines()


class Recorder:
    """Writes what the live stream receives, so a real session can be replayed
    later. Parsing and disk writes happen on a background thread. Put
    ``{date}`` in the path to start a new file each trading day."""

    def __init__(self, path: str | Path, symbols: list[str] | None = None, seeds: dict | None = None):
        self.template = str(path)
        self.path = Path(path)
        self.f = None
        self.day = ""
        self.start = 0
        self.symbols = symbols or []
        self.seeds = seeds or {}
        self.count = 0
        self.q: queue.Queue = queue.Queue()
        self.thread = threading.Thread(target=self._run, name="recorder", daemon=True)
        self.thread.start()

    def _open(self, day: str) -> None:
        if self.f:
            self.f.close()
        self.day = day
        self.path = Path(self.template.replace("{date}", day))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.f = open_text(self.path, "at" if self.path.exists() and "{date}" not in self.template else "wt")
        self.start = 0

    def offer(self, text: str, arrival_ns: int) -> None:
        self.q.put((text, arrival_ns))

    def add_seed(self, symbol: str, seed: dict) -> None:
        """Seeds fetched while recording are written in-line, so a replay
        starts each symbol with the same prior close and baseline."""
        self.seeds[symbol] = seed
        self.q.put(("seed", symbol, seed))

    def _run(self) -> None:
        while True:
            item = self.q.get()
            if item is None:
                break
            if item[0] == "seed":
                if self.start and self.f:
                    row = {"at": time.time_ns() - self.start, "seed": {item[1]: item[2]}}
                    self.f.write(json.dumps(row) + "\n")
                continue
            self.write(*item)

    def write(self, text: str, arrival_ns: int) -> None:
        try:
            msgs = json.loads(text)
        except ValueError:
            return
        data = [m for m in msgs if m.get("T") in ("t", "s")]
        if not data:
            return
        day = dt.datetime.fromtimestamp(arrival_ns / NS, ET).date().isoformat()
        if self.f is None or ("{date}" in self.template and day != self.day):
            self._open(day)
        if not self.start:
            self.start = arrival_ns
            self.f.write(json.dumps({"type": "header", "date": day, "start_ns": arrival_ns,
                                     "symbols": self.symbols, "seeds": self.seeds,
                                     "note": "recorded from the live stream"}) + "\n")
        self.f.write(json.dumps({"at": arrival_ns - self.start, "msg": data}, separators=(",", ":")) + "\n")
        self.count += 1

    def close(self) -> None:
        self.q.put(None)
        self.thread.join(timeout=10)
        if self.f:
            self.f.close()


class ReplayClock:
    """Maps replayed ("now") timestamps back to the recording's market time,
    so 9:30 in the recording is still 9:30 to the rules at any speed."""

    def __init__(self, orig_start: int, speed: float):
        self.orig_start = orig_start
        self.speed = speed
        self.wall_start = time.time_ns()

    def start(self) -> None:
        self.wall_start = time.time_ns()

    def wall_for(self, orig_ns: int) -> int:
        return self.wall_start + int((orig_ns - self.orig_start) / self.speed)

    def session_ns(self, wall_ns: int) -> int:
        return self.orig_start + int((wall_ns - self.wall_start) * self.speed)


class ReplayFeed:
    """Plays a recording into the engine queue (in-process)."""

    def __init__(self, path: str | Path, speed: float = 1.0, net_delay_ms: tuple[float, float] = (5, 40),
                 seed: int = 7):
        self.path = Path(path)
        self.header, self._lines = read_recording(self.path)
        self.speed = speed
        self.clock = ReplayClock(self.header["start_ns"], speed)
        self.delay = net_delay_ms
        self.rng = random.Random(seed)
        self.sent_trades = 0
        self.sent_batches = 0
        self.done = asyncio.Event()

    @property
    def symbols(self) -> list[str]:
        return self.header.get("symbols", [])

    def seed_items(self) -> list[tuple]:
        return [(SEED, sym, dict(seed, source="replay")) for sym, seed in self.header.get("seeds", {}).items()]

    def restamp(self, msgs: list, wall_ns: int) -> str:
        """Move every timestamp in the batch to the replay's "now", minus a
        simulated network delay."""
        lo, hi = self.delay
        for m in msgs:
            if "t" in m:
                orig = parse_ts_ns(m["t"])
                m["t"] = format_ts_ns(self.clock.wall_for(orig) - int(self.rng.uniform(lo, hi) * 1e6))
        return json.dumps(msgs, separators=(",", ":"))

    async def batches(self):
        """Yield (text, trade_count) on schedule."""
        clock = self.clock
        clock.start()
        n = 0
        for at, msgs, seed in self._lines:
            target = clock.wall_start + int(at / self.speed)
            wait = (target - time.time_ns()) / NS
            if wait > 0:
                await asyncio.sleep(wait)
            elif n % 50 == 0:
                await asyncio.sleep(0)
            n += 1
            if seed:
                yield None, 0, seed
                continue
            trades = sum(1 for m in msgs if m.get("T") == "t")
            yield self.restamp(msgs, target), trades, msgs

    async def play(self, queue: asyncio.Queue, health) -> None:
        for item in self.seed_items():
            queue.put_nowait(item)
        health.set_connection("replay", f"{self.path.name} at {self.speed:g}x")
        async for text, trades, extra in self.batches():
            try:
                if text is None:
                    for sym, seed in extra.items():
                        queue.put_nowait((SEED, sym, dict(seed, source="replay")))
                    continue
                queue.put_nowait((RAW, text, time.time_ns()))
                self.sent_trades += trades
                self.sent_batches += 1
            except asyncio.QueueFull:
                health.note_drop()
        self.done.set()


# ---------------------------------------------------------------- sample data

# (minutes after 9:25 ET, % from prior close) keyframes for the scripted symbols
SCRIPT = {
    "FAKEA": (20.00, 8000, [(0, 5.5), (5, 6.5), (6, 6.8), (10, 8.0), (15, 10.0), (20, 12.0), (25, 11.0)]),
    "FAKEB": (50.00, 12000, [(0, 0.0), (13, 0.3), (14, 2.0), (15, 2.2), (25, 2.0)]),
    "FAKEC": (12.00, 10000, [(0, 0.0), (5, 0.0), (11, -1.6), (13, -1.2), (17, 1.0), (25, 1.2)]),
    "FAKED": (8.00, 14000, [(0, 0.5), (5, 0.5), (10, 6.0), (15.9, 11.0), (21, 15.0), (25, 13.0)]),
    "FAKEE": (30.00, 6000, [(0, 0.0), (5, 0.0), (19, -6.5), (25, -7.0)]),
    "FAKEF": (15.00, 7000, [(0, 0.0), (25, 0.3)]),
    "FAKEG": (42.00, 5000, [(0, 0.0), (25, -0.4)]),
    "FAKEH": (5.50, 18000, [(0, 0.0), (25, 0.5)]),
    "FAKEI": (75.00, 4000, [(0, 0.0), (25, -0.2)]),
    "FAKEJ": (9.00, 9000, [(0, 0.0), (25, 0.1)]),
    "FAKEPACA": (100.0, 6000, [(0, 0.0), (25, 0.2)]),
}
HALT = ("FAKED", 16.0, 21.0)      # halted 9:41 to 9:46


def _interp(keys, minute):
    for (m0, v0), (m1, v1) in zip(keys, keys[1:]):
        if m0 <= minute <= m1:
            return v0 + (v1 - v0) * (minute - m0) / (m1 - m0)
    return keys[-1][1]


def make_sample(path: str | Path, date: str = "2026-11-30", minutes: float = 25.0, seed: int = 1,
                rate_scale: float = 1.0) -> dict:
    """Write a synthetic, deterministic session from 9:25 ET that contains one
    of every signal: a gap and new highs (FAKEA), a volume spike (FAKEB), a
    VWAP reclaim (FAKEC), a halt and resume (FAKED) and a slide from the open
    (FAKEE). Returns counts."""
    rng = random.Random(seed)
    d = dt.date.fromisoformat(date)
    start = int(dt.datetime(d.year, d.month, d.day, 9, 25, tzinfo=ET).timestamp()) * NS
    open_min = 5.0
    events = []   # (ns, msg)
    trade_id = 1
    for sym, (prev, per_min, keys) in SCRIPT.items():
        noise = 0.0
        rate = per_min / 60.0 / 150.0 * rate_scale   # trades per second (avg 150 shares)
        sec = 0.0
        while sec < minutes * 60:
            minute = sec / 60
            mult = 0.25 if minute < open_min else 1.0
            if open_min <= minute < open_min + 2:
                mult = 6.0
            if sym == "FAKEB" and 13 <= minute < 14:
                mult = 20.0
            if sym == "FAKED" and 5 <= minute < 16:
                mult = 2.0
            if sym == HALT[0] and HALT[1] <= minute < HALT[2]:
                sec = HALT[2] * 60
                continue
            sec += rng.expovariate(rate * mult)
            if sec >= minutes * 60:
                break
            minute = sec / 60
            noise = 0.9 * noise + rng.gauss(0, 0.0003)
            price = round(prev * (1 + _interp(keys, minute) / 100) * math.exp(noise), 2)
            size = max(1, int(rng.lognormvariate(4.3, 1.0)))
            cond = ["@", "I"] if size < 100 else ["@"]
            ts = start + int(sec * NS)
            events.append((ts, {"T": "t", "S": sym, "i": trade_id, "x": "V", "p": price,
                                "s": size, "t": format_ts_ns(ts), "c": cond, "z": "A"}))
            trade_id += 1
    sym, h0, h1 = HALT
    for minute, code, text in ((h0, "H", "Trading Halt"), (h1, "T", "Trading Resumption")):
        ts = start + int(minute * 60 * NS)
        events.append((ts, {"T": "s", "S": sym, "sc": code, "sm": text, "rc": "LUDP",
                            "rm": "Volatility Trading Pause", "t": format_ts_ns(ts), "z": "C"}))
    events.sort(key=lambda e: e[0])

    seeds = {}
    for s, (prev, per_min, _) in SCRIPT.items():
        # usual shares per minute by 15-minute bucket; the open is busier
        seeds[s] = {"prev_close": prev, "baseline": {"37": per_min * 0.3, "38": per_min * 2.5,
                                                     "39": per_min * 1.5, "40": per_min}}
    header = {"type": "header", "date": date, "start_ns": start, "symbols": list(SCRIPT),
              "seeds": seeds, "note": "synthetic demo session (not real market data)"}
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    batches = 0
    with open_text(path, "wt") as f:
        f.write(json.dumps(header) + "\n")
        batch, batch_slot, batch_t = [], None, 0
        for ts, msg in events:
            slot = ts // (50 * 1_000_000)       # group messages within 50 ms, like Alpaca does
            if batch and slot != batch_slot:
                f.write(json.dumps({"at": batch_t - start, "msg": batch}, separators=(",", ":")) + "\n")
                batches += 1
                batch = []
            if not batch:
                batch_t = ts
            batch.append(msg)
            batch_slot = slot
        if batch:
            f.write(json.dumps({"at": batch_t - start, "msg": batch}, separators=(",", ":")) + "\n")
            batches += 1
    trades = sum(1 for _, m in events if m["T"] == "t")
    return {"path": str(path), "trades": trades, "batches": batches, "symbols": len(SCRIPT)}
