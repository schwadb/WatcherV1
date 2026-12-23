"""Load config.yaml and .env into one Settings object."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent

DEFAULTS: dict[str, Any] = {
    "location": {"name": "Plymouth, NE", "lat": 40.3039, "lon": -97.0012, "timezone": "America/Chicago"},
    "units": "imperial",
    "clock_24h": False,
    "clock": {"style": "led"},  # classic | neon | led | hud | rings (Settings → Panels)
    "weather": {
        "refresh_minutes": 10,
        "forecast_days": 10,
        "hourly_hours": 8,
        "air_quality": True,
        "alerts": True,
        "alerts_refresh_minutes": 5,
        "takeover": True,                 # a Warning-level alert fills the screen for a while
        "takeover_minutes": 10,
        "takeover_sound": True,
        "takeover_events": ["*Warning", "Tornado Watch"],
    },
    "chronalert": {"mode": "off", "url": "", "show_seconds": 90, "photo_seconds": 180, "open_mode": "iframe", "app_path": ""},
    "globe": {"enabled": False, "port": 4173},
    "remote": {"hostname": ""},  # the public name of the Cloudflare Tunnel (board.example.com), for the status page
    "radar": {
        "provider": "rainviewer",
        "refresh_minutes": 5,
        "zoom": 6,
        "frame_ms": 600,
        "basemap": "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}",
        "labels": "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Reference/MapServer/tile/{z}/{y}/{x}",
    },
    "roads": {"show": "all", "miles": 100, "ticker": True},  # winter road conditions on the radar map: all | trouble | off (Settings → Weather)
    "stocks": {
        "symbols": {"SPY": "S&P 500", "DIA": "Dow Jones", "QQQ": "Nasdaq 100"},
        "refresh_minutes_open": 2,
        "refresh_minutes_closed": 15,
    },
    "calendar": {"days_ahead": 7, "refresh_minutes": 15, "max_events": 12, "family_view": "month", "week_start": "sunday"},
    "calendars": [],
    "countdowns": [],
    "sports": {"refresh_minutes": 10, "rotate_seconds": 12, "teams": []},
    "news": {"refresh_minutes": 10, "max_headlines": 40, "feeds": [], "quotes": True, "quote_every": 4, "page_images": True, "video": "abc"},
    "pages": {"cycle": True, "seconds": 60, "list": ["home", "weather", "photos", "family", "sports", "news", "markets"]},
    "cameras": {"list": [], "popup_seconds": 30},  # Reolink cameras via the Neolink.NET bridge (Settings → Cameras); passwords in data/camera_secrets.json
    "markets": {  # the Markets page (Settings → Markets page); snapshots from Yahoo Finance at these local times
        "symbols": [{"symbol": "^GSPC", "name": "S&P 500"}, {"symbol": "^DJI", "name": "Dow Jones"}, {"symbol": "^IXIC", "name": "Nasdaq"},
                    {"symbol": "ZC=F", "name": "Corn"}, {"symbol": "ZS=F", "name": "Soybeans"}, {"symbol": "LE=F", "name": "Live cattle"},
                    {"symbol": "CL=F", "name": "Crude oil"}, {"symbol": "GC=F", "name": "Gold"}, {"symbol": "BTC-USD", "name": "Bitcoin"}],
        "times": [],          # empty = before the open, noon and after the close, in local time
        "seconds": 12,        # per screen of six symbols
        "headlines": True,
    },
    "photos": {"album_link": "", "folder": "photos", "seconds_per_photo": 20, "order": "shuffle", "rescan_minutes": 5, "max_size": 1920, "max_upload_mb": 25, "fit": "fit", "art": True, "art_every": 4, "art_per_artist": 5, "artists": [], "art_sources": ["aic", "met", "cma"], "art_modern": True, "captions": True, "memories": True},
    "todo": {"max_items": 8},
    "now_playing": {"provider": "off", "refresh_seconds": 10, "device_name": "Dashboard"},
    "panels": {
        "alerts": True, "radar": True, "stocks": True, "sports": True, "calendar": True,
        "todo": True, "news": True, "photos": True, "nowplaying": True,
    },
    "display": {"reload_at": "03:30", "screen_off": "", "screen_on": "", "dim_from": "", "dim_level": 0.5, "night_mode": True, "night_from": "22:00", "night_to": "06:00", "control": "auto", "start_at_login": True, "locked_kiosk": False, "stop_idle_lock": True, "text_size": "normal", "safe_edge": 0},
    "audio": {"card": "", "profile": "", "port": ""},
    "scores": {"leagues": ["football/nfl", "football/college-football", "basketball/nba", "baseball/mlb", "hockey/nhl", "basketball/mens-college-basketball",
                           "volleyball/womens-college-volleyball", "baseball/college-baseball", "nsaa/fb", "nsaa/vb", "nsaa/bb", "nsaa/gb", "nsaa/wr"],
               "high_schools": []},  # names (or parts of names) of the local high schools to list first  # the sound output picked on the Music tab, re-applied at start-up
    "backup": {"enabled": True, "folder": "~/WatcherBackups", "time": "03:15", "keep": 14, "photos": False},  # Settings → System → Backups
    "health": {"watchdog": True, "ntfy_topic": "", "ntfy_server": "https://ntfy.sh"},  # Settings → System → Health
    "server": {"host": "0.0.0.0", "port": 8080},
}

_ENV_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        elif value is None and isinstance(out.get(key), dict):
            continue  # a section whose lines are all commented out reads as "nothing": keep the built-in values
        else:
            out[key] = value
    return out


def _read_settings_file(path: Path) -> dict:
    with open(path, encoding="utf-8") as fh:
        found = yaml.safe_load(fh)
    if found is None:
        return {}
    if not isinstance(found, dict):
        raise ValueError("it is not a list of settings")
    return found


_PLAIN_NAMES = ("HOME", "USER")                                   # harmless, allowed in any setting (a photo folder, say)
_KEY_WORDS = {"PIN", "TOKEN", "KEY", "SECRET", "PASSWORD", "PASS"}       # a name with one of these words is never pasted into a setting
_KEY_NAMES = {"SPOTIFY_CLIENT_ID"}


def _expand_env(value: Any, links: bool = False) -> Any:
    """Replace ${NAME} with its value from .env. Any other ${...} is left as typed.

    Settings are shown on the TV and the settings page, so only calendar links (links=True) may pull a private
    value in, and never a PIN, token or key.
    """
    if isinstance(value, str):
        def swap(m: re.Match) -> str:
            name = m.group(1)
            private = name.upper() in _KEY_NAMES or bool(_KEY_WORDS & set(name.upper().split("_")))
            allowed = name in _PLAIN_NAMES or (links and not private)
            return os.environ.get(name, "") if allowed else m.group(0)

        return _ENV_REF.sub(swap, value)
    if isinstance(value, dict):
        return {k: _expand_env(v, links) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env(v, links) for v in value]
    return value


def expand_settings(merged: dict[str, Any]) -> dict[str, Any]:
    out = _expand_env(merged)
    for entry in out.get("calendars") or []:  # the one place a private link is expected
        if isinstance(entry, dict) and isinstance(entry.get("url"), str):
            entry["url"] = _expand_env(entry["url"], links=True)
    return out


@dataclass
class Settings:
    cfg: dict[str, Any]
    raw_cfg: dict[str, Any] = field(default_factory=dict)  # before ${VAR} expansion
    finnhub_key: str = ""
    ics_url: str = ""
    pin: str = ""
    spotify_client_id: str = ""
    track17_key: str = ""
    tunnel_token: str = ""
    mock: bool = False
    root: Path = ROOT
    config_path: Path = ROOT / "config.yaml"
    errors: list[str] = field(default_factory=list)
    version: int = 1

    # Convenience accessors -------------------------------------------------
    @property
    def timezone(self) -> str:
        return self.cfg["location"]["timezone"]

    @property
    def imperial(self) -> bool:
        return str(self.cfg.get("units", "imperial")).lower() != "metric"

    def minutes(self, section: str, key: str = "refresh_minutes") -> float:
        return float(self.cfg[section][key])

    def panel(self, name: str) -> bool:
        return bool((self.cfg.get("panels") or {}).get(name, True))

    @property
    def photo_dir(self) -> Path:
        folder = Path(str(self.cfg["photos"]["folder"])).expanduser()
        return folder if folder.is_absolute() else (self.root / folder)

    @property
    def cache_dir(self) -> Path:
        return self.root / "cache"

    @property
    def data_dir(self) -> Path:
        return self.root / "data"

    @property
    def fixtures_dir(self) -> Path:
        return self.root / "fixtures"

    def countdowns(self) -> list[dict[str, Any]]:
        out = []
        for entry in self.cfg.get("countdowns") or []:
            if not isinstance(entry, dict):
                continue
            try:
                when = date.fromisoformat(str(entry.get("date")))
            except (TypeError, ValueError):
                continue
            out.append({"title": str(entry.get("title") or "Countdown"), "date": when.isoformat(), "icon": str(entry.get("icon") or "")})
        return sorted(out, key=lambda c: c["date"])

    def public(self) -> dict[str, Any]:
        """The subset of settings the web page needs. Never includes secrets."""
        from .sources.calendar import calendars  # local import to avoid a cycle
        from .sources.sports import teams

        c = self.cfg
        symbols = c["stocks"]["symbols"]
        if isinstance(symbols, list):  # allow a plain list in config.yaml
            symbols = {s: s for s in symbols}
        sports_cfg = c.get("sports") if isinstance(c.get("sports"), dict) else {}
        return {
            "location": c["location"],
            "units": "imperial" if self.imperial else "metric",
            "clock_24h": bool(c.get("clock_24h", False)),
            "clock": {"style": (c.get("clock") or {}).get("style") or DEFAULTS["clock"]["style"]},
            "timezone": self.timezone,
            "intervals_seconds": {
                "weather": self.minutes("weather") * 60,
                "alerts": self.minutes("weather", "alerts_refresh_minutes") * 60,
                "radar": self.minutes("radar") * 60,
                "stocks": self.minutes("stocks", "refresh_minutes_open") * 60,
                "calendar": self.minutes("calendar") * 60,
                "news": self.minutes("news") * 60,
                "photos": self.minutes("photos", "rescan_minutes") * 60,
                "sports": float(sports_cfg.get("refresh_minutes", 10)) * 60,
                "todo": 30,
            },
            "radar": {"zoom": c["radar"]["zoom"], "frame_ms": c["radar"]["frame_ms"], "provider": c["radar"]["provider"]},
            "roads": {"show": str((c.get("roads") or {}).get("show", "all")).lower(), "ticker": bool((c.get("roads") or {}).get("ticker", True))},
            "photos": {"seconds_per_photo": c["photos"]["seconds_per_photo"], "fit": (c.get("photos") or {}).get("fit", "fit")},
            "calendar": {"days_ahead": c["calendar"]["days_ahead"], "max_events": c["calendar"]["max_events"],
                         "family_view": "list" if str(c["calendar"].get("family_view") or "").lower() == "list" else "month"},
            "calendars": [{"name": cal["name"], "color": cal["color"]} for cal in calendars(self)],
            "countdowns": self.countdowns(),
            "symbols": symbols,
            "sports_enabled": bool(teams(self)) and self.panel("sports"),
            "sports": {"rotate_seconds": int((c.get("sports") or {}).get("rotate_seconds") or 12)},
            "scores": {"leagues": [k for k in ((c.get("scores") or {}).get("leagues") or DEFAULTS["scores"]["leagues"])], "high_schools": list((c.get("scores") or {}).get("high_schools") or [])},
            "panels": {**DEFAULTS["panels"], **(c.get("panels") or {})},
            "todo": c.get("todo") or DEFAULTS["todo"],
            "now_playing": {"provider": (c.get("now_playing") or {}).get("provider", "off"), "refresh_seconds": (c.get("now_playing") or {}).get("refresh_seconds", 10), "device_name": (c.get("now_playing") or {}).get("device_name") or "Dashboard"},
            "display": c["display"],
            "takeover": {k: c["weather"].get(k, DEFAULTS["weather"][k]) for k in ("takeover", "takeover_minutes", "takeover_sound")},
            "chronalert": {**DEFAULTS["chronalert"], **(c.get("chronalert") or {})},
            "globe": {**DEFAULTS["globe"], **(c.get("globe") or {})},
            "pages": {**DEFAULTS["pages"], **(c.get("pages") or {})},
            "markets": {"seconds": int((c.get("markets") or {}).get("seconds") or 12), "count": len((c.get("markets") or {}).get("symbols") or [])},
            "cameras": {"count": len([r for r in ((c.get("cameras") or {}).get("list") or []) if isinstance(r, dict) and r.get("name")])},
            "news_page": {"video": (c.get("news") or {}).get("video", "abc"), "images": bool((c.get("news") or {}).get("page_images", True))},
            "reload_at": c["display"]["reload_at"],
            "mock": self.mock,
            "manage": True,
            "setup_needed": self.setup_needed(),
            "pin_required": bool(self.pin),
            "config_version": self.version,
        }

    def setup_needed(self) -> list[str]:
        """Which required secrets are still missing (drives the on-screen 'set up at…' note)."""
        from .sources.calendar import calendars

        missing = []
        if self.panel("stocks") and not self.finnhub_key:
            missing.append("FINNHUB_API_KEY")
        if self.panel("calendar") and not any(cal["url"] for cal in calendars(self)):
            missing.append("OUTLOOK_ICS_URL")
        return missing


def load_settings(config_path: str | os.PathLike | None = None, override_env: bool = False, version: int = 1) -> Settings:
    load_dotenv(ROOT / ".env", override=override_env)
    path = Path(config_path or os.environ.get("DASHBOARD_CONFIG") or ROOT / "config.yaml")
    user_cfg: dict = {}
    errors: list[str] = []
    source = path if path.exists() else (ROOT / "config.example.yaml" if (ROOT / "config.example.yaml").exists() else None)
    if source is not None:
        try:
            user_cfg = _read_settings_file(source)
            if source != path:
                errors.append(f"{path.name} not found; using {source.name} (the settings page will create {path.name})")
        except (OSError, ValueError, yaml.YAMLError) as exc:
            # A damaged file must not stop the dashboard: use the copy kept by the last good save, else the built-in settings.
            why = " ".join(str(exc).split())[:160]
            backup = path.with_name(path.name + ".bak")
            try:
                user_cfg = _read_settings_file(backup)
                errors.append(f"{source.name} can't be read ({why}). Using the last good copy, {backup.name}. Saving any setting replaces the damaged file.")
            except (OSError, ValueError, yaml.YAMLError):
                user_cfg = {}
                errors.append(f"{source.name} can't be read ({why}). Using the built-in settings until it is fixed or replaced from the settings page.")
    else:
        errors.append(f"config file not found: {path} (using defaults)")
    # A clock time written without quotes (22:30) comes back from YAML as the number 1350; turn it back.
    for key in ("reload_at", "screen_off", "screen_on", "dim_from", "night_from", "night_to"):
        v = (user_cfg.get("display") or {}).get(key)
        if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 1440:
            user_cfg["display"][key] = f"{v // 60:02d}:{v % 60:02d}"
    # "video: off" written without quotes is read by YAML as the boolean False; turn it back.
    nv = (user_cfg.get("news") or {}).get("video")
    if isinstance(nv, bool):
        user_cfg["news"]["video"] = "off" if nv is False else "abc"
    # A hand edit can leave a word where a number belongs, or a choice that does not exist. Each such
    # value goes back to the built-in one (app/schema.py) and is named on the settings page.
    from . import schema

    user_cfg, wrong = schema.check(user_cfg, DEFAULTS, path.name)
    errors.extend(wrong)
    merged = _merge(DEFAULTS, user_cfg)
    cfg = expand_settings(merged)
    for entry in cfg.get("countdowns") or []:
        if isinstance(entry, dict):
            try:
                date.fromisoformat(str(entry.get("date")))
            except (TypeError, ValueError):
                errors.append(f"countdown '{entry.get('title')}' has an invalid date (use YYYY-MM-DD)")
    return Settings(
        cfg=cfg,
        raw_cfg=merged,
        config_path=path,
        finnhub_key=os.environ.get("FINNHUB_API_KEY", "").strip(),
        ics_url=os.environ.get("OUTLOOK_ICS_URL", "").strip(),
        pin=os.environ.get("DASHBOARD_PIN", "").strip(),
        spotify_client_id=os.environ.get("SPOTIFY_CLIENT_ID", "").strip(),
        track17_key=os.environ.get("TRACK17_API_KEY", "").strip(),
        tunnel_token=os.environ.get("CLOUDFLARE_TUNNEL_TOKEN", "").strip(),
        mock=os.environ.get("DASHBOARD_MOCK", "0").strip().lower() in ("1", "true", "yes"),
        errors=errors,
        version=version,
    )
