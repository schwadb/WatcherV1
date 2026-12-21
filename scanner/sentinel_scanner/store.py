"""SQLite log of every alert (with its timings), health events, a per-minute
latency summary, and the usual-volume baselines.

All writes go through one background thread, so a slow disk can never stall
the engine. Reads (scorecard, reports) open their own connection.
"""
from __future__ import annotations

import logging
import queue
import sqlite3
import threading
from contextlib import closing
from pathlib import Path

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS alerts (
    id            INTEGER PRIMARY KEY,
    session_date  TEXT NOT NULL,
    symbol        TEXT NOT NULL,
    kind          TEXT NOT NULL,
    direction     INTEGER NOT NULL,
    price         REAL,
    detail        TEXT,
    trade_ns      INTEGER,      -- the trade's own timestamp
    session_ns    INTEGER,      -- market time of the trade (same as trade_ns unless replaying)
    arrival_ns    INTEGER,
    dequeue_ns    INTEGER,
    signal_ns     INTEGER,
    dashboard_ns  INTEGER,
    telegram_ns   INTEGER,
    late          INTEGER DEFAULT 0,
    data_gap      INTEGER DEFAULT 0,
    news          TEXT DEFAULT '',
    feed          TEXT,
    mode          TEXT          -- live / replay
);
CREATE INDEX IF NOT EXISTS alerts_day ON alerts(session_date);
CREATE TABLE IF NOT EXISTS events (
    ts_ns   INTEGER NOT NULL,
    event   TEXT NOT NULL,
    level   TEXT NOT NULL,
    text    TEXT,
    mode    TEXT
);
CREATE TABLE IF NOT EXISTS latency_minutes (
    minute_ns   INTEGER NOT NULL,    -- market time at the start of the minute
    hop         TEXT NOT NULL,
    count       INTEGER,
    p50_ms      REAL,
    p95_ms      REAL,
    p99_ms      REAL,
    max_ms      REAL,
    mode        TEXT,
    PRIMARY KEY (minute_ns, hop, mode)
);
CREATE TABLE IF NOT EXISTS baselines (
    symbol      TEXT NOT NULL,
    feed        TEXT NOT NULL,
    bucket      INTEGER NOT NULL,    -- 15-minute slot of the ET day (38 = 9:30-9:45)
    per_min     REAL NOT NULL,       -- usual shares per minute in that slot
    days        INTEGER NOT NULL,
    updated     TEXT NOT NULL,       -- ET date the baseline was computed
    PRIMARY KEY (symbol, feed, bucket)
);
CREATE TABLE IF NOT EXISTS outcomes (
    alert_id    INTEGER PRIMARY KEY,
    ret_1m      REAL, ret_5m REAL, ret_15m REAL, ret_30m REAL,
    mfe_15m     REAL, mae_15m REAL,
    source      TEXT
);
"""

_STOP = object()


def connect(path: str | Path) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    conn.row_factory = sqlite3.Row
    return conn


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        connect(self.path).close()          # create tables up front
        self.q: queue.Queue = queue.Queue()
        self.thread = threading.Thread(target=self._run, name="sqlite-writer", daemon=True)
        self.thread.start()

    # ------------------------------------------------------------ writer
    def _run(self) -> None:
        conn = connect(self.path)
        while True:
            item = self.q.get()
            if item is _STOP:
                break
            batch = [item]
            while True:                     # write whatever is waiting in one transaction
                try:
                    nxt = self.q.get_nowait()
                except queue.Empty:
                    break
                if nxt is _STOP:
                    self.q.put(_STOP)
                    break
                batch.append(nxt)
            try:
                with conn:
                    for sql, args in batch:
                        conn.execute(sql, args)
            except sqlite3.Error:
                log.exception("SQLite write failed")
            for _ in batch:
                self.q.task_done()
        conn.close()

    def execute(self, sql: str, args=()) -> None:
        self.q.put((sql, args))

    def flush(self) -> None:
        self.q.join()

    def close(self) -> None:
        self.q.put(_STOP)
        self.thread.join(timeout=10)

    # ------------------------------------------------------------ helpers
    def add_alert(self, sig, session_date: str, feed: str, mode: str) -> None:
        self.execute(
            "INSERT INTO alerts (id, session_date, symbol, kind, direction, price, detail, trade_ns,"
            " session_ns, arrival_ns, dequeue_ns, signal_ns, late, data_gap, feed, mode)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (sig.id, session_date, sig.symbol, sig.kind, sig.direction, sig.price, sig.detail,
             sig.trade_ns, sig.session_ns, sig.arrival_ns, sig.dequeue_ns, sig.signal_ns,
             int(sig.late), int(sig.data_gap), feed, mode))

    def set_alert(self, alert_id: int, **fields) -> None:
        cols = ", ".join(f"{k} = ?" for k in fields)
        self.execute(f"UPDATE alerts SET {cols} WHERE id = ?", (*fields.values(), alert_id))

    def add_event(self, ts_ns: int, event: str, level: str, text: str, mode: str) -> None:
        self.execute("INSERT INTO events VALUES (?,?,?,?,?)", (ts_ns, event, level, text, mode))

    def add_latency_minute(self, minute_ns: int, hop: str, s: dict, mode: str) -> None:
        self.execute("INSERT OR REPLACE INTO latency_minutes VALUES (?,?,?,?,?,?,?,?)",
                     (minute_ns, hop, s["count"], s["p50_ms"], s["p95_ms"], s["p99_ms"], s["max_ms"], mode))

    def save_baseline(self, symbol: str, feed: str, per_min: dict[int, float], days: int, updated: str) -> None:
        self.execute("DELETE FROM baselines WHERE symbol = ? AND feed = ?", (symbol, feed))
        for bucket, value in per_min.items():
            self.execute("INSERT INTO baselines VALUES (?,?,?,?,?,?)",
                         (symbol, feed, int(bucket), float(value), days, updated))

    def load_baseline(self, symbol: str, feed: str, updated: str) -> dict[int, float] | None:
        with closing(connect(self.path)) as conn:
            rows = conn.execute("SELECT bucket, per_min FROM baselines WHERE symbol = ? AND feed = ?"
                                " AND updated = ?", (symbol, feed, updated)).fetchall()
        return {r["bucket"]: r["per_min"] for r in rows} or None

    def next_alert_id(self) -> int:
        with closing(connect(self.path)) as conn:
            row = conn.execute("SELECT COALESCE(MAX(id), 0) FROM alerts").fetchone()
        return int(row[0]) + 1
