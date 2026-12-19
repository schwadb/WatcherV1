"""The chore chart (data/chores.json): who is in the family, what each person does on which days, and what is done.

Chores start fresh every morning. A tick is remembered with the day and the person the chore belonged to, so the
"done this week" count stays right even after a chore is changed or deleted.
"""
from __future__ import annotations

import re
import uuid
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .store import JsonStore

EMPTY: dict[str, Any] = {"people": [], "chores": [], "done": {}, "points": {}}
COLORS = ["#5aa9ff", "#f5b942", "#3ecf8e", "#ff6b6b", "#b06cff", "#4dd0e1", "#ff9f5a", "#e87bd1"]
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MAX_PEOPLE = 12
MAX_CHORES = 100
MAX_POINTS = 100             # the most one chore can be worth; 0 means the chore has no points
KEEP_DAYS = 35               # ticks older than this are forgotten
_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


def store(data_dir: Path) -> JsonStore:
    return JsonStore(data_dir / "chores.json", EMPTY)


def new_id() -> str:
    return uuid.uuid4().hex[:8]


def clean_people(rows: Any, existing: list[dict[str, Any]]) -> tuple[list[dict[str, Any]] | None, str | None]:
    """The whole list from the phone -> (people, None) or (None, why). A row keeps its id; a new row gets one."""
    if not isinstance(rows, list):
        return None, "Nothing to save."
    known = {p["id"] for p in existing}
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = " ".join(str(row.get("name") or "").split())[:20]
        if not name:
            continue  # an empty row is simply dropped
        if name.lower() in seen:
            return None, f"There are two people called {name}."
        seen.add(name.lower())
        color = str(row.get("color") or "")
        pid = str(row.get("id") or "")
        out.append({"id": pid if pid in known and pid not in {p["id"] for p in out} else new_id(), "name": name,
                    "color": color.lower() if _COLOR.match(color) else COLORS[len(out) % len(COLORS)]})
    if len(out) > MAX_PEOPLE:
        return None, f"The chart holds up to {MAX_PEOPLE} people."
    return out, None


def clean_chore(body: Any, people: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, str | None]:
    """What the phone sent -> (chore, None) or (None, why it can't be saved)."""
    if not isinstance(body, dict):
        return None, "Nothing to save."
    title = " ".join(str(body.get("title") or "").split())[:60]
    if not title:
        return None, "Give the chore a name."
    who = str(body.get("who") or "")
    if who and who not in {p["id"] for p in people}:
        return None, "Pick who does it from the list."
    raw = body.get("days")
    if raw in (None, ""):
        raw = []
    if not isinstance(raw, list) or any(not isinstance(d, int) or isinstance(d, bool) or not 0 <= d <= 6 for d in raw):
        return None, "Pick the days from Monday to Sunday."
    days = sorted(set(raw))
    points = body.get("points")
    if points in (None, ""):
        points = 0
    if not isinstance(points, int) or isinstance(points, bool) or not 0 <= points <= MAX_POINTS:
        return None, f"Points are a whole number from 0 to {MAX_POINTS}."
    return {"title": title, "who": who, "days": [] if len(days) == 7 else days, "points": points}, None  # [] means every day


def due(chore: dict[str, Any], day: date) -> bool:
    days = chore.get("days") or []
    return not days or day.weekday() in days


def days_words(chore: dict[str, Any]) -> str:
    days = chore.get("days") or []
    if not days:
        return "Every day"
    if days == [0, 1, 2, 3, 4]:
        return "Weekdays"
    if days == [5, 6]:
        return "Weekends"
    return ", ".join(DAYS[d] for d in days)


def week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())  # Monday


def set_done(data: dict[str, Any], chore_id: str, day: date, done: bool) -> dict[str, Any]:
    """Tick or untick one of today's chores. Raises LookupError when the chore is gone or not due that day."""
    chore = next((c for c in data.get("chores") or [] if c.get("id") == chore_id), None)
    if chore is None:
        raise LookupError("That chore is no longer on the chart.")
    if not due(chore, day):
        raise LookupError("That chore is not for today.")
    ticks = dict(data.get("done") or {})
    today = dict(ticks.get(day.isoformat()) or {})
    totals = dict(data.get("points") or {})
    before = today.get(chore_id)
    if before is not None:  # take back what the earlier tick earned, whatever the chore is worth now
        earner = (before or {}).get("who") or ""
        totals[earner] = totals.get(earner, 0) - _points(before)
        today.pop(chore_id)
    if done:
        who = chore.get("who") or ""
        worth = _points(chore) if who else 0  # a chore that is everyone's earns nobody points
        today[chore_id] = {"who": who, "points": worth}
        totals[who] = totals.get(who, 0) + worth
    ticks[day.isoformat()] = today
    cutoff = (day - timedelta(days=KEEP_DAYS)).isoformat()
    return {**data, "done": {d: v for d, v in ticks.items() if d >= cutoff and v}, "points": {k: v for k, v in totals.items() if k and v > 0}}


def _points(row: Any) -> int:
    value = (row or {}).get("points") if isinstance(row, dict) else 0
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_POINTS else 0


def reset_points(data: dict[str, Any]) -> dict[str, Any]:
    """Start everyone's running total again from zero (after a reward, say). This week's ticks stay ticked."""
    return {**data, "points": {}}


def without_people(data: dict[str, Any], people: list[dict[str, Any]]) -> dict[str, Any]:
    """Save a new list of people. Chores of someone who left the list become everyone's."""
    ids = {p["id"] for p in people}
    chores = [{**c, "who": c.get("who") if c.get("who") in ids else ""} for c in data.get("chores") or []]
    return {**data, "people": people, "chores": chores, "points": {k: v for k, v in (data.get("points") or {}).items() if k in ids}}


def view(data: dict[str, Any], today: date) -> dict[str, Any]:
    """Everything the TV and the phone show: today's chores with their ticks, each person's count, and the full chart."""
    people = [p for p in data.get("people") or [] if isinstance(p, dict) and p.get("id")]
    chores = [c for c in data.get("chores") or [] if isinstance(c, dict) and c.get("id")]
    ticks = data.get("done") or {}
    ticked = ticks.get(today.isoformat()) or {}
    order = {p["id"]: i for i, p in enumerate(people)}
    todays = sorted((c for c in chores if due(c, today)), key=lambda c: (order.get(c.get("who") or "", len(order)), c["title"].lower()))
    monday = week_start(today)
    week: dict[str, int] = {}
    week_points: dict[str, int] = {}
    for offset in range((today - monday).days + 1):
        for tick in (ticks.get((monday + timedelta(days=offset)).isoformat()) or {}).values():
            who = (tick or {}).get("who") or ""
            week[who] = week.get(who, 0) + 1
            week_points[who] = week_points.get(who, 0) + _points(tick)
    totals = data.get("points") if isinstance(data.get("points"), dict) else {}
    rows = [{"id": c["id"], "title": c["title"], "who": c.get("who") or "", "done": c["id"] in ticked, "points": _points(c) if c.get("who") else 0} for c in todays]
    return {
        "date": today.isoformat(),
        "people": [{**p, "total": sum(1 for r in rows if r["who"] == p["id"]), "done": sum(1 for r in rows if r["who"] == p["id"] and r["done"]), "week": week.get(p["id"], 0),
                    "points_week": week_points.get(p["id"], 0), "points": max(0, _points_total(totals.get(p["id"])))} for p in people],
        "today": rows,
        "total": len(rows),
        "done": sum(1 for r in rows if r["done"]),
        # points are shown only once a chore is worth some, so a family that does not use them never sees the word
        "uses_points": any(_points(c) and c.get("who") for c in chores) or any(_points_total(v) > 0 for v in totals.values()),
        "chores": [{"id": c["id"], "title": c["title"], "who": c.get("who") or "", "days": c.get("days") or [], "days_words": days_words(c), "points": _points(c)}
                   for c in sorted(chores, key=lambda c: (order.get(c.get("who") or "", len(order)), c["title"].lower()))],
    }


def _points_total(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0
