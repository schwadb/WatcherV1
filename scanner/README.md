# SentinelBot Hybrid Scanner

A sub-second stock scanner for the Mac mini, built from the plan
*"SentinelBot Hybrid Scanner: Sub-Second Build Plan"* (phases 1 to 6).
It watches live trades, fires alerts in well under a second, shows them on a live
dashboard, sends them to Telegram and logs every one with its timings.

**Alerts only.** The scanner cannot place orders. Its link to SentinelBot's paper
trader is **off** until you turn it on.

```
 Alpaca stream ──► queue ──► engine ──► alert bus ──► dashboard (pushed instantly)
 (or replay file)            │  per-symbol state      ├─► SQLite log with timings
                             │  6 signals             ├─► Telegram (background)
                             │  latency at every hop  ├─► Finnhub news tag (after the alert)
                             ▲                        └─► paper-trader link (OFF)
 discovery (slow lane): movers, most-actives, TradingView
   → keeps the best 30 symbols subscribed, with a 10-minute hold
```

## Try it now, no keys needed

You need Python 3.11 or newer (`python3 --version` to check).

```bash
cd scanner
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

python -m sentinel_scanner replay --open --keep-open
```

That plays a 25-minute **made-up** demo session (symbols FAKEA…FAKEJ) at 10× speed,
and opens the live dashboard at <http://127.0.0.1:8765>. You will see a gap, new highs,
a volume spike, a VWAP reclaim, a halt and resume, and moves from the open. Press
Ctrl+C to stop.

Run the tests (about 30 seconds):

```bash
python -m unittest discover -s tests
```

## The phases and how to check each one

| # | Phase | Where it is | Check that it's done |
|---|-------|-------------|----------------------|
| 1 | Replay feed | `replay.py` | `python -m sentinel_scanner replay --no-dashboard` plays start to finish offline |
| 2 | Engine and latency monitor | `engine.py`, `rules.py`, `latency.py` | `python -m sentinel_scanner replay --speed 10 --check` prints **PASS** (engine under 5 ms, nothing dropped) |
| 3 | Live stream | `stream.py` | Offline: `python -m sentinel_scanner run --fake --drop-every 20` (real client, fake Alpaca, forced disconnects). Live: `check-stream`, then a full market session of `run` |
| 4 | Discovery and shortlist | `discovery.py` | During market hours a new mover appears in the dashboard's Streaming table within one poll (10 s) |
| 5 | Alerts out | `alerts.py`, `dashboard.py`, `store.py` | Dashboard's "Trade to dashboard" p95 row is green for a full session |
| 6 | Soak in paper mode | `scorecard.py`, `deploy/` | After 4–6 weeks, `python -m sentinel_scanner scorecard` gives a per-signal table |

Phase 7 (decide on the $99 feed) is your call, using the phase 6 scorecard.
Phase 8 (Stage 2) is one setting — `feed = "sip"` and `universe = "all"` — plus a load
test at the open, which can only be run once you pay for that feed.

## Going live on the Mac mini (phases 3–5)

1. **Keys.** Copy `.env.example` to `.env` and fill in the Alpaca keys SentinelBot
   already uses. Telegram and Finnhub are optional. `.env` is never committed.
2. **Settings.** Copy `scanner.example.toml` to `scanner.toml`. The defaults match the plan
   (free IEX feed, 30 symbols).
3. **Can the scanner own the stream?** Alpaca gives most accounts **one** stream connection
   per feed. Run:
   ```bash
   python -m sentinel_scanner check-stream
   ```
   - `OK` → good, the scanner can own it.
   - `406 connection limit exceeded` → something else (probably SentinelBot) already has
     the stream open. That stream should move into the scanner; until it does, stop the
     other program while the scanner runs.
   - To try Alpaca's always-on test stream first, set `feed = "test"` in `scanner.toml`
     (it streams the fake symbol FAKEPACA, day and night).
4. **Mac clock.** System Settings → General → Date & Time → *Set time automatically* must be
   on. If a trade ever seems to arrive before it happened, the dashboard warns you.
5. **Run it:**
   ```bash
   python -m sentinel_scanner run --open
   ```
   Leave it running through a full market day. The dashboard shows every hop's latency
   against its target (green = on target, red = missing it).

The Mac mini should use wired Ethernet with sleep turned off.

## The soak (phase 6)

Run the scanner every market day for four to six weeks and review the alerts.

**Start it automatically.** `deploy/com.sentinelbot.scanner.plist` starts the scanner at login,
restarts it if it stops, keeps the Mac awake, and records each day's stream into
`data/recordings/` so any session can be replayed later.

```bash
# 1. put the full path of this scanner folder into the plist (3 places)
sed -i '' "s|REPLACE_WITH_SCANNER_FOLDER|$(pwd)|g" deploy/com.sentinelbot.scanner.plist
# 2. install and start it
cp deploy/com.sentinelbot.scanner.plist ~/Library/LaunchAgents/
launchctl load ~/Library/LaunchAgents/com.sentinelbot.scanner.plist
# to stop it:  launchctl unload ~/Library/LaunchAgents/com.sentinelbot.scanner.plist
```

**Each evening:**

```bash
python -m sentinel_scanner report            # today's alerts, worst latency, any problems
```

Look at the "9:30–9:45 ET" latency column: the open is when the queue fails first.

**Each week:**

```bash
python -m sentinel_scanner scorecard
```

For every alert it looks at the price 1, 5, 15 and 30 minutes later (in the alert's
direction, using Alpaca minute bars) and summarises each signal: how often it fired, how
often it would have paid after 15 minutes, the average move, and the best/worst move
within 15 minutes. Tune the thresholds in `[rules]` from what you see.

Remember: on the free feed, thinly traded small caps rarely trade on IEX, so their
signals lag or go missing. Don't judge those signals on Stage 1 alone.

## The six signals

| Signal | Fires when | Kept in memory |
|--------|-----------|----------------|
| New high of day | a trade prints above the session high (not in the first 5 minutes) | session high |
| Volume spike | last-60-second volume is 5× the usual pace for that time of day | rolling 60 s total; usual pace from SQLite |
| Gap | the first regular-session trade is 4%+ from the prior close | prior close |
| Change from open | price moves 5%, 10%, 15%… from the opening trade | opening price |
| VWAP reclaim | price was clearly below VWAP and crosses back above | running price×volume and volume totals |
| Halt / resume | Alpaca's trading-status channel says so | last status |

The same signal on the same symbol fires at most once per 5 minutes (`cooldown_seconds`).
Signals on a halted symbol are held until it resumes. Usual-volume baselines are built from
IEX history when you're on the IEX feed, so IEX volume is only ever compared with IEX volume.

## Guardrails

- **Stale data:** no messages for 30 s during market hours → warning on the dashboard and
  Telegram, and signals pause. Pre-market, after hours, weekends, holidays and early closes
  don't raise false alarms (Alpaca's market calendar, with a built-in fallback).
- **Reconnects:** automatic, with growing delays, then resubscribe. Alerts in the next 60 s
  are tagged "data gap".
- **Falling behind:** the queue has a fixed size. If queue wait passes 1 s the dashboard
  shows DEGRADED and alerts are labelled LATE.
- **Separate process:** the scanner runs on its own, so a scanner crash can't touch orders.
- **Personal use:** the data licences are for personal, non-professional use. The dashboard
  listens only on this computer unless you change `host`.

## Turning on the paper-trader link (later)

When you decide the paper trader may act on alerts, set `paper_trader_link = true`. Each
alert is then appended as one JSON line to `data/paper_trader_outbox.jsonl` (and POSTed to
`paper_trader_webhook` if you set one). SentinelBot reads from there and keeps all its own
rules: paper-only automation, Telegram confirmation for live trades, kill switch unchanged.
The SentinelBot side of this link is not built yet.

## Files

```
scanner/
  sentinel_scanner/
    replay.py       phase 1: recordings, the player, the demo-session generator, the recorder
    engine.py       phase 2: the fast path (state per symbol, runs the rules, times every hop)
    rules.py        the six signals
    latency.py      per-hop histograms and targets
    stream.py       phase 3: Alpaca websocket client (login, reconnect, resubscribe)
    fakealpaca.py   a local stand-in for Alpaca's stream server, for offline tests
    discovery.py    phase 4: movers / most-actives / TradingView pollers and the shortlist
    alerts.py       phase 5: alert bus, cooldowns, Telegram, news tags, paper-trader link
    dashboard.py    phase 5: live scanner tab (pushed over one connection)
    store.py        SQLite log (written on a background thread)
    scorecard.py    phase 6: per-signal scorecard and daily report
    health.py       stale data, reconnects, degraded, clock checks
    clock.py        timestamps and the market calendar
    config.py       settings
    app.py          wires it all together
  tests/            36 tests, all offline
  deploy/           launchd file and start script for the Mac mini
```

The only package it needs is `websockets` (Python's own library has no websocket client).
`tradingview-screener` is optional, for pre-market discovery.

## Troubleshooting

- **`CERTIFICATE_VERIFY_FAILED` when sending to Telegram or calling Alpaca:** if you
  installed Python from python.org, double-click *Install Certificates.command* in your
  `Applications/Python 3.x` folder once.
- **Dashboard says "dashboard disconnected – retrying":** the scanner stopped; check
  `data/scanner.log` (when started by launchd) or the terminal.
- **Port 8765 already in use:** change `port` under `[dashboard]`.
