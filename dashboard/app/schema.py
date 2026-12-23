"""What each setting is allowed to be, checked every time config.yaml is read.

The settings page checks what it saves (app/manage/settings.py). This file covers the other way
in: a hand edit of config.yaml. A wrong value there (a word where a number belongs, a number far
out of range, a made-up choice) used to be loaded as written and could stop a panel or the whole
dashboard. Now each such value is set back to the built-in one, the rest of the file is kept, and
the settings page says plainly which line needs a look.

Two layers:
  1. Shape, taken from the built-in settings (DEFAULTS in app/config.py): a number stays a
     number, a yes/no stays a yes/no, a list stays a list, a section stays a section.
  2. RULES below: ranges, choices and clock times for the settings where a wrong value does harm.
Settings the dashboard does not know are left alone (a newer version may know them); a section
name that looks like a typo of a known one is pointed out.
"""
from __future__ import annotations

import difflib
import re
from typing import Any
from zoneinfo import available_timezones

_CLOCK = re.compile(r"^([01]?\d|2[0-3]):[0-5]\d$")
_MINUTES = (0.5, 1440)          # how often a source may be fetched: every 30 seconds to once a day


def _num(lo: float, hi: float) -> tuple[str, float, float]:
    return ("num", lo, hi)


def _choice(*options: str) -> tuple[str, tuple[str, ...]]:
    return ("choice", options)


CLOCK = ("clock",)               # "22:30", or empty for "not set"
TIMEZONE = ("timezone",)

RULES: dict[str, tuple] = {
    "location.lat": _num(-90, 90), "location.lon": _num(-180, 180), "location.timezone": TIMEZONE,
    "units": _choice("imperial", "metric"),
    "clock.style": _choice("classic", "neon", "led", "hud", "rings"),
    "weather.refresh_minutes": _num(*_MINUTES), "weather.alerts_refresh_minutes": _num(*_MINUTES),
    "weather.forecast_days": _num(1, 10), "weather.hourly_hours": _num(4, 12), "weather.takeover_minutes": _num(1, 60),
    "chronalert.mode": _choice("off", "rotate", "button"), "chronalert.open_mode": _choice("iframe", "window"),
    "chronalert.show_seconds": _num(10, 3600), "chronalert.photo_seconds": _num(10, 3600),
    "globe.port": _num(1024, 65535),
    "roads.show": _choice("all", "trouble", "off"), "roads.miles": _num(10, 200),
    "radar.refresh_minutes": _num(*_MINUTES), "radar.zoom": _num(4, 12), "radar.frame_ms": _num(100, 5000),
    "stocks.refresh_minutes_open": _num(*_MINUTES), "stocks.refresh_minutes_closed": _num(*_MINUTES),
    "calendar.days_ahead": _num(1, 14), "calendar.refresh_minutes": _num(*_MINUTES),
    "calendar.family_view": _choice("month", "list"), "calendar.week_start": _choice("sunday", "monday"),
    "sports.refresh_minutes": _num(*_MINUTES), "sports.rotate_seconds": _num(3, 600),
    "news.refresh_minutes": _num(*_MINUTES), "news.max_headlines": _num(1, 200), "news.quote_every": _num(1, 20),
    "pages.seconds": _num(15, 600),
    "cameras.popup_seconds": _num(5, 600),
    "markets.seconds": _num(6, 60),
    "photos.seconds_per_photo": _num(5, 600), "photos.order": _choice("shuffle", "name"), "photos.rescan_minutes": _num(*_MINUTES),
    "photos.max_size": _num(320, 7680), "photos.max_upload_mb": _num(1, 100), "photos.fit": _choice("fit", "fill"),
    "photos.art_every": _num(1, 20), "photos.art_per_artist": _num(1, 50),
    "todo.max_items": _num(1, 20),
    "now_playing.provider": _choice("off", "spotify"), "now_playing.refresh_seconds": _num(3, 600),
    "display.reload_at": CLOCK, "display.screen_off": CLOCK, "display.screen_on": CLOCK, "display.dim_from": CLOCK,
    "display.night_from": CLOCK, "display.night_to": CLOCK, "display.dim_level": _num(0, 0.9),
    "display.control": _choice("auto", "off"), "display.text_size": _choice("normal", "large", "xlarge"), "display.safe_edge": _num(0, 8),
    "backup.time": CLOCK, "backup.keep": _num(1, 365),
    "server.port": _num(1, 65535),
}
# Lists that may also be written as one line of text ("Norris, Beatrice"); the code that uses them splits it.
TEXT_OR_LIST = {"scores.high_schools", "photos.artists"}
# Settings whose built-in value is only a placeholder of one kind while several kinds are fine.
ANY_SHAPE = {"location.name", "stocks.symbols", "remote.hostname"}


def _kind(value: Any) -> str:
    if isinstance(value, bool):
        return "a yes/no (true or false)"
    if isinstance(value, (int, float)):
        return "a number"
    if isinstance(value, str):
        return "text"
    if isinstance(value, list):
        return "a list"
    if isinstance(value, dict):
        return "a section with its own settings under it"
    return "empty" if value is None else type(value).__name__


def _show(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"   # the way it is written in the file
    text = repr(value) if not isinstance(value, str) else f'"{value}"'
    return text if len(text) <= 40 else text[:37] + "…"


def _shape_problem(key: str, value: Any, default: Any) -> tuple[Any, str | None]:
    """(value to use, why it was not accepted or None). Harmless differences are converted quietly."""
    if key in ANY_SHAPE or default is None:
        return value, None
    if isinstance(default, bool):
        if isinstance(value, bool):
            return value, None
    elif isinstance(default, (int, float)):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return value, None
        if isinstance(value, str):  # "7" in quotes is still seven
            try:
                number = float(value.strip())
                return (int(number) if number.is_integer() and isinstance(default, int) else number), None
            except ValueError:
                pass
    elif isinstance(default, str):
        if isinstance(value, str):
            return value, None
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return str(value), None
        if value is None:
            return "", None
    elif isinstance(default, list):
        if isinstance(value, list):
            return value, None
        if value is None:
            return [], None
        if isinstance(value, str) and key in TEXT_OR_LIST:
            return value, None
    elif isinstance(default, dict):
        if isinstance(value, dict):
            return value, None
        if value is None:
            return {}, None
    return default, f"should be {_kind(default)} but is {_kind(value)} ({_show(value)})"


def _rule_problem(key: str, value: Any) -> str | None:
    rule = RULES.get(key)
    if rule is None:
        return None
    if rule[0] == "num":
        _, lo, hi = rule
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or not lo <= value <= hi:
            return f"must be between {lo:g} and {hi:g} but is {_show(value)}"
    elif rule[0] == "choice":
        if str(value).strip().lower() not in rule[1]:
            return f"must be one of {', '.join(rule[1])} but is {_show(value)}"
    elif rule[0] == "clock":
        if str(value).strip() and not _CLOCK.match(str(value).strip()):
            return f'must be a time like "22:30" (or empty) but is {_show(value)}'
    elif rule[0] == "timezone":
        if str(value).strip() not in available_timezones():
            return f'must be a time zone such as "America/Chicago" but is {_show(value)}'
    return None


def _yaml_word(key: str, value: Any) -> Any:
    """`show: off` typed without quotes reaches us as the yes/no value False, because YAML reads off, on, yes
    and no that way. Where the word is one of the setting's choices, it is plainly what was meant."""
    rule = RULES.get(key)
    if isinstance(value, bool) and rule and rule[0] == "choice":
        for word in (("on", "yes") if value else ("off", "no")):
            if word in rule[1]:
                return word
    return value


def check(user_cfg: Any, defaults: dict[str, Any], file_name: str = "config.yaml") -> tuple[dict[str, Any], list[str]]:
    """(the settings to use, what was wrong). Never raises; whatever is wrong is replaced by the built-in value."""
    if not isinstance(user_cfg, dict):
        return {}, ([] if user_cfg is None else [f"{file_name} is not a list of settings; using the built-in settings."])
    problems: list[str] = []
    clean: dict[str, Any] = {}

    def said(key: str, why: str, default: Any) -> None:
        using = "the built-in list" if isinstance(default, list) else "the built-in settings" if isinstance(default, dict) else _show(default)
        problems.append(f"{file_name}: {key} {why}. Using {using} instead.")

    for section, value in user_cfg.items():
        name = str(section)
        if name not in defaults:
            close = difflib.get_close_matches(name, [k for k in defaults if isinstance(k, str)], n=1, cutoff=0.75)
            if close:
                problems.append(f'{file_name}: there is a section called "{name}", which the dashboard does not know. Did you mean "{close[0]}"? It is ignored as written.')
            clean[section] = value
            continue
        default = defaults[name]
        value, why = _shape_problem(name, value, default)
        if why:
            said(name, why, default)
        elif not isinstance(default, dict):
            why = _rule_problem(name, value)
            if why:
                said(name, why, default)
                value = default
        if not isinstance(default, dict) or not isinstance(value, dict):
            clean[section] = value
            continue
        kept: dict[str, Any] = {}
        for sub, inner in value.items():
            key = f"{name}.{sub}"
            if sub not in default:
                kept[sub] = inner  # not known here: left alone
                continue
            inner = _yaml_word(key, inner)
            inner, why = _shape_problem(key, inner, default[sub])
            if not why:
                why = _rule_problem(key, inner)
                if why:
                    inner = default[sub]
            if why:
                said(key, why, default[sub])
            kept[sub] = inner
        clean[section] = kept
    return clean, problems
