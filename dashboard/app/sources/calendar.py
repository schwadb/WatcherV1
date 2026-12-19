"""Upcoming events from one or more published calendars (ICS links), with recurring events expanded."""
from __future__ import annotations

import asyncio
import re
from datetime import date, datetime, time as dtime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import icalendar
import recurring_ical_events

from ..cache import describe
from ..config import Settings

PALETTE = ["#5aa9ff", "#f5b942", "#3ecf8e", "#ff6b6b", "#b06cff", "#4dd0e1"]
_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


def calendars(settings: Settings) -> list[dict[str, Any]]:
    """The configured calendars: [{name, url, color}]. Falls back to OUTLOOK_ICS_URL as a single 'Work' calendar."""
    raw = settings.cfg.get("calendars") or []
    unexpanded = getattr(settings, "raw_cfg", {}).get("calendars") or []
    out: list[dict[str, Any]] = []
    for i, entry in enumerate(raw):
        if not isinstance(entry, dict):
            continue
        color = str(entry.get("color") or "")
        template = str((unexpanded[i] if i < len(unexpanded) and isinstance(unexpanded[i], dict) else {}).get("url") or "")
        env_match = re.fullmatch(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", template.strip())
        out.append(
            {
                "name": str(entry.get("name") or f"Calendar {i + 1}"),
                "url": str(entry.get("url") or "").strip(),
                "color": color if _COLOR.match(color) else PALETTE[i % len(PALETTE)],
                "env": env_match.group(1) if env_match else "",
            }
        )
    if not out and settings.ics_url:
        out = [{"name": "Work", "url": settings.ics_url, "color": PALETTE[0]}]
    return out


def added_here(settings: Settings, used_colors: list[str], now: datetime | None = None) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Events added from the settings page (app/events.py) for the days on screen, and their legend entry."""
    from .. import events as local

    tz, now, list_start, list_end = _window(settings, now)
    window_start, window_end = wide_window(settings, now)
    stored = local.store(settings.data_dir).read().get("events") or []
    taken = {c.lower() for c in used_colors}
    color = next((c for c in reversed(PALETTE) if c.lower() not in taken), PALETTE[-1])
    found = local.for_calendar(stored, tz, now, window_start, window_end, color, keep_past=True)
    # The legend names this calendar only while one of its events is in the day list (as before the month grid).
    listed = any(e["_sort"][0] < list_end and _ends(e) > list_start for e in for_list(found, now))
    return found, ({"name": local.CALENDAR_NAME, "color": color, "ok": True, "error": None} if listed else None)


def _to_local(value: Any, tz: ZoneInfo) -> datetime:
    """Return an aware datetime in the dashboard's time zone. Naive times are assumed local."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=tz)
        return value.astimezone(tz)
    return datetime.combine(value, dtime.min, tzinfo=tz)


def _text(component: Any, key: str) -> str:
    value = component.get(key)
    return str(value).strip() if value is not None else ""


def _window(settings: Settings, now: datetime | None) -> tuple[ZoneInfo, datetime, datetime, datetime]:
    tz = ZoneInfo(settings.timezone)
    now = (now or datetime.now(tz=tz)).astimezone(tz)
    days_ahead = int(settings.cfg["calendar"]["days_ahead"])
    start = datetime.combine(now.date(), dtime.min, tzinfo=tz)
    return tz, now, start, start + timedelta(days=days_ahead + 1)


MONTH_WEEKS = 5  # the month grid on the Family page: this week and the four after it


def week_starts_monday(settings: Settings) -> bool:
    return str(settings.cfg["calendar"].get("week_start") or "sunday").lower() == "monday"


def month_window(settings: Settings, now: datetime | None = None) -> tuple[datetime, datetime]:
    """The days the month grid covers: from the first day of this week, MONTH_WEEKS weeks on."""
    tz, now, today, _ = _window(settings, now)
    back = today.weekday() if week_starts_monday(settings) else (today.weekday() + 1) % 7
    first = (today - timedelta(days=back)).date()
    start = datetime.combine(first, dtime.min, tzinfo=tz)
    return start, datetime.combine(first + timedelta(days=7 * MONTH_WEEKS), dtime.min, tzinfo=tz)


def wide_window(settings: Settings, now: datetime | None = None) -> tuple[datetime, datetime]:
    """Everything either view needs: the day list and the month grid."""
    _, _, list_start, list_end = _window(settings, now)
    grid_start, grid_end = month_window(settings, now)
    return min(list_start, grid_start), max(list_end, grid_end)


def events_from_ics(
    ics_bytes: bytes, settings: Settings, now: datetime | None = None, calendar: dict[str, Any] | None = None, wide: bool = False
) -> list[dict[str, Any]]:
    """Events for the day list. With wide=True: for the month grid as well, earlier days of this week included."""
    tz, now, window_start, window_end = _window(settings, now)
    if wide:
        window_start, window_end = wide_window(settings, now)
    cal = icalendar.Calendar.from_ical(ics_bytes)
    events: list[dict[str, Any]] = []
    for ev in recurring_ical_events.of(cal, components=["VEVENT"]).between(window_start, window_end):
        if _text(ev, "STATUS").upper() == "CANCELLED":
            continue
        start_raw = ev.get("DTSTART").dt
        end_raw = ev.get("DTEND").dt if ev.get("DTEND") is not None else None
        all_day = isinstance(start_raw, date) and not isinstance(start_raw, datetime)
        start = _to_local(start_raw, tz)
        if end_raw is None:
            duration = ev.get("DURATION")
            end = start + (duration.dt if duration is not None else (timedelta(days=1) if all_day else timedelta(0)))
        else:
            end = _to_local(end_raw, tz)
        if end < now and not all_day and not wide:
            continue  # already over today
        events.append(
            {
                "title": _text(ev, "SUMMARY") or "(No title)",
                "location": _text(ev, "LOCATION"),
                "start": start.isoformat(),
                "end": end.isoformat(),
                "all_day": all_day,
                "date": start.date().isoformat(),
                "calendar": (calendar or {}).get("name", ""),
                "color": (calendar or {}).get("color", PALETTE[0]),
                "_sort": (start, 0 if all_day else 1),
            }
        )
    return events


def group_by_day(events: list[dict[str, Any]], settings: Settings, now: datetime | None = None) -> list[dict[str, Any]]:
    tz, now, window_start, _ = _window(settings, now)
    days_ahead = int(settings.cfg["calendar"]["days_ahead"])
    events = sorted(for_list(events, now), key=lambda e: e["_sort"])
    days = []
    for offset in range(days_ahead + 1):
        day = (window_start + timedelta(days=offset)).date()
        label = "Today" if offset == 0 else "Tomorrow" if offset == 1 else day.strftime("%A")
        day_start = datetime.combine(day, dtime.min, tzinfo=tz)
        day_end = day_start + timedelta(days=1)
        todays = []
        for e in events:
            s = e["_sort"][0]
            e_end = max(datetime.fromisoformat(e["end"]), s + timedelta(minutes=1))  # an event with no length still belongs to its day
            # an event belongs to a day if it overlaps that day
            if s < day_end and e_end > day_start and not (e["all_day"] and e_end == day_start):
                todays.append({k: v for k, v in e.items() if not k.startswith("_")})
        days.append({"date": day.isoformat(), "label": label, "events": todays})
    return days


def _ends(event: dict[str, Any]) -> datetime:
    return max(datetime.fromisoformat(event["end"]), event["_sort"][0] + timedelta(minutes=1))


def for_list(events: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    """Leave out anything timed that is already over (the month grid keeps those; the day list does not)."""
    return [e for e in events if e["all_day"] or not datetime.fromisoformat(e["end"]) < now]


def count_listed(events: list[dict[str, Any]], settings: Settings, now: datetime | None = None) -> int:
    """How many events fall in the day list's window (what "count" has always meant)."""
    _, now, start, end = _window(settings, now)
    return sum(1 for e in for_list(events, now) if e["_sort"][0] < end and _ends(e) > start)


def month_grid(events: list[dict[str, Any]], settings: Settings, now: datetime | None = None) -> dict[str, Any]:
    """The month grid for the Family page: MONTH_WEEKS weeks of days, each with its events in short form."""
    tz, now, _, _ = _window(settings, now)
    start, end = month_window(settings, now)
    events = sorted(events, key=lambda e: e["_sort"])
    days = []
    day_start = start
    while day_start < end:
        day_end = day_start + timedelta(days=1)
        todays = []
        for e in events:
            s = e["_sort"][0]
            e_end = _ends(e)
            if s < day_end and e_end > day_start and not (e["all_day"] and e_end == day_start):
                # a timed event that runs past midnight shows its time only on the day it starts
                todays.append({"title": e["title"], "start": e["start"], "end": e["end"], "all_day": e["all_day"] or s < day_start, "color": e["color"]})
        todays.sort(key=lambda x: (0 if x["all_day"] else 1, x["start"]))
        days.append({"date": day_start.date().isoformat(), "events": todays})
        day_start = day_end
    return {"start": start.date().isoformat(), "weeks": MONTH_WEEKS, "week_start": "monday" if week_starts_monday(settings) else "sunday", "days": days}


def parse(ics_bytes: bytes, settings: Settings, now: datetime | None = None, calendar: dict[str, Any] | None = None) -> dict[str, Any]:
    """One ICS file -> {days, count}. Kept for tools/check_calendar.py and mock mode."""
    events = events_from_ics(ics_bytes, settings, now, calendar, wide=True)
    return {"days": group_by_day(events, settings, now), "count": count_listed(events, settings, now), "month": month_grid(events, settings, now)}


async def fetch(client: httpx.AsyncClient, settings: Settings) -> dict[str, Any]:
    wanted = calendars(settings)
    local, local_meta = await asyncio.to_thread(added_here, settings, [c["color"] for c in wanted])
    if not wanted:
        if not local:
            raise RuntimeError("OUTLOOK_ICS_URL is not set in .env (Outlook > Settings > Calendar > Shared calendars > Publish)")
        return {"days": group_by_day(local, settings), "count": count_listed(local, settings), "month": month_grid(local, settings), "calendars": [local_meta] if local_meta else [], "errors": []}

    async def one(cal: dict[str, Any]) -> list[dict[str, Any]]:
        if not cal["url"]:
            raise RuntimeError(f"link not set ({cal['env']} in .env)" if cal.get("env") else "link not set")
        resp = await client.get(cal["url"], timeout=30, follow_redirects=True)
        resp.raise_for_status()
        if b"BEGIN:VCALENDAR" not in resp.content[:2000]:
            raise RuntimeError("the link did not return a calendar; copy the ICS link, not the HTML one")
        return await asyncio.to_thread(events_from_ics, resp.content, settings, None, cal, True)

    results = await asyncio.gather(*(one(c) for c in wanted), return_exceptions=True)
    events: list[dict[str, Any]] = []
    meta, errors = [], []
    for cal, result in zip(wanted, results):
        if isinstance(result, BaseException):
            errors.append(f"{cal['name']}: {describe(result)}")
            meta.append({"name": cal["name"], "color": cal["color"], "ok": False, "error": str(result)})
        else:
            events.extend(result)
            meta.append({"name": cal["name"], "color": cal["color"], "ok": True, "error": None})
    if not any(m["ok"] for m in meta):
        raise RuntimeError("; ".join(errors))
    events.extend(local)
    if local_meta:
        meta.append(local_meta)
    return {"days": group_by_day(events, settings), "count": count_listed(events, settings), "month": month_grid(events, settings), "calendars": meta, "errors": errors}
