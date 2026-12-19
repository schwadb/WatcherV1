"""Events added from the settings page and kept on this computer (data/events.json).

They are shown on the TV together with the events from the published calendars. Each one has a title, a day,
an optional start and end time, and may repeat every week, month or year.
"""
from __future__ import annotations

import calendar as _calendar
import re
import uuid
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .store import JsonStore

CALENDAR_NAME = "Added here"
REPEATS = ("none", "weekly", "monthly", "yearly")
MAX_EVENTS = 300
KEEP_PAST_DAYS = 30          # a one-time event is forgotten this long after its day
DEFAULT_MINUTES = 60         # how long an event with no end time is taken to last
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
EMPTY: dict[str, Any] = {"events": []}


def store(data_dir: Path) -> JsonStore:
    return JsonStore(data_dir / "events.json", EMPTY)


def _hhmm(value: Any) -> str | None:
    """'9:05' or '09:05' -> '09:05'; '' -> ''; anything else -> None."""
    text = str(value or "").strip()
    if not text:
        return ""
    if re.fullmatch(r"\d:[0-5]\d", text):
        text = "0" + text
    return text if _HHMM.match(text) else None


def clean(body: Any) -> tuple[dict[str, Any] | None, str | None]:
    """What the phone sent -> (event, None) or (None, why it can't be saved)."""
    if not isinstance(body, dict):
        return None, "Nothing to save."
    title = " ".join(str(body.get("title") or "").split())[:80]
    if not title:
        return None, "Give the event a name."
    try:
        day = date.fromisoformat(str(body.get("date") or ""))
    except ValueError:
        return None, "Pick a day for the event."
    if not 2000 <= day.year <= 2100:
        return None, "That year looks wrong."
    start, end = _hhmm(body.get("time")), _hhmm(body.get("end_time"))
    if start is None or end is None:
        return None, "Times look like 3:30 PM or 15:30."
    if end and not start:
        return None, "Add a start time, or clear the end time for an all-day event."
    if start and end and end <= start:
        return None, "The end time has to be after the start time."
    repeat = str(body.get("repeat") or "none").lower()
    if repeat not in REPEATS:
        return None, "Repeat can be never, every week, every month or every year."
    return {"title": title, "date": day.isoformat(), "time": start, "end_time": end, "repeat": repeat}, None


def new_id() -> str:
    return uuid.uuid4().hex[:10]


def _on_day_of_month(year: int, month: int, day: int) -> date:
    """That day of that month, or the month's last day when it is shorter (the 31st in April, 29 Feb)."""
    return date(year, month, min(day, _calendar.monthrange(year, month)[1]))


def occurrences(event: dict[str, Any], first: date, last: date) -> list[date]:
    """Every day from first to last (inclusive) on which the event happens."""
    try:
        start = date.fromisoformat(str(event.get("date")))
    except ValueError:
        return []
    repeat = event.get("repeat") or "none"
    if last < start or last < first:
        return []
    if repeat == "weekly":
        day = start if start >= first else start + timedelta(days=((first - start).days + 6) // 7 * 7)
        out = []
        while day <= last:
            out.append(day)
            day += timedelta(days=7)
        return out
    if repeat == "monthly":
        out = []
        year, month = max(first, start).year, max(first, start).month
        while (year, month) <= (last.year, last.month):
            day = _on_day_of_month(year, month, start.day)
            if max(first, start) <= day <= last:
                out.append(day)
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        return out
    if repeat == "yearly":
        return [day for year in range(max(first, start).year, last.year + 1)
                if max(first, start) <= (day := _on_day_of_month(year, start.month, start.day)) <= last]
    return [start] if first <= start <= last else []


def next_day(event: dict[str, Any], today: date) -> date | None:
    """The next day (today included) the event happens, or None when it is in the past."""
    found = occurrences(event, today, today + timedelta(days=366 * 4 + 1))
    return found[0] if found else None


def prune(events: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    """Forget one-time events that are long past, so the file doesn't grow for ever."""
    cutoff = (today - timedelta(days=KEEP_PAST_DAYS)).isoformat()
    return [e for e in events if (e.get("repeat") or "none") != "none" or str(e.get("date") or "") >= cutoff]


def upcoming(events: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    """For the settings page: each event that still has a day to come, soonest first, with that day."""
    out = []
    for event in events:
        day = next_day(event, today)
        if day is not None:
            out.append({**event, "next": day.isoformat()})
    return sorted(out, key=lambda e: (e["next"], e.get("time") or "", e["title"].lower()))


def for_calendar(events: list[dict[str, Any]], tz: ZoneInfo, now: datetime, window_start: datetime, window_end: datetime, color: str, keep_past: bool = False) -> list[dict[str, Any]]:
    """Stored events -> the same shape the calendar source builds from an ICS file, for the days on screen."""
    out = []
    last_day = (window_end - timedelta(days=1)).date()
    for event in events:
        if not isinstance(event, dict) or not event.get("title"):
            continue
        for day in occurrences(event, window_start.date(), last_day):
            all_day = not event.get("time")
            if all_day:
                start = datetime.combine(day, dtime.min, tzinfo=tz)
                end = start + timedelta(days=1)
            else:
                start = datetime.combine(day, dtime.fromisoformat(event["time"]), tzinfo=tz)
                end = datetime.combine(day, dtime.fromisoformat(event["end_time"]), tzinfo=tz) if event.get("end_time") else start + timedelta(minutes=DEFAULT_MINUTES)
                if end < now and not keep_past:
                    continue  # already over today
            out.append({
                "title": str(event["title"]), "location": "", "start": start.isoformat(), "end": end.isoformat(), "all_day": all_day,
                "date": day.isoformat(), "calendar": CALENDAR_NAME, "color": color, "_sort": (start, 0 if all_day else 1),
            })
    return out
