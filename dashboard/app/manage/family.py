"""What the family adds from the phone: to-do list, notes, events, chores, messages and packages."""
from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, HTTPException, Request

from .. import chores as chores_mod, events as events_mod, messages
from ..cache import refresh_once
from ..config import Settings
from ..sources import packages as packages_src
from ..store import JsonStore

from .common import _envelope, _settings, _store, _today, require_pin

log = logging.getLogger("dashboard")
router = APIRouter()

# ---------------------------------------------------------------------------------------------
# to-do list and notes
# ---------------------------------------------------------------------------------------------
def _prune_done(items: list[dict[str, Any]], today: str) -> list[dict[str, Any]]:
    """Checked items disappear the day after they were checked."""
    return [i for i in items if not (i.get("done") and (i.get("done_on") or "") < today)]


def _refresh_soon(request: Request, name: str) -> None:
    """Fetch one source again in the background, so the TV shows a change within a minute."""
    source = request.app.state.sources.get(name)
    if source is None:
        return
    pending = getattr(request.app.state, "background", None)
    if pending is None:
        pending = request.app.state.background = set()  # keeps the tasks alive until they finish
    task = asyncio.create_task(refresh_once(*source), name=f"refresh-{name}")
    pending.add(task)
    task.add_done_callback(pending.discard)


# ---------------------------------------------------------------------------------------------
# events added from the phone (app/events.py); shown with the published calendars
# ---------------------------------------------------------------------------------------------
def _events_store(request: Request) -> JsonStore:
    return _store(request, "events", events_mod.EMPTY)


@router.get("/api/events")
async def events_get(request: Request):
    today = datetime.now(ZoneInfo(_settings(request).timezone)).date()
    return {"events": events_mod.upcoming(_events_store(request).read().get("events") or [], today), "today": today.isoformat(), "calendar": events_mod.CALENDAR_NAME}


@router.post("/api/events")
async def events_add(request: Request):
    require_pin(request)
    event, problem = events_mod.clean(await request.json())
    if problem:
        raise HTTPException(422, problem)
    today = datetime.now(ZoneInfo(_settings(request).timezone)).date()
    if events_mod.next_day(event, today) is None:
        raise HTTPException(422, "That day has already passed.")
    event["id"] = events_mod.new_id()

    def add(data: dict) -> dict:
        kept = events_mod.prune(data.get("events") or [], today)
        if len(kept) >= events_mod.MAX_EVENTS:
            raise HTTPException(422, f"There are already {events_mod.MAX_EVENTS} events. Delete some first.")
        return {"events": kept + [event]}

    await _events_store(request).update(add)
    _refresh_soon(request, "calendar")
    return event


@router.put("/api/events/{event_id}")
async def events_change(request: Request, event_id: str):
    require_pin(request)
    event, problem = events_mod.clean(await request.json())
    if problem:
        raise HTTPException(422, problem)
    event["id"] = event_id

    def change(data: dict) -> dict:
        found = data.get("events") or []
        if not any(e.get("id") == event_id for e in found):
            raise HTTPException(404, "That event is no longer there.")
        return {"events": [event if e.get("id") == event_id else e for e in found]}

    await _events_store(request).update(change)
    _refresh_soon(request, "calendar")
    return event


@router.delete("/api/events/{event_id}")
async def events_delete(request: Request, event_id: str):
    require_pin(request)
    await _events_store(request).update(lambda d: {"events": [e for e in (d.get("events") or []) if e.get("id") != event_id]})
    _refresh_soon(request, "calendar")
    return {"ok": True}


# ---------------------------------------------------------------------------------------------
# chore chart (app/chores.py): people, their chores by day, and today's ticks
# ---------------------------------------------------------------------------------------------
def _chores_store(request: Request) -> JsonStore:
    return _store(request, "chores", chores_mod.EMPTY)


def _chores_today(request: Request):
    return datetime.now(ZoneInfo(_settings(request).timezone)).date()


def _chores_reply(request: Request, data: dict) -> dict:
    return _envelope("chores", chores_mod.view(data, _chores_today(request)))


@router.get("/api/chores")
async def chores_get(request: Request):
    return _chores_reply(request, _chores_store(request).read())


@router.put("/api/chores/people")
async def chores_people(request: Request):
    """Save the whole list of people (names and colors)."""
    require_pin(request)
    body = await request.json()

    def save(data: dict) -> dict:
        people, problem = chores_mod.clean_people((body or {}).get("people") if isinstance(body, dict) else None, data.get("people") or [])
        if problem:
            raise HTTPException(422, problem)
        return chores_mod.without_people(data, people)

    return _chores_reply(request, await _chores_store(request).update(save))


@router.post("/api/chores")
async def chores_add(request: Request):
    require_pin(request)
    body = await request.json()

    def add(data: dict) -> dict:
        chore, problem = chores_mod.clean_chore(body, data.get("people") or [])
        if problem:
            raise HTTPException(422, problem)
        if len(data.get("chores") or []) >= chores_mod.MAX_CHORES:
            raise HTTPException(422, f"The chart holds up to {chores_mod.MAX_CHORES} chores.")
        return {**data, "chores": (data.get("chores") or []) + [{**chore, "id": chores_mod.new_id()}]}

    return _chores_reply(request, await _chores_store(request).update(add))


@router.put("/api/chores/{chore_id}")
async def chores_change(request: Request, chore_id: str):
    require_pin(request)
    body = await request.json()

    def change(data: dict) -> dict:
        chore, problem = chores_mod.clean_chore(body, data.get("people") or [])
        if problem:
            raise HTTPException(422, problem)
        if not any(c.get("id") == chore_id for c in data.get("chores") or []):
            raise HTTPException(404, "That chore is no longer on the chart.")
        return {**data, "chores": [{**chore, "id": chore_id} if c.get("id") == chore_id else c for c in data["chores"]]}

    return _chores_reply(request, await _chores_store(request).update(change))


@router.delete("/api/chores/{chore_id}")
async def chores_delete(request: Request, chore_id: str):
    require_pin(request)
    return _chores_reply(request, await _chores_store(request).update(lambda d: {**d, "chores": [c for c in d.get("chores") or [] if c.get("id") != chore_id]}))


@router.post("/api/chores/points/reset")
async def chores_points_reset(request: Request):
    """Start everyone's points total again from zero."""
    require_pin(request)
    return _chores_reply(request, await _chores_store(request).update(chores_mod.reset_points))


@router.post("/api/chores/{chore_id}/done")
async def chores_done(request: Request, chore_id: str):
    """Tick (or untick) one of today's chores."""
    require_pin(request)
    body = await request.json()
    today = _chores_today(request)

    def tick(data: dict) -> dict:
        try:
            return chores_mod.set_done(data, chore_id, today, bool(body.get("done", True)) if isinstance(body, dict) else True)
        except LookupError as exc:
            raise HTTPException(404, str(exc))

    return _chores_reply(request, await _chores_store(request).update(tick))


@router.get("/api/todo")
async def todo_get(request: Request):
    store = _store(request, "todo", {"items": []})
    today = _today(_settings(request))
    data = store.read()
    pruned = _prune_done(data.get("items", []), today)
    if len(pruned) != len(data.get("items", [])):
        data = await store.update(lambda d: {**d, "items": _prune_done(d.get("items", []), today)})
    items = sorted(data["items"], key=lambda i: (bool(i.get("done")), i.get("created", "")))
    return _envelope("todo", {"items": items, "max_items": int(_settings(request).cfg.get("todo", {}).get("max_items", 8))})


@router.post("/api/todo")
async def todo_add(request: Request):
    require_pin(request)
    body = await request.json()
    text = str(body.get("text", "")).strip()[:200]
    if not text:
        raise HTTPException(422, "text is required")
    item = {"id": uuid.uuid4().hex[:8], "text": text, "done": False, "created": datetime.now(timezone.utc).isoformat(), "done_on": None}
    await _store(request, "todo", {"items": []}).update(lambda d: {**d, "items": d.get("items", []) + [item]})
    return item


@router.patch("/api/todo/{item_id}")
async def todo_patch(request: Request, item_id: str):
    require_pin(request)
    body = await request.json()
    today = _today(_settings(request))

    def apply(d):
        for i in d.get("items", []):
            if i["id"] == item_id:
                if "done" in body:
                    i["done"] = bool(body["done"])
                    i["done_on"] = today if i["done"] else None
                if "text" in body and str(body["text"]).strip():
                    i["text"] = str(body["text"]).strip()[:200]
        return d

    data = await _store(request, "todo", {"items": []}).update(apply)
    item = next((i for i in data["items"] if i["id"] == item_id), None)
    if not item:
        raise HTTPException(404, "item not found")
    return item


@router.delete("/api/todo/{item_id}")
async def todo_delete(request: Request, item_id: str):
    require_pin(request)
    await _store(request, "todo", {"items": []}).update(lambda d: {**d, "items": [i for i in d.get("items", []) if i["id"] != item_id]})
    return {"ok": True}


@router.delete("/api/todo")
async def todo_clear_done(request: Request):
    require_pin(request)
    await _store(request, "todo", {"items": []}).update(lambda d: {**d, "items": [i for i in d.get("items", []) if not i.get("done")]})
    return {"ok": True}


@router.get("/api/notes")
async def notes_get(request: Request):
    return _envelope("notes", _store(request, "notes", {"text": "", "updated": None}).read())


# ---------------------------------------------------------------------------------------------
# family messages (posted from the phone, shown on the TV for a while)
# ---------------------------------------------------------------------------------------------
def _msg_now(settings: Settings) -> datetime:
    return datetime.now(ZoneInfo(settings.timezone))


@router.get("/api/messages")
async def messages_get(request: Request):
    settings = _settings(request)
    store = _store(request, "messages", {"items": []})
    now = _msg_now(settings)
    data = store.read()
    live = messages.prune(data.get("items") or [], now)
    if len(live) != len(data.get("items") or []):
        data = await store.update(lambda d: {"items": messages.prune(d.get("items") or [], now)})
    return _envelope("messages", {"items": live, "now": now.isoformat()})


@router.post("/api/messages")
async def messages_post(request: Request):
    require_pin(request)
    settings = _settings(request)
    body = await request.json()
    text = " ".join(str(body.get("text", "")).split())
    if not text:
        raise HTTPException(422, "Type a message first.")
    ttl = str(body.get("ttl", "midnight")).lower()
    if ttl not in messages.TTL_CHOICES:
        raise HTTPException(422, "ttl must be one of: " + ", ".join(messages.TTL_CHOICES))
    now = _msg_now(settings)
    item = messages.make(text, body.get("from", ""), ttl, now)
    await _store(request, "messages", {"items": []}).update(lambda d: {"items": messages.prune([item, *(d.get("items") or [])], now)})
    return item


@router.delete("/api/messages/{msg_id}")
async def messages_delete(request: Request, msg_id: str):
    require_pin(request)
    store = _store(request, "messages", {"items": []})
    before = len(store.read().get("items") or [])
    data = await store.update(lambda d: {"items": [m for m in (d.get("items") or []) if m.get("id") != msg_id]})
    if len(data["items"]) == before:
        raise HTTPException(404, "That message is already gone.")
    return {"ok": True}


# ---------------------------------------------------------------------------------------------
# package tracking (17TRACK)
# ---------------------------------------------------------------------------------------------
async def _packages_refresh(request: Request) -> None:
    src = request.app.state.sources.get("packages")
    if src:
        await refresh_once(*src)


@router.post("/api/packages")
async def packages_add(request: Request):
    """Start tracking a number: register it with 17TRACK (one quota unit) and remember it."""
    require_pin(request)
    settings = _settings(request)
    body = await request.json()
    try:
        number = packages_src.valid_number(body.get("number", ""))
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    label = " ".join(str(body.get("label", "")).split())[:packages_src.MAX_LABEL]
    if not settings.mock and not settings.track17_key:
        raise HTTPException(422, "Add your 17TRACK API key first (Settings → Keys & links). A free key is at api.17track.net.")
    st = packages_src.store(settings)
    if any(p.get("number") == number for p in (st.read() or {}).get("items") or []):
        raise HTTPException(409, "That number is already on the list.")
    carrier = ""
    if not settings.mock:
        try:
            reg = await packages_src.register(request.app.state.client, settings.track17_key, number)
        except httpx.HTTPError as exc:
            raise HTTPException(502, f"17TRACK did not answer: {exc}")
        if not reg["ok"]:
            raise HTTPException(422, reg["message"])
    item = {"number": number, "label": label or number, "carrier": carrier, "added": datetime.now(timezone.utc).isoformat(),
            "status": "NotFound", "status_text": "Checking…", "order": 1, "done": False}
    await st.update(lambda d: {"items": [*(d.get("items") or []), item][-packages_src.MAX_ITEMS:]})
    await _packages_refresh(request)
    return {"ok": True, "message": "Tracking started. The TV shows it under the to-do list.", "item": item}


@router.delete("/api/packages/{number}")
async def packages_delete(request: Request, number: str):
    require_pin(request)
    st = packages_src.store(_settings(request))
    before = len((st.read() or {}).get("items") or [])
    data = await st.update(lambda d: {"items": [p for p in (d.get("items") or []) if p.get("number") != number.upper()]})
    if len(data["items"]) == before:
        raise HTTPException(404, "That package is not on the list.")
    await _packages_refresh(request)
    return {"ok": True}


@router.put("/api/notes")
async def notes_put(request: Request):
    require_pin(request)
    body = await request.json()
    text = str(body.get("text", ""))[:2000]
    data = await _store(request, "notes", {"text": "", "updated": None}).update(lambda d: {"text": text, "updated": datetime.now(timezone.utc).isoformat()})
    return data
