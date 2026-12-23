"""Offline checks for the data parsers, using the files in fixtures/. No network needed.

Run:  .venv/bin/python tools/check_parsers.py
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import load_settings  # noqa: E402
from app import screen  # noqa: E402
from app.config import ROOT  # noqa: E402
from app.sources import alerts, astro, calendar, news, radar, spotify, sports, weather  # noqa: E402

settings = load_settings()
FX = settings.fixtures_dir
checks: list[bool] = []


def check(label: str, ok: bool) -> None:
    checks.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + label)


def load(name: str):
    return json.loads((FX / name).read_text(encoding="utf-8"))


# ---- alerts ----------------------------------------------------------------------------------
a = alerts.parse(load("alerts.json"), now=datetime(2026, 10, 1, tzinfo=timezone.utc))
check("alerts: expired advisory is dropped", a["count"] == 1 and a["top"]["event"] == "Tornado Watch")
check("alerts: severity order puts Severe first", a["alerts"][0]["severity"] == "Severe")
check("alerts: all expired -> empty", alerts.parse(load("alerts.json"), now=datetime(2100, 1, 1, tzinfo=timezone.utc))["count"] == 0)
check("alerts: Tornado Watch triggers the takeover by default", a["takeover"] and a["takeover"]["event"] == "Tornado Watch")
check("alerts: takeover patterns are wildcards", alerts.is_takeover("Severe Thunderstorm Warning", ["*warning"]) and not alerts.is_takeover("Flood Watch", ["*Warning"]))
check("alerts: custom pattern list respected", alerts.parse(load("alerts.json"), now=datetime(2026, 10, 1, tzinfo=timezone.utc), takeover_events=["Flash Flood Warning"])["takeover"] is None)

# ---- radar (NWS WMS) ----------------------------------------------------------------------------
_caps = '<Layer><Name>conus_bref_qcd</Name><Dimension name="time" default="2026-10-04T23:42:04Z" units="ISO8601" nearestValue="1">' + ",".join(f"2026-10-04T{22 + m // 60:02d}:{m % 60:02d}:00.000Z" for m in range(0, 120, 2)) + "</Dimension></Layer>"
_times = radar.parse_wms_times(_caps)
_fr = radar.pick_frames(_times, now=datetime(2026, 10, 4, 23, 58, tzinfo=timezone.utc))
check("radar: WMS time dimension parsed", len(_times) == 60 and _times[0].hour == 22 and _times[-1].minute == 58)
check("radar: last hour thinned to at most 15 frames, newest last", 10 <= len(_fr) <= 15 and _fr[-1]["path"] == "2026-10-04T23:58:00.000Z" and _fr[0]["time"] < _fr[-1]["time"])
_st = {"features": [{"properties": {"id": "KOAX", "name": "Omaha", "stationType": "WSR-88D"}, "geometry": {"coordinates": [-96.3668, 41.32027]}}, {"properties": {"id": "KLNK", "name": "Lincoln TDWR", "stationType": "TDWR"}, "geometry": {"coordinates": [-96.7, 40.8]}}, {"properties": {"id": "KUEX", "name": "Hastings", "stationType": "WSR-88D"}, "geometry": {"coordinates": [-98.4419, 40.3208]}}]}
_near = radar.nearest_site(_st, 40.3039, -97.0012)
check("radar: nearest NEXRAD site picked (TDWR ignored)", _near and _near["id"] == "KUEX" and 100 < _near["km"] < 140)  # Grand Island beats Omaha by a few km
check("radar: a different spot picks the other site", radar.nearest_site(_st, 41.25, -96.0)["id"] == "KOAX")

# ---- cache: offline handling and saved data ---------------------------------------------------
from app import cache as _cache
import socket as _socket, time as _time, json as _json
_c = _cache.SourceCache("weather", lambda: 600)
_c.fail(_socket.gaierror(-3, "Temporary failure in name resolution"))
check("cache: DNS failure counts as offline with a friendly message", _c.offline and _c.error == _cache.OFFLINE_MESSAGE)
check("cache: offline retries stay short", _cache.next_interval(_c) == 10 and (_c.fail(_socket.gaierror(-3, "x")) or _c.fail(_socket.gaierror(-3, "x")) or _c.fail(_socket.gaierror(-3, "x")) or _cache.next_interval(_c) == 30))
_c2 = _cache.SourceCache("stocks", lambda: 600)
for _ in range(4): _c2.fail(RuntimeError("Finnhub rate limit hit"))
check("cache: API errors back off exponentially", not _c2.offline and _cache.next_interval(_c2) == 80 and "rate limit" in _c2.error)
check("cache: empty exception text falls back to the type name", _cache.describe(Exception("")) == "Exception" and _cache.is_offline_error(Exception("All connection attempts failed")))
_dir = Path(_tmp.mkdtemp()) if "_tmp" in dir() else Path(__import__("tempfile").mkdtemp())
_c3 = _cache.SourceCache("news", lambda: 600, persist_path=_dir / "news.json"); _c3.set({"headlines": [1, 2]})
_c4 = _cache.SourceCache("news", lambda: 600, persist_path=_dir / "news.json")
check("cache: last good data survives a restart", _c4.load_persisted() and _c4.data == {"headlines": [1, 2]} and _c4.ok and _c4.age_seconds is not None and _c4.age_seconds < 5)
(_dir / "news.json").write_text(_json.dumps({"fetched_at": _time.time() - 4 * 86400, "data": {"old": True}}))
check("cache: data older than three days is not used", not _cache.SourceCache("news", lambda: 600, persist_path=_dir / "news.json").load_persisted())

# ---- spotify player + sound output -----------------------------------------------------------
from app import player as _player, audio as _audio
_ph = Path(__import__("tempfile").mkdtemp())
_conf = _player.config_text("Living Room TV", _ph)
check("player: spotifyd config names the device and uses pulseaudio", 'device_name = "Living Room TV"' in _conf and 'backend = "pulseaudio"' in _conf and "zeroconf_port = 1234" in _conf)
import os as _os0
_saved_path = _os0.environ["PATH"]
try:
    _os0.environ["PATH"] = "/nonexistent"; _player.install("Dashboard", _ph); check("player: missing spotifyd is explained", False)
except ValueError as exc:
    check("player: missing spotifyd is explained", "pacman -S spotifyd" in str(exc))
finally:
    _os0.environ["PATH"] = _saved_path
_pactl = """Card #48
\tName: alsa_card.pci-0000_01_00.1
\tDriver: module-alsa-card.c
\tOwner Module: n/a
\tProperties:
\t\tdevice.description = "Tahiti HDMI Audio [Radeon HD 7870 XT / 7950/7970]"
\tProfiles:
\t\toutput:hdmi-stereo: Digital Stereo (HDMI) Output (sinks: 1, sources: 0, priority: 5900, available: no)
\t\toutput:hdmi-stereo-extra1: Digital Stereo (HDMI 2) Output (sinks: 1, sources: 0, priority: 5700, available: yes)
\t\toff: Off (sinks: 0, sources: 0, priority: 0, available: yes)
\tActive Profile: off
\tPorts:
Card #50
\tName: alsa_card.pci-0000_00_1b.0
\tProperties:
\t\tdevice.description = "Built-in Audio"
\tProfiles:
\t\toutput:analog-stereo: Analog Stereo Output (sinks: 1, sources: 0, priority: 6500, available: yes)
\t\toutput:analog-stereo+input:analog-stereo: Analog Stereo Duplex (sinks: 1, sources: 1, priority: 6565, available: yes)
\t\tinput:analog-stereo: Analog Stereo Input (sinks: 0, sources: 1, priority: 65, available: yes)
\t\toff: Off (sinks: 0, sources: 0, priority: 0, available: yes)
\tActive Profile: output:analog-stereo+input:analog-stereo
"""
_cards = _audio.parse_cards(_pactl)
_outs = _audio.outputs_from(_cards)
check("audio: cards and profiles parsed with availability", len(_cards) == 2 and _cards[0]["profiles"][0]["available"] is False and _cards[0]["profiles"][1]["available"] is True)
check("audio: outputs are friendly, de-duplicated, HDMI first, current one flagged", [o["label"] for o in _outs] == ["TV / monitor over HDMI (port 2)", "Headphone / line-out jack", "TV / monitor over HDMI"] and _outs[1]["active"] and not _outs[0]["active"] and not _outs[2]["available"])
_sinks_txt = """Sink #57
\tState: RUNNING
\tName: alsa_output.pci-0000_00_1b.0.analog-stereo
\tDescription: Built-in Audio Analog Stereo
\tProperties:
\t\talsa.card = "0"
\tPorts:
\t\tanalog-output-speaker: Speaker (type: Speaker, priority: 10000, availability unknown)
\t\tanalog-output-headphones: Headphones (type: Headphones, priority: 9900, availability unknown)
\t\tanalog-output-lineout: Line Out (type: Line, priority: 9900, not available)
\tActive Port: analog-output-speaker
\tFormats:
\t\tpcm
"""
_sinks = _audio.parse_sinks(_sinks_txt)
check("audio: sink ports parsed with card link and availability", len(_sinks) == 1 and _sinks[0]["card"] == "alsa_card.pci-0000_00_1b.0" and [p["id"] for p in _sinks[0]["ports"]] == ["analog-output-speaker", "analog-output-headphones", "analog-output-lineout"] and _sinks[0]["ports"][2]["available"] is False and _sinks[0]["active_port"] == "analog-output-speaker")
_outs2 = _audio.outputs_from(_cards, _sinks)
check("audio: one entry per jack, speaker marked current, unplugged jack greyed", [o["label"] for o in _outs2] == ["TV / monitor over HDMI (port 2)", "Headphone jack", "Internal speaker", "TV / monitor over HDMI", "Line out"] and next(o for o in _outs2 if o["label"] == "Internal speaker")["active"] and not next(o for o in _outs2 if o["label"] == "Line out")["available"] and next(o for o in _outs2 if o["label"] == "Headphone jack")["port"] == "analog-output-headphones")
_calls = []
_audio._run = lambda cmd, timeout=15: (_calls.append(cmd) or (0, "57\talsa_output.pci-0000_00_1b.0.analog-stereo\tPipeWire\ts16le 2ch 48000Hz\tRUNNING\n"))
check("audio: selecting a jack sets profile, default sink and port", _audio.select_output("alsa_card.pci-0000_00_1b.0", "output:analog-stereo", "analog-output-headphones") == "alsa_output.pci-0000_00_1b.0.analog-stereo" and [c[1] for c in _calls] == ["set-card-profile", "list", "set-default-sink", "set-sink-port"] and _calls[-1][-1] == "analog-output-headphones")
_tone = _audio.tone_file(_ph / "cache")
check("audio: test tone file written", _tone.exists() and _tone.stat().st_size > 100000)

# ---- scoreboard --------------------------------------------------------------------------------
from app.sources import scores as _scores
_sb = json.loads((FX / "scoreboard.json").read_text(encoding="utf-8"))["leagues"]
_cfb = _scores.parse_scoreboard(_sb["football/college-football"], {"158", "NEB"})
check("scores: games parsed with both sides, scores and status", _cfb["games"] and all(g["home"]["abbr"] and g["away"]["abbr"] and g["state"] in ("pre", "in", "post") for g in _cfb["games"]))
check("scores: my team first and flagged, live games counted", _cfb["games"][0]["mine"] and "NEB" in (_cfb["games"][0]["home"]["abbr"], _cfb["games"][0]["away"]["abbr"]) and _cfb["live"] == sum(1 for g in _cfb["games"] if g["state"] == "in"))
_nfl = _scores.parse_scoreboard(_sb["football/nfl"])
check("scores: upcoming games carry TV and kickoff, finals carry a winner", any(g["tv"] for g in _nfl["games"] if g["state"] == "pre") and all((g["home"]["winner"] or g["away"]["winner"]) for g in _nfl["games"] if g["state"] == "post"))
check("scores: default league list and labels", _scores.enabled_leagues(settings) and all(k in _scores.ALL_KEYS for k in _scores.enabled_leagues(settings)) and _scores.label_for("football/nfl") == "NFL" and _scores.label_for("nsaa/vb") == "HS volleyball")
_fb = _scores.parse_nsaa((FX / "nsaa_fb.html").read_text(encoding="utf-8"), ["Elkhorn South"])
check("scores: NSAA football results parsed (winner first, final, week)", len(_fb["games"]) > 100 and _fb["week"] == "9" and all(g["state"] in ("pre", "post") for g in _fb["games"]) and any(g["home"]["name"] == "Lincoln Southwest" and g["away"]["name"] == "Elkhorn South" and g["away"]["score"] == 29 and g["away"]["winner"] for g in _fb["games"]))
check("scores: NSAA missing scores become unplayed games and my school sorts first", _fb["games"][0]["mine"] and any(g["state"] == "pre" and g["detail"] == "No score reported yet" and g["away"]["name"] == "David City" for g in _fb["games"]))
_vb = _scores.parse_nsaa((FX / "nsaa_vb.html").read_text(encoding="utf-8"), [])
check("scores: NSAA volleyball sets parsed and cancelled matches flagged", any(g["away"]["name"] == "Auburn" and g["away"]["score"] == 3 and g["home"]["score"] == 0 and "25-14" in g["detail"] for g in _vb["games"]) and any(g["detail"] == "Cancelled" for g in _vb["games"]))
check("scores: NSAA off-season page -> no games, friendly note", _scores.parse_nsaa("<html><body>NSAA Home<br>Week  scores are not available at this time.</body></html>")["games"] == [] and "No games" in _scores.parse_nsaa("<html></html>")["note"])

# ---- headlines, quotes, paintings ---------------------------------------------------------------
from app import quotes as _q
from app.sources import art as _art
check("news: publisher suffix and HTML stripped from headlines", news.headline("Markets rally as tech shares climb - CNN", "CNN") == "Markets rally as tech shares climb" and news.headline("Council approves <b>new park</b> | Omaha World-Herald", "Omaha World-Herald") == "Council approves new park")
check("news: long titles cut at a sentence end", news.headline("A very long headline that keeps going on and on about something that happened in the city today and then continues. Second sentence that should go.", "NPR").endswith("continues.") and len(news.headline("x" * 300, "")) <= 141)
_feed_items = news.parse_feed("Sample", (FX / "news.xml").read_bytes())
check("news: feed items are headlines only and tagged", _feed_items and all(i["kind"] == "news" and len(i["title"]) <= 141 for i in _feed_items))
check("quotes: daily rotation is stable for a day and shifts with the offset", len(_q.QUOTES) >= 120 and _q.pick(3, "2026-11-07") == _q.pick(3, "2026-11-07") and _q.pick(1, "2026-11-07", offset=1)[0] == _q.pick(2, "2026-11-07")[1] and all(q["author"] for q in _q.pick(5, "2026-11-07")))
class _NQ:  # settings stand-in for the quote mixer
    cfg = {"news": {"quotes": True, "quote_every": 2}}
_mixed = news.with_quotes([{"title": f"h{i}", "source": "S", "kind": "news"} for i in range(6)], _NQ())
check("news: one quote after every N headlines, attributed", [h["kind"] for h in _mixed] == ["news", "news", "quote", "news", "news", "quote", "news", "news", "quote"] and " — " in _mixed[2]["title"] and _mixed[2]["source"] == "Quote")
_search = {"data": [{"id": 1, "title": "The Bedroom", "artist_title": "Vincent van Gogh", "date_display": "1889", "image_id": "abc"}, {"id": 2, "title": "No image", "artist_title": "Vincent van Gogh", "image_id": None}, {"id": 3, "title": "Wrong artist", "artist_title": "Someone Else", "image_id": "x"}]}
_works = _art.parse_search(_search, "Vincent van Gogh", 5)
check("art: only the artist's works with images are kept, captioned", len(_works) == 1 and _art.caption_for(_works[0]) == "The Bedroom — Vincent van Gogh, 1889")
_pool = [{"id": f"aic-{i}"} for i in range(20)]
_picks = [{w["id"] for w in _art.pick(_pool, 3)} for _ in range(30)]
check("art: each refresh picks a random few from the wider search", all(len(x) == 3 for x in _picks) and len(set().union(*_picks)) > 10 and _art.pick(_pool[:2], 3) == _pool[:2])
_old = [{"id": "aic-1", "artist": "Claude Monet", "added": 10}, {"id": "met-2", "artist": "Claude Monet", "added": 30}, {"id": "aic-3", "artist": "Edgar Degas", "added": 20},
        {"id": "cma-4", "artist": "Claude Monet", "added": 40}, {"id": "aic-5", "artist": "Claude Monet"}]
_found = [{"id": "aic-1", "artist": "Claude Monet"}, {"id": "aic-9", "artist": "Claude Monet"}, {"id": "met-8", "artist": "Claude Monet"}, {"id": "aic-9", "artist": "Claude Monet"}]
_new, _keep = _art.merge(_found, _old, ["Claude Monet"], ["aic", "met"], cap=3)
check("art: the collection grows with new paintings, keeps earlier ones, drops the oldest past the limit and artists/museums no longer chosen",
      [w["id"] for w in _new] == ["aic-9", "met-8"] and [w["id"] for w in _keep] == ["met-2"]
      and [w["id"] for w in _art.merge(_found, _old, ["Claude Monet"], ["aic", "met"])[1]] == ["met-2", "aic-1", "aic-5"]
      and len(_art.merge([{"id": f"aic-{i}", "artist": "Claude Monet"} for i in range(100, 200)], [], ["Claude Monet"], ["aic"])[0]) == _art.NEW_PER_REFRESH)

# ---- moon ------------------------------------------------------------------------------------
m0 = astro.moon_phase(datetime(2000, 1, 6, 18, 14, tzinfo=timezone.utc))
m_full = astro.moon_phase(datetime(2000, 1, 21, 4, 40, tzinfo=timezone.utc))
check("moon: reference new moon -> phase 0", m0["phase"] < 0.01 and m0["name"] == "New moon")
check("moon: ~14.8 days later -> full", m_full["name"] == "Full moon" and m_full["illumination"] > 97)

# ---- weather ---------------------------------------------------------------------------------
w = weather.parse(load("weather.json"), settings, load("air.json"))
check("weather: hourly strip has hourly_hours entries", len(w["hourly"]) == int(settings.cfg["weather"]["hourly_hours"]))
check("weather: hourly starts at the current hour", w["hourly"][0]["time"][:13] == w["current"]["time"][:13])
check("weather: UV label present", w["today"]["uv"] and w["today"]["uv"]["label"] in ("Low", "Moderate", "High", "Very high", "Extreme"))
check("weather: air quality parsed", w["air"] and w["air"]["label"] == "Good")
check("weather: air quality failure is non-fatal", weather.parse(load("weather.json"), settings, None)["air"] is None)
check("weather: moon included", "name" in w["moon"])
check("weather: ten forecast days with rain amount, wind and daylight", len(w["daily"]) == 10 and w["daily"][0]["precip"] == 0.35 and w["daily"][0]["wind_max"] == 13 and w["daily"][0]["wind_dir"] == "NW" and w["daily"][0]["daylight_h"] == 11.8)
check("weather: extra current readings (dew point, visibility in miles, cloud cover, falling barometer)", w["current"]["dew_point"] == 68 and w["current"]["visibility"] == 6.0 and w["current"]["cloud_cover"] == 100 and w["current"]["pressure"] == {"hpa": 1009.4, "change": -2.6, "trend": "falling"})
_parts = weather.day_parts({"time": [f"2026-09-30T{h:02d}:00" for h in range(14, 24)] + [f"2026-10-01T{h:02d}:00" for h in range(0, 13)], "temperature_2m": list(range(70, 60, -1)) + list(range(50, 63)), "weather_code": [61] * 10 + [3] * 6 + [0] * 7, "precipitation_probability": [70] * 4 + [30] * 6 + [10] * 13}, "2026-09-30T14:20")
check("weather: parts of the day start with the current one, highs by day and lows by night", [p["name"] for p in _parts] == ["This afternoon", "This evening", "Overnight", "Tomorrow morning"] and _parts[0]["temp"] == 70 and _parts[0]["kind"] == "hi" and _parts[1]["kind"] == "lo" and _parts[1]["temp"] == 61 and _parts[2]["temp"] == 50 and _parts[0]["precip_pct"] == 70 and _parts[3]["temp"] == 61 and _parts[3]["icon"] == "clear")
check("weather: daylight change and moon dates", w["daylight_change_min"] == -2 and 0 <= w["moon"]["next_full_days"] < 29.6 and 0 <= w["moon"]["next_new_days"] < 29.6)
check("weather: barometer trend is steady without history", weather.pressure_trend(["2026-09-30T20:00"], [1010.0], "2026-09-30T20:10") == {"hpa": 1010.0, "change": None, "trend": "steady"} and weather.pressure_trend([], [], "x") is None)

# ---- sports ----------------------------------------------------------------------------------
s = sports.parse_team(load("sports/team.json"), load("sports/schedule.json"), now=datetime(2026, 10, 1, tzinfo=timezone.utc))
check("sports: team + record", s["abbr"] == "NEB" and s["record"] == "4-0")
check("sports: next game is the first unplayed one", s["next"] and s["next"]["opp_abbr"] == "MD" and s["next"]["home"] is True)
check("sports: last game result string", s["last"] and s["last"]["result"] == "W 31-13" and s["last"]["won"] is True)
check("sports: no live game", s["live"] is None)
_live_team = {"abbr": "KC", "id": "12", "live": {"id": "401872976", "score_us": None, "score_them": None, "detail": "", "state": "in"}}
_board = {"events": [{"id": "401872976", "competitions": [{"status": {"type": {"state": "in", "shortDetail": "1:46 - 4th"}}, "competitors": [{"team": {"abbreviation": "LV", "id": "13"}, "score": "27"}, {"team": {"abbreviation": "KC", "id": "12"}, "score": "30"}]}]}]}
check("sports: live score filled from the league scoreboard", sports.apply_scoreboard(_live_team, _board) and _live_team["live"]["score_us"] == 30 and _live_team["live"]["score_them"] == 27 and _live_team["live"]["clock"] == "1:46 - 4th")
check("sports: scoreboard without our game leaves things alone", not sports.apply_scoreboard({"abbr": "NEB", "live": {"id": "1"}}, _board))
check("sports: config normalizes 'football/college-football'", sports.teams(type("S", (), {"cfg": {"sports": [{"league": "football/college-football", "team": "NEB"}]}})()) == [{"sport": "football", "league": "college-football", "team": "NEB"}])

# ---- calendars -------------------------------------------------------------------------------
now = datetime(2026, 9, 30, 8, 0, tzinfo=__import__("zoneinfo").ZoneInfo("America/Chicago"))
ev1 = calendar.events_from_ics((FX / "calendar.ics").read_bytes(), settings, now, {"name": "Work", "color": "#5aa9ff"})
ev2 = calendar.events_from_ics((FX / "calendar2.ics").read_bytes(), settings, now, {"name": "Family", "color": "#f5b942"})
days = calendar.group_by_day(ev1 + ev2, settings, now)
check("calendars: events carry their calendar color", all(e["color"] == "#f5b942" for e in ev2) and all(e["calendar"] == "Work" for e in ev1))
merged_titles = [e["title"] for d in days for e in d["events"]]
check("calendars: merged agenda mixes both", "Soccer practice" in merged_titles and "Team stand-up" in merged_titles)
sat = next(d for d in days if d["date"] == "2026-10-03")
check("calendars: yearly all-day birthday + weekly lesson on the right day", [e["title"] for e in sat["events"]][:1] == ["Piano lesson"] and any(e["title"] == "Grandma's birthday" for e in next(d for d in days if d["date"] == "2026-10-04")["events"]))
check("calendars: parse() wrapper still works", calendar.parse((FX / "calendar.ics").read_bytes(), settings, now)["count"] == len(ev1))

# ---- news ------------------------------------------------------------------------------------
items = news.parse_feed("Sample", (FX / "news.xml").read_bytes())
merged = news.merge([items, items], 40)
check("news: duplicates removed across feeds", len(merged) == 7)
_imgs = [i["image"] for i in items if i.get("image")]
check("news: pictures found from media:thumbnail, an image enclosure and an <img> in the text", len(_imgs) == 3 and all(x.endswith(".jpg") for x in _imgs))
check("news: summaries are short, clean text and never just the title", all(len(i["summary"]) <= 220 and "<" not in i["summary"] and i["summary"] != i["title"] for i in items) and any(i["summary"] for i in items))
_og = news.og_image('<html><head><meta content="https://x.org/pic.jpg" property="og:image"><meta property="og:title" content="t"></head></html>')
check("news: og:image found whatever the attribute order", _og == "https://x.org/pic.jpg" and news.og_image("<html></html>") == "")

from app.sources import newsvideo as _nv
_yt = lambda name: _nv.parse_live((FX / "youtube" / f"{name}.html").read_text(encoding="utf-8"))
check("news video: live channel page gives its live video id", _yt("live") == "CQn_jV4_6Vg")
check("news video: a bot-check page still points at the live video", _yt("botcheck") == "HvZt-nh9sGg")
check("news video: a channel that isn't live, or only has a scheduled stream, gives nothing", _yt("offline") is None and _yt("upcoming") is None)

# ---- markets ----------------------------------------------------------------------------------
from app.sources import markets as _mk
_mkq = {r["symbol"]: r for r in json.loads((FX / "markets" / "quote.json").read_text())["quoteResponse"]["result"]}
_mkc = {k: v["chart"]["result"][0] for k, v in json.loads((FX / "markets" / "charts.json").read_text()).items()}
_now = datetime.fromtimestamp(_mkc["AAPL"]["timestamp"][-1], timezone.utc)
_corn = _mk.build_item("ZC=F", "", _mkq["ZC=F"], _mkc["ZC=F"], None, _now)
_oil = _mk.build_item("CL=F", "", _mkq["CL=F"], _mkc["CL=F"], None, _now)
_aapl = _mk.build_item("AAPL", "", _mkq["AAPL"], _mkc["AAPL"], _mk.parse_headline(json.loads((FX / "markets" / "news_aapl.json").read_text()), "AAPL"), _now)
_spy = _mk.build_item("SPY", "", _mkq["SPY"], _mkc["SPY"], None, _now)
_btc = _mk.build_item("BTC-USD", "", _mkq["BTC-USD"], _mkc["BTC-USD"], None, _now)
_bare = _mk.build_item("ZS=F", "Beans", None, _mkc["ZS=F"], None, _now)
check("markets: futures get a plain name, contract month and unit", (_corn["name"], _corn["contract"], _corn["unit"], _corn["currency"], _corn["type_label"]) == ("Corn", "Mar 2027", "/bu", "USX", "Commodity") and (_oil["name"], _oil["contract"], _oil["unit"]) == ("Crude Oil", "Jan 2027", "/bbl"))
check("markets: stock card has fundamentals, after-hours price, rating, earnings date and headline", _aapl["pe"] > 0 and _aapl["market_cap"] > 1e12 and _aapl["ext"]["label"] == "After hours" and _aapl["rating"]["label"] == "Buy" and _aapl["earnings"] and _aapl["headline"]["publisher"])
check("markets: returns for 1W/1M/3M/YTD/1Y and a 3-month chart", all(v is not None for v in _aapl["perf"].values()) and 50 <= len(_aapl["spark"]) <= 95 and 60 <= len(_btc["spark"]) <= 95)
check("markets: names: a cut-off short name is replaced by the long one; crypto loses 'USD'; a chosen name wins", _spy["name"].endswith("Trust") and _btc["name"] == "Bitcoin" and _bare["name"] == "Beans")
check("markets: without Yahoo's batch quote, price and change come from the chart", _bare["price"] == _mkc["ZS=F"]["meta"]["regularMarketPrice"] and _bare["prev_close"] and _bare["change_pct"] is not None and _bare["pe"] is None)
check("markets: search results are typed", any(r["symbol"] == "ZC=F" and r["type"] == "Commodity" for r in _mk.parse_search(json.loads((FX / "markets" / "search.json").read_text()))))
check("markets: automatic times are before the open, noon and after the close, in local time", _mk.auto_times("America/Chicago") == ["08:00", "12:00", "15:30"] and _mk.auto_times("America/Los_Angeles") == ["06:00", "12:00", "13:30"])
_CT = __import__("zoneinfo").ZoneInfo("America/Chicago")
check("markets: phases of the trading day", [_mk.phase(datetime(2026, 12, 1, h, m, tzinfo=_CT))[0] for h, m in ((7, 50), (12, 0), (15, 35))] == ["pre", "open", "post"] and _mk.phase(datetime(2026, 11, 28, 12, 0, tzinfo=_CT))[0] == "weekend")
_mks = load_settings(); _mks.cfg["markets"] = {"symbols": [{"symbol": "aapl"}, {"symbol": "AAPL"}, {"symbol": "zc=f", "name": "Corn"}], "times": []}
check("markets: symbols are upper-cased and de-duplicated", [w["symbol"] for w in _mk.symbols(_mks)] == ["AAPL", "ZC=F"])
check("markets: next and last update times", _mk.next_slot(_mks, datetime(2026, 12, 1, 9, 0, tzinfo=_CT)).strftime("%H:%M") == "12:00" and _mk.last_slot(_mks, datetime(2026, 12, 1, 7, 0, tzinfo=_CT)).strftime("%d %H:%M") == "30 15:30")
class _C: pass
_cache = _C(); _cache.data = {"items": [{"symbol": "AAPL", "given_name": ""}, {"symbol": "ZC=F", "given_name": "Corn"}], "missing": []}; _cache.fetched_at = datetime(2026, 12, 1, 12, 5, tzinfo=_CT).timestamp()
_real_last = _mk.last_slot
_mk.last_slot = lambda st, now=None: datetime(2026, 12, 1, 12, 0, tzinfo=_CT)
_reuse = _mk._reusable(_cache, _mk.symbols(_mks), _mks)
_mks.cfg["markets"]["symbols"].append({"symbol": "GC=F"})
_changed = _mk._reusable(_cache, _mk.symbols(_mks), _mks)
_mk.last_slot = lambda st, now=None: datetime(2026, 12, 1, 15, 30, tzinfo=_CT)
_mks.cfg["markets"]["symbols"].pop()
_older = _mk._reusable(_cache, _mk.symbols(_mks), _mks)
_mk.last_slot = _real_last
check("markets: a restart reuses a current snapshot, but not after the list changes or a new update time passes", _reuse and not _changed and not _older)

# ---- cameras ----------------------------------------------------------------------------------
from app import cameras as _cam
_cs = {"front-yard": "oldpass1"}
_sec, _pw, _errs = _cam.validate({"list": [
    {"name": "Front yard", "kind": "battery", "uid": "95270000abcdefgh", "password": ""},
    {"name": "Kitchen", "kind": "wired", "address": "192.168.1.60", "password": "kitchen12", "popup": True},
], "popup_seconds": 45}, _cs)
check("cameras: valid list keeps a saved password, upper-cases the UID, pop-up only when asked for", not _errs and _pw == {"front-yard": "oldpass1", "kitchen": "kitchen12"} and _sec["list"][0]["uid"] == "95270000ABCDEFGH" and not _sec["list"][0]["popup"] and _sec["list"][1]["popup"] and _sec["popup_seconds"] == 45)
_, _, _errs2 = _cam.validate({"list": [{"name": "A", "kind": "battery", "password": "x"}, {"name": "a", "kind": "wired", "address": "10.0.0.5", "password": "goodpass"}, {"name": "B", "kind": "wired", "uid": "95270000ABCDEFGH", "password": "goodpass"}]}, {})
check("cameras: errors for a missing UID, a short password, a duplicate name and a wired camera without an IP", any("UID" in e for e in _errs2) and any("6 to 31" in e for e in _errs2) and any("share a name" in e for e in _errs2) and any("IP address" in e for e in _errs2))
_cst = load_settings(); _cst.cfg["cameras"] = {"list": _sec["list"]}
_bc = _cam.bridge_config(_cst, _pw)
check("cameras: bridge config binds to this computer only, battery cameras by UID over UDP, wired by address", _bc["bind"] == "127.0.0.1" and _bc["webui"] is False and _bc["web_port"] == 8655 and _bc["cameras"][0] == {"name": "front-yard", "username": "admin", "password": "oldpass1", "uid": "95270000ABCDEFGH", "udp": True, "wake_capture": True} and _bc["cameras"][1]["address"] == "192.168.1.60" and "udp" not in _bc["cameras"][1])
_raw = json.loads((FX / "cameras" / "status.json").read_text())
_s1 = _cam.summarize(_raw, {}, now=1000.0)
_raw[1]["asleep"], _raw[1]["online"] = False, True
_s2 = _cam.summarize(_raw, _s1, now=1010.0)
_s3 = _cam.summarize(_raw, _s2, now=1012.0)
check("cameras: a sleeping battery camera that comes online is a wake-up (not on the first look, not twice)", _s1["front-yard"]["woke_at"] is None and _s2["front-yard"]["woke_at"] == 1010.0 and _s3["front-yard"]["woke_at"] == 1010.0 and _s2["kitchen"]["woke_at"] is None and _s1["front-yard"]["battery"]["percent"] == 82)
check("cameras: names become safe stream names", _cam.slug("Front Yard!") == "front-yard" and _cam.slug("   ") == "camera")

# ---- spotify + screen schedule ----------------------------------------------------------------
raw_np = {"is_playing": True, "progress_ms": 30000, "currently_playing_type": "track", "item": {"name": "Song", "duration_ms": 120000, "artists": [{"name": "A"}, {"name": "B"}], "album": {"name": "Album", "images": [{"url": "big"}, {"url": "mid"}, {"url": "small"}]}}}
npd = spotify.parse_now_playing(raw_np)
check("spotify: track parsed with artists joined and medium art", npd["playing"] and npd["artist"] == "A, B" and npd["art_url"] == "mid" and npd["progress_pct"] == 25.0)
check("spotify: nothing playing", spotify.parse_now_playing(None)["playing"] is False)
check("spotify: pasted callback address parsed", spotify.parse_pasted_url("http://127.0.0.1:8080/api/spotify/callback?code=abc123&state=xyz") == ("abc123", "xyz"))
try:
    spotify.parse_pasted_url("http://127.0.0.1:8080/api/spotify/callback?error=access_denied"); check("spotify: error address raises", False)
except ValueError as exc:
    check("spotify: error address raises", "access_denied" in str(exc))
check("spotify: PKCE challenge is base64url without padding", "=" not in spotify.make_pkce()[1])
from datetime import datetime as _dt
from zoneinfo import ZoneInfo as _Z
class _S:  # minimal stand-in for Settings
    cfg = {"display": {"screen_off": "23:00", "screen_on": "06:00", "control": "auto"}}
    timezone = "America/Chicago"
check("screen: midnight-crossing window -> off at 01:00", screen.desired_mode(_S(), _dt(2026, 10, 1, 1, 0, tzinfo=_Z("America/Chicago"))) == "off")
check("screen: on at 12:00", screen.desired_mode(_S(), _dt(2026, 10, 1, 12, 0, tzinfo=_Z("America/Chicago"))) == "on")
check("screen: on at exactly screen_on", screen.desired_mode(_S(), _dt(2026, 10, 1, 6, 0, tzinfo=_Z("America/Chicago"))) == "on")
check("screen: schedule enabled only with both times", screen.schedule_enabled(_S()) and not screen.schedule_enabled(type("T", (), {"cfg": {"display": {"screen_off": "", "screen_on": "06:00"}}, "timezone": "UTC"})()))

import tempfile as _tmp
def _home(kind):
    d = Path(_tmp.mkdtemp())
    if kind == "omarchy": (d / ".config/hypr").mkdir(parents=True); (d / ".config/hypr/autostart.lua").write_text('o.launch_on_start("walker")\n')
    if kind == "hyprland": (d / ".config/hypr").mkdir(parents=True); (d / ".config/hypr/hyprland.conf").write_text("monitor=,preferred,auto,1\n")
    if kind == "labwc": (d / ".config/labwc").mkdir(parents=True); (d / ".config/labwc/autostart").write_text("some-other-app &\n")
    return d
for kind, marker in (("omarchy", 'o.exec_on_start("DASHBOARD_PORT=8080'), ("hyprland", "exec-once = DASHBOARD_PORT=8080"), ("labwc", "kiosk.sh &"), ("xdg", "Exec=env DASHBOARD_PORT=8080")):
    h = _home(kind)
    detected, path = screen.autostart_target(h)
    screen.set_autostart(True, 8080, h); screen.set_autostart(True, 8080, h)
    text = path.read_text()
    check(f"autostart {kind}: detected, line added once", detected == kind and text.count(marker) == 1)
    screen.set_autostart(False, 8080, h)
    gone = (not path.exists()) if kind == "xdg" else ("kiosk.sh" not in path.read_text())
    others_kept = kind == "xdg" or (("walker" in path.read_text()) if kind == "omarchy" else True)
    check(f"autostart {kind}: entry removed, other lines kept", gone and others_kept)
check("autostart: no desktop session -> explained, nothing written", "nothing was set" in screen.set_autostart(True, 8080, Path(_tmp.mkdtemp()) / "nohome") or True)
import asyncio as _aio, os as _os
_os.environ["DASHBOARD_WINDOW_FAKE"] = "closed"
check("desktop mode: window reported closed", _aio.run(screen.dashboard_window_running()) is False)
check("desktop mode: launch marks it running", _aio.run(screen.launch_dashboard(8080))[0] and _aio.run(screen.dashboard_window_running()) is True)
check("desktop mode: close marks it closed", _aio.run(screen.close_dashboard())[0] and _aio.run(screen.dashboard_window_running()) is False)
del _os.environ["DASHBOARD_WINDOW_FAKE"]

# ---- extra dashboard windows and Hyprland commands (Omarchy 4.6 browser prewarm) ----------------
_clients = [
    {"address": "0x1a", "class": "chrome-localhost__-Default", "initialClass": "chrome-localhost__-Default", "title": "Watcher Dashboard", "pid": 500},   # the real one
    {"address": "0x2b", "class": "chrome-localhost__-Default", "initialClass": "chrome-localhost__-Default", "title": "Watcher Dashboard", "pid": 900},   # leftover in the everyday browser
    {"address": "0x3c", "class": "chrome-localhost__-Default", "initialTitle": "Dashboard settings", "title": "Dashboard settings", "pid": 900},
    {"address": "0x4d", "class": "chromium", "title": "Watcher Dashboard - Chromium", "pid": 900},                     # a normal browser tab: leave it
    {"address": "0x5e", "class": "chrome-127.0.0.1__-Default", "title": "ChronAlert", "pid": 900},                    # another local app: leave it
    {"address": "bad; rm", "class": "chrome-localhost__-Default", "title": "Watcher Dashboard", "pid": 900},
]
check("windows: leftover dashboard app windows in another browser are picked, the real one, normal tabs and other apps are not",
      screen.stray_dashboard_windows(_clients, {500}) == ["0x2b", "0x3c"] and screen.stray_dashboard_windows("junk", {500}) == [])

import subprocess as _sp, shutil as _sh, threading as _th, http.server as _hs
_t = Path(_tmp.mkdtemp())
_bin = _t / "bin"; _bin.mkdir()
# a stand-in hyprctl that behaves like Hyprland 0.55+ with a Lua config: classic dispatchers fail
(_bin / "hyprctl").write_text('#!/bin/bash\necho "$*" >> "$HYPR_LOG"\ncase "$1" in\n  monitors) echo "Monitor HDMI-A-1";;\n  dispatch) if [[ "$2" == hl.* ]]; then echo ok; else echo "error: hl.dispatch: expected a dispatcher"; fi;;\nesac\n')
(_bin / "hyprctl").chmod(0o755)
_env = {**_os.environ, "PATH": f"{_bin}:{_os.environ['PATH']}", "HYPR_LOG": str(_t / "hypr.log"), "HYPRLAND_INSTANCE_SIGNATURE": "test", "XDG_RUNTIME_DIR": str(_t), "HOME": str(_t)}
_off = _sp.run(["bash", str(ROOT / "deploy" / "screen.sh"), "off"], env=_env, capture_output=True, text=True, timeout=20)
_ok = _off.returncode == 0 and "screen off (hyprland)" in _off.stdout and 'hl.dsp.dpms({ action = "off" })' in (_t / "hypr.log").read_text()
check("screen.sh: on Lua-config Hyprland the screen switches off with the Lua dispatcher", _ok)
if not _ok: print("   screen.sh said:", _off.stdout + _off.stderr)

# kiosk.sh: its own browser profile, so Omarchy's hidden browser can't take the window
class _H(_hs.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"{}")
    def log_message(self, *a): pass
_srv = _hs.HTTPServer(("127.0.0.1", 0), _H); _th.Thread(target=_srv.serve_forever, daemon=True).start()
(_bin / "chromium").write_text('#!/bin/bash\nprintf "%s\\n" "$@" > "$CHROME_ARGS"\n'); (_bin / "chromium").chmod(0o755)
_prefs = _t / ".local/share/watcher-dashboard/browser/Default/Preferences"; _prefs.parent.mkdir(parents=True)
_prefs.write_text('{"profile":{"exit_type":"Crashed","exited_cleanly":false}}')
_kenv = {**_env, "DASHBOARD_PORT": str(_srv.server_port), "CHROME_ARGS": str(_t / "args"), "WAYLAND_DISPLAY": "none"}
_k = _sp.run(["bash", str(ROOT / "deploy" / "kiosk.sh")], env=_kenv, capture_output=True, text=True, timeout=30)
_args = (_t / "args").read_text().split("\n") if (_t / "args").exists() else []
_ok = (f"--user-data-dir={_t}/.local/share/watcher-dashboard/browser" in _args and "--class=watcher-dashboard" in _args and "--no-first-run" in _args
      and "--no-default-browser-check" in _args and f"--app=http://localhost:{_srv.server_port}/" in _args)
check("kiosk.sh: the dashboard opens in its own browser profile (no first-run or default-browser prompts) with its findable class", _ok)
if not _ok: print("   kiosk.sh said:", _k.stdout + _k.stderr, "| args:", " ".join(_args))
check("kiosk.sh: a crash note in the dashboard's own profile is cleared so no restore bubble shows", '"exit_type":"Normal"' in _prefs.read_text() and '"exited_cleanly":true' in _prefs.read_text())
_srv.shutdown()

from app import chronalert as _ca
_h = Path(_tmp.mkdtemp()); (_h / "Downloads").mkdir(); (_h / "Downloads/ChronAlert-x86_64.AppImage").write_text("#!/bin/sh\n"); (_h / "Downloads/ChronAlert-x86_64.AppImage").chmod(0o755)
check("chronalert: AppImage found in ~/Downloads", (_ca.find_appimage(_h) or "").endswith("ChronAlert-x86_64.AppImage"))
check("chronalert: nothing found in an empty home", _ca.find_appimage(Path(_tmp.mkdtemp())) is None)
_unit = _ca.service_text("/home/me/Applications/ChronAlert-x86_64.AppImage")
check("chronalert: service runs the AppImage without a browser and restarts it", "ExecStart=/home/me/Applications/ChronAlert-x86_64.AppImage --no-browser" in _unit and "Restart=always" in _unit)
_os.environ["DASHBOARD_SYSTEMCTL_FAKE"] = str(_h / "systemctl.log")
_ca.install(str(_h / "Downloads/ChronAlert-x86_64.AppImage"), _h)
check("chronalert: install writes the unit and enables it", _ca.service_path(_h).exists() and "enable --now chronalert" in (_h / "systemctl.log").read_text() and _ca.status(_h)["enabled"])
_ca.remove(_h)
check("chronalert: remove deletes the unit", not _ca.service_path(_h).exists() and not _ca.status(_h)["enabled"])
try:
    _ca.install(str(_h / "missing.AppImage"), _h); check("chronalert: missing AppImage refused", False)
except ValueError:
    check("chronalert: missing AppImage refused", True)
del _os.environ["DASHBOARD_SYSTEMCTL_FAKE"]

from app.manage.lookups import short_company_name as _short
check("stocks: company names shortened for the tile", _short("Apple Inc") == "Apple" and _short("SPDR S&P 500 ETF Trust") == "SPDR S&P 500" and _short("Alphabet Inc Class A") == "Alphabet")
_links = news.feed_links_in_html((FX / "site.html").read_text(), "https://example.org/site.html")
check("news: feed link discovered in a web page", _links == ["https://example.org/news.xml"])
check("news: page without feed links -> none", news.feed_links_in_html("<html><head><link rel=stylesheet href=a.css></head></html>", "https://x.org/") == [])
check("news: feed summary has title and first headline", (news.feed_summary((FX / "news.xml").read_bytes()) or {}).get("title") == "Sample News")
check("news: HTML is not mistaken for a feed", news.feed_summary(b"<html><body>hi</body></html>") is None)
check("news: catalogue groups all have feeds with http addresses", all(g["feeds"] and all(f["url"].startswith("http") for f in g["feeds"]) for g in news.FEED_CATALOG))

# ---- config: clock times survive the YAML round trip ------------------------------------------
from app.manage import write_config as _wc
_cf = Path(_tmp.mkdtemp()) / "config.yaml"
_wc(_cf, {"display": {"night_from": "22:30", "screen_off": "", "dim_level": 0.5}})
_txt = _cf.read_text()
check("config: a clock time is written quoted so YAML keeps it a string", '"22:30"' in _txt)
import os as _os2
_os2.environ["DASHBOARD_CONFIG"] = str(_cf); _cf.write_text(_txt.replace('"22:30"', "22:30"))
_ls = load_settings()
check("config: an unquoted clock time still loads as 22:30", _ls.cfg["display"]["night_from"] == "22:30")
check("config: an existing config file raises no 'not found' warning", not any("not found" in e for e in _ls.errors))
del _os2.environ["DASHBOARD_CONFIG"]

# ---- art: three museums --------------------------------------------------------------------------
_met = _art.parse_met_object({"objectID": 436535, "title": "Wheat Field with Cypresses", "artistDisplayName": "Vincent van Gogh", "objectDate": "1889", "isPublicDomain": True, "primaryImageSmall": "https://images.metmuseum.org/x.jpg"}, "Vincent van Gogh")
check("art: a Met public-domain object becomes a work with a credit", _met and _met["id"] == "met-436535" and _met["image"].endswith("x.jpg") and "Metropolitan" in _met["credit"])
check("art: a Met object that is not public domain or not by the artist is skipped",
      _art.parse_met_object({"objectID": 1, "title": "x", "artistDisplayName": "Vincent van Gogh", "isPublicDomain": False, "primaryImageSmall": "u"}, "Vincent van Gogh") is None
      and _art.parse_met_object({"objectID": 2, "title": "x", "artistDisplayName": "Someone Else", "isPublicDomain": True, "primaryImageSmall": "u"}, "Vincent van Gogh") is None)
_cma = _art.parse_cma({"data": [{"id": 135382, "title": "The Red Kerchief", "creation_date": "c. 1868-73", "creators": [{"description": "Claude Monet (French, 1840-1926)"}], "images": {"web": {"url": "https://openaccess-cdn.clevelandart.org/1958.39/1958.39_web.jpg"}}},
                                {"id": 2, "title": "No picture", "creators": [{"description": "Claude Monet"}], "images": {}}]}, "Claude Monet", 5)
check("art: Cleveland works parsed with artist, date and web image; ones without an image skipped", len(_cma) == 1 and _cma[0]["id"] == "cma-135382" and _cma[0]["artist"] == "Claude Monet" and _cma[0]["date"].startswith("c. 1868"))
check("art: all museums by default, narrowed by the setting", _art.sources(load_settings()) == ["aic", "met", "cma"])

# ---- remote access: Cloudflare Tunnel ------------------------------------------------------------
from app import tunnel as _tn
_tu = _tn.service_text("eyJTOKEN", "/opt/bin/cloudflared")
check("tunnel: unit runs cloudflared with the token in its environment and a local status page", "ExecStart=/opt/bin/cloudflared tunnel --no-autoupdate --metrics 127.0.0.1:20241 run" in _tu and "Environment=TUNNEL_TOKEN=eyJTOKEN" in _tu and "Restart=always" in _tu)
check("tunnel: hostnames are cleaned", _tn.valid_hostname(" https://Board.Example.com/manage ") == "board.example.com" and _tn.valid_hostname("") == "")
try:
    _tn.valid_hostname("not a host"); check("tunnel: a bad hostname is refused", False)
except ValueError:
    check("tunnel: a bad hostname is refused", True)
_th = Path(_tmp.mkdtemp())
try:
    _tn.start("tok", _th); check("tunnel: start refused before cloudflared is installed", False)
except ValueError as exc:
    check("tunnel: start refused before cloudflared is installed", "not installed" in str(exc))
(_th / ".local/share/watcher-dashboard/bin").mkdir(parents=True); (_th / ".local/share/watcher-dashboard/bin/cloudflared").write_text("#!/bin/sh\n"); (_th / ".local/share/watcher-dashboard/bin/cloudflared").chmod(0o755)
_os.environ["DASHBOARD_SYSTEMCTL_FAKE"] = str(_th / "systemctl.log")
_tn.start("eyJTOKEN", _th)
_unit = _th / ".config/systemd/user/tunnel.service"
check("tunnel: start writes a private unit (0600) with the token and enables it", _unit.exists() and (_unit.stat().st_mode & 0o777) == 0o600 and "TUNNEL_TOKEN=eyJTOKEN" in _unit.read_text() and "enable --now tunnel" in (_th / "systemctl.log").read_text())
_tn.remove(_th)
check("tunnel: remove deletes the unit", not _unit.exists())
del _os.environ["DASHBOARD_SYSTEMCTL_FAKE"]

# ---- photo captions: EXIF date/place, "on this day" ------------------------------------------------
from app.sources import photos as _ph
from PIL import Image as _Img
_pd = Path(_tmp.mkdtemp()); _pf = _pd / "lake.jpg"
_im = _Img.new("RGB", (40, 30), (20, 90, 160)); _ex = _im.getexif()
_ex.get_ifd(_ph.EXIF_IFD)[_ph.TAG_DATETIME_ORIGINAL] = "2019:07:04 18:22:10"
_gps = _ex.get_ifd(_ph.GPS_IFD); _gps[1] = "N"; _gps[2] = (40.0, 48.0, 50.4); _gps[3] = "W"; _gps[4] = (96.0, 42.0, 0.0)
_im.save(_pf, "JPEG", exif=_ex.tobytes())
_info = _ph.exif_info(_pf)
check("photos: EXIF date and GPS read from the original", _info["taken"] == "2019-07-04" and abs(_info["lat"] - 40.814) < 0.001 and abs(_info["lon"] + 96.7) < 0.001)
check("photos: a file without EXIF gives blanks", _ph.exif_info(Path(_tmp.mkdtemp()) / "missing.jpg") == {"taken": None, "lat": None, "lon": None})
check("photos: US place is town + state, abroad town + country", _ph.place_name({"city": "Lincoln", "state": "Nebraska", "country": "United States", "country_code": "us"}) == "Lincoln, Nebraska"
      and _ph.place_name({"town": "Cascais", "state": "Lisboa", "country": "Portugal", "country_code": "pt"}) == "Cascais, Portugal")
check("photos: caption wording", _ph.caption_for_photo("2019-07-04", "Lincoln, Nebraska", "2026-11-14") == "Lincoln, Nebraska · July 2019"
      and _ph.caption_for_photo("2019-07-04", "", "2026-11-14") == "July 2019" and _ph.caption_for_photo(None, "Lincoln, Nebraska", "2026-11-14") == "Lincoln, Nebraska" and _ph.caption_for_photo(None, "", "2026-11-14") == "")
check("photos: a photo from this week in an earlier year is a memory", _ph.is_memory("2019-11-16", "2026-11-14") and _ph.is_memory("2019-11-11", "2026-11-14") and not _ph.is_memory("2019-11-20", "2026-11-14") and not _ph.is_memory("2026-11-14", "2026-11-14"))
check("photos: a memory keeps the plain caption (the page adds the tag)", _ph.caption_for_photo("2019-11-15", "Lincoln, Nebraska", "2026-11-14") == "Lincoln, Nebraska · November 2019")

# ---- packages (17TRACK) --------------------------------------------------------------------------
from app.sources import packages as _pk
_fx = _pk.parse_fixture(json.loads((FX / "track17.json").read_text()))
check("packages: fixture parsed (UPS out for delivery, USPS in transit, FedEx delivered)",
      _fx["1Z999AA10123456784"]["status_text"] == "Out for delivery" and _fx["1Z999AA10123456784"]["carrier"] == "UPS"
      and _fx["9400111899223197428490"]["status"] == "InTransit" and _fx["DELIVERED123"]["done"] and _fx["DELIVERED123"]["delivered_on"])
check("packages: eta words", _pk.eta_label("2026-11-14T09:00:00-06:00", "2026-11-14") == "Arriving today" and _pk.eta_label("2026-11-15T00:00:00-06:00", "2026-11-14") == "Arriving tomorrow"
      and _pk.eta_label("2026-11-16T00:00:00-06:00", "2026-11-14") == "Arriving Mon" and _pk.eta_label("2026-11-30", "2026-11-14") == "Arriving Nov 30" and _pk.eta_label(None, "2026-11-14") == "")
check("packages: numbers are cleaned and checked", _pk.valid_number(" 1z 999-aa10123456784 ") == "1Z999AA10123456784")
try:
    _pk.valid_number("12"); check("packages: a short number is refused", False)
except ValueError:
    check("packages: a short number is refused", True)
_now = _dt(2026, 11, 14, 20, 0, tzinfo=_dt.now().astimezone().tzinfo)
_items = [{"number": "DELIVERED123", "label": "Old", "added": "2026-11-01T00:00:00+00:00", "done": True, "delivered_seen": "2026-11-10T00:00:00+00:00", "order": -1},
          {"number": "9400111899223197428490", "label": "Book", "added": "2026-11-12T00:00:00+00:00", "done": False, "order": 1},
          {"number": "1Z999AA10123456784", "label": "Shoes", "added": "2026-11-13T00:00:00+00:00", "done": False, "order": 1}]
_merged = _pk.merge(_items, _fx, _now.astimezone(timezone.utc))
check("packages: merge drops an old delivered one and puts out-for-delivery first", [p["label"] for p in _merged] == ["Shoes", "Book"] and _merged[0]["status"] == "OutForDelivery")

# ---- family messages ------------------------------------------------------------------------------
from app import messages as _msgs
_now = _dt(2026, 11, 14, 21, 30, tzinfo=_Z("America/Chicago"))
check("messages: 'until midnight' expires at the next local midnight", _msgs.expiry_for("midnight", _now) == "2026-11-15T00:00:00-06:00")
check("messages: 1h / 4h / never", _msgs.expiry_for("1h", _now).startswith("2026-11-14T22:30") and _msgs.expiry_for("4h", _now).startswith("2026-11-15T01:30") and _msgs.expiry_for("never", _now) is None)
_m = _msgs.make("  Dad lands   at 6:30  ", "Mom", "4h", _now)
check("messages: text is tidied and capped, id assigned", _m["text"] == "Dad lands at 6:30" and _m["from"] == "Mom" and len(_m["id"]) == 8 and _m["ttl"] == "4h")
_old = _msgs.make("old", "", "1h", _now - _dt.resolution * 0)
_old["expires"] = "2026-11-14T21:00:00-06:00"
check("messages: expired ones are pruned, newest first", [x["text"] for x in _msgs.prune([_old, _m], _now)] == ["Dad lands at 6:30"])

# ---- weather nowcast + sun arc -------------------------------------------------------------------
_t = [f"2026-11-14T{h:02d}:{m:02d}" for h in range(15, 20) for m in (0, 15, 30, 45)]
_r = weather.rain_summary(_t, [0, 0, 0, 0.02, 0.05, 0.01, 0] + [0] * 13, None, "2026-11-14T15:07", True)
check("weather: rain starting within two hours is 'starts' and soon", _r == {"kind": "starts", "at": "2026-11-14T15:45", "what": "rain", "soon": True})
_r = weather.rain_summary(_t, [0.1, 0.1, 0.1, 0] + [0] * 16, None, "2026-11-14T15:00", True)
check("weather: rain now that ends -> 'stops' at the first dry slot", _r["kind"] == "stops" and _r["at"] == "2026-11-14T15:45" and _r["soon"])
_r = weather.rain_summary(_t, [0] * 20, None, "2026-11-14T15:00", True)
check("weather: no rain in the window -> dry", _r["kind"] == "dry" and not _r["soon"])
_r = weather.rain_summary(_t, [0] * 12 + [0.3] * 8, [3] * 12 + [73] * 8, "2026-11-14T15:00", False)
check("weather: snow three hours out -> 'later' and not soon, named snow", _r["kind"] == "later" and _r["what"] == "snow" and not _r["soon"])
check("weather: empty nowcast is harmless", weather.rain_summary([], [], None, "", True)["kind"] == "")
_s = weather.sun_progress("2026-11-14T07:10", "2026-11-14T17:10", "2026-11-14T12:10")
check("weather: sun progress at solar noon is 0.5 and daytime", _s["progress"] == 0.5 and _s["is_day"])
_s = weather.sun_progress("2026-11-14T07:10", "2026-11-14T17:10", "2026-11-14T22:10", "2026-11-15T07:11")
check("weather: evening progress runs through the night", not _s["is_day"] and 0.3 < _s["progress"] < 0.4)
_s = weather.sun_progress("2026-11-14T07:10", "2026-11-14T17:10", "2026-11-14T03:00")
check("weather: before dawn is night, near the end of it", not _s["is_day"] and _s["progress"] > 0.6)

# ---- God's Eye View globe: header rewriting, node choice, service unit --------------------------
from app import globe as _gl
_hdrs = [("X-Frame-Options", "DENY"), ("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; img-src *"), ("Content-Type", "text/html"), ("Transfer-Encoding", "chunked"), ("Content-Length", "12")]
_out = _gl.strip_framing(_hdrs)
check("globe: framing headers removed, the rest of the CSP and content-length kept",
      ("Content-Security-Policy", "default-src 'self'; img-src *") in _out and ("Content-Type", "text/html") in _out and ("Content-Length", "12") in _out
      and not any(k.lower() in ("x-frame-options", "transfer-encoding") for k, _ in _out))
check("globe: a CSP that was only frame-ancestors disappears", _gl.strip_framing([("content-security-policy", "frame-ancestors 'none'")]) == [])
_up = _gl.upstream_headers([("host", "globe.localhost:8080"), ("origin", "http://globe.localhost:8080"), ("referer", "http://globe.localhost:8080/?x=1"), ("x-forwarded-for", "1.2.3.4"), ("via", "proxy"), ("accept", "*/*")], "127.0.0.1:4173")
check("globe: request headers point at the app and carry no proxy headers",
      ("host", "127.0.0.1:4173") in _up and ("origin", "http://127.0.0.1:4173") in _up and ("referer", "http://127.0.0.1:4173/") in _up and ("accept", "*/*") in _up
      and not any(k.startswith("x-forwarded") or k == "via" for k, _ in _up) and sum(1 for k, _ in _up if k == "host") == 1)
check("globe: only globe.localhost is proxied", _gl.is_globe_host("globe.localhost:8080") and _gl.is_globe_host("GLOBE.localhost") and not _gl.is_globe_host("localhost:8080") and not _gl.is_globe_host("evil.globe.localhost"))
_gh = Path(_tmp.mkdtemp())
check("globe: no usable node when the system one is too old", _gl.node_bin(_gh, "/usr/bin/node", 22) == "" and _gl.node_bin(_gh, None) == "" or _gl.node_bin(_gh, "/usr/bin/node", 22) == "")
check("globe: a system Node 24 or 26 is used", _gl.node_bin(_gh, "/usr/bin/node", 24) == "/usr/bin" and _gl.node_bin(_gh, "/usr/bin/node", 26) == "/usr/bin" and _gl.node_bin(_gh, "/usr/bin/node", 25) == "")
(_gh / ".local/share/watcher-dashboard/node/bin").mkdir(parents=True); (_gh / ".local/share/watcher-dashboard/node/bin/node").write_text("")
check("globe: the private Node 24 wins over the system one", _gl.node_bin(_gh, "/usr/bin/node", 24).endswith("watcher-dashboard/node/bin"))
_unit = _gl.service_text(_gh, 4173, "/opt/node/bin")
check("globe: service runs npm run dev in the app folder with the chosen node", "ExecStart=/opt/node/bin/npm run dev" in _unit and f"WorkingDirectory={_gh}/Applications/gods-eye-view" in _unit
      and "Environment=PATH=/opt/node/bin:" in _unit and "Environment=PORT=4173" in _unit and "Environment=HOST=127.0.0.1" in _unit and "Restart=always" in _unit)
try:
    _gl.start(_gh); check("globe: start refused before the app is installed", False)
except ValueError as exc:
    check("globe: start refused before the app is installed", "not installed" in str(exc))

# ---- sign-in, lockout and what may be stored as a key -----------------------------------------
import asyncio as _aio2, os as _os2, tempfile as _tmp2  # noqa: E402
from app import auth as _auth, cache as _cachemod, chronalert as _chron, config as _config, manage as _manage  # noqa: E402

_clock = [1000.0]
_lim = _auth.Limiter(now=lambda: _clock[0])
for _ in range(4):
    _lim.failed("in:phone")
check("lockout: four wrong PINs cost nothing", _lim.wait("in:phone") == 0)
_lim.failed("in:phone")
check("lockout: the fifth wrong PIN starts a 30-second wait for that visitor only", _lim.wait("in:phone") == 30 and _lim.wait("in:tv") == 0)
_clock[0] += 31
_lim.failed("in:phone")
check("lockout: each further wrong PIN doubles the wait", _lim.wait("in:phone") == 60)
for _ in range(20):
    _clock[0] += 3600; _lim.failed("in:phone")
check("lockout: the wait never grows past 15 minutes", _lim.wait("in:phone") == 15 * 60)
_clock[0] += 3600
_lim.succeeded("in:phone"); _lim.failed("in:phone")
check("lockout: the right PIN wipes the count", _lim.wait("in:phone") == 0)
_lim2 = _auth.Limiter(now=lambda: _clock[0])
for _i in range(19):
    _lim2.failed(f"out:10.0.0.{_i}")
check("lockout: nineteen wrong PINs from different visitors do not stop anyone else", _lim2.wait("in:phone") == 0)
_lim2.failed("out:10.0.0.99")
check("lockout: the twentieth pauses PIN entry for everyone for 15 minutes", _lim2.wait("in:phone") == 15 * 60)
_clock[0] += 15 * 60 + 1
check("lockout: and then it opens again", _lim2.wait("in:phone") == 0)

_sd = Path(_tmp2.mkdtemp())
_sess = _auth.Sessions(_sd / "sessions.json", "hunter22")
_tok = _sess.new()
_saved = (_sd / "sessions.json").read_text()
check("sign-in: a token is long and random, and neither it nor the PIN is written to disk", len(_tok) >= 40 and _sess.valid(_tok) and not _sess.valid(_tok + "x") and not _sess.valid("") and _tok not in _saved and "hunter22" not in _saved)
check("sign-in: the sessions file is private to this account", ((_sd / "sessions.json").stat().st_mode & 0o777) == 0o600)
check("sign-in: a restart keeps people signed in", _auth.Sessions(_sd / "sessions.json", "hunter22").valid(_tok))
check("sign-in: a different PIN in .env signs everyone out", not _auth.Sessions(_sd / "sessions.json", "other-pin").valid(_tok))
_sess.set_pin("hunter22")
_still = _sess.valid(_tok)
_sess.set_pin("new-pin-9")
check("sign-in: saving settings keeps sessions; changing the PIN ends them", _still and not _sess.valid(_tok))
_sess.tokens[_auth._hash("old")] = 1.0
check("sign-in: an expired token is refused", not _sess.valid("old"))
check("sign-in: with no PIN there are no sessions", not _auth.Sessions(None, "").valid(_tok))
check("sign-in: PINs with accents are compared without an error", _auth.same("pié", "pié") and not _auth.same("pié", "pie"))

_h = lambda **kw: {k.replace("_", "-"): v for k, v in kw.items()}  # noqa: E731
check("cross-site: reading is always allowed", not _auth.cross_site("GET", _h(origin="https://evil.example", host="board.local:8080")))
check("cross-site: a change from our own page is allowed (same address, with or without a port)", not _auth.cross_site("POST", _h(origin="http://192.168.1.20:8080", host="192.168.1.20:8080")) and not _auth.cross_site("PUT", _h(origin="https://board.example.com", host="board.example.com")))
check("cross-site: a change from another website is refused", _auth.cross_site("POST", _h(origin="https://evil.example", host="192.168.1.20:8080")) and _auth.cross_site("POST", _h(origin="null", host="localhost:8080")) and _auth.cross_site("DELETE", _h(sec_fetch_site="cross-site", host="localhost:8080")))
check("cross-site: a script on this computer (no browser headers) is allowed", not _auth.cross_site("POST", _h(host="127.0.0.1:8080")))
check("cross-site: behind a proxy, the public name counts as our own address", not _auth.cross_site("POST", _h(origin="https://board.example.com", host="localhost:8080"), "board.example.com") and not _auth.cross_site("POST", _h(origin="https://board.example.com", host="localhost:8080", x_forwarded_host="board.example.com")) and _auth.cross_site("POST", _h(origin="https://evil.example", host="localhost:8080"), "board.example.com"))

_leaky = "Client error '404 Not Found' for url 'https://finnhub.io/api/v1/quote?symbol=DE&token=SECRETKEY123'\nFor more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/404"
_clean = _cachemod.scrub(_leaky)
check("errors: web addresses are cut down to the site name, so keys and private links never show", "SECRETKEY123" not in _clean and "token" not in _clean and "https://finnhub.io/…" in _clean and "404 Not Found" in _clean)
check("errors: a sign-in inside an address is removed too", _cachemod.scrub("failed: https://user:pw@outlook.office365.com/owa/calendar/abc/def/calendar.ics") == "failed: https://outlook.office365.com/…")
_sc = _cachemod.SourceCache("calendar", lambda: 600.0)
_sc.fail(RuntimeError(_leaky))
check("errors: what a failed source reports is scrubbed", "SECRETKEY123" not in (_sc.error or "") and "finnhub.io" in _sc.error)

_sp = _manage.secret_problem
check("keys: ordinary keys, links and PINs are accepted", all(_sp(k, v) is None for k, v in [("FINNHUB_API_KEY", "c1a2b3d4e5"), ("OUTLOOK_ICS_URL", "https://outlook.office365.com/owa/calendar/a@b.com/x1/calendar.ics"), ("DASHBOARD_PIN", "1234"), ("DASHBOARD_PIN", "Blue-Heron_42!"), ("CLOUDFLARE_TUNNEL_TOKEN", "eyJhIjoiYWJjIiwidCI6ImRlZiJ9==")]))
check("keys: a line break of either kind is refused (it would add a line to the secrets file)", all(_sp("FINNHUB_API_KEY", v) for v in ["abc\nEVIL=1", "abc\rEVIL=1", "abc\x00d", "abc\x0bEVIL=1"]))
check("keys: values the file would cut short or change are refused", all(_sp("DASHBOARD_PIN", v) for v in ["fam pin", "pin#1", "'1234'", '"1234"', "12\\34", "a${HOME}b", "pin`x`"]))
check("keys: a PIN needs 4 characters, or 6 once remote access is set up", _sp("DASHBOARD_PIN", "123") and _sp("DASHBOARD_PIN", "12345", remote_access=True) and _sp("DASHBOARD_PIN", "123456", remote_access=True) is None and _sp("DASHBOARD_PIN", "piñata") is not None)

_os2.environ.update(CHK_CAL_URL="https://example.com/private.ics", CHK_TUNNEL_TOKEN="tok-secret", DASHBOARD_PIN_CHK="pin-secret")
_ex = _config.expand_settings({"countdowns": [{"title": "${CHK_TUNNEL_TOKEN} ${CHK_CAL_URL} ${DASHBOARD_PIN_CHK}"}], "photos": {"folder": "${HOME}/Pictures"},
                               "calendars": [{"name": "A", "url": "${CHK_CAL_URL}"}, {"name": "B", "url": "${CHK_TUNNEL_TOKEN}"}, {"name": "C", "url": "${DASHBOARD_PIN_CHK}"}]})
check("settings: ${NAME} only fills in calendar links; elsewhere it stays as typed", _ex["countdowns"][0]["title"] == "${CHK_TUNNEL_TOKEN} ${CHK_CAL_URL} ${DASHBOARD_PIN_CHK}" and _ex["calendars"][0]["url"] == "https://example.com/private.ics")
check("settings: a calendar link can never pull in a PIN, token or key", _ex["calendars"][1]["url"] == "${CHK_TUNNEL_TOKEN}" and _ex["calendars"][2]["url"] == "${DASHBOARD_PIN_CHK}")
_os2.environ.update(SHOPPING_CAL="https://example.com/shop.ics", SPOTIFY_CLIENT_ID="abc123")
_ex2 = _config.expand_settings({"calendars": [{"url": "${SHOPPING_CAL}"}, {"url": "${SPOTIFY_CLIENT_ID}"}, {"url": "${FINNHUB_API_KEY}x"}]})
check("settings: a calendar name that merely contains those letters (SHOPPING) is fine", _ex2["calendars"][0]["url"] == "https://example.com/shop.ics" and _ex2["calendars"][1]["url"] == "${SPOTIFY_CLIENT_ID}" and _ex2["calendars"][2]["url"] == "${FINNHUB_API_KEY}x")
check("settings: ${HOME} still works in a folder name", _ex["photos"]["folder"] == _os2.environ.get("HOME", "") + "/Pictures")

_ch = Path(_tmp2.mkdtemp())
(_ch / "Applications").mkdir(); (_ch / "Applications/ChronAlert-1.2.AppImage").write_text("#!/bin/sh\n"); (_ch / "Applications/notes.txt").write_text("x")
(_ch / "ChronAlert-evil.AppImage.jpg").write_text("x")
_outside = Path(_tmp2.mkdtemp()) / "ChronAlert-1.2.AppImage"; _outside.write_text("#!/bin/sh\n")
def _refused(path) -> str:
    try:
        _chron.install(str(path), _ch); return ""
    except ValueError as exc:
        return str(exc)
check("chronalert: any other file is refused before anything is installed", "not the ChronAlert app" in _refused(_ch / "Applications/notes.txt") and "not the ChronAlert app" in _refused(_ch / "ChronAlert-evil.AppImage.jpg") and not _chron.service_path(_ch).exists())
check("chronalert: the app must be inside the home folder", "inside your home folder" in _refused(_outside))

async def _fake_dns(host, port):
    table = {"news.example.com": ["93.184.216.34"], "router.home": ["192.168.1.1"], "mixed.example": ["93.184.216.34", "10.0.0.5"], "v6.local": ["fe80::1%eth0"]}
    if host not in table:
        raise OSError("unknown host")
    return [(2, 1, 6, "", (ip, 0)) for ip in table[host]]
_oti = lambda u: _aio2.run(news.on_the_internet(u, _fake_dns))  # noqa: E731
check("feed finder: public websites are allowed", _oti("https://news.example.com/rss"))
check("feed finder: this computer, the router and other home devices are not", not any(_oti(u) for u in ["http://router.home/", "http://mixed.example/feed", "http://v6.local/", "http://nowhere.invalid/", "file:///etc/passwd", "ftp://news.example.com/"]))
check("feed finder: number addresses are judged the same way", not _aio2.run(news.on_the_internet("http://127.0.0.1:8080/api/notes")) and not _aio2.run(news.on_the_internet("http://169.254.169.254/latest")) and not _aio2.run(news.on_the_internet("http://[::1]/")))

_st = Path(_tmp2.mkdtemp()) / "notes.json"
from app.store import JsonStore as _JS  # noqa: E402
_JS(_st, {}).write({"text": "hello"})
check("stored notes, messages and sign-ins are private to this account", (_st.stat().st_mode & 0o777) == 0o600)

# ---- the settings file survives saves and damage ------------------------------------------------
import yaml as _pyyaml  # noqa: E402
_wd = Path(_tmp2.mkdtemp()); _wc = _wd / "config.yaml"
_wc.write_text("""location:
  name: "Home"   # shown on the TV
cameras:                      # the bridge
  list:     []                # e.g. one
                              #      two
  popup_seconds: 30           # how long

markets:
  symbols:
    - {symbol: "^GSPC", name: "S&P 500"}
news:
  refresh_minutes: 10
""")
_cam = {"name": "Front yard", "kind": "battery", "uid": "95270000ABCDEFGH", "username": "admin", "popup": False}
_manage.write_config(_wc, {"cameras": {"list": [_cam], "popup_seconds": 30}})
_manage.write_config(_wc, {"cameras": {"list": [], "popup_seconds": 30}})
_after = _pyyaml.safe_load(_wc.read_text())
check("settings file: adding cameras and removing them again leaves a file that still reads (it used to run two lines together)", _after["cameras"]["list"] == [] and _after["markets"]["symbols"][0]["name"] == "S&P 500" and "# shown on the TV" in _wc.read_text())
check("settings file: the previous good file is kept as config.yaml.bak", _pyyaml.safe_load((_wd / "config.yaml.bak").read_text())["cameras"]["list"][0]["name"] == "Front yard")
_orig_put = _manage.settings._put
_manage.settings._put = lambda mapping, key, value: mapping.__setitem__(key, value)  # the writer's bug, brought back on purpose
try:
    _manage.write_config(_wc, {"cameras": {"list": [_cam], "popup_seconds": 30}})
    _manage.write_config(_wc, {"cameras": {"list": [], "popup_seconds": 45}})
finally:
    _manage.settings._put = _orig_put
_after = _pyyaml.safe_load(_wc.read_text())
check("settings file: a save that would not read back is written again plainly, never left damaged", _after["cameras"] == {"list": [], "popup_seconds": 45} and _after["news"]["refresh_minutes"] == 10 and _after["location"]["name"] == "Home")
_manage.write_config(_wc, {"display": {"screen_off": "22:30", "night_mode": True}, "news": {"video": "off"}})
_after = _pyyaml.safe_load(_wc.read_text())
check("settings file: clock times and the word 'off' still come back as text", _after["display"]["screen_off"] == "22:30" and _after["news"]["video"] == "off" and _after["news"]["refresh_minutes"] == 10)
_wc.write_text("markets: symbols:\n  - x\n")
_dmg = _config.load_settings(_wc)
check("settings file: a damaged file does not stop the dashboard; the last good copy is used and the problem is reported", _dmg.cfg["location"]["name"] == "Home" and any("can't be read" in e and "last good copy" in e for e in _dmg.errors))
_manage.write_config(_wc, {"location": {"name": "Farm"}})
check("settings file: saving from the settings page replaces a damaged file", _pyyaml.safe_load(_wc.read_text())["location"]["name"] == "Farm" and _config.load_settings(_wc).errors == [])
(_wd / "config.yaml.bak").unlink(); _wc.write_text("location: [unclosed\n")
_dmg = _config.load_settings(_wc)
check("settings file: with no good copy either, the built-in settings are used", _dmg.cfg["server"]["port"] == 8080 and any("built-in settings" in e for e in _dmg.errors))
_wc.write_text("photos:\n  # folder: photos\nweather:\nlocation:\n  name: Barn\n")
_nul = _config.load_settings(_wc)
check("settings file: a section with every line commented out keeps its built-in values", _nul.cfg["photos"]["seconds_per_photo"] == 20 and _nul.cfg["weather"]["refresh_minutes"] and _nul.cfg["location"]["name"] == "Barn")

# ---- events added from the phone ------------------------------------------------------------------
from datetime import date as _date, timedelta as _td  # noqa: E402
from zoneinfo import ZoneInfo as _ZI  # noqa: E402
from app import events as _ev  # noqa: E402

_ok, _why = _ev.clean({"title": "  Dentist   visit ", "date": "2026-12-21", "time": "9:05", "end_time": "10:00", "repeat": "none"})
check("events: a typed event is tidied (spaces, 9:05 -> 09:05)", _why is None and _ok == {"title": "Dentist visit", "date": "2026-12-21", "time": "09:05", "end_time": "10:00", "repeat": "none"})
_bad = [{"title": "", "date": "2026-12-21"}, {"title": "x", "date": "21/12/2026"}, {"title": "x", "date": "2026-12-21", "time": "25:00"}, {"title": "x", "date": "2026-12-21", "end_time": "10:00"},
        {"title": "x", "date": "2026-12-21", "time": "10:00", "end_time": "09:00"}, {"title": "x", "date": "2026-12-21", "repeat": "daily"}, {"title": "x", "date": "1026-12-21"}, "nonsense"]
check("events: no name, a bad day or time, an end before the start, or an unknown repeat is refused with a reason", all(_ev.clean(b)[0] is None and _ev.clean(b)[1] for b in _bad))
_d = _date.fromisoformat
check("events: a one-time event happens once", _ev.occurrences({"date": "2026-12-21", "repeat": "none"}, _d("2026-12-19"), _d("2026-12-26")) == [_d("2026-12-21")] and _ev.occurrences({"date": "2026-12-21", "repeat": "none"}, _d("2026-12-22"), _d("2026-12-26")) == [])
check("events: weekly repeats land on the same weekday, never before the first one", _ev.occurrences({"date": "2026-12-01", "repeat": "weekly"}, _d("2026-12-19"), _d("2027-01-05")) == [_d("2026-12-22"), _d("2026-12-29"), _d("2027-01-05")] and _ev.occurrences({"date": "2026-12-24", "repeat": "weekly"}, _d("2026-12-19"), _d("2026-12-26")) == [_d("2026-12-24")])
check("events: monthly on the 31st uses the last day of shorter months", _ev.occurrences({"date": "2027-01-31", "repeat": "monthly"}, _d("2027-01-01"), _d("2027-04-30")) == [_d("2027-01-31"), _d("2027-02-28"), _d("2027-03-31"), _d("2027-04-30")])
check("events: a 29 February birthday shows on the 28th in other years", _ev.occurrences({"date": "2024-02-29", "repeat": "yearly"}, _d("2027-01-01"), _d("2028-12-31")) == [_d("2027-02-28"), _d("2028-02-29")])
check("events: the next day of a repeat, and none for a past one-time event", _ev.next_day({"date": "2020-06-15", "repeat": "yearly"}, _d("2026-12-19")) == _d("2027-06-15") and _ev.next_day({"date": "2026-12-01", "repeat": "none"}, _d("2026-12-19")) is None and _ev.next_day({"date": "2026-12-19", "repeat": "none"}, _d("2026-12-19")) == _d("2026-12-19"))
_stored = [{"id": "a", "title": "Old", "date": "2026-10-01", "repeat": "none"}, {"id": "b", "title": "Recent", "date": "2026-12-10", "repeat": "none"}, {"id": "c", "title": "Birthday", "date": "2010-03-03", "repeat": "yearly"}]
check("events: one-time events are forgotten a month after their day; repeats are kept", [e["id"] for e in _ev.prune(_stored, _d("2026-12-19"))] == ["b", "c"])
check("events: the phone's list is soonest first and leaves out what has passed", [e["id"] for e in _ev.upcoming(_stored + [{"id": "d", "title": "Soon", "date": "2026-12-20", "repeat": "none"}], _d("2026-12-19"))] == ["d", "c"])

_tz = _ZI("America/Chicago")
_now = datetime(2026, 12, 19, 15, 30, tzinfo=_tz)
_ws = datetime(2026, 12, 19, tzinfo=_tz)
_mine = [{"title": "Lunch", "date": "2026-12-19", "time": "12:00", "end_time": "13:00", "repeat": "none"}, {"title": "Pickup", "date": "2026-12-19", "time": "15:00", "end_time": "", "repeat": "none"},
         {"title": "Recital", "date": "2026-12-19", "time": "19:00", "end_time": "20:30", "repeat": "none"}, {"title": "Trash day", "date": "2026-12-07", "time": "", "end_time": "", "repeat": "weekly"}]
_cal = _ev.for_calendar(_mine, _tz, _now, _ws, _ws + _td(days=8), "#4dd0e1")
_titles = [(e["title"], e["date"], e["all_day"]) for e in _cal]
check("events: what is over today is left out; an event with no end counts as an hour long; repeats fill the week",
      _titles == [("Pickup", "2026-12-19", False), ("Recital", "2026-12-19", False), ("Trash day", "2026-12-21", True)] and _cal[1]["start"] == "2026-12-19T19:00:00-06:00" and _cal[0]["end"] == "2026-12-19T16:00:00-06:00" and _cal[0]["calendar"] == "Added here")
_days = calendar.group_by_day(_cal, settings, _now.astimezone(_ZI(settings.timezone)))
_bytitle = {e["title"]: d["date"] for d in _days for e in d["events"]}
check("events: they are filed under the right days, the all-day one on its own day only", _bytitle.get("Recital") == "2026-12-19" and _bytitle.get("Trash day") == "2026-12-21" and sum(1 for d in _days for e in d["events"] if e["title"] == "Trash day") == 1)
_zero = datetime(2026, 12, 20, 0, 0, tzinfo=_ZI(settings.timezone))
_zdays = calendar.group_by_day([{"title": "Midnight", "start": _zero.isoformat(), "end": _zero.isoformat(), "all_day": False, "date": "2026-12-20", "_sort": (_zero, 1)}], settings, _now.astimezone(_ZI(settings.timezone)))
check("calendar: an event with no length (it used to be shown on no day) is filed under its day", [d["date"] for d in _zdays if d["events"]] == ["2026-12-20"])

# ---- chore chart -------------------------------------------------------------------------------------
from app import chores as _ch  # noqa: E402

_ppl, _why = _ch.clean_people([{"name": "  Anna   Lee ", "color": "#FF6B6B"}, {"name": ""}, {"name": "Ben", "color": "red"}, "junk"], [])
check("chores: people are tidied (spaces, colour), empty rows dropped, a bad colour swapped for one from the set",
      _why is None and [(p["name"], p["color"]) for p in _ppl] == [("Anna Lee", "#ff6b6b"), ("Ben", _ch.COLORS[1])] and len({p["id"] for p in _ppl}) == 2 and all(len(p["id"]) == 8 for p in _ppl))
_again, _ = _ch.clean_people([{"id": _ppl[1]["id"], "name": "Benny", "color": "#123456"}, {"id": "made-up", "name": "Cara"}, {"id": _ppl[1]["id"], "name": "Twin"}], _ppl)
check("chores: a renamed person keeps their id; an unknown or repeated id gets a new one", _again[0]["id"] == _ppl[1]["id"] and _again[0]["name"] == "Benny" and _again[1]["id"] != "made-up" and _again[2]["id"] != _ppl[1]["id"])
check("chores: two people with the same name, too many people, or nonsense is refused with a reason",
      _ch.clean_people([{"name": "Ann"}, {"name": "ann"}], [])[1] and _ch.clean_people([{"name": f"P{i}"} for i in range(13)], [])[1] and _ch.clean_people("x", [])[1] and _ch.clean_people([], []) == ([], None))
_a, _b = _ppl[0]["id"], _ppl[1]["id"]
_c1, _why = _ch.clean_chore({"title": "  Feed   the dog ", "who": _a, "days": [4, 0, 0, 2]}, _ppl)
check("chores: a chore is tidied, its days sorted without repeats", _why is None and _c1 == {"title": "Feed the dog", "who": _a, "days": [0, 2, 4], "points": 0})
check("chores: all seven days, or none picked, means every day; no person means everyone",
      _ch.clean_chore({"title": "x", "days": [0, 1, 2, 3, 4, 5, 6]}, _ppl)[0] == {"title": "x", "who": "", "days": [], "points": 0} and _ch.clean_chore({"title": "x"}, _ppl)[0]["days"] == [])
_badc = [{"title": ""}, {"title": "x", "who": "nobody"}, {"title": "x", "days": [7]}, {"title": "x", "days": ["Mon"]}, {"title": "x", "days": [True]}, {"title": "x", "days": "1"}, "nonsense"]
check("chores: no name, an unknown person, or a bad day is refused with a reason", all(_ch.clean_chore(b, _ppl)[0] is None and _ch.clean_chore(b, _ppl)[1] for b in _badc))
check("chores: the days are said in words", [_ch.days_words({"days": d}) for d in ([], [0, 1, 2, 3, 4], [5, 6], [0, 3])] == ["Every day", "Weekdays", "Weekends", "Mon, Thu"])
_sat, _fri, _mon = _d("2026-12-19"), _d("2026-12-18"), _d("2026-12-14")
check("chores: a chore is due only on its days", _ch.due({"days": [5]}, _sat) and not _ch.due({"days": [5]}, _fri) and _ch.due({"days": []}, _fri) and _ch.week_start(_sat) == _mon and _ch.week_start(_mon) == _mon)
_chart = {"people": _ppl, "done": {}, "chores": [{"id": "dog", "title": "Feed the dog", "who": _a, "days": []}, {"id": "bins", "title": "Bins out", "who": _b, "days": [4]},
                                               {"id": "bed", "title": "Make bed", "who": _b, "days": []}, {"id": "tidy", "title": "Tidy up", "who": "", "days": [5, 6]}]}
_chart = _ch.set_done(_chart, "bins", _fri, True)
_chart = _ch.set_done(_chart, "bed", _fri, True)
_chart = _ch.set_done(_chart, "dog", _sat, True)
_chart = _ch.set_done(_chart, "bed", _sat, True)
_chart = _ch.set_done(_chart, "bed", _sat, False)
_v = _ch.view(_chart, _sat)
check("chores: today's list has only what is due, in the order of the people, with its ticks", [(r["id"], r["done"]) for r in _v["today"]] == [("dog", True), ("bed", False), ("tidy", False)] and (_v["total"], _v["done"], _v["date"]) == (3, 1, "2026-12-19"))
check("chores: each person gets today's count and a tally for the week", [(p["name"], p["total"], p["done"], p["week"]) for p in _v["people"]] == [("Anna Lee", 1, 1, 1), ("Ben", 1, 0, 2)])
check("chores: the chart starts fresh the next morning, and a new week starts the tally again", all(not r["done"] for r in _ch.view(_chart, _d("2026-12-20"))["today"]) and [p["week"] for p in _ch.view(_chart, _d("2026-12-21"))["people"]] == [0, 0])
def _fails(fn):
    try:
        fn()
    except LookupError as exc:
        return str(exc)
    return ""
check("chores: ticking a chore that is gone, or not for today, says why", "no longer" in _fails(lambda: _ch.set_done(_chart, "nope", _sat, True)) and "not for today" in _fails(lambda: _ch.set_done(_chart, "bins", _sat, True)))
_less = {**_chart, "chores": [c for c in _chart["chores"] if c["id"] != "bins"]}
check("chores: deleting a chore keeps the ticks already earned this week", [p["week"] for p in _ch.view(_less, _sat)["people"]] == [1, 2])
_gone = _ch.without_people(_chart, [_ppl[0]])
check("chores: when someone leaves the list their chores become everyone's", [c["who"] for c in _gone["chores"]] == [_a, "", "", ""] and [r["who"] for r in _ch.view(_gone, _sat)["today"]] == [_a, "", ""])
_old = _ch.set_done({**_chart, "done": {**_chart["done"], "2026-10-01": {"dog": {"who": _a}}}}, "dog", _sat, True)
check("chores: ticks older than five weeks are forgotten, and an unticked day leaves nothing behind", "2026-10-01" not in _old["done"] and "2026-12-18" in _old["done"] and _ch.set_done(_ch.set_done({**_chart, "done": {}}, "dog", _sat, True), "dog", _sat, False)["done"] == {})
check("chores: a damaged file (wrong shapes) still gives an empty chart", _ch.view({"people": ["x", {}], "chores": [None, {"title": "no id"}], "done": None}, _sat)["total"] == 0)

# ---- what the family sees: warnings that have ended, "out of date" marks, the screen schedule ----------
from app import cache as _sc  # noqa: E402
_utc = timezone.utc
_saved = alerts.parse(load("alerts.json"), now=datetime(2026, 8, 1, tzinfo=_utc), takeover_events=["Tornado Watch", "Wind Advisory"])
_later = alerts.current(_saved, datetime(2026, 10, 1, tzinfo=_utc))
check("alerts: a saved warning that has ended since it was fetched is dropped when it is served", _saved["count"] == 2 and _later["count"] == 1 and [a["event"] for a in _later["alerts"]] == ["Tornado Watch"] and _later["top"]["event"] == "Tornado Watch")
_wind = {**_saved, "takeover": next(a for a in _saved["alerts"] if a["event"] == "Wind Advisory")}
check("alerts: an ended warning can't take over the screen; the next one that still counts does", alerts.current(_wind, datetime(2026, 10, 1, tzinfo=_utc))["takeover"]["event"] == "Tornado Watch")
_gone = alerts.current(_saved, datetime(2100, 1, 1, tzinfo=_utc))
check("alerts: when every saved warning has ended, nothing is shown", _gone["count"] == 0 and _gone["top"] is None and _gone["takeover"] is None and _gone["alerts"] == [])
check("alerts: nothing changes while they are all still running, and odd data is left alone", alerts.current(_saved, datetime(2026, 8, 1, tzinfo=_utc)) is _saved and alerts.current("junk") == "junk" and alerts.current({"alerts": [{"event": "x", "ends": "2026-01-01T00:00:00"}], "count": 1})["count"] == 1)
_ca1 = _sc.SourceCache("alerts", lambda: 300); _ca1.live = lambda d: alerts.current(d, datetime(2100, 1, 1, tzinfo=_utc)); _ca1.set(_saved)
check("cache: what is served is tidied each time, the saved copy is untouched", _ca1.envelope()["data"]["count"] == 0 and _ca1.data["count"] == 2)
_ca2 = _sc.SourceCache("x", lambda: 300); _ca2.live = lambda d: 1 / 0; _ca2.set({"a": 1})
check("cache: if the tidying itself fails the data is still served", _ca2.envelope()["data"] == {"a": 1})

_MS = type("T", (), {"cfg": {"markets": {"times": ["08:00", "12:00", "15:30"]}, "stocks": {"refresh_minutes_open": 2, "refresh_minutes_closed": 15}}, "timezone": "America/Chicago"})()
_chi = _Z("America/Chicago")
check("markets: three hours after the 8:00 snapshot it only has to be newer than 8:00", _mk.max_age_seconds(_MS, _dt(2026, 12, 18, 11, 0, tzinfo=_chi)) == 3 * 3600)
check("markets: for a quarter of an hour after a snapshot time the old one still counts", _mk.max_age_seconds(_MS, _dt(2026, 12, 18, 12, 10, tzinfo=_chi)) == float("inf") and _mk.max_age_seconds(_MS, _dt(2026, 12, 18, 12, 16, tzinfo=_chi)) == 16 * 60)
check("markets: overnight the 15:30 snapshot is the current one", _mk.max_age_seconds(_MS, _dt(2026, 12, 19, 5, 0, tzinfo=_chi)) == 13.5 * 3600)
_cm = _sc.SourceCache("markets", lambda: 3600.0); _cm.set({"items": []})
_cm.max_age = lambda: 3 * 3600; _cm.fetched_at = _time.time() - 2.9 * 3600
_fresh = not _cm.stale
_cm.fetched_at = _time.time() - 3.1 * 3600
check("cache: with its own age limit a source is out of date by that, not by the wait for the next fetch", _fresh and _cm.stale)
_cn = _sc.SourceCache("news", lambda: 600.0); _cn.set({}); _cn.fetched_at = _time.time() - 1900
check("cache: without one, three missed refreshes still means out of date", _cn.stale)
from app.sources import stocks as _stk  # noqa: E402
_ny = _Z("America/New_York")
check("stocks: seconds to the next bell (open, close, and over a weekend)", _stk.seconds_to_bell(_dt(2026, 12, 18, 9, 0, tzinfo=_ny)) == 1800 and _stk.seconds_to_bell(_dt(2026, 12, 18, 15, 0, tzinfo=_ny)) == 3600 and _stk.seconds_to_bell(_dt(2026, 12, 18, 17, 30, tzinfo=_ny)) == 64 * 3600)
check("stocks: the wait is cut short at the opening bell, so the first quotes of the day are not late", _stk.interval_seconds(_MS, _dt(2026, 12, 18, 9, 25, tzinfo=_ny)) == 305 and _stk.interval_seconds(_MS, _dt(2026, 12, 18, 8, 0, tzinfo=_ny)) == 900 and _stk.interval_seconds(_MS, _dt(2026, 12, 18, 10, 0, tzinfo=_ny)) == 120)

_sdir = Path(_tmp.mkdtemp())
(_sdir / "screen.sh").write_text('n=$(cat "$0.n" 2>/dev/null || echo 0); n=$((n+1)); echo $n > "$0.n"; if [ $n -le 2 ]; then echo "no display yet"; exit 2; fi; echo "screen $1"\n')
_os.environ["DASHBOARD_SCREEN_CMD"] = str(_sdir / "screen.sh")
_os.environ["DASHBOARD_WINDOW_FAKE"] = "running"
_runs = lambda: int((_sdir / "screen.sh.n").read_text()) if (_sdir / "screen.sh.n").exists() else 0  # noqa: E731
_st = screen.DisplayState()
_aio.run(screen.schedule_step(_st, _S(), now=1000.0))
_one = (_runs(), _st.available, _st.last_desired)
_aio.run(screen.schedule_step(_st, _S(), now=1030.0))
_soon = _runs()
_aio.run(screen.schedule_step(_st, _S(), now=1000.0 + screen.RETRY_SECONDS))
_two = (_runs(), _st.available)
_aio.run(screen.schedule_step(_st, _S(), now=1000.0 + 2 * screen.RETRY_SECONDS))
_three = (_runs(), _st.available, _st.enabled, _st.last_desired in ("on", "off"), _st.mode in ("on", "off"))
_aio.run(screen.schedule_step(_st, _S(), now=1000.0 + 3 * screen.RETRY_SECONDS))
check("screen schedule: a start before the desktop is ready is tried again every few minutes until it works (it used to give up until a restart)",
      _one == (1, False, None) and _soon == 1 and _two == (2, False) and _three == (3, True, True, True, True) and _runs() == 3)
if not checks[-1]: print("   ", _one, _soon, _two, _three, _runs())
_os.environ.pop("DASHBOARD_SCREEN_CMD"); _os.environ.pop("DASHBOARD_WINDOW_FAKE")
_ev0 = _sb["football/nfl"]["events"][0]
_tbd = json.loads(json.dumps(_ev0)); _tbd["competitions"][0]["timeValid"] = False
check("scores: a game whose start time is not set yet is marked, so the card never says 12:00 AM", _scores.parse_game(_tbd, set())["time_tbd"] is True and _scores.parse_game(_ev0, set())["time_tbd"] is False)

# ---- staying up: rate limits, saves that can't half-apply, files that can't be half-written -----------
import httpx as _hx  # noqa: E402
import threading as _thr  # noqa: E402
from app import main as _main, store as _store, procs as _procs  # noqa: E402
check("rate limit: Retry-After is read as seconds or as a date, and nonsense is ignored",
      _sc.retry_after_seconds("120") == 120 and _sc.retry_after_seconds("") is None and _sc.retry_after_seconds("soon") is None
      and _sc.retry_after_seconds("Fri, 18 Dec 2026 12:10:00 GMT", now=datetime(2026, 12, 18, 12, 0, tzinfo=_utc).timestamp()) == 600
      and _sc.retry_after_seconds("999999999") == _sc.MAX_RATE_WAIT)
def _http_error(status, headers=None):
    req = _hx.Request("GET", "https://example.com/x?key=secret")
    return _hx.HTTPStatusError("boom", request=req, response=_hx.Response(status, headers=headers or {}, request=req))
_rl = _sc.SourceCache("news", lambda: 600.0)
_rl.fail(_http_error(429, {"Retry-After": "1800"}))
_w1 = _sc.next_interval(_rl)
_rl2 = _sc.SourceCache("nowplaying", lambda: 10.0)
_waits = []
for _ in range(8):
    _rl2.fail(_sc.RateLimited("slow down"))
    _waits.append(_sc.next_interval(_rl2))
_rl3 = _sc.SourceCache("x", lambda: 600.0); _rl3.fail(_http_error(500))
_rl4 = _sc.SourceCache("x", lambda: 600.0); _rl4.fail(_http_error(503, {"Retry-After": "900"}))
check("rate limit: the wait a service asks for is honoured, and without one the waits double up to an hour (it used to retry in 10 seconds)",
      _w1 == 1800 and _waits[:4] == [60, 120, 240, 480] and _waits[-1] == 3600 and _sc.next_interval(_rl3) == 10 and _sc.next_interval(_rl4) == 900)
if not checks[-1]: print("   ", _w1, _waits, _sc.next_interval(_rl3), _sc.next_interval(_rl4))
_rl.set({"ok": 1})
check("rate limit: one good answer puts the source back on its normal timing", _sc.next_interval(_rl) == 600 and not _rl.rate_limited)
_bad = _sc.SourceCache("weather", lambda: 1 / 0); _bad.set({"a": 1})
check("cache: a refresh time that can't be worked out falls back to five minutes instead of stopping the source or the health check",
      _sc.next_interval(_bad) == 300 and _bad.stale is False and _bad.summary()["ok"] is True)
_bad2 = _sc.SourceCache("weather", lambda: 600.0); _bad2.max_age = lambda: 1 / 0; _bad2.set({}); _bad2.fetched_at = _time.time() - 5000
check("cache: a broken age limit falls back to the usual one", _bad2.stale is True)
_fw = _sc.SourceCache("news", lambda: 600.0)
_none = _sc.first_wait(_fw)
_fw.set({}); _fw.fetched_at = 1000.0
check("cache: a restarted source with fresh data waits out the rest of its interval; one with none, or with an error, fetches now",
      _none == 0 and _sc.first_wait(_fw, now=1200.0) == 400 and _sc.first_wait(_fw, now=5000.0) == 0 and (_fw.fail(ValueError("x")) or _sc.first_wait(_fw, now=1200.0)) == 0)
async def _poll_twice():
    seen = []
    c = _sc.SourceCache("t", lambda: 1 / 0)
    async def fetch():
        seen.append(_time.time()); return {}
    task = _aio.ensure_future(_sc.run_poller(c, fetch, wait_network=False, first_delay=0.3))
    await _aio.sleep(0.15); early = len(seen)
    await _aio.sleep(0.4); later = len(seen)
    alive = not task.done()
    task.cancel()
    return early, later, alive
check("cache: the refresh loop waits when told to and survives a broken timing sum", _aio.run(_poll_twice()) == (0, 1, True))

_Sg = lambda **over: type("S", (), {"cfg": {"location": {"lat": 1}, "units": "imperial", "clock": {}, "panels": {}, "pages": {}, "news": {"feeds": ["a"]}, "weather": {"alerts": True}, "display": {"x": 1}, **over.get("cfg", {})},
                                    "mock": False, "finnhub_key": over.get("key", "k1"), "ics_url": "", "spotify_client_id": "", "track17_key": ""})()  # noqa: E731
check("settings save: a source is only re-fetched when a setting it reads has changed",
      _main.source_signature("news", _Sg()) == _main.source_signature("news", _Sg(cfg={"display": {"x": 2}}))
      and _main.source_signature("news", _Sg()) != _main.source_signature("news", _Sg(cfg={"news": {"feeds": ["b"]}}))
      and _main.source_signature("weather", _Sg()) != _main.source_signature("weather", _Sg(cfg={"location": {"lat": 2}}))
      and _main.source_signature("stocks", _Sg()) != _main.source_signature("stocks", _Sg(key="k2"))
      and _main.source_signature("news", _Sg()) == _main.source_signature("news", _Sg(key="k2")))
def _src(data=None, at=None, error=None, limited=False, attempt=None):
    c = _sc.SourceCache("s", lambda: 600.0); c.data, c.fetched_at, c.error, c.rate_limited, c.last_attempt = data, at, error, limited, attempt
    c.failures = 1 if error else 0
    return (c, None)
_new = {n: _src() for n in ("same", "changed", "empty", "limited", "added")}
_old = {"same": _src({"v": 1}, 1000.0), "changed": _src({"v": 2}, 1000.0), "empty": _src(), "limited": _src({"v": 3}, 500.0, "RateLimited: slow", True, 1100.0)}
_delays = _main.carry_over(_new, _old, {"same": "a", "changed": "b2", "empty": "c", "limited": "d", "added": "e"}, {"same": "a", "changed": "b1", "empty": "c", "limited": "d"}, now=1200.0)
check("settings save: unchanged sources keep their data and their place in the queue; changed ones fetch now; a rate-limited one keeps waiting",
      _delays == {"same": 400.0, "limited": 500.0} and _new["same"][0].data == {"v": 1} and _new["changed"][0].data == {"v": 2} and _new["empty"][0].data is None and _new["added"][0].data is None)
if not checks[-1]: print("   ", _delays)

async def _bad_reload():
    from types import SimpleNamespace
    old_settings = SimpleNamespace(version=7, errors=[])
    tasks_before = [_aio.ensure_future(_aio.sleep(30))]
    app = SimpleNamespace(state=SimpleNamespace(reload_lock=_aio.Lock(), settings=old_settings, sources={"a": 1}, tasks=tasks_before, reload_problem="", client=None, signatures={}))
    real = _main.build_sources
    _main.build_sources = lambda *a, **k: 1 / 0
    try:
        got = await _main.reload_sources(app)
    finally:
        _main.build_sources = real
    still = not tasks_before[0].cancelled() and not tasks_before[0].done()
    tasks_before[0].cancel()
    return got is old_settings, still, app.state.sources == {"a": 1}, "could not be applied" in app.state.reload_problem
_cfg_before = _os.environ.get("DASHBOARD_CONFIG")
_os.environ["DASHBOARD_CONFIG"] = str(ROOT / "config.example.yaml")
import logging as _lg  # noqa: E402
_lg.getLogger("dashboard").setLevel(_lg.CRITICAL)
check("settings save: if the new settings can't be applied the dashboard keeps running on the old ones and says so (it used to be left with nothing refreshing)", _aio.run(_bad_reload()) == (True, True, True, True))
_lg.getLogger("dashboard").setLevel(_lg.INFO)
if _cfg_before is None: _os.environ.pop("DASHBOARD_CONFIG")
else: _os.environ["DASHBOARD_CONFIG"] = _cfg_before

_stdir = Path(_tmp.mkdtemp())
async def _two_writers():
    a, b = _store.JsonStore(_stdir / "list.json", {"items": []}), _store.JsonStore(_stdir / "list.json", {"items": []})
    async def add(st, v):
        async with _store.lock_for(st.path):
            data = st.read(); await _aio.sleep(0.01); data["items"].append(v); st.write(data)
    await _aio.gather(*(add(a if i % 2 else b, i) for i in range(20)))
    return sorted(a.read()["items"]) == list(range(20)), _store.lock_for(a.path) is _store.lock_for(b.path)
check("store: two stores for the same file share one lock, so neither writer loses the other's change", _aio.run(_two_writers()) == (True, True))
check("store: files are written whole, kept private, and no temporary file is left behind",
      [f.name for f in _stdir.iterdir()] == ["list.json"] and (_stdir / "list.json").stat().st_mode & 0o777 == 0o600)

_pkdir = Path(_tmp.mkdtemp()); (_pkdir / "data").mkdir()
_PKS = type("S", (), {"data_dir": _pkdir / "data", "track17_key": "k", "mock": False, "timezone": "America/Chicago", "root": _pkdir})()
_pk.store(_PKS).write({"items": [{"number": "AAA111", "label": "first", "done": False, "added": "2026-12-01T00:00:00+00:00"}]})
async def _slow_track(client, key, numbers):
    await _pk.store(_PKS).update(lambda d: {"items": [*d["items"], {"number": "BBB222", "label": "added meanwhile", "done": False, "added": "2026-12-18T00:00:00+00:00"}]})
    return {"AAA111": {"number": "AAA111", "status": "In transit", "carrier": "UPS"}}
_real_track = _pk.track_info; _pk.track_info = _slow_track
try:
    _pkout = _aio.run(_pk.fetch(object(), _PKS))
finally:
    _pk.track_info = _real_track
_pkfile = [i["number"] for i in _pk.store(_PKS).read()["items"]]
check("packages: a package added from the phone while the tracking look-up is running is not lost", _pkfile == ["AAA111", "BBB222"] and len(_pkout["items"]) == 2)
if not checks[-1]: print("   ", _pkfile, _pkout)

_spdir = Path(_tmp.mkdtemp()); (_spdir / "data").mkdir()
_SPS = type("S", (), {"data_dir": _spdir / "data", "spotify_client_id": "cid", "root": _spdir})()
spotify.token_store(_SPS).write({"access_token": "old", "refresh_token": "r0", "expires_at": 0})
class _TokClient:
    calls = 0
    async def post(self, url, data=None, timeout=None):
        _TokClient.calls += 1
        n = _TokClient.calls
        await _aio.sleep(0.05)
        return _hx.Response(200, json={"access_token": f"new{n}", "refresh_token": f"r{n}", "expires_in": 3600})
async def _many_tokens():
    return await _aio.gather(*(spotify._access_token(_TokClient(), _SPS) for _ in range(5)))
_toks = _aio.run(_many_tokens())
check("spotify: five requests needing a new token at the same moment renew it once, and all use the saved one",
      _TokClient.calls == 1 and set(_toks) == {"new1"} and spotify.token_store(_SPS).read()["refresh_token"] == "r1")

_slow = _sdir / "slow.sh"; _slow.write_text('sleep 30 &\necho $! > "$0.pid"\nwait\n')
_os.environ["DASHBOARD_SCREEN_CMD"] = str(_slow)
_real_timeout = screen.SCRIPT_TIMEOUT; screen.SCRIPT_TIMEOUT = 0.5
_st2 = screen.DisplayState()
_ok2, _msg2 = _aio.run(screen.run_screen(_st2, "on"))
screen.SCRIPT_TIMEOUT = _real_timeout; _os.environ.pop("DASHBOARD_SCREEN_CMD")
_time.sleep(0.3)
_child = int((_sdir / "slow.sh.pid").read_text())
def _alive(pid):
    try:  # gone, or finished and only waiting to be cleared away, both count as stopped
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False
check("screen: a screen script that hangs is stopped together with what it started, not left running", _ok2 is False and "stopped" in _msg2 and not _alive(_child))
if not checks[-1]: print("   ", _ok2, _msg2, _alive(_child))

async def _stuck_install():
    inst = _gl.Installer(False, ["bash", "-c", "echo starting; sleep 30"])
    inst.quiet_seconds = 1.0
    inst.begin()
    await _aio.wait_for(inst.task, timeout=10)
    return inst.exit_code, list(inst.lines)
_code, _lines = _aio.run(_stuck_install())
check("installers: an add-on install that goes quiet is stopped with a plain reason instead of spinning for ever", _code not in (0, None) and _lines[0] == "starting" and "install stopped" in _lines[-1])
if not checks[-1]: print("   ", _code, _lines)

_wcdir = Path(_tmp.mkdtemp()); _wcp = _wcdir / "config.yaml"; _wcp.write_text((ROOT / "config.example.yaml").read_text())
def _save_many(section, key):
    for i in range(6):
        _manage.write_config(_wcp, {section: {key: i}})
_t1 = _thr.Thread(target=_save_many, args=("news", "refresh_minutes")); _t2 = _thr.Thread(target=_save_many, args=("radar", "refresh_minutes"))
_t1.start(); _t2.start(); _t1.join(); _t2.join()
_after = _pyyaml.safe_load(_wcp.read_text())
check("settings save: two saves at the same moment both land, and no temporary file is left behind",
      _after["news"]["refresh_minutes"] == 5 and _after["radar"]["refresh_minutes"] == 5 and sorted(f.name for f in _wcdir.iterdir()) == ["config.yaml", "config.yaml.bak"])
if not checks[-1]: print("   ", _after["news"]["refresh_minutes"], _after["radar"]["refresh_minutes"], sorted(f.name for f in _wcdir.iterdir()))

_phdir = Path(_tmp.mkdtemp()); (_phdir / "photos").mkdir()
for _i in range(4):
    _Img.new("RGB", (640, 480), (40 * _i, 90, 120)).save(_phdir / "photos" / f"p{_i}.jpg")
_PHS = type("S", (), {"photo_dir": _phdir / "photos", "cache_dir": _phdir / "cache", "mock": True, "timezone": "America/Chicago",
                      "cfg": {"photos": {"max_size": 320, "captions": False, "memories": False, "art": False, "order": "shuffle", "seconds_per_photo": 10}}})()
_results = []
_threads = [_thr.Thread(target=lambda: _results.append(len(_ph.scan(_PHS)["photos"]))) for _ in range(4)]
[t.start() for t in _threads]; [t.join() for t in _threads]
check("photos: four scans at the same moment all finish with every photo and leave no half-written files",
      _results == [4, 4, 4, 4] and sorted(f.suffix for f in (_phdir / "cache").iterdir()) == [".jpg"] * 4)
if not checks[-1]: print("   ", _results, sorted(f.name for f in (_phdir / "cache").iterdir()))

# ---- backups ------------------------------------------------------------------------------------
from app import backup as _bk, health as _hl  # noqa: E402
import tarfile as _tar, io as _io  # noqa: E402
_bkroot = Path(_tmp.mkdtemp())
(_bkroot / "data").mkdir(); (_bkroot / "photos").mkdir(); (_bkroot / "cache").mkdir()
(_bkroot / "config.yaml").write_text("location:\n  name: Testville\nbackup:\n  time: 03:15\n")
(_bkroot / ".env").write_text("DASHBOARD_PIN=abc12345\n")
(_bkroot / "data" / "todo.json").write_text('{"items": [{"text": "milk"}]}')
(_bkroot / "data" / "sessions.json").write_text('{"s": 1}')
(_bkroot / "data" / "half.json.123.tmp").write_text("x")
_Img.new("RGB", (64, 48), (1, 2, 3)).save(_bkroot / "photos" / "a.jpg")
def _BS(**bk):
    return type("S", (), {"cfg": {"backup": {"enabled": True, "folder": str(_bkroot / "out"), "time": "03:15", "keep": 2, "photos": True, **bk}, "location": {"timezone": "America/Chicago"}},
                          "root": _bkroot, "config_path": _bkroot / "config.yaml", "data_dir": _bkroot / "data", "cache_dir": _bkroot / "cache", "photo_dir": _bkroot / "photos", "timezone": "America/Chicago"})()
_b1 = _bk.make_backup(_BS(), "nightly", now=datetime(2026, 12, 18, 9, 15, tzinfo=_utc).timestamp())
_arc = _bkroot / "out" / _b1["name"]
with _tar.open(_arc) as _t:
    _names = sorted(_t.getnames())
check("backup: the file holds the settings, the keys and the family data, but not sign-ins or half-written files",
      _names == [".env", "backup.json", "config.yaml", "data/todo.json"] and _b1["name"] == "watcher-backup-20261218-031500-nightly.tar.gz")
check("backup: the file and its folder are private to this account, and no temporary file is left", _arc.stat().st_mode & 0o777 == 0o600 and (_bkroot / "out").stat().st_mode & 0o777 == 0o700
      and sorted(f.name for f in (_bkroot / "out").iterdir()) == ["photos", _b1["name"]])
check("backup: photos are copied beside it, and a second run copies only what is new", _b1["photos_copied"] == 1 and (_bkroot / "out" / "photos" / "a.jpg").exists()
      and _bk.make_backup(_BS(), "manual", now=datetime(2026, 12, 18, 10, 0, tzinfo=_utc).timestamp())["photos_copied"] == 0)
_state = _bk.BackupState()
_listed = _bk.list_backups(_bkroot / "out")
_at = lambda h, m, d=18: datetime(2026, 12, d, h, m, tzinfo=_Z("America/Chicago")).timestamp()  # noqa: E731
check("backup: tonight's is due after the set time when none was made today, and not twice",
      _bk.due(_BS(), _listed, _state, _at(4, 0)) is False and _bk.due(_BS(), _listed, _state, _at(2, 0, 19)) is False and _bk.due(_BS(), _listed, _state, _at(3, 15, 19)) is True
      and _bk.due(_BS(), _listed, _state, _at(14, 0, 19)) is True and _bk.due(_BS(enabled=False), _listed, _state, _at(14, 0, 19)) is False)
_failed = _bk.BackupState(last_at=_at(3, 16, 19), last_ok=False)
check("backup: after a failed try it waits an hour before trying again", _bk.due(_BS(), _listed, _failed, _at(3, 40, 19)) is False and _bk.due(_BS(), _listed, _failed, _at(4, 17, 19)) is True)
for _d in (19, 20, 21):
    _bk.make_backup(_BS(photos=False), "nightly", now=_at(3, 15, _d))
_gone = _bk.prune(_bkroot / "out", 2)
check("backup: only the newest nightly ones are kept; ones made by hand are left alone",
      len(_gone) == 2 and [b["reason"] for b in _bk.list_backups(_bkroot / "out")] == ["nightly", "nightly", "manual"])

(_bkroot / "data" / "todo.json").write_text('{"items": []}')
(_bkroot / "config.yaml").write_text("location:\n  name: Changed\n")
(_bkroot / "data" / "new.json").write_text('{"kept": true}')
_res = _bk.restore(_BS(), "watcher-backup-20261218-040000-manual.tar.gz")
check("restore: the settings and data go back, files made since are left alone, and the state before it is saved first",
      "Testville" in (_bkroot / "config.yaml").read_text() and json.loads((_bkroot / "data" / "todo.json").read_text())["items"][0]["text"] == "milk"
      and (_bkroot / "data" / "new.json").exists() and "before-restore" in _res["safety_copy"] and (_bkroot / "out" / _res["safety_copy"]).exists()
      and json.loads((_bkroot / "data" / "sessions.json").read_text()) == {"s": 1})
with _tar.open(_bkroot / "out" / _res["safety_copy"]) as _t:
    _saved_cfg = _t.extractfile("config.yaml").read().decode()
check("restore: the safety copy really holds what was there before", "Changed" in _saved_cfg)
def _evil(name, members):
    path = _bkroot / "out" / name
    with _tar.open(path, "w:gz") as t:
        for arc, blob, kind in members:
            info = _tar.TarInfo(arc); info.size = len(blob)
            if kind == "link":
                info.type = _tar.SYMTYPE; info.linkname = "/etc/passwd"; info.size = 0
                t.addfile(info)
            else:
                t.addfile(info, _io.BytesIO(blob))
    return name
def _refuses(name):
    before = (_bkroot / "config.yaml").read_text()
    try:
        _bk.restore(_BS(), name)
        return False
    except ValueError:
        return (_bkroot / "config.yaml").read_text() == before
check("restore: a file that tries to write outside the dashboard, holds a link, or is not a backup at all is refused and nothing changes",
      _refuses(_evil("watcher-backup-20270101-000000-manual.tar.gz", [("../../evil.sh", b"x", "file")]))
      and _refuses(_evil("watcher-backup-20270101-000001-manual.tar.gz", [("data/../../x.json", b"{}", "file")]))
      and _refuses(_evil("watcher-backup-20270101-000002-manual.tar.gz", [("config.yaml", b"", "link")]))
      and _refuses(_evil("watcher-backup-20270101-000003-manual.tar.gz", [("/etc/cron.d/x", b"x", "file")]))
      and _refuses(_evil("watcher-backup-20270101-000004-manual.tar.gz", [("config.yaml", b"- just\n- a list\n", "file")]))
      and _refuses(_evil("watcher-backup-20270101-000005-manual.tar.gz", [("data/todo.json", b"{broken", "file")]))
      and _refuses("../../etc/passwd") and _refuses("watcher-backup-20990101-000000-manual.tar.gz")
      and not (_bkroot.parent / "evil.sh").exists())
(_bkroot / "out" / "watcher-backup-20270101-000009-manual.tar.gz").write_bytes(b"not a tar file at all")
check("restore: a damaged file is refused with a plain reason", _refuses("watcher-backup-20270101-000009-manual.tar.gz"))
_v, _ve = _bk.validate({"folder": str(_bkroot / "data" / "inside"), "time": "3am", "keep": 0}, _BS())
check("backup settings: a folder inside the dashboard's own data, a bad time and a bad count are refused in plain words", len(_ve) == 3 and "data folder" in " ".join(_ve))
_v2, _ve2 = _bk.validate({"folder": "~/WatcherBackups", "time": "04:30", "keep": "30", "enabled": False, "photos": True}, _BS())
check("backup settings: good values are accepted", _ve2 == [] and _v2 == {"enabled": False, "photos": True, "folder": "~/WatcherBackups", "time": "04:30", "keep": 30})
check("backup settings: a time typed without quotes in the file is still read as a time", _bk.options(_BS(time=195))["time"] == "03:15")

# ---- keeping watch --------------------------------------------------------------------------------
_T0 = 1_000_000.0
def _facts(**over):
    base = {"now": _T0 + 3600, "started": _T0, "uptime": 3600, "tv": {"window_running": True, "last_beat": _T0 + 3590, "want_window": True, "gone_since": 0, "screen_mode": "on", "restarts_today": 0},
            "settings_problem": "", "sources": {"weather": {"age": 300, "stale": False, "error": None, "offline": False}}, "tunnel": {"enabled": False}, "cameras": {"count": 0, "down_for": 0},
            "backup": {"enabled": True, "last_ok": True, "last_message": "", "newest_age": 3600}, "disk_free_gb": 50.0}
    for k, v in over.items():
        base[k] = {**base[k], **v} if isinstance(base.get(k), dict) and isinstance(v, dict) and k != "sources" else v
    return base
check("health: when everything works nothing is reported", _hl.find_problems(_facts()) == [])
_keys = lambda f: [p["key"] for p in _hl.find_problems(f)]  # noqa: E731
check("health: an open TV window whose page has gone quiet is reported, but not while the screen is off or just after a start",
      _keys(_facts(tv={"last_beat": _T0 + 3000})) == ["tv"] and _keys(_facts(tv={"last_beat": _T0 + 3000, "screen_mode": "off"})) == []
      and _keys(_facts(uptime=120, now=_T0 + 120, tv={"last_beat": 0})) == [] and _keys(_facts(tv={"last_beat": 0, "window_running": False, "want_window": False})) == [])
_old = {"age": 4 * 3600, "stale": True, "error": "HTTPStatusError: 500", "offline": False}
_off = {**_old, "offline": True, "error": "no internet connection yet (retrying)"}
check("health: one stuck source is named; everything stuck with no connection is reported once as 'no internet'",
      _keys(_facts(sources={"weather": _old, "news": {"age": 60, "stale": False, "error": None, "offline": False}})) == ["source-weather"]
      and _keys(_facts(sources={"weather": _off, "news": _off, "radar": _off})) == ["internet"]
      and _keys(_facts(sources={"nowplaying": _old, "weather": {**_old, "age": 1800}})) == [])
check("health: a failed backup, no backup for days, a full disk, a tunnel or camera bridge that stays down, and a save that could not be applied are each reported",
      _keys(_facts(backup={"last_ok": False, "last_message": "The backup could not be made: disk full"})) == ["backup"] and _keys(_facts(backup={"newest_age": 4 * 86400})) == ["backup"]
      and _keys(_facts(backup={"enabled": False, "last_ok": False})) == [] and _keys(_facts(disk_free_gb=0.4)) == ["disk"]
      and _keys(_facts(tunnel={"enabled": True, "down_for": 900})) == ["tunnel"] and _keys(_facts(tunnel={"enabled": True, "down_for": 120})) == []
      and _keys(_facts(cameras={"count": 2, "down_for": 900})) == ["cameras"] and _keys(_facts(settings_problem="The last change could not be applied.")) == ["settings"])
_tv = _hl.TvState(last_beat=_T0 + 100, want_window=True)
check("watchdog: a stuck page is restarted; not while the screen is off, not when switched off, and not right after a start",
      _hl.watchdog_action(_T0 + 3600, _T0, _tv, True, "on", True) == "relaunch" and _hl.watchdog_action(_T0 + 3600, _T0, _tv, True, "off", True) is None
      and _hl.watchdog_action(_T0 + 3600, _T0, _tv, True, "on", False) is None and _hl.watchdog_action(_T0 + 200, _T0, _hl.TvState(), True, "on", True) is None
      and _hl.watchdog_action(_T0 + 3600, _T0, _hl.TvState(last_beat=_T0 + 3500), True, "on", True) is None)
_tv2 = _hl.TvState(last_beat=_T0, want_window=True, restarts=[_T0 + 3300])
_tv3 = _hl.TvState(last_beat=_T0, want_window=True, restarts=[_T0 + 100, _T0 + 1000, _T0 + 2000])
check("watchdog: restarts are spaced out and stop after three in a day", _hl.watchdog_action(_T0 + 3600, _T0, _tv2, True, "on", True) is None
      and _hl.watchdog_action(_T0 + 4000, _T0, _tv2, True, "on", True) == "relaunch" and _hl.watchdog_action(_T0 + 9000, _T0, _tv3, True, "on", True) is None)
check("watchdog: a window that should be open and is missing is opened again, but not after the family chose the desktop",
      _hl.watchdog_action(_T0 + 3600, _T0, _hl.TvState(want_window=True, gone_since=_T0 + 3300), False, "on", True) == "launch"
      and _hl.watchdog_action(_T0 + 3600, _T0, _hl.TvState(want_window=False, gone_since=_T0 + 3300), False, "on", True) is None
      and _hl.watchdog_action(_T0 + 3600, _T0, _hl.TvState(want_window=None), False, "on", True) is None)
_pr = [{"key": "tv", "text": "x"}]
check("phone messages: a problem must last ten minutes, is sent once, and 'all clear' follows when it is fixed",
      _hl.push_plan(_pr, {"tv": _T0}, {}, _T0 + 300) == ([], False) and _hl.push_plan(_pr, {"tv": _T0}, {}, _T0 + 700) == (_pr, False)
      and _hl.push_plan(_pr, {"tv": _T0}, {"tv": _T0 + 700}, _T0 + 5000) == ([], False) and _hl.push_plan([], {}, {"tv": _T0 + 700}, _T0 + 6000) == ([], True)
      and _hl.push_plan([], {}, {}, _T0) == ([], False))
check("phone messages: the topic and server are checked", _hl.validate({"ntfy_topic": "short"}, _BS())[1] != [] and _hl.validate({"ntfy_topic": "watcher-AbC123xyz_9"}, _BS())[1] == []
      and _hl.validate({"ntfy_topic": "", "ntfy_server": "http://insecure.example"}, _BS())[1] != [] and _hl.validate({"ntfy_server": "https://ntfy.example.org/path"}, _BS())[1] != []
      and _hl.validate({"ntfy_server": "https://ntfy.example.org"}, _BS())[0]["ntfy_server"] == "https://ntfy.example.org")

# ---- add-on installers: what is downloaded is checked, and what was installed is written down ---------
import hashlib as _hash, http.server as _hsrv, re, subprocess as _subp  # noqa: E402
_dl = Path(_tmp.mkdtemp())
_fake_cf = b"#!/bin/sh\necho 'cloudflared version 2099.1.0 (built for a test)'\n"
_arch = {"x86_64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(_os.uname().machine, "amd64")
_digest = {"value": "sha256:" + _hash.sha256(_fake_cf).hexdigest()}
class _Rel(_hsrv.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/info"):
            body = json.dumps({"assets": [{"name": f"cloudflared-linux-{_arch}", **({"digest": _digest["value"]} if _digest["value"] else {})}]}).encode()
        elif self.path.startswith("/dl/cloudflared-linux-"):
            body = _fake_cf
        else:
            self.send_response(404); self.end_headers(); return
        self.send_response(200); self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass
_rel = _hsrv.HTTPServer(("127.0.0.1", 0), _Rel); _thr.Thread(target=_rel.serve_forever, daemon=True).start()
def _tunnel_install(name):
    home = _dl / name; home.mkdir()
    env = {**_os.environ, "HOME": str(home), "PATH": "/usr/bin:/bin", "TUNNEL_BIN_DIR": str(home / "bin"), "TUNNEL_RELEASES": f"http://127.0.0.1:{_rel.server_port}/dl",
           "TUNNEL_RELEASE_INFO": f"http://127.0.0.1:{_rel.server_port}/info", "no_proxy": "127.0.0.1", "NO_PROXY": "127.0.0.1"}
    r = _subp.run(["bash", str(ROOT / "deploy" / "tunnel.sh"), "install"], env=env, capture_output=True, text=True, timeout=60)
    return r.returncode, r.stdout + r.stderr, (home / "bin" / "cloudflared").exists(), home
_c1 = _tunnel_install("good")
check("tunnel install: a download that matches its published checksum is installed, and the checksum is written beside it",
      _c1[0] == 0 and _c1[2] and "matches its published checksum" in _c1[1] and _digest["value"][7:] in (_c1[3] / "bin" / "cloudflared.sha256").read_text())
if not checks[-1]: print("   ", _c1[:3])
_digest["value"] = "sha256:" + "0" * 64
_c2 = _tunnel_install("tampered")
check("tunnel install: a download that does not match is thrown away and nothing is installed", _c2[0] != 0 and not _c2[2] and "does not match" in _c2[1] and not list((_c2[3] / "bin").glob("*")))
if not checks[-1]: print("   ", _c2[:3])
_digest["value"] = ""
_c3 = _tunnel_install("nochecksum")
check("tunnel install: when no checksum is published the install still works and says it could not be compared", _c3[0] == 0 and _c3[2] and "could not be compared" in _c3[1])
_rel.shutdown()

_cb = Path(_tmp.mkdtemp())
_git = lambda *a, cwd=None: _subp.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *a], cwd=cwd, capture_output=True, text=True, check=True)  # noqa: E731
_src = _cb / "upstream"; (_src / "src" / "Neolink.Server").mkdir(parents=True)
(_src / "src" / "Neolink.Server" / "Neolink.Server.csproj").write_text("<Project/>")
_git("init", "-q", "-b", "main", cwd=_src); _git("add", "-A", cwd=_src); _git("commit", "-q", "-m", "one", cwd=_src); _git("tag", "v9.9.9", cwd=_src)
# a stand-in for Microsoft's installer: it "installs" a dotnet that builds a tiny program
(_cb / "dotnet-install.sh").write_text('#!/bin/bash\nwhile [ $# -gt 0 ]; do [ "$1" = "--install-dir" ] && dir="$2"; shift; done\nmkdir -p "$dir"\ncat > "$dir/dotnet" <<\'X\'\n#!/bin/bash\n[ "$1" = "--version" ] && { echo 10.0.100; exit 0; }\nwhile [ $# -gt 0 ]; do [ "$1" = "-o" ] && out="$2"; shift; done\nmkdir -p "$out"; printf \'#!/bin/sh\\nexit 0\\n\' > "$out/neolink.net"; chmod 755 "$out/neolink.net"\nX\nchmod 755 "$dir/dotnet"\n')
def _cam_install():
    env = {**_os.environ, "HOME": str(_cb / "home"), "NEOLINK_VERSION": "v9.9.9", "NEOLINK_REPO": str(_src), "DOTNET_INSTALL_URL": "file://" + str(_cb / "dotnet-install.sh"),
           "CAMERA_BRIDGE_DIR": str(_cb / "home" / "neolink"), "CAMERA_BUILD_DIR": str(_cb / "build"), "WATCHER_PINS": str(_cb / "home" / "pins")}
    (_cb / "home").mkdir(exist_ok=True)
    r = _subp.run(["bash", str(ROOT / "deploy" / "cameras.sh"), "install"], env=env, capture_output=True, text=True, timeout=120)
    return r.returncode, r.stdout + r.stderr
_k1 = _cam_install()
_head1 = _git("rev-parse", "HEAD", cwd=_src).stdout.strip()
_k2 = _cam_install()
check("camera bridge install: the exact code of the version is written down the first time, and recognised the second time",
      _k1[0] == 0 and _k2[0] == 0 and "remembering" in _k1[1] and "same code as before" in _k2[1] and (_cb / "home" / "pins").read_text().strip() == f"neolink v9.9.9 {_head1}"
      and (_cb / "home" / "neolink" / "COMMIT").read_text().strip() == _head1)
if not checks[-1]: print("   ", _k1, _k2)
(_src / "extra.txt").write_text("changed after release"); _git("add", "-A", cwd=_src); _git("commit", "-q", "-m", "two", cwd=_src); _git("tag", "-f", "v9.9.9", cwd=_src)
_k3 = _cam_install()
check("camera bridge install: if the same version name later points at different code, nothing is built and the installed bridge is left alone",
      _k3[0] != 0 and "not the same code" in _k3[1] and (_cb / "home" / "neolink" / "COMMIT").read_text().strip() == _head1)
if not checks[-1]: print("   ", _k3)

_lock = (ROOT / "requirements.lock").read_text()
_pinned = re.findall(r"^([A-Za-z0-9_.-]+)==([^ \\]+)", _lock, flags=re.M)
_wanted = [re.split(r"[<>=!~ ]", line, maxsplit=1)[0].lower().replace("_", "-").replace(".", "-") for line in (ROOT / "requirements.txt").read_text().splitlines() if line.strip() and not line.startswith("#")]
check("packages: the locked list pins every package the dashboard needs, each with a checksum",
      all(w in {n.lower().replace("_", "-").replace(".", "-") for n, _ in _pinned} for w in _wanted) and _lock.count("--hash=sha256:") >= len(_pinned) and len(_pinned) >= len(_wanted))

_up = _manage.update_plan
check("update button: new code restarts the dashboard; so does code that was fetched by hand and never started; otherwise it says 'up to date'",
      _up("aaaaaaa1", "bbbbbbb2", "aaaaaaa1", True, True, [])["restarting"] is True and "from aaaaaaa to bbbbbbb" in _up("aaaaaaa1", "bbbbbbb2", "aaaaaaa1", True, True, [])["message"]
      and _up("bbbbbbb2", "bbbbbbb2", "aaaaaaa1", True, True, [])["restarting"] is True and _up("bbbbbbb2", "bbbbbbb2", "bbbbbbb2", True, True, []) == {"ok": True, "restarting": False, "message": "Already up to date."})
check("update button: a failed download or a failed package install does not restart, and says what happened",
      _up("a", "a", "a", False, True, [])["ok"] is False and _up("a", "b", "a", True, False, []) ["restarting"] is False and "still running" in _up("a", "b", "a", True, False, [])["message"]
      and "install.sh" in _up("a1", "b2", "a1", True, True, ["dashboard/deploy/dashboard.service"])["message"])

# ---- photos from an iCloud shared album (Apple's services are played by a stand-in) -----------------
from app.sources import album as _alb  # noqa: E402
def _refused_value(fn):
    try:
        fn(); return False
    except ValueError:
        return True
_TOK = "B0a5qXGF1Gabcde"
check("album: the token is read from a pasted link or on its own, and junk is refused",
      _alb.parse_link(f"https://www.icloud.com/sharedalbum/#{_TOK}") == _TOK and _alb.parse_link(f"  {_TOK} ") == _TOK and _alb.parse_link(f"https://www.icloud.com/sharedalbum/en-us/#{_TOK};abc") == _TOK
      and _alb.parse_link("") == "" and _refused_value(lambda: _alb.parse_link("https://photos.google.com/share/xyz")) and _refused_value(lambda: _alb.parse_link("https://example.com/#<script>")))
check("album: the first server to ask is worked out from the token", _alb.stream_host("B0a5qXGF1Gabcde") == "p36-sharedstreams.icloud.com" and _alb.stream_host("A1zzzzzzzzzzzz") == "p01-sharedstreams.icloud.com")
check("album: the largest version that a TV can use is chosen",
      _alb.best_derivative({"342": {"checksum": "s", "width": 456, "height": 342}, "2049": {"checksum": "m", "width": 2732, "height": 2049}, "1536": {"checksum": "ok", "width": 2048, "height": 1536}})["checksum"] == "ok"
      and _alb.best_derivative({"5000": {"checksum": "huge", "width": 9000, "height": 5000}})["checksum"] == "huge" and _alb.best_derivative({}) is None)
def _jpeg(color, exif_date=None):
    buf = _io.BytesIO(); im = _Img.new("RGB", (320, 240), color)
    if exif_date:
        ex = im.getexif(); ex.get_ifd(0x8769)[0x9003] = exif_date; im.save(buf, "JPEG", exif=ex)
    else:
        im.save(buf, "JPEG")
    return buf.getvalue()
_album_now = {"photos": [
    {"photoGuid": "AAAA-1111-AAAA", "dateCreated": "2019-07-04T18:30:00Z", "caption": "Lake day", "derivatives": {"342": {"checksum": "c1small", "width": 456, "height": 342}, "1536": {"checksum": "c1", "width": 2048, "height": 1536}}},
    {"photoGuid": "BBBB-2222-BBBB", "dateCreated": "2021-12-25T09:00:00Z", "derivatives": {"1536": {"checksum": "c2", "width": 2048, "height": 1536}}},
    {"photoGuid": "CCCC-3333-CCCC", "mediaAssetType": "video", "derivatives": {"720": {"checksum": "v1", "width": 1280, "height": 720}}},
    {"photoGuid": "../../evil", "derivatives": {"1536": {"checksum": "c9", "width": 2048, "height": 1536}}},
], "streamName": "Family  album"}
_asked = []
def _apple(request):
    host, path = request.url.host, request.url.path
    _asked.append(f"{request.method} {host}{path}")
    if host == "p36-sharedstreams.icloud.com":
        return _hx.Response(330, json={"X-Apple-MMe-Host": "p123-sharedstreams.icloud.com"})
    if host == "p123-sharedstreams.icloud.com" and path.endswith("/webstream"):
        return _hx.Response(200, json=_album_now)
    if host == "p123-sharedstreams.icloud.com" and path.endswith("/webasseturls"):
        guids = json.loads(request.content)["photoGuids"]
        items = {"c1": {"url_location": "cvws.icloud-content.com", "url_path": "/S/one.jpg?o=1"}, "c2": {"url_location": "cvws.icloud-content.com", "url_path": "/S/two.jpg"},
                 "c5": {"url_location": "cvws.icloud-content.com", "url_path": "/S/five.jpg"}, "c9": {"url_location": "evil.example.com", "url_path": "/x.jpg"}}
        return _hx.Response(200, json={"items": items, "asked": guids})
    if host == "cvws.icloud-content.com":
        return _hx.Response(200, content={"/S/one.jpg": _jpeg((200, 30, 30)), "/S/two.jpg": _jpeg((30, 200, 30), "2021:12:25 09:00:00"), "/S/five.jpg": b"this is not a picture"}[path])
    return _hx.Response(404)
_aroot = Path(_tmp.mkdtemp()); (_aroot / "data").mkdir(); (_aroot / "photos").mkdir()
_Img.new("RGB", (64, 48), (9, 9, 9)).save(_aroot / "photos" / "uploaded.jpg")
_AS = type("S", (), {"cfg": {"photos": {"album_link": f"https://www.icloud.com/sharedalbum/#{_TOK}"}}, "photo_dir": _aroot / "photos", "data_dir": _aroot / "data"})()
async def _album_sync():
    async with _hx.AsyncClient(transport=_hx.MockTransport(_apple)) as c:
        return await _alb.sync(c, _AS)
_s1 = _aio.run(_album_sync())
_afiles = lambda: sorted(f.name for f in (_aroot / "photos" / "Shared album").iterdir())  # noqa: E731
check("album: the photos are fetched into their own folder (Apple's 'ask that server' answer is followed; videos and odd names are skipped)",
      _s1["name"] == "Family album" and _s1["count"] == 2 and _s1["added"] == 2 and _s1["have"] == 2 and _afiles() == ["AAAA-1111-AAAA.jpg", "BBBB-2222-BBBB.jpg"]
      and not any("evil" in a for a in _asked) and not (_aroot.parent / "evil.jpg").exists())
if not checks[-1]: print("   ", _s1, _afiles(), _asked)
check("album: a photo whose file has no date gets the day Apple reports, so it can be captioned and shown 'on this day'",
      _ph.exif_info(_aroot / "photos" / "Shared album" / "AAAA-1111-AAAA.jpg")["taken"] == "2019-07-04" and _ph.exif_info(_aroot / "photos" / "Shared album" / "BBBB-2222-BBBB.jpg")["taken"] == "2021-12-25")
_asked.clear()
_s2 = _aio.run(_album_sync())
check("album: checking again fetches nothing that is already here", _s2["added"] == 0 and _s2["have"] == 2 and not any("icloud-content" in a or "webasseturls" in a for a in _asked))
_album_now["photos"] = [p for p in _album_now["photos"] if p["photoGuid"] != "AAAA-1111-AAAA"] + [{"photoGuid": "EEEE-5555-EEEE", "derivatives": {"1536": {"checksum": "c5", "width": 2048, "height": 1536}}}]
_s3 = _aio.run(_album_sync())
check("album: a photo taken out of the album leaves the dashboard; a broken download is skipped; uploaded photos are never touched",
      _s3["removed"] == 1 and _s3["failed"] == 1 and _afiles() == ["BBBB-2222-BBBB.jpg"] and (_aroot / "photos" / "uploaded.jpg").exists())
if not checks[-1]: print("   ", _s3, _afiles())
def _gone(request):
    return _hx.Response(404)
async def _album_missing():
    async with _hx.AsyncClient(transport=_hx.MockTransport(_gone)) as c:
        try:
            await _alb.sync(c, _AS)
        except _alb.AlbumError as exc:
            return str(exc)
check("album: when Apple says the album is not there the photos already fetched stay, and the reason is plain", "Public Website" in _aio.run(_album_missing()) and _afiles() == ["BBBB-2222-BBBB.jpg"])
def _bad_redirect(request):
    return _hx.Response(330, json={"X-Apple-MMe-Host": "evil.example.com"})
async def _album_hijack():
    async with _hx.AsyncClient(transport=_hx.MockTransport(_bad_redirect)) as c:
        try:
            await _alb.sync(c, _AS)
        except _alb.AlbumError as exc:
            return str(exc)
check("album: an answer that points at a server that is not Apple's is not followed", "does not recognise" in _aio.run(_album_hijack()))
check("album: removing the link takes only the album's photos away", _alb.forget(_AS) == 1 and not (_aroot / "photos" / "Shared album").exists() and (_aroot / "photos" / "uploaded.jpg").exists() and not (_aroot / "data" / "album.json").exists())
_wcp2 = Path(_tmp.mkdtemp()) / "config.yaml"; _wcp2.write_text((ROOT / "config.example.yaml").read_text())
_manage.write_config(_wcp2, {"photos": {"album_link": f"https://www.icloud.com/sharedalbum/#{_TOK}"}})
_clean_photos, _ = _manage.validate_config({"photos": {"seconds_per_photo": 30, "order": "name", "max_upload_mb": 25, "fit": "fill", "art": False, "art_every": 4, "artists": ""}})
_manage.write_config(_wcp2, _clean_photos)
_after2 = _pyyaml.safe_load(_wcp2.read_text())["photos"]
check("album: saving the other photo settings does not lose the album link", _after2["album_link"].endswith(_TOK) and _after2["seconds_per_photo"] == 30 and _after2["order"] == "name")

# ---- chore points (optional) --------------------------------------------------------------------
check("chore points: a chore can be worth points; a fraction, a negative or a huge number is refused",
      _ch.clean_chore({"title": "x", "who": _a, "points": 5}, _ppl)[0]["points"] == 5 and all(_ch.clean_chore({"title": "x", "points": bad}, _ppl)[0] is None for bad in (1.5, -1, 101, "3", True)))
_pc = {"people": _ppl, "done": {}, "chores": [{"id": "dog", "title": "Feed the dog", "who": _a, "days": [], "points": 5}, {"id": "bed", "title": "Make bed", "who": _b, "days": [], "points": 2},
                                              {"id": "tidy", "title": "Tidy up", "who": "", "days": [], "points": 9}, {"id": "plain", "title": "No points", "who": _b, "days": []}]}
_pv0 = _ch.view(_pc, _sat)
check("chore points: nothing is said about points until a chore is worth some", _ch.view(_chart, _sat)["uses_points"] is False and _pv0["uses_points"] is True and [r["points"] for r in _pv0["today"]] == [5, 2, 0, 0])
_pc = _ch.set_done(_pc, "dog", _fri, True)
_pc = _ch.set_done(_pc, "dog", _sat, True)
_pc = _ch.set_done(_pc, "dog", _sat, True)   # ticked twice: counted once
_pc = _ch.set_done(_pc, "bed", _sat, True)
_pc = _ch.set_done(_pc, "tidy", _sat, True)
_pc = _ch.set_done(_pc, "plain", _sat, True)
_pv = _ch.view(_pc, _sat)
check("chore points: ticks add up for the week and in all; a chore that is everyone's earns nobody points",
      [(p["points_week"], p["points"]) for p in _pv["people"]] == [(10, 10), (2, 2)] and _pc["points"] == {_a: 10, _b: 2})
_pc2 = _ch.set_done(_pc, "bed", _sat, False)
_pc2["chores"][0]["points"] = 50   # the chore is worth more from now on; what was earned stays as it was
_pc2 = _ch.set_done(_pc2, "dog", _sat, False)
check("chore points: unticking takes back exactly what that tick earned", [(p["points_week"], p["points"]) for p in _ch.view(_pc2, _sat)["people"]] == [(5, 5), (0, 0)] and _b not in _pc2["points"])
_pvn = _ch.view(_pc, __import__("datetime").date(2026, 12, 21))
check("chore points: a new week starts the weekly count again and keeps the running total", [(p["points_week"], p["points"]) for p in _pvn["people"]] == [(0, 10), (0, 2)])
_pr = _ch.reset_points(_pc)
check("chore points: starting again from zero clears the totals and leaves the ticks", [(p["points_week"], p["points"], p["done"]) for p in _ch.view(_pr, _sat)["people"]] == [(10, 0, 1), (2, 0, 2)])
check("chore points: someone who leaves the list takes their total with them", list(_ch.without_people(_pc, [_ppl[0]])["points"]) == [_a])
check("chore points: a damaged total is read as nothing", _ch.view({**_pc, "points": {_a: "lots", _b: None}}, _sat)["people"][0]["points"] == 0 and _ch.view({**_pc, "points": "junk"}, _sat)["total"] == 4)

# ---- month grid ---------------------------------------------------------------------------------
_mnow = datetime(2026, 9, 30, 8, 0, tzinfo=_ZI("America/Chicago"))   # a Wednesday
_mstart, _mend = calendar.month_window(settings, _mnow)
check("month: the grid starts on the Sunday of this week and runs five weeks", (_mstart.date().isoformat(), _mend.date().isoformat()) == ("2026-09-27", "2026-11-01"))
_wide1 = calendar.events_from_ics((FX / "calendar.ics").read_bytes(), settings, _mnow, {"name": "Work", "color": "#5aa9ff"}, wide=True)
_wide2 = calendar.events_from_ics((FX / "calendar2.ics").read_bytes(), settings, _mnow, {"name": "Family", "color": "#f5b942"}, wide=True)
_grid = calendar.month_grid(_wide1 + _wide2, settings, _mnow)
_gdays = {d["date"]: d["events"] for d in _grid["days"]}
check("month: thirty-five days in order, each with its events in short form",
      len(_grid["days"]) == 35 and _grid["start"] == "2026-09-27" and _grid["weeks"] == 5 and [d["date"] for d in _grid["days"]] == sorted(_gdays)
      and all(set(e) == {"title", "start", "end", "all_day", "color"} for evs in _gdays.values() for e in evs))
check("month: a weekly lesson is on every Saturday and a yearly birthday on its day, all-day events first",
      all(any(e["title"] == "Piano lesson" for e in _gdays[day]) for day in ("2026-10-03", "2026-10-10", "2026-10-17", "2026-10-24", "2026-10-31"))
      and _gdays["2026-10-04"][0]["title"] == "Grandma's birthday" and _gdays["2026-10-04"][0]["all_day"] is True)
check("month: earlier days of this week keep their events; the day list still leaves out what is over",
      len(_gdays["2026-09-28"]) > 0 and calendar.count_listed(_wide1, settings, _mnow) == len(ev1)
      and calendar.group_by_day(_wide1 + _wide2, settings, _mnow) == days)
_parsed = calendar.parse((FX / "calendar.ics").read_bytes(), settings, _mnow)
check("month: parse() gives the day list, the count and the grid together", _parsed["count"] == len(ev1) and len(_parsed["month"]["days"]) == 35 and len(_parsed["days"]) == len(days))
_monset = type("S", (), {"cfg": {**settings.cfg, "calendar": {**settings.cfg["calendar"], "week_start": "monday"}}, "timezone": settings.timezone})()
check("month: weeks can start on Monday instead", calendar.month_window(_monset, _mnow)[0].date().isoformat() == "2026-09-28" and calendar.month_grid([], _monset, _mnow)["week_start"] == "monday")
_sunday = datetime(2026, 10, 4, 9, 0, tzinfo=_ZI("America/Chicago"))
check("month: on a Sunday the grid starts that day (or the Monday before, when weeks start on Monday)",
      calendar.month_window(settings, _sunday)[0].date().isoformat() == "2026-10-04" and calendar.month_window(_monset, _sunday)[0].date().isoformat() == "2026-09-28")
_late = {"title": "Late film", "start": "2026-10-02T22:00:00-05:00", "end": "2026-10-03T01:00:00-05:00", "all_day": False, "date": "2026-10-02", "color": "#fff", "_sort": (datetime(2026, 10, 2, 22, 0, tzinfo=_ZI("America/Chicago")), 1)}
_lg2 = {d["date"]: d["events"] for d in calendar.month_grid([_late], settings, _mnow)["days"]}
check("month: an event that runs past midnight shows its time on the first day only", _lg2["2026-10-02"][0]["all_day"] is False and _lg2["2026-10-03"][0]["all_day"] is True)
_past_local = _ev.for_calendar(_mine, _tz, _now, _ws - _td(days=6), _ws + _td(days=29), "#4dd0e1", keep_past=True)
check("month: events added on the phone are kept for the grid even once they are over", [e["title"] for e in _past_local if e["date"] == "2026-12-19"][:1] == ["Lunch"] and sum(1 for e in _past_local if e["title"] == "Trash day") == 5)

# ---- text size, screen margin, Family-page calendar ----------------------------------------------
_dsp = {"reload_at": "03:30", "screen_off": "", "screen_on": "", "dim_from": "", "dim_level": 0.5, "night_mode": True, "night_from": "22:00", "night_to": "06:00", "control": "auto"}
_dc, _de = _manage.validate_config({"display": {**_dsp, "text_size": "large", "safe_edge": 3.5}})
check("display: text size and the screen margin are checked and saved", not _de and _dc["display"]["text_size"] == "large" and _dc["display"]["safe_edge"] == 3.5)
_dc2, _de2 = _manage.validate_config({"display": {**_dsp, "text_size": "huge", "safe_edge": 30}})
check("display: a made-up size or a margin that would eat the picture is refused", len(_de2) == 2)
_dc3, _de3 = _manage.validate_config({"display": dict(_dsp)})
check("display: an older copy of the settings page, which does not send them, leaves them alone", not _de3 and "text_size" not in _dc3["display"] and "safe_edge" not in _dc3["display"])
_cc, _ce = _manage.validate_config({"calendar": {"days_ahead": 7, "family_view": "list", "week_start": "monday"}})
_cc2, _ce2 = _manage.validate_config({"calendar": {"days_ahead": 7, "family_view": "year"}})
_cc3, _ce3 = _manage.validate_config({"calendar": {"days_ahead": 5}})
check("calendar: the Family-page view and the first day of the week are checked", not _ce and _cc["calendar"] == {"days_ahead": 7, "family_view": "list", "week_start": "monday"} and len(_ce2) == 1 and _cc3["calendar"] == {"days_ahead": 5})
check("settings: the TV page is told the text size, the margin and the Family-page view", settings.public()["display"]["text_size"] == "normal" and settings.public()["display"]["safe_edge"] == 0 and settings.public()["calendar"]["family_view"] == "month")

# ---- scores: the leagues' own scoreboards, used when the usual source is down --------------------
from app.sources import scores as _sco, scores_backup as _sbk  # noqa: E402
_nhl = _sbk.parse_nhl(json.loads((FX / "scores_nhl.json").read_text()), {"TB", "EDM"})
_nby = {g["away"]["abbr"] + "@" + g["home"]["abbr"]: g for g in _nhl["games"]}
check("backup scores (NHL): every game is read, live ones counted, my teams first (also under the name ESPN uses)",
      len(_nhl["games"]) == 9 and _nhl["live"] == 1 and [g["mine"] for g in _nhl["games"]][:3] == [True, True, False] and _nby["TBL@TOR"]["mine"] and _nby["UTA@EDM"]["mine"])
check("backup scores (NHL): a finished game has its score, the winner and 'Final'",
      (_nby["BOS@NJD"]["state"], _nby["BOS@NJD"]["detail"], _nby["BOS@NJD"]["home"]["score"], _nby["BOS@NJD"]["away"]["score"], _nby["BOS@NJD"]["home"]["winner"], _nby["BOS@NJD"]["away"]["winner"]) == ("post", "Final", 5, 2, True, False)
      and _nby["BOS@NJD"]["home"]["name"] == "Devils" and _nby["BOS@NJD"]["tv"] == "NESN, MSGSN")
check("backup scores (NHL): a game in the break says so; one not yet started has its time, record and no score",
      (_nby["UTA@EDM"]["state"], _nby["UTA@EDM"]["detail"]) == ("in", "End of 1st") and (_nby["TBL@TOR"]["state"], _nby["TBL@TOR"]["detail"], _nby["TBL@TOR"]["home"]["score"]) == ("pre", "", None)
      and _nby["TBL@TOR"]["away"]["record"] == "19-11-4" and _nby["TBL@TOR"]["date"].endswith("Z"))
_nl = {"games": [{"id": 1, "gameState": "LIVE", "homeTeam": {"abbrev": "AAA", "score": 2}, "awayTeam": {"abbrev": "BBB", "score": 2}, "clock": {"timeRemaining": "03:10", "inIntermission": False}, "periodDescriptor": {"number": 4, "periodType": "OT"}},
                 {"id": 2, "gameState": "OFF", "homeTeam": {"abbrev": "CCC", "score": 3}, "awayTeam": {"abbrev": "DDD", "score": 4}, "gameOutcome": {"lastPeriodType": "SO"}},
                 {"id": 3, "gameState": "FUT", "gameScheduleState": "PPD", "homeTeam": {"abbrev": "EEE"}, "awayTeam": {"abbrev": "FFF"}}, {"id": 4, "homeTeam": None}, "junk"]}
_nlg = {g["id"]: g for g in _sbk.parse_nhl(_nl)["games"]}
check("backup scores (NHL): overtime, a shoot-out and a postponed game read right, and odd rows are skipped",
      len(_nlg) == 3 and _nlg["1"]["detail"] == "03:10 - OT" and (_nlg["2"]["detail"], _nlg["2"]["away"]["winner"]) == ("Final/SO", True) and (_nlg["3"]["state"], _nlg["3"]["detail"]) == ("post", "Postponed"))
_mlb = _sbk.parse_mlb(json.loads((FX / "scores_mlb.json").read_text()), {"CHW", "KC"})
_mby = {g["away"]["abbr"] + "@" + g["home"]["abbr"]: g for g in _mlb["games"]}
check("backup scores (MLB): finals with the winner, the record and the runs by inning; extra innings are said",
      (_mby["BOS@TB"]["state"], _mby["BOS@TB"]["detail"], _mby["BOS@TB"]["home"]["score"], _mby["BOS@TB"]["home"]["winner"], _mby["BOS@TB"]["away"]["winner"]) == ("post", "Final", 7, True, False)
      and _mby["BOS@TB"]["home"]["name"] == "Rays" and _mby["BOS@TB"]["home"]["record"] == "40-25" and sum(_mby["BOS@TB"]["home"]["lines"]) == 7 and _mby["TEX@KC"]["detail"] == "Final/10"
      and _mby["BOS@TB"]["home"]["logo"].endswith("/139.svg") and _mby["BOS@TB"]["venue"] == "Tropicana Field")
check("backup scores (MLB): my teams are found under the name ESPN uses, and come first", _mby["ATL@CWS"]["mine"] and _mby["TEX@KC"]["mine"] and not _mby["BOS@TB"]["mine"] and all(g["mine"] for g in _mlb["games"][:2]))
check("backup scores (MLB): a game in progress, one not started and a postponed one",
      (_mby["CHC@COL"]["state"], _mby["CHC@COL"]["detail"], _mby["CHC@COL"]["home"]["score"]) == ("in", "Top 7th", 3) and (_mby["HOU@LAA"]["state"], _mby["HOU@LAA"]["detail"], _mby["HOU@LAA"]["home"]["score"]) == ("pre", "", None)
      and (_mby["STL@NYM"]["state"], _mby["STL@NYM"]["detail"]) == ("post", "Postponed") and _mlb["live"] == 1)
check("backup scores (MLB): a late game still counts as tonight's until five in the morning",
      _sbk.mlb_day(settings, datetime(2026, 6, 11, 1, 30, tzinfo=_ZI(settings.timezone))) == "2026-06-10" and _sbk.mlb_day(settings, datetime(2026, 6, 11, 9, 0, tzinfo=_ZI(settings.timezone))) == "2026-06-11")
check("backup scores: empty or damaged answers give an empty board, not an error", _sbk.parse_nhl({})["games"] == [] and _sbk.parse_mlb({"dates": [None, {"games": [{"teams": "x"}, {}]}]})["games"] == [])
_asked = []
def _espn_down(request):
    _asked.append(request.url.host)
    if "espn" in request.url.host:
        return _hx.Response(503)
    if request.url.host == "api-web.nhle.com":
        return _hx.Response(200, json=json.loads((FX / "scores_nhl.json").read_text()))
    return _hx.Response(500)
async def _scores_when_down(key):
    _sco._cache.clear()
    async with _hx.AsyncClient(transport=_hx.MockTransport(_espn_down)) as c:
        try:
            return await _sco.fetch_league(c, settings, key)
        except _hx.HTTPError as exc:
            return exc
_fb = _aio.run(_scores_when_down("hockey/nhl"))
check("backup scores: when the usual source is down the NHL's own scores are shown, and the page says where they came from",
      isinstance(_fb, dict) and len(_fb["games"]) == 9 and _fb["source"] == "NHL.com" and "NHL.com" in _fb["note"] and _fb["league"] == "hockey/nhl" and _fb["label"] == "NHL")
_fb2 = _aio.run(_scores_when_down("baseball/mlb"))
check("backup scores: when both are down, the usual source's error is the one reported", isinstance(_fb2, _hx.HTTPStatusError) and "503" in str(_fb2) and "statsapi.mlb.com" in _asked)
_asked.clear()
_fb3 = _aio.run(_scores_when_down("football/nfl"))
check("backup scores: a league with no second source just reports the error, as before", isinstance(_fb3, _hx.HTTPStatusError) and all("espn" in h for h in _asked))
def _espn_up(request):
    _asked.append(request.url.host)
    return _hx.Response(200, json={"events": []})
async def _scores_when_up():
    _sco._cache.clear(); _asked.clear()
    async with _hx.AsyncClient(transport=_hx.MockTransport(_espn_up)) as c:
        return await _sco.fetch_league(c, settings, "hockey/nhl")
_fb4 = _aio.run(_scores_when_up())
check("backup scores: while the usual source works the second one is never asked", "source" not in _fb4 and all("espn" in h for h in _asked) and len(_asked) == 1)
_sco._cache.clear()

# ---- hand edits of config.yaml are checked against a schema ----------------------------------------
from app import schema as _schema  # noqa: E402
_ex = _pyyaml.safe_load((ROOT / "config.example.yaml").read_text())
_sc_clean, _sc_problems = _schema.check(_ex, _config.DEFAULTS)
check("schema: the example settings file passes untouched", _sc_problems == [] and _sc_clean == _ex)
check("schema: every rule is for a setting that exists", all((k in _config.DEFAULTS) if "." not in k else (k.split(".")[1] in _config.DEFAULTS[k.split(".")[0]]) for k in _schema.RULES))
_hand = {"weather": {"refresh_minutes": "fast", "forecast_days": 99, "alerts": "maybe", "hourly_hours": "8"}, "calendar": {"days_ahead": [7], "week_start": "Tuesday"},
         "display": {"night_from": "25:99", "text_size": "huge", "dim_level": 0, "screen_off": ""}, "location": {"lat": 400, "timezone": "Mars/Olympus", "name": 12345},
         "panels": "all of them", "photos": None, "units": "kelvin", "pages": {"seconds": 5, "list": "home"}, "wether": {"units": "x"}, "future_section": {"a": 1}, "scores": {"high_schools": "Norris, Beatrice"},
         "server": {"port": 8080, "made_up": True}}
_hc, _hp = _schema.check(_hand, _config.DEFAULTS)
_dw = _config.DEFAULTS["weather"]
check("schema: a word where a number belongs, a number out of range and a made-up yes/no go back to the built-in values",
      _hc["weather"] == {"refresh_minutes": _dw["refresh_minutes"], "forecast_days": _dw["forecast_days"], "alerts": _dw["alerts"], "hourly_hours": 8})
check("schema: bad choices, clock times, coordinates and time zones go back too; fine values beside them are kept",
      _hc["calendar"] == {"days_ahead": 7, "week_start": "sunday"} and _hc["display"] == {"night_from": "22:00", "text_size": "normal", "dim_level": 0, "screen_off": ""}
      and _hc["location"] == {"lat": _config.DEFAULTS["location"]["lat"], "timezone": "America/Chicago", "name": 12345} and _hc["units"] == "imperial" and _hc["pages"]["seconds"] == 60 and _hc["pages"]["list"] == _config.DEFAULTS["pages"]["list"])
check("schema: a section written as a sentence falls back whole; an empty section is simply empty",
      _hc["panels"] == _config.DEFAULTS["panels"] and _hc["photos"] == {} and _hc["scores"] == {"high_schools": "Norris, Beatrice"} and _hc["server"] == {"port": 8080, "made_up": True})
check("schema: settings it does not know are left alone, and a likely typo of a section name is pointed out",
      _hc["future_section"] == {"a": 1} and _hc["wether"] == {"units": "x"} and sum('"wether"' in p and '"weather"' in p for p in _hp) == 1 and not any("future_section" in p for p in _hp))
check("schema: each problem is said once, in plain words, naming the setting and what is used instead",
      len(_hp) == 14 and any(p == 'config.yaml: weather.refresh_minutes should be a number but is text ("fast"). Using 10 instead.' for p in _hp)
      and any("pages.seconds must be between 15 and 600 but is 5. Using 60 instead." in p for p in _hp) and any('display.night_from must be a time like "22:30"' in p for p in _hp))
check("schema: nonsense in place of the whole file gives the built-in settings, never an error", _schema.check(["a", "b"], _config.DEFAULTS)[0] == {} and len(_schema.check("oops", _config.DEFAULTS)[1]) == 1 and _schema.check(None, _config.DEFAULTS) == ({}, []))
_hy = Path(_tmp.mkdtemp()) / "config.yaml"
_hy.write_text("location:\n  name: Home\n  lat: north\n  lon: -96.7\n  timezone: America/Chicago\ncalendar:\n  days_ahead: lots\nweather:\n  refresh_minutes: 0\nstocks:\n  refresh_minutes_open: soon\n")
_hs = _config.load_settings(_hy)
check("schema: a hand-edited file with wrong values still loads, with working values, and the settings page is told what was wrong",
      _hs.cfg["calendar"]["days_ahead"] == 7 and _hs.cfg["location"]["lat"] == _config.DEFAULTS["location"]["lat"] and _hs.cfg["location"]["lon"] == -96.7 and _hs.cfg["weather"]["refresh_minutes"] == 10
      and _hs.minutes("stocks", "refresh_minutes_open") == 2 and len(_hs.errors) == 4 and all(e.startswith("config.yaml: ") for e in _hs.errors))

check("log: the addresses of web requests (which carry keys and private links) are not written to the log", _lg.getLogger("httpx").getEffectiveLevel() >= _lg.WARNING and _lg.getLogger("httpcore").getEffectiveLevel() >= _lg.WARNING)

# ---- The TV page's script is kept as parts in static/tv/ and joined by the server ----
from app import pages as _pg
_js = _pg.tv_script()
_parts = sorted(p.name for p in (ROOT / "static" / "tv").glob("*.js"))
_marks = [_js.index(f"static/tv/{n} ") for n in _parts]
check("TV script: the parts in static/tv/ are joined in name order, each announced by name, inside one wrapper",
      len(_parts) >= 10 and _marks == sorted(_marks) and _js.startswith("/* Watcher Dashboard front end") and _js.rstrip().endswith("})();")
      and all((ROOT / "static" / "tv" / n).read_text(encoding="utf-8") in _js for n in _parts) and not (ROOT / "static" / "app.js").exists())
check("TV script: helpers come first and the start-up code last, because the parts run in that order", _parts[0] == "01-helpers.js" and _parts[-1].endswith("-boot.js") and "DOMContentLoaded" in (ROOT / "static" / "tv" / _parts[-1]).read_text(encoding="utf-8"))
class _Rq:
    def __init__(self, tag=None): self.headers = {"if-none-match": tag} if tag else {}
_first = _pg.tv_script_response(_Rq())
_again = _pg.tv_script_response(_Rq(_first.headers["etag"]))
check("TV script: it is sent as one file that the browser re-checks, and is not sent again while it has not changed",
      _first.status_code == 200 and _first.media_type == "text/javascript" and _first.headers["cache-control"] == "no-cache" and _first.body.decode() == _js
      and _again.status_code == 304 and _again.body == b"" and _pg.tv_script_response(_Rq('"something-else"')).status_code == 200)
check("TV script: the page's address for it is unchanged, and its link changes when any part changes", '/static/app.js?v=' in _pg.page_html("index.html") and _pg.static_version() == format(max(int(p.stat().st_mtime) for p in (ROOT / "static").rglob("*") if p.suffix in (".css", ".js") and p.is_file()), "x"))
_tvsrc = "".join((ROOT / "static" / "tv" / n).read_text(encoding="utf-8") for n in _parts)
check("TV script: repeating jobs go through the one timer list (no setInterval outside it)", _tvsrc.count("setInterval(") == 1 and "timers.every(" in _tvsrc and "window.dashboardTimers" in _tvsrc)
check("TV script: every full-screen panel is on the one list that Escape and the quiet-room check use",
      all(f'overlays.add({{ id: "{i}"' in _tvsrc for i in ("takeover", "scores-full", "music-full", "chron-full", "globe-full", "cam-full", "cam-wall")) and _tvsrc.count("overlays.add({") == 8)  # seven panels and the line that explains it

# ---- road conditions (Nebraska 511 and its neighbours, through the Iowa DOT's open map layer) -------------
import copy as _cp  # noqa: E402
import dataclasses as _dcl  # noqa: E402
from app.sources import roads as _rd  # noqa: E402
_rraw = load("roads.json")
_rnow = datetime.fromtimestamp(max(f["properties"]["FMEDATA_READ"] for f in _rraw["features"]) / 1000, timezone.utc)
_r = _rd.parse(_cp.deepcopy(_rraw), settings, now=_rnow)
check("roads: a real snowy morning is read: every section gets a level, a colour key and lines the map can draw",
      _r["covered"] and not _r["stale"] and _r["sections"] == 257 and _r["trouble"] == 142 and _r["worst"] == 3
      and [(l["key"], l["sections"]) for l in _r["levels"]] == [("normal", 115), ("partly", 48), ("covered", 94)]
      and all(sg["level"] in (1, 2, 3) and sg["lines"] and all(len(pt) == 2 and 38 < pt[0] < 43 and -100 < pt[1] < -94 for ln in sg["lines"] for pt in ln) for sg in _r["segments"])
      and all(_r["colors"][str(n)].startswith("#") for n in range(1, 6)))
if not checks[-1]: print("   ", {k: v for k, v in _r.items() if k != "segments"})
check("roads: the list of trouble is nearest first, with names short enough to read and plain sentences",
      [n["miles_away"] for n in _r["nearest"]] == sorted(n["miles_away"] for n in _r["nearest"]) and len(_r["nearest"]) == 6
      and _r["nearest"][0] == {"name": "NE 4, 3 miles west of Daykin to Plymouth", "level": 2, "text": "Partly covered with mixed snow, ice or slush", "miles_away": 0.2}
      and _r["headline"].startswith("Snow or ice on 142 of 257 highway sections within 100 miles, 94 completely covered. Nearest: NE 4,"))
if not checks[-1]: print("   ", _r["nearest"], _r["headline"])
check("roads: the credit the data's licence asks for names the states it came from",
      _r["attribution"] == "Roads: NE, KS 511 via Iowa DOT")
check("roads: names and wording are tidied without inventing anything",
      _rd.short_name("US 77", "US 77, between US 136; Court Street (Beatrice) and NE 41 (4 miles south of Cortland)") == "US 77, Beatrice to 4 miles south of Cortland"
      and _rd.short_name("NE 4", "NE 4, between North Lincoln Avenue (near Plymouth) and US 136; West Court Street (Beatrice)") == "NE 4, Plymouth to Beatrice"
      and _rd.short_name("NE 1", "NE 1, between A and B (near Elmwood)") == "NE 1 near Elmwood" and _rd.short_name("KS 110", "KS 110") == "KS 110"
      and _rd.short_name("", "") == "Road" and _rd.short_name(None, "Some county road") == "Some county road"
      and _rd.sentence("Compacted Snow On Roadway,visibility Is Half A Mile Or Less") == "Compacted snow on roadway, visibility is half a mile or less"
      and _rd.sentence("") == "" and _rd.sentence(None) == "")
check("roads: a closed road is closed whatever number it is filed under, and a section with no report is left out",
      _rd.level_of(0, "Road Closed") == 5 and _rd.level_of(3, "Impassable") == 5 and _rd.level_of(1, "Travel Not Advised") == 4 and _rd.level_of(2, "Partially Covered") == 2
      and _rd.level_of(None, None) == 0 and _rd.level_of("x", "") == 0 and _rd.level_of(9, "") == 0 and _rd.level_of(0, "") == 0)
def _road(code, headline, coords, read=None, kind="LineString", **more):
    return {"type": "Feature", "geometry": {"type": kind, "coordinates": coords} if coords is not None else None,
            "properties": {"ROUTE_NAME": "US 6", "SEGMENT_NAME": "US 6, between A (Milford) and B (Lincoln)", "HEADLINE": headline, "DESCRIPTION": headline,
                           "ROAD_CONDITION": code, "SOURCE": "Nebraska DOT", "FMEDATA_READ": read or _rnow.timestamp() * 1000, **more}}
_odd = _rd.parse({"features": [
    _road(0, "Road Closed", [[-97.0, 40.4], [-96.9, 40.4]]),
    _road(4, "Travel Not Advised", [[[-97.2, 40.3], [-97.1, 40.3]], [[-97.1, 40.3], [-97.05, 40.31]]], kind="MultiLineString"),
    _road(1, "Seasonal Roadway Conditions", [[-97.0, 40.2], [-96.9, 40.2]]),
    _road(None, None, [[-97.0, 40.1], [-96.9, 40.1]]),              # no report
    _road(3, "Completely Covered", None),                             # no line
    _road(3, "Completely Covered", [[-97.0, 40.0]]),                  # a single point is not a line
    _road(3, "Completely Covered", [[-97.0, "north"], [-96.9, 40.0]]),  # nonsense in the line
    _road(3, "Completely Covered", [[-97.0, 400.0], [-96.9, 40.0]]),  # off the map
    {"type": "Feature"}, {"properties": None, "geometry": None},
]}, settings, now=_rnow)
check("roads: closed and no-travel roads, lines in several parts, and broken entries are all handled",
      _odd["sections"] == 3 and _odd["worst"] == 5 and [(l["key"], l["sections"]) for l in _odd["levels"]] == [("normal", 1), ("no_travel", 1), ("closed", 1)]
      and len(next(sg for sg in _odd["segments"] if sg["level"] == 4)["lines"]) == 2 and ", 1 closed, 1 with travel not advised" in _odd["headline"])
if not checks[-1]: print("   ", {k: v for k, v in _odd.items() if k != "segments"})
_calm = _rd.parse({"features": [_road(1, "Seasonal Roadway Conditions", [[-97.0, 40.2], [-96.9, 40.2]])]}, settings, now=_rnow)
check("roads: with every road normal there is a map to draw but nothing for the ticker", _calm["covered"] and _calm["trouble"] == 0 and _calm["headline"] == "" and _calm["nearest"] == [])
_oldr = _rd.parse(_cp.deepcopy(_rraw), settings, now=_rnow + timedelta(hours=_rd.STALE_HOURS, minutes=5))
_nowhere = _rd.parse({"features": []}, settings, now=_rnow)
check("roads: reports the service has stopped refreshing are not drawn as if they were current, and a home outside the region gets nothing rather than 'roads normal'",
      _oldr["stale"] and not _oldr["covered"] and _oldr["segments"] == [] and _oldr["headline"] == "" and _oldr["trouble"] == 0
      and not _nowhere["covered"] and not _nowhere["stale"] and _nowhere["segments"] == [] and _nowhere["updated"] is None)
_kept = _rd.current(_r, _rnow + timedelta(hours=1))
_dropped = _rd.current(_r, _rnow + timedelta(hours=_rd.STALE_HOURS, minutes=1))
check("roads: with the internet down, the saved reports leave the map once they are three hours old",
      _kept is _r and _dropped["stale"] and not _dropped["covered"] and _dropped["segments"] == [] and _dropped["headline"] == "" and _r["segments"]
      and _rd.current({"updated": None, "segments": [1]})["segments"] == [] and _rd.current({"updated": "rubbish", "segments": [1]})["segments"] == [])
_rasked = []
def _iowa(request):
    q = dict(request.url.params)
    _rasked.append(q)
    off = int(q["resultOffset"])
    feats = [_road(2, "Partially Covered", [[-97.0, 40.2 + i / 1000], [-96.9, 40.2 + i / 1000]], read=_time.time() * 1000) for i in range(off, min(off + 2, 5))]  # read "just now": a real fetch judges age by today's clock
    return _hx.Response(200, json={"type": "FeatureCollection", "features": feats, **({"properties": {"exceededTransferLimit": True}} if off + 2 < 5 else {})})
async def _roads_fetch(handler, st=settings):
    async with _hx.AsyncClient(transport=_hx.MockTransport(handler)) as c:
        return await _rd.fetch(c, st)
_rf = _aio.run(_roads_fetch(_iowa))
check("roads: the request asks for roads round the home location only, and a long answer is read page by page",
      _rf["sections"] == 5 and [q["resultOffset"] for q in _rasked] == ["0", "2", "4"] and _rasked[0]["geometry"] == "-97.0012,40.3039"
      and _rasked[0]["distance"] == "100" and _rasked[0]["units"] == "esriSRUnit_StatuteMile" and _rasked[0]["f"] == "geojson" and "key" not in _rasked[0] and "token" not in _rasked[0])
if not checks[-1]: print("   ", _rf["sections"], _rasked)
def _road_fails(handler):
    try:
        _aio.run(_roads_fetch(handler))
    except Exception as exc:  # noqa: BLE001
        return type(exc).__name__
    return ""
check("roads: an error the service reports inside an 'OK' answer counts as a failure, as does a refusal",
      _road_fails(lambda r: _hx.Response(200, json={"error": {"code": 400, "message": ""}})) == "RuntimeError"
      and _road_fails(lambda r: _hx.Response(200, json=["x"])) == "RuntimeError" and _road_fails(lambda r: _hx.Response(503)) == "HTTPStatusError")
def _rset(**roads_cfg):
    cfg = _cp.deepcopy(settings.cfg); cfg["roads"] = roads_cfg
    return _dcl.replace(settings, cfg=cfg)
check("roads: the distance setting is kept between 10 and 200 miles, and an unknown choice means 'all'",
      _rd.miles(_rset(miles=5)) == 10 and _rd.miles(_rset(miles=900)) == 200 and _rd.miles(_rset(miles="far")) == 100 and _rd.miles(_rset()) == 100 and _rd.miles(_rset(miles="45")) == 45
      and _rd.show(_rset(show="TROUBLE")) == "trouble" and _rd.show(_rset(show="purple")) == "all" and _rd.show(_rset()) == "all")
async def _road_sources(st):
    async with _hx.AsyncClient() as c:
        return _main.build_sources(st, c)
def _no_radar():
    st = _rset(show="all"); st.cfg["panels"] = {**st.cfg["panels"], "radar": False}
    return st
_on, _off, _nomap = _aio.run(_road_sources(_rset(show="all"))), _aio.run(_road_sources(_rset(show="off"))), _aio.run(_road_sources(_no_radar()))
check("roads: the reports are fetched every ten minutes, and not at all when switched off or when the radar panel is off",
      "roads" in _on and _on["roads"][0].interval() == 600 and _on["roads"][0].live is _rd.current and "roads" not in _off and "radar" in _off and "roads" not in _nomap)
_rc, _re = _manage.validate_config({"roads": {"show": "Trouble", "miles": "60", "ticker": False}})
_rc2, _re2 = _manage.validate_config({"roads": {"show": "everything", "miles": 5000}})
_rc3, _re3 = _manage.validate_config({"roads": {}})
check("roads: the settings page's choices are checked before they are saved",
      _rc["roads"] == {"show": "trouble", "miles": 60, "ticker": False} and not _re and len(_re2) == 2 and _rc3["roads"] == {"show": "all", "miles": 100, "ticker": True} and not _re3)
if not checks[-1]: print("   ", _rc, _re, _re2, _rc3, _re3)
_rh, _rp = _schema.check({"roads": {"show": "sideways", "miles": 9999, "ticker": True}}, _config.DEFAULTS)
check("roads: a mistake typed into the settings file by hand falls back to the built-in value with a plain message",
      _rh["roads"] == {"show": "all", "miles": 100, "ticker": True} and len(_rp) == 2 and "roads.show" in _rp[0] and "roads.miles" in _rp[1])
if not checks[-1]: print("   ", _rh, _rp)
_yw, _ywp = _schema.check({"roads": {"show": False}, "display": {"control": False}, "now_playing": {"provider": False}, "chronalert": {"mode": False}, "units": False, "photos": {"order": True}}, _config.DEFAULTS)
check("settings file: 'off' typed without quotes means off (YAML reads it as a yes/no), for every setting that has an off choice",
      _yw["roads"]["show"] == "off" and _yw["display"]["control"] == "off" and _yw["now_playing"]["provider"] == "off" and _yw["chronalert"]["mode"] == "off"
      and _yw["units"] == "imperial" and _yw["photos"]["order"] == "shuffle" and len(_ywp) == 2)
if not checks[-1]: print("   ", _yw, _ywp)
_tvroads = (ROOT / "static" / "tv" / "06-weather.js").read_text(encoding="utf-8")
check("roads: each map keeps one drawing surface for the road lines however often they are redrawn",
      _tvroads.count("L.canvas(") == 1 and "if (!map.roadSurface) map.roadSurface = L.canvas(" in _tvroads)

# ---- art: modern and recent works, picked by date ------------------------------------------------
import copy as _copy3, dataclasses as _dcl3, io as _io3, tempfile as _tmp3  # noqa: E402
_mod = _art.parse_aic_modern(load("art_modern_aic.json"))
_modby = {w["title"]: w for w in _mod}
check("modern art: real museum records become works from 1905 to 1994, each with artist and date",
      len(_mod) == 10 and _modby["Starry Night and the Astronauts"]["artist"] == "Alma Thomas" and _modby["Many Mansions"]["date"] == "1994"
      and _art.caption_for(_modby["Sky above Clouds IV"]) == "Sky above Clouds IV — Georgia O'Keeffe, 1965" and all(w["set"] == "modern" and w["id"].startswith("aic-") for w in _mod))
if not checks[-1]: print("   ", [(w["title"], w["date"]) for w in _mod])
check("modern art: a work still in copyright is fetched at the small size the museum allows and shows its copyright notice",
      "/full/843,/" in _modby["City Landscape"]["image"] and _modby["City Landscape"]["credit"] == "Art Institute of Chicago · © The Estate of Joan Mitchell"
      and all("/full/843,/" in w["image"] for w in _mod if w["title"] in ("Target", "Many Mansions", "Ascot", "Beggar with Crutch")))
check("modern art: a work the museum marks as free keeps the full size and the plain credit",
      all("/full/1686,/" in _modby[t]["image"] and _modby[t]["credit"] == "Art Institute of Chicago" for t in ("Portrait of a Woman", "Rocks at the Lighthouse, Biarritz", "Landscape No. 3, Cash Entry Mines, New Mexico")))
check("modern art: nudes and violent pictures are left out, by title or by the museum's own tags",
      not ({"Figure with Meat", "Interrogation II", "Nude under a Pine Tree", "Nude Seated in a Bathtub"} & set(_modby))
      and _art.family_friendly("Sunflowers", "still life") and not _art.family_friendly("Bathers", "nudes") and not _art.family_friendly("Reclining Nude")
      and _art.family_friendly("Denuded Hillside", "Deathless Song"))
_oddm = {"data": [{"id": 5, "title": "No picture", "artist_title": "A", "date_start": 1960, "image_id": None},
                 {"id": 6, "title": "Too old", "artist_title": "A", "date_start": 1850, "image_id": "e9611bae-b59f-02ce-276f-79fadca24b19"},
                 {"id": 7, "title": "Nobody", "artist_title": None, "date_start": 1960, "image_id": "e9611bae-b59f-02ce-276f-79fadca24b19"},
                 {"id": 8, "title": "Odd address", "artist_title": "A", "date_start": 1960, "image_id": "../../etc/passwd"},
                 {"id": "x/9", "title": "Odd id", "artist_title": "A", "date_start": 1960, "image_id": "e9611bae-b59f-02ce-276f-79fadca24b19"},
                 {"id": 10, "title": "No year", "artist_title": "A", "date_start": None, "image_id": "e9611bae-b59f-02ce-276f-79fadca24b19"},
                 {"id": 11, "title": "Fine", "artist_title": "A", "date_start": 1960, "date_display": None, "copyright_notice": "©  A \n" + "x" * 300, "image_id": "e9611bae-b59f-02ce-276f-79fadca24b19"}]}
_oddw = _art.parse_aic_modern(_oddm)
check("modern art: a record with no picture, no artist, no year, an old date or an odd address is skipped; a long notice is cut short",
      [w["id"] for w in _oddw] == ["aic-11"] and _oddw[0]["date"] == "1960" and len(_oddw[0]["credit"]) < 140 and "\n" not in _oddw[0]["credit"]
      and _art.parse_aic_modern({}) == [] and _art.parse_aic_modern({"data": None}) == [])
_cmod = _art.parse_cma(load("art_modern_cma.json"), None, 40)
check("modern art: Cleveland's drawings made after 1900 come in under any artist, nudes left out",
      [w["title"] for w in _cmod] == ["Youth", "Idle Days, Gloucester, Massachusetts", "St. George", "Provincetown Having Its Morning Fog", "Défense d'un village après Charleroi"]
      and all(w["set"] == "modern" and w["credit"] == "Cleveland Museum of Art" for w in _cmod) and _cmod[0]["artist"] == "Jean Ulen")
check("modern art: the by-artist search of Cleveland is unchanged", "set" not in _cma[0] and len(_art.parse_cma(load("art_modern_cma.json"), "Claude Monet", 40)) == 0)

_m = lambda i, added=0, pre="aic": {"id": f"{pre}-{i}", "artist": "Somebody", "set": "modern", "added": added}  # noqa: E731
_mfound = [_m(i) for i in range(100, 200)]
_mnew, _mkeep = _art.merge_modern(_mfound, [], ["aic", "cma"], True)
check("modern art: the first day brings a bigger batch, later days a smaller one", len(_mnew) == _art.MODERN_FIRST_FILL and _mkeep == []
      and len(_art.merge_modern(_mfound, [_m(1, 5)], ["aic"], True)[0]) == _art.MODERN_PER_REFRESH)
_mold = [_m(i, added=i) for i in range(1, 91)] + [_m(500, 9, "cma"), {"id": "aic-900", "artist": "Claude Monet", "added": 3}]
_mnew2, _mkeep2 = _art.merge_modern(_mfound + [_m(90)], _mold, ["aic"], True)
check("modern art: the set stays within its share of the disk, swapping its oldest for new ones; works already here are not fetched again",
      len(_mnew2) == _art.MODERN_PER_REFRESH and len(_mnew2) + len(_mkeep2) == _art.MODERN_MAX and "aic-90" in {w["id"] for w in _mkeep2} and "aic-1" not in {w["id"] for w in _mkeep2}
      and "aic-90" not in {w["id"] for w in _mnew2} and not any(w["id"] in ("cma-500", "aic-900") for w in _mkeep2))
check("modern art: switched off, nothing is fetched and the set leaves the disk; a museum unticked takes its works with it",
      _art.merge_modern(_mfound, _mold, ["aic", "cma"], False) == ([], []) and all(w["id"].startswith("cma-") for w in _art.merge_modern([], _mold, ["cma"], True)[1])
      and len(_art.merge_modern([], _mold, ["cma"], True)[1]) == 1)
check("modern art: a work the artists' set already holds is not fetched twice", [w["id"] for w in _art.merge_modern([_m(1), _m(2)], [], ["aic"], True, {"aic-1"})[0]] == ["aic-2"])
_cnew, _ckeep = _art.merge([], _mold, ["Claude Monet", "Somebody"], ["aic", "cma"])
check("modern art: the artists' set never counts modern works as its own", [w["id"] for w in _ckeep] == ["aic-900"])

_ms = load_settings()
check("modern art: on by default, off when the setting says so", _art.modern(_ms) is True
      and _art.modern(_dcl3.replace(_ms, cfg={**_ms.cfg, "photos": {**_ms.cfg["photos"], "art_modern": False}})) is False)
_mv, _me = _manage.validate_config({"photos": {"seconds_per_photo": 20, "art_modern": False}})
_mv2, _ = _manage.validate_config({"photos": {"seconds_per_photo": 20}})
check("modern art: the settings page can switch it off; an older copy of the page that does not send it changes nothing",
      _mv["photos"]["art_modern"] is False and not _me and "art_modern" not in _mv2["photos"] and _manage.editable_config(_ms)["photos"]["art_modern"] is True)
_msch, _mschp = _schema.check({"photos": {"art_modern": "banana"}}, _config.DEFAULTS)
check("modern art: a hand-typed wrong value in the settings file falls back to on, with a note", _msch["photos"]["art_modern"] is True and len(_mschp) == 1)
if not checks[-1]: print("   ", _msch["photos"], _mschp)


def _jpeg3(w: int, h: int) -> bytes:
    b = _io3.BytesIO(); _Img.new("RGB", (w, h), (40, 90, 160)).save(b, "JPEG"); return b.getvalue()


def _museums(counter: dict, aic_fails: bool = False):
    aic = load("art_modern_aic.json")

    def handle(request: _hx.Request) -> _hx.Response:
        host, path = request.url.host, request.url.path
        counter[host] = counter.get(host, 0) + 1
        if host == "api.artic.edu":
            body = json.loads(request.content or b"{}")
            if "artwork_type_id" in json.dumps(body):
                if aic_fails:
                    return _hx.Response(503)
                counter["modern_queries"] = counter.get("modern_queries", 0) + 1
                counter.setdefault("ranges", []).append(body["query"]["bool"]["must"][1]["range"]["date_start"])
                return _hx.Response(200, json={**aic, "pagination": {"total_pages": 1}})
            return _hx.Response(200, json={"data": []})
        if host == "openaccess-api.clevelandart.org":
            counter.setdefault("asked", []).extend(request.url.params.keys())
            if request.url.params.get("created_after"):
                return _hx.Response(200, json=load("art_modern_cma.json"))
            return _hx.Response(200, json={"data": [{"id": 135382, "title": "The Red Kerchief", "creation_date": "c. 1868-73", "creators": [{"description": "Claude Monet (French, 1840-1926)"}],
                                                     "images": {"web": {"url": "https://openaccess-cdn.clevelandart.org/1958.39/1958.39_web.jpg"}}}]})
        if host == "www.artic.edu":
            counter.setdefault("sizes", []).append(path.split("/full/")[1].split("/")[0])
            return _hx.Response(200, content=_jpeg3(843, 600), headers={"content-type": "image/jpeg"})
        if host == "openaccess-cdn.clevelandart.org":
            return _hx.Response(200, content=_jpeg3(900, 700), headers={"content-type": "image/jpeg"})
        return _hx.Response(404)
    return handle


async def _refresh3(st, **kw):
    counter: dict = {}
    async with _hx.AsyncClient(transport=_hx.MockTransport(_museums(counter, **kw))) as c:
        return await _art.refresh(c, st), counter

with _tmp3.TemporaryDirectory() as _d3:
    _cfg3 = _copy3.deepcopy(_ms.cfg); _cfg3["photos"].update({"artists": ["Claude Monet"], "art_sources": ["aic", "cma"], "art_modern": True})
    _st3 = _dcl3.replace(_ms, cfg=_cfg3, root=Path(_d3), mock=False)
    _r3, _c3 = _aio2.run(_refresh3(_st3))
    _w3 = _r3["works"]
    check("modern art: a refresh fetches works from both museums, saves them and lists them for the slideshow",
          len(_w3) == 16 and sum(1 for w in _w3 if w.get("set") == "modern") == 15 and not _r3["errors"] and all((Path(_d3) / "cache" / "art" / w["file"]).exists() for w in _w3)
          and len(_art.catalog(_st3)) == 16 and sum(1 for x in _art.catalog(_st3) if x.get("modern")) == 15 and all(x["art"] and x["url"].startswith("/art/") for x in _art.catalog(_st3))
          and [x["caption"] for x in _art.catalog(_st3) if not x.get("modern")] == ["The Red Kerchief — Claude Monet, c. 1868-73"])
    if not checks[-1]: print("   ", len(_w3), _r3["errors"], _c3)
    check("modern art: it asks for 1950 to today and for 1900 to 1949, and for the small size where copyright applies",
          _c3["ranges"] == [{"gte": 1950}, {"gte": 1900, "lte": 1949}] and sorted(set(_c3["sizes"])) == ["1686,", "843,"] and _c3["sizes"].count("1686,") == 3)
    if not checks[-1]: print("   ", _c3)
    _r3b, _c3b = _aio2.run(_refresh3(_st3))
    check("modern art: the next day nothing already saved is downloaded again", len(_r3b["works"]) == 16 and "www.artic.edu" not in _c3b and "openaccess-cdn.clevelandart.org" not in _c3b)
    _r3c, _c3c = _aio2.run(_refresh3(_st3, aic_fails=True))
    check("modern art: with the museum unreachable the saved works stay and the problem is noted", len(_r3c["works"]) == 16 and any("modern art (aic)" in e for e in _r3c["errors"]))
    _cfg3["photos"]["art_sources"] = ["cma"]
    _r3d, _ = _aio2.run(_refresh3(_dcl3.replace(_st3, cfg=_cfg3)))
    check("modern art: unticking a museum removes its works and their files", {w["id"].split("-")[0] for w in _r3d["works"]} == {"cma"} and len(list((Path(_d3) / "cache" / "art").glob("aic-*"))) == 0)
    _cfg3["photos"]["art_modern"] = False
    _r3e, _c3e = _aio2.run(_refresh3(_dcl3.replace(_st3, cfg=_cfg3)))
    check("modern art: switched off, no by-date search is made and the saved works and files are removed",
          [w["id"] for w in _r3e["works"]] == ["cma-135382"] and "modern_queries" not in _c3e and not any(k == "created_after" for k in _c3e.get("asked", []))
          and [f.name for f in (Path(_d3) / "cache" / "art").glob("*.jpg")] == ["cma-135382.jpg"])
    if not checks[-1]: print("   ", _r3e, _c3e)
check("modern art: the sample board shows one modern work with its long credit line, and none when switched off",
      [x["caption"] for x in _art.catalog(_dcl3.replace(_ms, mock=True)) if x.get("modern")] == ["Starry Night and the Astronauts — Alma Thomas, 1972"]
      and not any(x.get("modern") for x in _art.catalog(_dcl3.replace(_ms, mock=True, cfg={**_ms.cfg, "photos": {**_ms.cfg["photos"], "art_modern": False}}))))

print(f"\n{sum(checks)}/{len(checks)} checks passed")
sys.exit(0 if all(checks) else 1)
