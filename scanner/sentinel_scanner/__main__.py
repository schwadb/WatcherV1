"""Command line.

    python -m sentinel_scanner replay                 # phase 1-2: canned session, no keys, opens the dashboard
    python -m sentinel_scanner replay --speed 10 --check
    python -m sentinel_scanner run --fake             # phase 3 offline: real websocket client vs a fake Alpaca
    python -m sentinel_scanner check-stream           # phase 3: can we log in and own the stream?
    python -m sentinel_scanner run                    # live (phases 3-5)
    python -m sentinel_scanner run --record "data/recordings/{date}.jsonl.gz"
    python -m sentinel_scanner scorecard              # phase 6
    python -m sentinel_scanner report --date 2026-12-01
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import logging
import sys
import webbrowser
from pathlib import Path

from .config import load_settings

DEFAULT_SAMPLE = "data/demo_session.jsonl.gz"


def _settings(args):
    path = args.config
    if path is None and Path("scanner.toml").is_file():
        path = "scanner.toml"
    return load_settings(path)


def _sample(settings, path: str | None) -> Path:
    from .replay import make_sample
    if path:
        return Path(path)
    p = settings.path(DEFAULT_SAMPLE)
    if not p.exists():
        info = make_sample(p)
        print(f"Made a demo session: {info['trades']:,} trades, {info['symbols']} symbols -> {p}")
    return p


def cmd_make_sample(args) -> int:
    from .replay import make_sample
    info = make_sample(args.out, args.date, args.minutes, args.seed)
    print(f"Wrote {info['trades']:,} trades in {info['batches']:,} messages for {info['symbols']} symbols to {info['path']}")
    return 0


def _run_scanner(args, settings, **kw) -> dict:
    from .app import Scanner
    sc = Scanner(settings, dashboard=not args.no_dashboard, **kw)
    if not args.no_dashboard:
        url = f"http://{settings.dashboard.host}:{settings.dashboard.port}"
        print(f"Dashboard: {url}")
        if getattr(args, "open", False):
            webbrowser.open(url)
    try:
        return asyncio.run(sc.run(duration=getattr(args, "minutes", None) and args.minutes * 60))
    except KeyboardInterrupt:
        return sc.summary()


def cmd_replay(args) -> int:
    from .app import print_summary
    settings = _settings(args)
    path = _sample(settings, args.file)
    summary = _run_scanner(args, settings, replay=path, speed=args.speed, linger=args.keep_open,
                           use_store=not args.no_db)
    ok = print_summary(summary)
    return 0 if ok or not args.check else 1


def cmd_run(args) -> int:
    from .app import print_summary
    settings = _settings(args)
    kw = {}
    if args.fake is not None:
        kw = {"fake": _sample(settings, args.fake or None), "speed": args.speed,
              "fake_drop_every": args.drop_every}
    summary = _run_scanner(args, settings, record=args.record, use_store=not args.no_db, **kw)
    print_summary(summary)
    if args.fake is not None:
        print(f"Reconnects: {summary.get('reconnects', 0)}")
    return 0


def cmd_check_stream(args) -> int:
    """Log in to the configured feed and subscribe to one symbol."""
    from .stream import ERRORS
    from websockets.asyncio.client import connect

    settings = _settings(args)
    s = settings.secrets
    if not s.has_alpaca:
        print("No Alpaca keys found. Set APCA_API_KEY_ID and APCA_API_SECRET_KEY (or put them in .env).")
        return 2
    symbol = "FAKEPACA" if settings.stream.feed == "test" else args.symbol

    async def go():
        async with connect(settings.stream_url, open_timeout=15) as ws:
            print("connected:", await ws.recv())
            await ws.send(json.dumps({"action": "auth", "key": s.alpaca_key, "secret": s.alpaca_secret}))
            reply = json.loads(await ws.recv())
            print("login:", reply)
            for m in reply:
                if m.get("T") == "error":
                    print("->", ERRORS.get(m.get("code"), m.get("msg")))
                    return 1
            await ws.send(json.dumps({"action": "subscribe", "trades": [symbol]}))
            print("subscribe:", await ws.recv())
            try:
                print("first message:", (await asyncio.wait_for(ws.recv(), args.wait))[:300])
            except asyncio.TimeoutError:
                print(f"no trades for {symbol} within {args.wait:.0f} s (normal outside market hours)")
            return 0

    try:
        rc = asyncio.run(go())
    except Exception as exc:  # noqa: BLE001
        print("could not connect:", exc)
        return 1
    if rc == 0:
        print("OK: the scanner can own this feed's stream connection.")
    return rc


def cmd_scorecard(args) -> int:
    from .rest import AlpacaREST
    from .scorecard import build_outcomes, dumps, print_scorecard, scorecard
    settings = _settings(args)
    db = settings.path(settings.storage.db_path)
    rest = AlpacaREST(settings.secrets) if settings.secrets.has_alpaca else None
    feed = "iex" if settings.stream.feed == "test" else settings.stream.feed
    n = build_outcomes(db, rest, args.recording, feed)
    if n:
        print(f"Scored {n} new alerts.")
    mode = args.mode if args.mode != "all" else None
    rows = scorecard(db, mode, args.since)
    print(dumps(rows) if args.json else "", end="")
    if not args.json:
        print_scorecard(rows)
    return 0


def cmd_report(args) -> int:
    from .scorecard import daily_report, dumps, print_report
    settings = _settings(args)
    rep = daily_report(settings.path(settings.storage.db_path), args.date, args.mode)
    print(dumps(rep)) if args.json else print_report(rep)
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m sentinel_scanner", description="SentinelBot hybrid scanner")
    p.add_argument("--config", help="settings file (default: scanner.toml if present)")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("make-sample", help="write the synthetic demo session")
    a.add_argument("--out", default=DEFAULT_SAMPLE)
    a.add_argument("--date", default="2026-11-30")
    a.add_argument("--minutes", type=float, default=25.0)
    a.add_argument("--seed", type=int, default=1)
    a.set_defaults(fn=cmd_make_sample)

    a = sub.add_parser("replay", help="play a recorded session through the engine (no keys)")
    a.add_argument("file", nargs="?", help="recording (default: the demo session)")
    a.add_argument("--speed", type=float, default=10.0, help="1 = real time, 10 = ten times faster")
    a.add_argument("--check", action="store_true", help="exit 1 unless engine p95 < 5 ms and nothing dropped")
    a.add_argument("--keep-open", action="store_true", help="keep the dashboard up after the replay ends")
    a.add_argument("--open", action="store_true", help="open the dashboard in a browser")
    a.add_argument("--no-dashboard", action="store_true")
    a.add_argument("--no-db", action="store_true", help="do not log alerts to SQLite")
    a.set_defaults(fn=cmd_replay)

    a = sub.add_parser("run", help="run the scanner on the live stream")
    a.add_argument("--record", help="also save everything received for replays; {date} in the name = one file per day")
    a.add_argument("--fake", nargs="?", const="", default=None,
                   help="test offline: stream a recording through a local fake Alpaca server")
    a.add_argument("--speed", type=float, default=10.0, help="speed for --fake")
    a.add_argument("--drop-every", type=float, default=0.0, help="with --fake: drop the connection every N seconds")
    a.add_argument("--minutes", type=float, help="stop after this many minutes")
    a.add_argument("--open", action="store_true", help="open the dashboard in a browser")
    a.add_argument("--no-dashboard", action="store_true")
    a.add_argument("--no-db", action="store_true")
    a.set_defaults(fn=cmd_run)

    a = sub.add_parser("check-stream", help="log in to the stream and subscribe to one symbol")
    a.add_argument("--symbol", default="SPY")
    a.add_argument("--wait", type=float, default=10.0)
    a.set_defaults(fn=cmd_check_stream)

    a = sub.add_parser("scorecard", help="per-signal results of logged alerts")
    a.add_argument("--since", help="first session date, YYYY-MM-DD")
    a.add_argument("--mode", default="live", choices=["live", "replay", "fake", "all"])
    a.add_argument("--recording", help="score replayed alerts against this recording instead of Alpaca bars")
    a.add_argument("--json", action="store_true")
    a.set_defaults(fn=cmd_scorecard)

    a = sub.add_parser("report", help="one session's alerts, latency at the open and problems")
    a.add_argument("--date", default=dt.date.today().isoformat())
    a.add_argument("--mode", default="live", choices=["live", "replay", "fake"])
    a.add_argument("--json", action="store_true")
    a.set_defaults(fn=cmd_report)

    args = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s", datefmt="%H:%M:%S")
    if not args.verbose:
        logging.getLogger("websockets").setLevel(logging.WARNING)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
