"""Phase 6: the soak scorecard and daily report.

For every logged alert, look at what the price did 1, 5, 15 and 30 minutes
later (in the alert's direction), then summarise per signal: how often it
fired, how often it would have paid, and by how much. Prices come from
Alpaca's historical minute bars, or from a recording for offline checks.
"""
from __future__ import annotations

import bisect
import datetime as dt
import json
import statistics
from contextlib import closing
from pathlib import Path

from .clock import NS, et_datetime, parse_ts_ns
from .models import SIGNAL_KINDS
from .replay import read_recording
from .store import connect

HORIZONS = {"ret_1m": 1, "ret_5m": 5, "ret_15m": 15, "ret_30m": 30}


class PricePath:
    """Sorted (ns, price) points for one symbol."""

    def __init__(self, points: list[tuple[int, float]]):
        points.sort()
        self.ts = [p[0] for p in points]
        self.px = [p[1] for p in points]

    def at(self, ns: int) -> float | None:
        i = bisect.bisect_right(self.ts, ns) - 1
        return self.px[i] if i >= 0 else None

    def window(self, a: int, b: int) -> list[float]:
        return self.px[bisect.bisect_left(self.ts, a):bisect.bisect_right(self.ts, b)]

    @property
    def end(self) -> int:
        return self.ts[-1] if self.ts else 0


def paths_from_recording(path: str | Path) -> dict[str, PricePath]:
    _, lines = read_recording(path)
    pts: dict[str, list] = {}
    for _, msgs, _seed in lines:
        for m in msgs or []:
            if m.get("T") == "t":
                pts.setdefault(m["S"], []).append((parse_ts_ns(m["t"]), m["p"]))
    return {s: PricePath(p) for s, p in pts.items()}


def paths_from_alpaca(rest, symbols: list[str], day: dt.date, feed: str) -> dict[str, PricePath]:
    bars = rest.data_get_all("/v2/stocks/bars", {
        "symbols": ",".join(symbols), "timeframe": "1Min", "start": day.isoformat(),
        "end": (day + dt.timedelta(days=1)).isoformat(), "feed": feed, "limit": 10000,
        "adjustment": "raw"}, "bars")
    out = {}
    for sym, rows in bars.items():
        # a 1-minute bar's close is the price at the END of that minute
        out[sym] = PricePath([(parse_ts_ns(r["t"]) + 60 * NS, r["c"]) for r in rows])
    return out


def score_alert(row, path: PricePath) -> dict | None:
    t0 = row["session_ns"]
    p0 = row["price"] or path.at(t0)
    if not p0:
        return None
    sign = row["direction"] or 1        # direction 0 (spike, halt) is scored as a long
    res = {}
    for key, minutes in HORIZONS.items():
        t = t0 + minutes * 60 * NS
        p = path.at(t) if t <= path.end else None
        res[key] = None if p is None else round(sign * (p / p0 - 1) * 100, 3)
    w = path.window(t0, t0 + 15 * 60 * NS)
    if w:
        moves = [sign * (p / p0 - 1) * 100 for p in w]
        res["mfe_15m"], res["mae_15m"] = round(max(moves), 3), round(min(moves), 3)
    else:
        res["mfe_15m"] = res["mae_15m"] = None
    return res


def build_outcomes(db: str | Path, rest=None, recording: str | Path | None = None,
                   feed: str = "iex", today: dt.date | None = None) -> int:
    """Fill the outcomes table for alerts that do not have one yet. Alerts from
    today are skipped until the 30-minute window has passed."""
    today = today or dt.date.today()
    with closing(connect(db)) as conn:
        rows = conn.execute("SELECT a.* FROM alerts a LEFT JOIN outcomes o ON o.alert_id = a.id"
                            " WHERE o.alert_id IS NULL").fetchall()
        if recording:
            paths = paths_from_recording(recording)
            source = f"recording:{Path(recording).name}"
        written = 0
        by_day: dict[str, list] = {}
        for r in rows:
            by_day.setdefault(r["session_date"], []).append(r)
        for day, alerts in sorted(by_day.items()):
            if not recording:
                if rest is None:
                    raise SystemExit("Scoring live alerts needs Alpaca keys (to fetch minute bars).")
                d = dt.date.fromisoformat(day)
                if d > today:
                    continue
                paths = paths_from_alpaca(rest, sorted({a["symbol"] for a in alerts}), d, feed)
                source = f"alpaca:{feed}"
            for a in alerts:
                path = paths.get(a["symbol"])
                if not path:
                    continue
                res = score_alert(a, path)
                if res is None or res["ret_1m"] is None:
                    continue
                if not recording and day == today.isoformat() and res["ret_30m"] is None:
                    continue           # today's alert, 30 minutes not over yet: score it later
                conn.execute("INSERT OR REPLACE INTO outcomes VALUES (?,?,?,?,?,?,?,?)",
                             (a["id"], res["ret_1m"], res["ret_5m"], res["ret_15m"], res["ret_30m"],
                              res["mfe_15m"], res["mae_15m"], source))
                written += 1
        conn.commit()
    return written


def scorecard(db: str | Path, mode: str | None = "live", since: str | None = None) -> list[dict]:
    q = ("SELECT a.kind, o.* FROM alerts a JOIN outcomes o ON o.alert_id = a.id WHERE 1=1")
    args: list = []
    if mode:
        q += " AND a.mode = ?"
        args.append(mode)
    if since:
        q += " AND a.session_date >= ?"
        args.append(since)
    with closing(connect(db)) as conn:
        rows = conn.execute(q, args).fetchall()
        fired = conn.execute("SELECT kind, COUNT(*) n, SUM(late) late FROM alerts WHERE (? IS NULL OR mode = ?)"
                             " AND (? IS NULL OR session_date >= ?) GROUP BY kind",
                             (mode, mode, since, since)).fetchall()
    by_kind: dict[str, list] = {}
    for r in rows:
        by_kind.setdefault(r["kind"], []).append(r)
    out = []
    for f in fired:
        k = f["kind"]
        rs = by_kind.get(k, [])

        def avg(col):
            vals = [r[col] for r in rs if r[col] is not None]
            return round(statistics.fmean(vals), 3) if vals else None

        r15 = [r["ret_15m"] for r in rs if r["ret_15m"] is not None]
        out.append({
            "signal": SIGNAL_KINDS.get(k, (k,))[0], "kind": k, "fired": f["n"], "late": f["late"] or 0,
            "scored": len(rs),
            "win_15m_pct": round(100 * sum(1 for v in r15 if v > 0) / len(r15), 1) if r15 else None,
            "avg_1m": avg("ret_1m"), "avg_5m": avg("ret_5m"), "avg_15m": avg("ret_15m"),
            "avg_30m": avg("ret_30m"), "avg_mfe_15m": avg("mfe_15m"), "avg_mae_15m": avg("mae_15m"),
        })
    out.sort(key=lambda r: -(r["avg_15m"] or -99))
    return out


def print_scorecard(rows: list[dict]) -> None:
    if not rows:
        print("No alerts logged yet.")
        return
    print("Returns are % moves in the signal's direction (spikes and halts scored as long).")
    print(f"{'Signal':<18}{'fired':>7}{'scored':>8}{'late':>6}{'win@15m':>9}{'+1m':>8}{'+5m':>8}"
          f"{'+15m':>8}{'+30m':>8}{'best15':>8}{'worst15':>9}")

    def f(v, suffix=""):
        return "-" if v is None else f"{v:.2f}{suffix}"
    for r in rows:
        print(f"{r['signal']:<18}{r['fired']:>7}{r['scored']:>8}{r['late']:>6}{f(r['win_15m_pct'], '%'):>9}"
              f"{f(r['avg_1m']):>8}{f(r['avg_5m']):>8}{f(r['avg_15m']):>8}{f(r['avg_30m']):>8}"
              f"{f(r['avg_mfe_15m']):>8}{f(r['avg_mae_15m']):>9}")


def daily_report(db: str | Path, day: str, mode: str = "live") -> dict:
    """What happened on one session: alerts, latency at the open, health events."""
    d = dt.date.fromisoformat(day)
    from .clock import ns_of
    lo, hi = ns_of(d, "00:00"), ns_of(d + dt.timedelta(days=1), "00:00")
    open_lo, open_hi = ns_of(d, "09:30"), ns_of(d, "09:45")
    with closing(connect(db)) as conn:
        alerts = conn.execute("SELECT kind, COUNT(*) n, SUM(late) late, SUM(data_gap) gap,"
                              " AVG((signal_ns - trade_ns) / 1e6) t2s,"
                              " AVG(CASE WHEN dashboard_ns > 0 THEN (dashboard_ns - trade_ns) / 1e6 END) t2d"
                              " FROM alerts WHERE session_date = ? AND mode = ? GROUP BY kind", (day, mode)).fetchall()
        lat = conn.execute("SELECT hop, MAX(p95_ms) worst_p95, SUM(count) n FROM latency_minutes"
                           " WHERE minute_ns >= ? AND minute_ns < ? AND mode = ? GROUP BY hop", (lo, hi, mode)).fetchall()
        lat_open = conn.execute("SELECT hop, MAX(p95_ms) worst_p95 FROM latency_minutes WHERE minute_ns >= ?"
                                " AND minute_ns < ? AND mode = ? GROUP BY hop", (open_lo, open_hi, mode)).fetchall()
        events = conn.execute("SELECT ts_ns, event, level, text FROM events WHERE ts_ns >= ? AND ts_ns < ?"
                              " AND mode = ? AND level != 'info' ORDER BY ts_ns", (lo, hi, mode)).fetchall()
    return {
        "date": day,
        "alerts": [dict(r) for r in alerts],
        "latency_worst_minute_p95": {r["hop"]: r["worst_p95"] for r in lat},
        "latency_open_worst_p95": {r["hop"]: r["worst_p95"] for r in lat_open},
        "trades_measured": max((r["n"] or 0 for r in lat), default=0),
        "problems": [f"{et_datetime(r['ts_ns']).strftime('%H:%M:%S')} {r['event']}: {r['text']}" for r in events],
    }


def print_report(rep: dict) -> None:
    print(f"Session {rep['date']}")
    print(f"Trades measured: {rep['trades_measured']:,}")
    print("Alerts:")
    for a in rep["alerts"]:
        t2d = "-" if a["t2d"] is None else f"{a['t2d']:.0f} ms"
        print(f"  {SIGNAL_KINDS.get(a['kind'], (a['kind'],))[0]:<18}{a['n']:>5}  late {a['late'] or 0}"
              f"  data-gap {a['gap'] or 0}  avg trade->signal {a['t2s']:.0f} ms  trade->dashboard {t2d}")
    print("Worst one-minute p95 latency (whole day / 9:30-9:45 ET):")
    for hop, v in rep["latency_worst_minute_p95"].items():
        o = rep["latency_open_worst_p95"].get(hop)
        print(f"  {hop:<24}{v or 0:>10.2f} ms   {'-' if o is None else f'{o:.2f} ms':>12}")
    print("Problems:" if rep["problems"] else "Problems: none")
    for p in rep["problems"]:
        print("  " + p)


def dumps(obj) -> str:
    return json.dumps(obj, indent=2)
