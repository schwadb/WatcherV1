"""Reading, checking and saving the settings and the keys (config.yaml and .env)."""
from __future__ import annotations

import asyncio
import json
import io
import itertools
import logging
import os
import re
import shutil
import threading
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import available_timezones

import httpx
from dotenv import set_key, unset_key
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from ruamel.yaml import YAML
from ruamel.yaml.scalarstring import DoubleQuotedScalarString

from .. import auth, tunnel
from ..config import DEFAULTS, ROOT, Settings
from ..screen import set_autostart
from ..sources.markets import auto_times as markets_auto_times
from ..sources import roads as roads_src

from .common import CLOCK_STYLES, NEWS_VIDEO, PAGE_KEYS, SECRET_KEYS, STATE_TZ, _COLOR, _HHMM, _LEAGUE, _SYMBOL, _settings, require_pin

log = logging.getLogger("dashboard")
router = APIRouter()

# ---------------------------------------------------------------------------------------------
# settings and secrets
# ---------------------------------------------------------------------------------------------
def _mask(value: str) -> dict[str, Any]:
    value = value or ""
    if not value:
        return {"set": False, "hint": ""}
    hint = value if len(value) <= 6 else f"{value[:3]}…{value[-3:]}"
    if value.startswith("http"):
        hint = value[:28] + "…"
    return {"set": True, "hint": hint}


def editable_config(settings: Settings) -> dict[str, Any]:
    """The whitelisted part of the config the settings page may read and write."""
    c = settings.raw_cfg or settings.cfg
    symbols = c["stocks"]["symbols"]
    if isinstance(symbols, list):
        symbols = {s: s for s in symbols}
    sports_cfg = c.get("sports") if isinstance(c.get("sports"), dict) else {"refresh_minutes": 10, "teams": c.get("sports") or []}
    return {
        "location": {k: c["location"].get(k) for k in ("name", "lat", "lon", "timezone")},
        "units": c.get("units", "imperial"),
        "clock_24h": bool(c.get("clock_24h", False)),
        "clock": {"style": (c.get("clock") or {}).get("style") or DEFAULTS["clock"]["style"]},
        "panels": {**DEFAULTS["panels"], **(c.get("panels") or {})},
        "weather": {k: c["weather"].get(k, DEFAULTS["weather"][k]) for k in ("forecast_days", "hourly_hours", "air_quality", "alerts", "takeover", "takeover_minutes", "takeover_sound")},
        "chronalert": {**DEFAULTS["chronalert"], **(c.get("chronalert") or {})},
        "globe": {**DEFAULTS["globe"], **(c.get("globe") or {})},
        "remote": {"hostname": (c.get("remote") or {}).get("hostname") or ""},
        "scores": {"leagues": list((c.get("scores") or {}).get("leagues") or DEFAULTS["scores"]["leagues"]), "high_schools": list((c.get("scores") or {}).get("high_schools") or [])},
        "radar": {k: c["radar"].get(k, DEFAULTS["radar"][k]) for k in ("provider", "zoom")},
        "roads": {"show": roads_src.show(settings), "miles": roads_src.miles(settings), "ticker": bool((c.get("roads") or {}).get("ticker", True))},
        "stocks": {"symbols": symbols},
        "calendars": [{"name": x.get("name", ""), "url": x.get("url", ""), "color": x.get("color", "")} for x in (c.get("calendars") or []) if isinstance(x, dict)],
        "calendar": {"days_ahead": c["calendar"].get("days_ahead", DEFAULTS["calendar"]["days_ahead"]),
                     "family_view": "list" if str(c["calendar"].get("family_view") or "").lower() == "list" else "month",
                     "week_start": "monday" if str(c["calendar"].get("week_start") or "").lower() == "monday" else "sunday"},
        "countdowns": [{"title": x.get("title", ""), "date": str(x.get("date", "")), "icon": x.get("icon", "")} for x in (c.get("countdowns") or []) if isinstance(x, dict)],
        "sports": {"teams": [{"sport": t.get("sport", ""), "league": t.get("league", ""), "team": str(t.get("team", t.get("team_id", ""))), "name": t.get("name", "")} for t in (sports_cfg.get("teams") or []) if isinstance(t, dict)]},
        "pages": {**DEFAULTS["pages"], **(c.get("pages") or {})},
        "markets": {"symbols": [{"symbol": str(x.get("symbol", "")), "name": str(x.get("name", ""))} for x in ((c.get("markets") or {}).get("symbols") or []) if isinstance(x, dict)],
                    "times": [str(t) for t in ((c.get("markets") or {}).get("times") or [])],
                    "auto_times": markets_auto_times(settings.timezone),
                    "seconds": int((c.get("markets") or {}).get("seconds") or 12), "headlines": bool((c.get("markets") or {}).get("headlines", True))},
        "news": {"page_images": (c.get("news") or {}).get("page_images", True), "video": (c.get("news") or {}).get("video", "abc"), "feeds": [{"name": f.get("name", ""), "url": f.get("url", "")} for f in (c["news"].get("feeds") or []) if isinstance(f, dict)], "quotes": c["news"].get("quotes", True), "quote_every": c["news"].get("quote_every", 4)},
        "photos": {k: c["photos"].get(k, DEFAULTS["photos"][k]) for k in ("seconds_per_photo", "order", "max_upload_mb", "fit", "art", "art_every", "artists", "art_sources", "art_modern", "captions", "memories")},
        "todo": {"max_items": (c.get("todo") or {}).get("max_items", 8)},
        "now_playing": {"provider": (c.get("now_playing") or {}).get("provider", "off"), "device_name": (c.get("now_playing") or {}).get("device_name") or "Dashboard"},
        "display": {k: c["display"].get(k, DEFAULTS["display"][k]) for k in ("reload_at", "screen_off", "screen_on", "dim_from", "dim_level", "night_mode", "night_from", "night_to", "control", "start_at_login", "locked_kiosk", "stop_idle_lock", "text_size", "safe_edge")},
    }


def validate_config(body: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Check an edited config; returns (clean subset, errors). Only known keys survive."""
    errors: list[str] = []
    clean: dict[str, Any] = {}

    def num(section: str, key: str, lo: float, hi: float, cast=float):
        try:
            v = cast(body[section][key])
        except (KeyError, TypeError, ValueError):
            return None
        if not lo <= v <= hi:
            errors.append(f"{section}.{key} must be between {lo} and {hi}")
            return None
        return v

    if "location" in body:
        loc = body["location"] or {}
        lat, lon = num("location", "lat", -90, 90), num("location", "lon", -180, 180)
        tzname = str(loc.get("timezone", "")).strip()
        if tzname and tzname not in available_timezones():
            errors.append("location.timezone is not a known time zone")
        clean["location"] = {"name": str(loc.get("name", "")).strip()[:60] or "Home", "lat": lat, "lon": lon, "timezone": tzname or "America/Chicago"}
        if lat is None or lon is None:
            errors.append("location needs a latitude and longitude (use the ZIP lookup)")
    if "units" in body:
        clean["units"] = "metric" if str(body["units"]).lower() == "metric" else "imperial"
    if "clock_24h" in body:
        clean["clock_24h"] = bool(body["clock_24h"])
    if "clock" in body:
        style = str((body["clock"] or {}).get("style", "")).strip().lower()
        if style not in CLOCK_STYLES:
            errors.append("clock.style must be one of: " + ", ".join(CLOCK_STYLES))
        else:
            clean["clock"] = {"style": style}
    if "panels" in body:
        clean["panels"] = {k: bool((body["panels"] or {}).get(k, True)) for k in DEFAULTS["panels"]}
    if "weather" in body:
        w = body["weather"] or {}
        clean["weather"] = {
            "forecast_days": int(num("weather", "forecast_days", 1, 10, int) or 10),
            "hourly_hours": int(num("weather", "hourly_hours", 4, 12, int) or 8),
            "air_quality": bool(w.get("air_quality", True)),
            "alerts": bool(w.get("alerts", True)),
            "takeover": bool(w.get("takeover", True)),
            "takeover_minutes": int(num("weather", "takeover_minutes", 1, 60, int) or 10),
            "takeover_sound": bool(w.get("takeover_sound", True)),
        }
    if "chronalert" in body:
        ca = body["chronalert"] or {}
        mode = str(ca.get("mode", "off")).lower()
        url = str(ca.get("url", "")).strip()
        if url and not url.startswith(("http://", "https://")):
            errors.append("chronalert.url must start with http://")
        clean["chronalert"] = {
            "mode": mode if mode in ("off", "rotate", "button") else "off",
            "url": url,
            "show_seconds": int(num("chronalert", "show_seconds", 10, 3600, int) or 90),
            "photo_seconds": int(num("chronalert", "photo_seconds", 10, 3600, int) or 180),
            "open_mode": "window" if str(ca.get("open_mode", "iframe")).lower() == "window" else "iframe",
            "app_path": str(ca.get("app_path", "")).strip()[:300],
        }
        if clean["chronalert"]["app_path"] and not Path(clean["chronalert"]["app_path"]).expanduser().is_file():
            errors.append("chronalert.app_path: no such file (use Find it, or leave blank)")
    if "pages" in body:
        pg = body["pages"] or {}
        wanted = [str(x).strip().lower() for x in (pg.get("list") or []) if str(x).strip().lower() in PAGE_KEYS]
        order = ["home"] + [k for k in PAGE_KEYS if k != "home" and k in wanted]
        clean["pages"] = {"cycle": bool(pg.get("cycle", True)), "seconds": int(num("pages", "seconds", 15, 600, int) or 60), "list": order}
    if "markets" in body:
        from ..sources.markets import MAX_SYMBOLS, SYMBOL_RE

        mk = body["markets"] or {}
        rows, seen = [], set()
        for i, row in enumerate(mk.get("symbols") or []):
            sym = str((row or {}).get("symbol", "") if isinstance(row, dict) else row).strip().upper()
            if not sym:
                continue
            if not SYMBOL_RE.match(sym):
                errors.append(f"markets symbol {i + 1}: {sym[:24]!r} isn't a symbol (letters, digits and . - = ^ only)")
                continue
            if sym not in seen:
                seen.add(sym)
                rows.append({"symbol": sym, "name": str((row or {}).get("name", "") if isinstance(row, dict) else "").strip()[:40]})
        if len(rows) > MAX_SYMBOLS:
            errors.append(f"markets: at most {MAX_SYMBOLS} symbols (you have {len(rows)})")
        when = [str(t).strip() for t in (mk.get("times") or []) if str(t).strip()]
        bad = [t for t in when if not _HHMM.match(t)]
        if bad:
            errors.append(f"markets.times: {', '.join(bad)} isn't a time like 08:00")
        if len(when) > 6:
            errors.append("markets.times: at most 6 update times")
        clean["markets"] = {"symbols": rows, "times": sorted({f"{int(t.split(':')[0]):02d}:{t.split(':')[1]}" for t in when if _HHMM.match(t)}),
                            "seconds": int(num("markets", "seconds", 6, 60, int) or 12) if "seconds" in mk else 12,
                            "headlines": bool(mk.get("headlines", True))}
    if "remote" in body:
        try:
            clean["remote"] = {"hostname": tunnel.valid_hostname((body["remote"] or {}).get("hostname", ""))}
        except ValueError as exc:
            errors.append(str(exc))
    if "globe" in body:
        gl = body["globe"] or {}
        clean["globe"] = {"enabled": bool(gl.get("enabled", False)), "port": int(num("globe", "port", 1024, 65535, int) or DEFAULTS["globe"]["port"])}
    if "scores" in body:
        from ..sources.scores import ALL_KEYS

        wanted = [str(k) for k in ((body["scores"] or {}).get("leagues") or []) if str(k) in ALL_KEYS]
        if not wanted:
            errors.append("scores.leagues: pick at least one league")
        hs = (body["scores"] or {}).get("high_schools") or []
        if isinstance(hs, str):
            hs = hs.split(",")
        clean["scores"] = {"leagues": wanted, "high_schools": [str(x).strip()[:40] for x in hs if str(x).strip()][:10]}
    if "audio" in body:
        a = body["audio"] or {}
        clean["audio"] = {k: str(a.get(k) or "")[:120] for k in ("card", "profile", "port")}
    if "radar" in body:
        provider = str((body["radar"] or {}).get("provider", "rainviewer")).lower()
        from ..sources.radar import PROVIDERS

        if provider not in PROVIDERS:
            errors.append("radar.provider must be one of " + ", ".join(PROVIDERS))
        clean["radar"] = {"provider": provider, "zoom": int(num("radar", "zoom", 4, 12, int) or 6)}
    if "roads" in body:
        rd = body["roads"] or {}
        how = str(rd.get("show", "all")).strip().lower()
        if how not in roads_src.SHOW:
            errors.append("roads.show must be one of: " + ", ".join(roads_src.SHOW))
        clean["roads"] = {"show": how, "miles": int(num("roads", "miles", roads_src.MIN_MILES, roads_src.MAX_MILES, int) or roads_src.DEFAULT_MILES), "ticker": bool(rd.get("ticker", True))}
    if "stocks" in body:
        symbols = {}
        for sym, name in ((body["stocks"] or {}).get("symbols") or {}).items():
            sym = str(sym).upper().strip()
            if not _SYMBOL.match(sym):
                errors.append(f"stock symbol '{sym}' looks wrong")
                continue
            symbols[sym] = str(name or sym).strip()[:30] or sym
        clean["stocks"] = {"symbols": symbols}
    if "calendars" in body:
        cals = []
        for i, cal in enumerate(body["calendars"] or []):
            url = str((cal or {}).get("url", "")).strip()
            color = str((cal or {}).get("color", "")).strip()
            if url and not (url.startswith(("http://", "https://", "webcal://")) or re.fullmatch(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}", url)):
                errors.append(f"calendar {i + 1}: the link must start with https:// (or be ${{NAME}} from .env)")
            if color and not _COLOR.match(color):
                errors.append(f"calendar {i + 1}: color must look like #5aa9ff")
            if url:
                cals.append({"name": str((cal or {}).get("name", "")).strip()[:30] or f"Calendar {i + 1}", "url": url.replace("webcal://", "https://"), "color": color})
        clean["calendars"] = cals
    if "calendar" in body:
        clean["calendar"] = {"days_ahead": int(num("calendar", "days_ahead", 1, 14, int) or 7)}  # max_events is no longer used: the list scrolls
        for key, allowed in (("family_view", ("month", "list")), ("week_start", ("sunday", "monday"))):
            if isinstance(body["calendar"], dict) and key in body["calendar"]:  # an older copy of the page does not send these
                value = str(body["calendar"][key] or "").strip().lower()
                if value not in allowed:
                    errors.append(f"calendar.{key} must be one of: {', '.join(allowed)}")
                else:
                    clean["calendar"][key] = value
    if "countdowns" in body:
        cds = []
        for i, cd in enumerate(body["countdowns"] or []):
            date_s = str((cd or {}).get("date", "")).strip()
            title = str((cd or {}).get("title", "")).strip()[:40]
            if not title and not date_s:
                continue
            try:
                datetime.strptime(date_s, "%Y-%m-%d")
            except ValueError:
                errors.append(f"countdown '{title or i + 1}': date must be YYYY-MM-DD")
                continue
            cds.append({"title": title or "Countdown", "date": date_s, "icon": str((cd or {}).get("icon", "")).strip()[:4]})
        clean["countdowns"] = cds
    if "sports" in body:
        teams = []
        for t in (body["sports"] or {}).get("teams") or []:
            sport, league, team = (str((t or {}).get(k, "")).strip().lower() for k in ("sport", "league", "team"))
            if not (sport and league and team):
                continue
            if not (_LEAGUE.match(sport) and _LEAGUE.match(league) and re.fullmatch(r"[a-z0-9]{1,8}", team)):
                errors.append(f"team entry '{team}' looks wrong (use the search box)")
                continue
            entry = {"sport": sport, "league": league, "team": team.upper() if team.isalpha() else team, "name": str((t or {}).get("name", "")).strip()[:40]}
            if any((x["sport"], x["league"], x["team"]) == (entry["sport"], entry["league"], entry["team"]) for x in teams):
                continue  # same team twice
            teams.append(entry)
        clean["sports"] = {"teams": teams}
    if "news" in body:
        feeds = []
        for i, f in enumerate((body["news"] or {}).get("feeds") or []):
            url = str((f or {}).get("url", "")).strip()
            if not url:
                continue
            if not url.startswith(("http://", "https://")):
                errors.append(f"news feed {i + 1}: the address must start with https://")
                continue
            feeds.append({"name": str((f or {}).get("name", "")).strip()[:20] or f"Feed {i + 1}", "url": url})
        nb = body["news"] or {}
        clean["news"] = {}  # only the keys that were sent change; the phone's News card sends them all
        if "feeds" in nb:
            clean["news"]["feeds"] = feeds
        if "quotes" in nb:
            clean["news"]["quotes"] = bool(nb.get("quotes", True))
        if "quote_every" in nb:
            clean["news"]["quote_every"] = int(num("news", "quote_every", 1, 20, int) or 4)
        if "page_images" in nb:
            clean["news"]["page_images"] = bool(nb.get("page_images", True))
        if "video" in nb:
            video = str(nb.get("video", "abc")).lower()
            clean["news"]["video"] = video if video in NEWS_VIDEO else "off"
    if "photos" in body:
        order = str((body["photos"] or {}).get("order", "shuffle")).lower()
        fit = str((body["photos"] or {}).get("fit", "fit")).lower()
        clean["photos"] = {"seconds_per_photo": int(num("photos", "seconds_per_photo", 5, 600, int) or 20), "order": order if order in ("shuffle", "name") else "shuffle", "max_upload_mb": int(num("photos", "max_upload_mb", 1, 100, int) or 25), "fit": fit if fit in ("fit", "fill") else "fit",
                          "art": bool((body["photos"] or {}).get("art", True)), "art_every": int(num("photos", "art_every", 1, 20, int) or 4),
                          "captions": bool((body["photos"] or {}).get("captions", True)), "memories": bool((body["photos"] or {}).get("memories", True)),
                          "art_sources": [k for k in ("aic", "met", "cma") if k in [str(x).strip().lower() for x in ((body["photos"] or {}).get("art_sources") or [])]] or ["aic", "met", "cma"],
                          "artists": [str(a).strip()[:60] for a in (((body["photos"] or {}).get("artists") or "").split(",") if isinstance((body["photos"] or {}).get("artists"), str) else ((body["photos"] or {}).get("artists") or [])) if str(a).strip()][:30]}
        if "art_modern" in (body["photos"] or {}):  # an older copy of the page does not send it
            clean["photos"]["art_modern"] = bool(body["photos"]["art_modern"])
    if "todo" in body:
        clean["todo"] = {"max_items": int(num("todo", "max_items", 1, 20, int) or 8)}
    if "now_playing" in body:
        provider = str((body["now_playing"] or {}).get("provider", "off")).lower()
        device_name = str((body["now_playing"] or {}).get("device_name") or "Dashboard").strip()[:30] or "Dashboard"
        clean["now_playing"] = {"provider": provider if provider in ("off", "spotify") else "off", "device_name": device_name}
    if "display" in body:
        d = body["display"] or {}
        out = {}
        for key in ("reload_at", "screen_off", "screen_on", "dim_from", "night_from", "night_to"):
            v = str(d.get(key, "")).strip()
            if v and not _HHMM.match(v):
                errors.append(f"display.{key} must be a time like 22:30")
            out[key] = v
        if not out["reload_at"]:
            out["reload_at"] = "03:30"
        out["night_from"] = out["night_from"] or DEFAULTS["display"]["night_from"]
        out["night_to"] = out["night_to"] or DEFAULTS["display"]["night_to"]
        out["night_mode"] = bool(d.get("night_mode", True))
        out["dim_level"] = num("display", "dim_level", 0, 0.9) if d.get("dim_level") not in (None, "") else 0.5
        out["control"] = "off" if str(d.get("control", "auto")).lower() == "off" else "auto"
        out["start_at_login"] = bool(d.get("start_at_login", True))
        out["locked_kiosk"] = bool(d.get("locked_kiosk", False))
        out["stop_idle_lock"] = bool(d.get("stop_idle_lock", True))
        if "text_size" in d:  # an older copy of the page does not send these two
            size = str(d.get("text_size") or "normal").strip().lower()
            if size not in TEXT_SIZES:
                errors.append(f"display.text_size must be one of: {', '.join(TEXT_SIZES)}")
            else:
                out["text_size"] = size
        if d.get("safe_edge") not in (None, ""):
            edge = num("display", "safe_edge", 0, 8)
            if edge is not None:
                out["safe_edge"] = round(edge, 1)
        clean["display"] = out
    return clean, errors


TEXT_SIZES = ("normal", "large", "xlarge")  # the TV page turns these into a zoom (static/tv/14-boot.js, applyScreenFit)


def _quote_times(value: Any) -> Any:
    """Clock times like 22:30 must be written quoted: unquoted, YAML reads them as the number 1350."""
    if isinstance(value, dict):
        return {k: _quote_times(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_quote_times(v) for v in value]
    if isinstance(value, str) and (_HHMM.match(value) or value.lower() in _YAML_BOOL_WORDS):
        return DoubleQuotedScalarString(value)
    return value


_YAML_BOOL_WORDS = {"off", "on", "yes", "no", "y", "n", "true", "false"}  # unquoted, YAML reads these as booleans


def _put(mapping: Any, key: str, value: Any) -> None:
    """mapping[key] = value, for a mapping read from a file with its comments.

    A comment that sat between the old key and its value must be let go first: left behind, it makes the
    writer run the following section's name and first line together, and the file can no longer be read.
    """
    notes = getattr(getattr(mapping, "ca", None), "items", None)
    if notes and key in notes and len(notes[key]) > 3 and notes[key][3] is not None:
        notes[key][3] = None
    mapping[key] = value


def _merged(doc: dict[str, Any], clean: dict[str, Any], put=None) -> None:
    put = put or _put
    for section, value in clean.items():
        if isinstance(value, dict) and isinstance(doc.get(section), dict) and section not in ("panels",):
            for key, v in value.items():
                put(doc[section], key, v)
        else:
            put(doc, section, value)


def _settings_text_ok(text: str, clean: dict[str, Any], sections: set[str]) -> bool:
    """Does the text read back as a settings file holding every section, with the edits in it?"""
    import yaml as plain_yaml

    try:
        back = plain_yaml.safe_load(text)
    except plain_yaml.YAMLError:
        return False
    if not isinstance(back, dict) or not sections <= set(back):
        return False
    for section, value in clean.items():
        got = back.get(section)
        if isinstance(value, dict) and isinstance(got, dict) and section not in ("panels",):
            if any(got.get(key) != v for key, v in value.items()):
                return False
        elif got != value:
            return False
    return True


_CONFIG_LOCK = threading.RLock()  # one change to config.yaml / .env at a time, whoever asks
_TMP_COUNT = itertools.count()


def write_config(path: Path, clean: dict[str, Any]) -> None:
    """Merge the edited keys into config.yaml (one writer at a time, so two saves can't undo each other)."""
    with _CONFIG_LOCK:
        _write_config(path, clean)


def _write_config(path: Path, clean: dict[str, Any]) -> None:
    """Merge the edited keys into config.yaml, keeping the file's comments.

    The new file is read back before it replaces the old one. If it would not read correctly, the settings are
    written again without comments, so a save can never leave a file the dashboard can't start from. The
    previous file is kept next to it as config.yaml.bak.
    """
    import yaml as plain_yaml

    yaml = YAML()
    yaml.preserve_quotes = True
    yaml.width = 4096
    example = ROOT / "config.example.yaml"
    doc = None
    for source in (path, path.with_name(path.name + ".bak"), example):
        if not source.exists():
            continue
        try:
            doc = yaml.load(source.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001 - a damaged file: fall back to the last good copy, then the example
            log.warning("settings: %s can't be read (%s); starting from the next best copy", source.name, str(exc).splitlines()[0])
            continue
        if isinstance(doc, dict):
            break
        doc = None
    if doc is None:
        doc = {}
    sections = set(doc) | set(clean)
    _merged(doc, {section: _quote_times(value) for section, value in clean.items()})
    buf = io.StringIO()
    yaml.dump(doc, buf)
    text = buf.getvalue()
    if not _settings_text_ok(text, clean, sections):
        log.warning("settings: the saved file would not read back correctly; writing it again without the comments")
        plain = json.loads(json.dumps(doc, default=str))  # the same settings as ordinary data, comments left behind
        _merged(plain, clean, put=lambda mapping, key, v: mapping.__setitem__(key, v))
        text = plain_yaml.safe_dump(plain, sort_keys=False, allow_unicode=True, width=4096)
        if not _settings_text_ok(text, clean, sections):
            raise RuntimeError("the settings could not be saved safely; nothing was changed")
    if path.exists():
        try:
            if isinstance(plain_yaml.safe_load(path.read_text(encoding="utf-8")), dict):
                shutil.copyfile(path, path.with_name(path.name + ".bak"))  # the last file known to read correctly
        except (OSError, plain_yaml.YAMLError):
            pass
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{next(_TMP_COUNT)}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


_SECRET_BAD = re.compile(r"""[\s#'"`\\]|\$\{""")
_SECRET_LABELS = {"DASHBOARD_PIN": "The PIN", "FINNHUB_API_KEY": "The Finnhub key", "OUTLOOK_ICS_URL": "The calendar link", "FAMILY_ICS_URL": "The calendar link",
                  "SPOTIFY_CLIENT_ID": "The Spotify Client ID", "TRACK17_API_KEY": "The 17TRACK key", "CLOUDFLARE_TUNNEL_TOKEN": "The tunnel token"}


def secret_problem(key: str, value: str, remote_access: bool = False) -> str | None:
    """Why this value can't be stored in .env, or None when it can.

    .env is a plain text file of NAME=value lines: a line break would start a new setting, and a space, quote or #
    would be cut off or changed when the file is read back.
    """
    value = value.strip()
    label = _SECRET_LABELS.get(key, key)
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return f"{key} must be a single line"
    if _SECRET_BAD.search(value):
        return f"{label} can't contain spaces, quotes, #, ` or \\."
    if key == "DASHBOARD_PIN":
        if not value.isascii():
            return "The PIN can only use plain letters, numbers and symbols."
        shortest = auth.MIN_PIN_REMOTE if remote_access else auth.MIN_PIN
        if not shortest <= len(value) <= 64:
            return f"The PIN needs at least {shortest} characters" + (" because remote access is set up." if remote_access else ".")
    return None


def save_secret(key: str, value: str) -> None:
    """Write one NAME=value line to .env (kept private to this account) and use it right away."""
    env_path = ROOT / ".env"
    with _CONFIG_LOCK:
        if not env_path.exists():
            env_path.write_text("", encoding="utf-8")
        set_key(str(env_path), key, value.strip(), quote_mode="never")
        keep_private(env_path)
        os.environ[key] = value.strip()


def clear_secret(key: str) -> None:
    """Take one NAME=value line out of .env and stop using it."""
    env_path = ROOT / ".env"
    with _CONFIG_LOCK:
        if env_path.exists():
            unset_key(str(env_path), key)
            keep_private(env_path)
        os.environ.pop(key, None)


def keep_private(path: Path, mode: int = 0o600) -> None:
    """Only this account may read the file (it holds keys, links or sign-ins)."""
    try:
        if path.exists() and (path.stat().st_mode & 0o777) != mode:
            path.chmod(mode)
    except OSError as exc:
        log.warning("could not make %s private: %s", path.name, exc)


@router.get("/api/settings")
async def settings_get(request: Request):
    require_pin(request)
    settings = _settings(request)
    env = {k: _mask(os.environ.get(k, "")) for k in SECRET_KEYS}
    return {
        "config": editable_config(settings),
        "secrets": env,
        "config_path": str(settings.config_path),
        "config_version": settings.version,
        "timezones": sorted(t for t in available_timezones() if t.startswith(("America/", "Pacific/Honolulu", "Europe/", "Australia/", "Asia/"))),
        "warnings": _warnings(request, settings),
    }


def _warnings(request: Request, settings: Settings) -> list[str]:
    """Problems with the settings file, plus a note when the last change could not be applied."""
    problem = getattr(request.app.state, "reload_problem", "")
    return [*settings.errors, *([problem] if problem else [])]


@router.put("/api/settings")
async def settings_put(request: Request):
    require_pin(request)
    settings = _settings(request)
    body = await request.json()
    clean, errors = validate_config(body.get("config") or {})
    secrets_in = body.get("secrets") or {}
    for key, value in secrets_in.items():
        if key not in SECRET_KEYS:
            errors.append(f"unknown secret {key}")
            continue
        value = str(value or "")
        if value and value != "__clear__":
            problem = secret_problem(key, value, remote_access=bool(settings.tunnel_token))
            if problem:
                errors.append(problem)
    if errors:
        return JSONResponse({"ok": False, "errors": errors}, status_code=422)
    from ..main import reload_sources  # late import: main imports this module

    async with request.app.state.save_lock:  # two people saving at once take turns
        if clean:
            await asyncio.to_thread(write_config, settings.config_path, clean)
        autostart_note = None
        if "display" in clean:
            autostart_note = await asyncio.to_thread(set_autostart, clean["display"]["start_at_login"], int(settings.cfg["server"]["port"]))
        changed_secrets = []
        for key, value in secrets_in.items():
            value = str(value or "")
            if not value:
                continue  # blank = unchanged
            if value == "__clear__":
                await asyncio.to_thread(clear_secret, key)
            else:
                await asyncio.to_thread(save_secret, key, value)
            changed_secrets.append(key)
        new_settings = await reload_sources(request.app)
    resp = JSONResponse({"ok": True, "config_version": new_settings.version, "changed_secrets": changed_secrets, "warnings": _warnings(request, new_settings), "autostart": autostart_note})
    if "DASHBOARD_PIN" in changed_secrets and new_settings.pin:  # a new PIN signs everyone out; keep the person who set it signed in
        request.app.state.auth.give_cookie(resp, request)
    return resp


@router.get("/api/zip/{zipcode}")
async def zip_lookup(request: Request, zipcode: str):
    if not re.fullmatch(r"\d{5}", zipcode):
        raise HTTPException(422, "enter a 5-digit US ZIP code")
    client: httpx.AsyncClient = request.app.state.client
    resp = await client.get(f"https://api.zippopotam.us/us/{zipcode}", timeout=15)
    if resp.status_code == 404:
        raise HTTPException(404, "ZIP code not found")
    resp.raise_for_status()
    place = resp.json()["places"][0]
    state = place.get("state abbreviation", "")
    return {
        "name": f"{place['place name']}, {state}",
        "lat": round(float(place["latitude"]), 4),
        "lon": round(float(place["longitude"]), 4),
        "timezone": STATE_TZ.get(state, "America/Chicago"),
    }


_chron_status: dict[str, Any] = {"checked": 0.0, "reachable": False, "url": "", "found": ""}
