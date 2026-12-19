"""Management API: photo uploads, to-do list, notes, settings, secrets and system actions.

Everything here is used by static/manage.html (the phone / on-TV settings page).
Mutating routes require the PIN when DASHBOARD_PIN is set in .env.
"""
from __future__ import annotations

import asyncio
import html
import json
import math
from functools import partial
import io
import itertools
import logging
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, available_timezones

import httpx
from dotenv import set_key, unset_key
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from PIL import Image
from ruamel.yaml import YAML
from ruamel.yaml.scalarstring import DoubleQuotedScalarString

from . import auth, chores as chores_mod, events as events_mod, globe, messages, tunnel
from .cache import refresh_once, scrub
from .config import DEFAULTS, ROOT, Settings
from .pages import page_response
from .screen import close_dashboard, dashboard_window_running, launch_dashboard, run_screen, set_autostart
from .sources import packages as packages_src
from .sources.markets import auto_times as markets_auto_times
from .sources import photos as photos_src
from .sources import spotify as spotify_src
from .store import JsonStore

try:  # iPhone HEIC photos, when the optional package is present
    import pillow_heif

    pillow_heif.register_heif_opener()
    HEIC_SUPPORTED = True
except Exception:  # noqa: BLE001
    HEIC_SUPPORTED = False

log = logging.getLogger("dashboard")
router = APIRouter()
STATIC_DIR = ROOT / "static"
SECRET_KEYS = ("FINNHUB_API_KEY", "OUTLOOK_ICS_URL", "FAMILY_ICS_URL", "DASHBOARD_PIN", "SPOTIFY_CLIENT_ID", "TRACK17_API_KEY", "CLOUDFLARE_TUNNEL_TOKEN")
UPLOAD_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
MAX_UPLOAD_FILES = 100
_HHMM = re.compile(r"^([01]?\d|2[0-3]):[0-5]\d$")
_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
_SYMBOL = re.compile(r"^[A-Z0-9.\-]{1,10}$")
_LEAGUE = re.compile(r"^[a-z0-9.\-]+$")

STATE_TZ = {
    "CT": "America/New_York", "DE": "America/New_York", "FL": "America/New_York", "GA": "America/New_York",
    "ME": "America/New_York", "MD": "America/New_York", "MA": "America/New_York", "NH": "America/New_York",
    "NJ": "America/New_York", "NY": "America/New_York", "NC": "America/New_York", "OH": "America/New_York",
    "PA": "America/New_York", "RI": "America/New_York", "SC": "America/New_York", "VT": "America/New_York",
    "VA": "America/New_York", "WV": "America/New_York", "DC": "America/New_York", "MI": "America/Detroit",
    "IN": "America/Indiana/Indianapolis", "KY": "America/New_York", "TN": "America/Chicago",
    "AL": "America/Chicago", "AR": "America/Chicago", "IL": "America/Chicago", "IA": "America/Chicago",
    "KS": "America/Chicago", "LA": "America/Chicago", "MN": "America/Chicago", "MS": "America/Chicago",
    "MO": "America/Chicago", "NE": "America/Chicago", "ND": "America/Chicago", "OK": "America/Chicago",
    "SD": "America/Chicago", "TX": "America/Chicago", "WI": "America/Chicago",
    "AZ": "America/Phoenix", "CO": "America/Denver", "ID": "America/Boise", "MT": "America/Denver",
    "NM": "America/Denver", "UT": "America/Denver", "WY": "America/Denver",
    "CA": "America/Los_Angeles", "NV": "America/Los_Angeles", "OR": "America/Los_Angeles", "WA": "America/Los_Angeles",
    "AK": "America/Anchorage", "HI": "Pacific/Honolulu",
}


# ---------------------------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------------------------
def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _locked(wait: float) -> HTTPException:
    return HTTPException(429, f"Too many wrong PINs. Try again in {auth.wait_words(wait)}.", headers={"Retry-After": str(math.ceil(wait))})


def require_pin(request: Request) -> None:
    """Let the request through when no PIN is set (at home only), the browser is signed in, or it sends the right PIN."""
    pin = _settings(request).pin
    if not pin:
        if auth.is_remote(request.headers):  # came in through the Cloudflare Tunnel, from outside the house
            raise HTTPException(403, "Set a PIN under Settings → Keys & links before changing settings from outside your home.")
        return
    gate: auth.Auth = request.app.state.auth
    if gate.signed_in(request):
        return
    given = request.headers.get("X-Pin") or ""  # scripts may send the PIN itself; browsers use the sign-in cookie
    if not given:
        raise HTTPException(401, "PIN required")
    ok, wait = gate.try_pin(request, given, pin)
    if ok:
        return
    raise _locked(wait) if wait > 0 else HTTPException(401, "PIN required")


def _store(request: Request, name: str, default: Any) -> JsonStore:
    stores = getattr(request.app.state, "stores", None)
    if stores is None:
        stores = request.app.state.stores = {}
    if name not in stores:
        stores[name] = JsonStore(_settings(request).data_dir / f"{name}.json", default)
    return stores[name]


def _envelope(name: str, data: Any) -> dict[str, Any]:
    return {"ok": True, "source": name, "fetched_at": datetime.now(timezone.utc).isoformat(), "age_seconds": 0, "stale": False, "error": None, "data": data}


def _today(settings: Settings) -> str:
    return datetime.now(ZoneInfo(settings.timezone)).date().isoformat()


# ---------------------------------------------------------------------------------------------
# pages
# ---------------------------------------------------------------------------------------------
@router.get("/manage")
async def manage_page():
    return page_response("manage.html")


@router.get("/upload")
async def upload_redirect():
    return RedirectResponse("/manage#photos", status_code=307)


@router.get("/lists")
async def lists_redirect():
    return RedirectResponse("/manage#todo", status_code=307)


@router.get("/api/session")
async def api_session(request: Request):
    """For the settings page: is a PIN set, is this browser signed in, and did it come from outside the house."""
    pin = _settings(request).pin
    return {"pin_set": bool(pin), "signed_in": bool(pin) and request.app.state.auth.signed_in(request), "remote": auth.is_remote(request.headers)}


@router.post("/api/pin")
async def api_pin(request: Request):
    """Sign in. The browser gets a random sign-in token, never the PIN itself."""
    try:
        body = await request.json()
    except ValueError:
        body = {}
    pin = _settings(request).pin
    if not pin:
        return {"ok": True}
    gate: auth.Auth = request.app.state.auth
    ok, wait = gate.try_pin(request, str(body.get("pin", "") if isinstance(body, dict) else "").strip(), pin)
    if not ok:
        raise _locked(wait) if wait > 0 else HTTPException(401, "wrong PIN")
    resp = JSONResponse({"ok": True})
    gate.give_cookie(resp, request)
    return resp


# ---------------------------------------------------------------------------------------------
# photos
# ---------------------------------------------------------------------------------------------
def _safe_name(name: str) -> str:
    base = re.sub(r"[^A-Za-z0-9._-]", "_", Path(name).name)[:60].strip("._") or "photo"
    return f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}-{base}"


@router.get("/api/photos/list")
async def photos_list(request: Request):
    settings = _settings(request)
    folder = settings.photo_dir
    out = []
    if folder.exists():
        for path in sorted(folder.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if not path.is_file() or path.suffix.lower() not in photos_src.EXTENSIONS or path.name.startswith("."):
                continue
            pid = photos_src.photo_id(path, folder)
            thumb = settings.cache_dir / f"{pid}.jpg"
            stat = path.stat()
            out.append({"name": path.name, "size": stat.st_size, "modified": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(), "thumb": f"/photos/{pid}.jpg" if thumb.exists() else None})
    return {"photos": out, "folder": str(folder), "heic_supported": HEIC_SUPPORTED}


@router.post("/api/photos/upload")
async def photos_upload(request: Request, files: list[UploadFile]):
    require_pin(request)
    settings = _settings(request)
    folder = settings.photo_dir
    folder.mkdir(parents=True, exist_ok=True)
    max_bytes = int(float(settings.cfg["photos"].get("max_upload_mb", 25)) * 1024 * 1024)
    saved, rejected = [], []
    if len(files) > MAX_UPLOAD_FILES:
        raise HTTPException(413, f"Send at most {MAX_UPLOAD_FILES} photos at a time.")
    for up in files:
        name = up.filename or "photo"
        ext = Path(name).suffix.lower()
        if ext not in UPLOAD_EXTENSIONS:
            rejected.append({"name": name, "reason": "Only JPG, PNG, WEBP or HEIC photos are supported."})
            continue
        if (up.size or 0) > max_bytes:  # known before the file is read into memory
            rejected.append({"name": name, "reason": f"Larger than {max_bytes // (1024 * 1024)} MB."})
            continue
        data = await up.read()
        if len(data) > max_bytes:
            rejected.append({"name": name, "reason": f"Larger than {max_bytes // (1024 * 1024)} MB."})
            continue
        if ext in (".heic", ".heif") and not HEIC_SUPPORTED:
            rejected.append({"name": name, "reason": "iPhone HEIC photos aren't supported on this Pi. Export it as JPEG, or set the iPhone camera to 'Most Compatible'."})
            continue
        target_name, reason = await asyncio.to_thread(_store_upload, folder, name, ext, data)  # image work off the main loop
        if target_name:
            saved.append(target_name)
        else:
            rejected.append({"name": name, "reason": reason})
    if saved and "photos" in request.app.state.sources:
        cache, fetch = request.app.state.sources["photos"]
        await refresh_once(cache, fetch)
    return {"saved": saved, "rejected": rejected}


def _store_upload(folder: Path, name: str, ext: str, data: bytes) -> tuple[str | None, str | None]:
    """Check one uploaded photo and save it. Returns (saved file name, None) or (None, why not)."""
    try:
        with Image.open(io.BytesIO(data)) as im:
            im.verify()
    except Exception:  # noqa: BLE001
        return None, "That file isn't a readable photo."
    try:
        if ext in (".heic", ".heif"):
            target = folder / (Path(_safe_name(name)).stem + ".jpg")
            with Image.open(io.BytesIO(data)) as im:
                from PIL import ImageOps

                im = ImageOps.exif_transpose(im) or im
                exif = im.info.get("exif")
                im.convert("RGB").save(target, "JPEG", quality=92, **({"exif": exif} if exif else {}))  # keep date + place
        else:
            target = folder / _safe_name(name)
            target.write_bytes(data)
        return target.name, None
    except Exception as exc:  # noqa: BLE001
        return None, f"Could not save: {exc}"


@router.delete("/api/photos/{name}")
async def photos_delete(request: Request, name: str):
    require_pin(request)
    settings = _settings(request)
    folder = settings.photo_dir.resolve()
    path = (folder / Path(name).name).resolve()
    if path.parent != folder or not path.is_file():
        raise HTTPException(404, "photo not found")
    pid = photos_src.photo_id(path, settings.photo_dir)
    path.unlink()
    (settings.cache_dir / f"{pid}.jpg").unlink(missing_ok=True)
    if "photos" in request.app.state.sources:
        cache, fetch = request.app.state.sources["photos"]
        await refresh_once(cache, fetch)
    return {"ok": True}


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
        "photos": {k: c["photos"].get(k, DEFAULTS["photos"][k]) for k in ("seconds_per_photo", "order", "max_upload_mb", "fit", "art", "art_every", "artists", "art_sources", "captions", "memories")},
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
        from .sources.markets import MAX_SYMBOLS, SYMBOL_RE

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
        from .sources.scores import ALL_KEYS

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
        from .sources.radar import PROVIDERS

        if provider not in PROVIDERS:
            errors.append("radar.provider must be one of " + ", ".join(PROVIDERS))
        clean["radar"] = {"provider": provider, "zoom": int(num("radar", "zoom", 4, 12, int) or 6)}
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


TEXT_SIZES = ("normal", "large", "xlarge")  # the TV page turns these into a zoom (static/app.js, applyScreenFit)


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
    env_path = ROOT / ".env"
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
    from .main import reload_sources  # late import: main imports this module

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


CHRON_PORTS = (8420, 8421, 8422, 8423, 8424, 8425)  # ChronAlert moves to the next free port if 8420 is busy


def _chron_candidates(settings) -> list[str]:
    url = ((settings.cfg.get("chronalert") or {}).get("url") or "").strip()
    if url:
        return [url]
    return [f"http://127.0.0.1:{port}/" for port in CHRON_PORTS]


async def _chron_probe(settings) -> tuple[bool, str]:
    """(reachable, url): the first candidate address that answers, else the first one."""
    candidates = _chron_candidates(settings)
    async with httpx.AsyncClient(timeout=3, follow_redirects=True, verify=False) as client:  # LAN app, plain http
        for url in candidates:
            try:
                resp = await client.get(url)
                if resp.status_code < 500:
                    return True, url
            except Exception:
                continue
    return False, candidates[0]


def _chron_public_url(url: str, request: Request) -> str:
    """The TV browser can't use 127.0.0.1 if it isn't on this computer: swap in the host it used for us."""
    host = (request.headers.get("host") or "").split(":")[0]
    if host and host not in ("127.0.0.1", "localhost") and "127.0.0.1" in url:
        return url.replace("127.0.0.1", host)
    return url


@router.get("/api/chronalert/status")
async def chronalert_status(request: Request):
    """Is the ChronAlert app answering, and at what address? The dashboard only shows its map when it is."""
    settings = request.app.state.settings
    now = time.monotonic()
    key = "|".join(_chron_candidates(settings))
    if _chron_status["url"] == key and now - _chron_status["checked"] < 60:
        return {"reachable": _chron_status["reachable"], "url": _chron_public_url(_chron_status["found"], request), "cached": True}
    reachable, found = await _chron_probe(settings)
    _chron_status.update(checked=now, reachable=reachable, url=key, found=found)
    return {"reachable": reachable, "url": _chron_public_url(found, request), "cached": False}


@router.get("/api/chronalert/app")
async def chronalert_app(request: Request):
    """For the settings page: where the AppImage is, whether we start it, whether it answers."""
    require_pin(request)
    from . import chronalert

    settings = request.app.state.settings
    cfg_path = (settings.cfg.get("chronalert") or {}).get("app_path") or ""
    svc = chronalert.status()
    reachable, found = await _chron_probe(settings)
    _chron_status.update(checked=time.monotonic(), reachable=reachable, url="|".join(_chron_candidates(settings)), found=found)
    return {
        "app_path": cfg_path, "found_path": chronalert.find_appimage(), "autostart": svc["enabled"], "service_running": svc["running"],
        "reachable": reachable, "url": _chron_public_url(found, request),
    }


@router.post("/api/chronalert/autostart")
async def chronalert_autostart(request: Request):
    """Turn 'the computer starts ChronAlert and keeps it running' on or off."""
    require_pin(request)
    from . import chronalert
    from .main import reload_sources

    settings = request.app.state.settings
    body = await request.json()
    if not body.get("on"):
        return {"ok": True, "message": chronalert.remove(), "autostart": False}
    app_path = str(body.get("app_path") or (settings.cfg.get("chronalert") or {}).get("app_path") or chronalert.find_appimage() or "").strip()
    if not app_path:
        raise HTTPException(422, "ChronAlert's AppImage was not found. Download it from chronalert.com/download into ~/Applications, then try again.")
    try:
        message = chronalert.install(app_path)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(422, str(exc))
    if app_path != (settings.cfg.get("chronalert") or {}).get("app_path"):
        write_config(settings.config_path, {"chronalert": {**(settings.cfg.get("chronalert") or {}), "app_path": app_path}})
        await reload_sources(request.app)
    _chron_status["checked"] = 0.0  # re-probe next time
    return {"ok": True, "message": message, "autostart": True, "app_path": app_path}


# ---------------------------------------------------------------------------------------------
# God's Eye View globe (app/globe.py)
# ---------------------------------------------------------------------------------------------
_globe_status: dict[str, Any] = {"checked": 0.0, "reachable": False, "port": 0}


def _globe_port(settings) -> int:
    return int((settings.cfg.get("globe") or {}).get("port") or DEFAULTS["globe"]["port"])


async def _globe_probe(port: int) -> bool:
    try:
        async with httpx.AsyncClient(timeout=2) as client:
            resp = await client.get(f"http://127.0.0.1:{port}/")
            return resp.status_code < 500
    except Exception:
        return False


@router.get("/api/globe/status")
async def globe_status(request: Request):
    """Is God's Eye View answering on this computer? The TV only opens the globe when it is."""
    settings = request.app.state.settings
    port = _globe_port(settings)
    now = time.monotonic()
    if _globe_status["port"] == port and now - _globe_status["checked"] < 30:
        reachable = _globe_status["reachable"]
    else:
        reachable = await _globe_probe(port)
        _globe_status.update(checked=now, reachable=reachable, port=port)
    return {"reachable": reachable, "port": port, "enabled": bool((settings.cfg.get("globe") or {}).get("enabled"))}


# ---------------------------------------------------------------------------------------------
# remote access: Cloudflare Tunnel (app/tunnel.py)
# ---------------------------------------------------------------------------------------------
def _need_remote_pin(settings: Settings) -> None:
    """From outside, everything sits behind the PIN, so there must be one that can't be guessed quickly."""
    if len(settings.pin) < auth.MIN_PIN_REMOTE:
        raise HTTPException(422, f"Set a PIN of at least {auth.MIN_PIN_REMOTE} characters first (Settings → Keys & links). From outside your home, the PIN is the only lock.")


@router.get("/api/tunnel")
async def tunnel_get(request: Request):
    """For the settings page: is cloudflared here, is the tunnel running and connected, what is the address."""
    require_pin(request)
    settings = _settings(request)
    info = {"installed": False, "binary": "", "version": ""} if settings.mock else await asyncio.to_thread(globe.script_status, tunnel.SCRIPT, {"installed": tunnel.installed(), "binary": tunnel.binary(), "version": ""})
    svc = await asyncio.to_thread(tunnel.status)
    return {
        **info, "autostart": svc["enabled"], "service_running": svc["running"], "connected": await tunnel.connected(),
        "token_set": bool(settings.tunnel_token), "hostname": (settings.cfg.get("remote") or {}).get("hostname") or "",
        "port": settings.cfg["server"]["port"], "pin_set": bool(settings.pin), "pin_ok": len(settings.pin) >= auth.MIN_PIN_REMOTE, "install": request.app.state.tunnel_install.summary(),
    }


@router.post("/api/tunnel/install")
async def tunnel_install(request: Request):
    """Save the token/hostname if given, fetch cloudflared in the background, then start the tunnel."""
    require_pin(request)
    settings = _settings(request)
    body = await request.json()
    token = str(body.get("token") or "").strip()
    if token and (secret_problem("CLOUDFLARE_TUNNEL_TOKEN", token) or len(token) < 20):
        raise HTTPException(422, "That doesn't look like a tunnel token (it is one long line, usually starting with eyJ).")
    _need_remote_pin(settings)
    try:
        hostname = tunnel.valid_hostname(body.get("hostname", ""))
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    from .main import reload_sources

    changed = False
    if token:
        save_secret("CLOUDFLARE_TUNNEL_TOKEN", token)
        changed = True
    if hostname and hostname != ((settings.cfg.get("remote") or {}).get("hostname") or ""):
        await asyncio.to_thread(write_config, settings.config_path, {"remote": {"hostname": hostname}})
        changed = True
    if changed:
        await reload_sources(request.app)
    installer = request.app.state.tunnel_install
    try:
        installer.begin()
    except RuntimeError as exc:
        raise HTTPException(409, str(exc))
    return {"ok": True, "message": "Setting up the tunnel. The log below shows progress.", "install": installer.summary()}


@router.post("/api/tunnel/autostart")
async def tunnel_autostart(request: Request):
    require_pin(request)
    settings = _settings(request)
    body = await request.json()
    if not body.get("on"):
        return {"ok": True, "message": tunnel.remove(), "autostart": False}
    _need_remote_pin(settings)
    try:
        message = await asyncio.to_thread(tunnel.start, settings.tunnel_token)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(422, str(exc))
    return {"ok": True, "message": message, "autostart": True}


@router.get("/api/globe/app")
async def globe_app(request: Request):
    """For the settings page: installed? which Node? started by us? answering? plus install progress."""
    require_pin(request)
    from . import globe

    settings = request.app.state.settings
    port = _globe_port(settings)
    info = {"dir": str(globe.install_dir()), "installed": False, "node": "", "node_version": ""} if settings.mock else await asyncio.to_thread(globe.script_status)
    svc = await asyncio.to_thread(globe.status)
    reachable = await _globe_probe(port)
    _globe_status.update(checked=time.monotonic(), reachable=reachable, port=port)
    return {
        **info, "autostart": svc["enabled"], "service_running": svc["running"], "reachable": reachable, "port": port,
        "enabled": bool((settings.cfg.get("globe") or {}).get("enabled")), "install": request.app.state.globe_install.summary(),
    }


@router.post("/api/globe/install")
async def globe_install(request: Request):
    """Download/update God's Eye View and its packages in the background (deploy/globe.sh install)."""
    require_pin(request)
    installer = request.app.state.globe_install
    try:
        installer.begin()
    except RuntimeError as exc:
        raise HTTPException(409, str(exc))
    return {"ok": True, "message": "Installing God's Eye View. This takes a few minutes the first time; the log below shows progress.", "install": installer.summary()}


@router.post("/api/globe/autostart")
async def globe_autostart(request: Request):
    """Turn 'the computer starts the globe and keeps it running' on or off."""
    require_pin(request)
    from . import globe

    settings = request.app.state.settings
    body = await request.json()
    if not body.get("on"):
        return {"ok": True, "message": globe.remove(), "autostart": False}
    try:
        message = await asyncio.to_thread(globe.start, None, _globe_port(settings))
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(422, str(exc))
    _globe_status["checked"] = 0.0
    return {"ok": True, "message": message, "autostart": True}


CLOCK_STYLES = ("classic", "neon", "led", "hud", "rings")
PAGE_KEYS = ("home", "weather", "photos", "family", "sports", "news", "markets")
from .sources.newsvideo import CHANNELS as _NEWS_CHANNELS  # noqa: E402
NEWS_VIDEO = {"off": "", **{k: v[1] for k, v in _NEWS_CHANNELS.items()}}  # YouTube channel ids of the free 24/7 news streams


STOCK_TYPES_FIRST = ("Common Stock", "ETP", "ETF")
MOCK_STOCKS = [("AAPL", "Apple Inc", "Common Stock"), ("MSFT", "Microsoft Corp", "Common Stock"), ("NVDA", "NVIDIA Corp", "Common Stock"),
               ("AMZN", "Amazon.com Inc", "Common Stock"), ("SPY", "SPDR S&P 500 ETF Trust", "ETP"), ("VTI", "Vanguard Total Stock Market ETF", "ETP")]


def short_company_name(name: str) -> str:
    """'Apple Inc' -> 'Apple', 'SPDR S&P 500 ETF Trust' -> 'SPDR S&P 500'. For the small tile label."""
    name = re.sub(r"\s*[,.]?\s*\b(Inc|Incorporated|Corp|Corporation|Co|Company|Ltd|Limited|plc|PLC|Holdings?|Group|ETF Trust|ETF|Trust|Fund|Class [A-C]|Common Stock|NV|SA|AG|SE)\b\.?", "", name, flags=re.I)
    return re.sub(r"\s+", " ", name).strip(" ,.-") or name


@router.get("/api/stocks/search")
async def stocks_search(request: Request, q: str = ""):
    """Finnhub symbol lookup, so the settings page can add a stock by company name."""
    require_pin(request)
    settings = _settings(request)
    q = q.strip()
    if len(q) < 1:
        return {"results": []}
    if settings.mock:
        rows = [(s, n, t) for s, n, t in MOCK_STOCKS if q.lower() in s.lower() or q.lower() in n.lower()]
        return {"results": [{"symbol": s, "name": short_company_name(n), "full_name": n, "type": t} for s, n, t in rows]}
    if not settings.finnhub_key:
        raise HTTPException(422, "Add your Finnhub key under Keys & links first (free at finnhub.io), then search.")
    client: httpx.AsyncClient = request.app.state.client
    resp = await client.get("https://finnhub.io/api/v1/search", params={"q": q, "token": settings.finnhub_key}, timeout=15)
    if resp.status_code in (401, 403):
        raise HTTPException(422, "Finnhub rejected the API key (check it under Keys & links)")
    resp.raise_for_status()
    rows = []
    for r in (resp.json().get("result") or []):
        sym = str(r.get("displaySymbol") or r.get("symbol") or "")
        if not sym or "." in sym and not re.fullmatch(r"[A-Z]+\.[A-B]", sym) or ":" in sym:
            continue  # skip foreign listings like 'AAPL.MX' and 'BINANCE:BTCUSDT'
        rows.append({"symbol": sym, "name": short_company_name(str(r.get("description") or sym).title()), "full_name": str(r.get("description") or "").title(), "type": str(r.get("type") or "")})
    rows.sort(key=lambda r: (r["type"] not in STOCK_TYPES_FIRST, len(r["symbol"])))
    return {"results": rows[:12]}


@router.get("/api/news/catalog")
async def news_catalog(request: Request):
    from .sources.news import FEED_CATALOG

    return {"groups": FEED_CATALOG}


@router.get("/api/markets/presets")
async def markets_presets(request: Request):
    from .sources.markets import MAX_SYMBOLS, PRESETS

    return {"groups": PRESETS, "max": MAX_SYMBOLS}


@router.get("/api/markets/search")
async def markets_search(request: Request, q: str = ""):
    """Company, commodity or coin name (or symbol) -> Yahoo symbols to add."""
    require_pin(request)
    from .sources import markets

    q = q.strip()
    if len(q) < 1:
        raise HTTPException(422, "type a name or symbol")
    if _settings(request).mock:
        rows = markets.parse_search(json.loads((ROOT / "fixtures" / "markets" / "search.json").read_text()))
        exact = q.upper()
        if markets.SYMBOL_RE.match(exact) and all(r["symbol"] != exact for r in rows):
            rows.insert(0, {"symbol": exact, "name": exact, "type": "Stock", "exchange": ""})
        return {"results": rows}
    try:
        return {"results": await markets.search(request.app.state.client, q)}
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502, f"Yahoo search didn't answer ({exc.__class__.__name__}); try again, or type the exact symbol")


@router.post("/api/markets/update")
async def markets_update(request: Request):
    """Take a new snapshot now (the phone's "Update now")."""
    require_pin(request)
    sources = request.app.state.sources
    if "markets" not in sources:
        raise HTTPException(409, "Turn on the Markets page (Settings → Pages) and add at least one symbol first")
    cache, fetch = sources["markets"]
    await refresh_once(cache, partial(fetch, force=True))
    return cache.envelope()


@router.get("/api/news/live")
async def news_live(request: Request):
    """The live news videos the News page can play: the chosen channel first, then live backups."""
    from .sources import newsvideo

    settings = _settings(request)
    preferred = str((settings.cfg.get("news") or {}).get("video", "abc"))
    if preferred == "off" or preferred not in newsvideo.CHANNELS:
        return {"preferred": preferred, "preferred_name": "", "streams": []}
    name = newsvideo.CHANNELS[preferred][0]
    if settings.mock:
        return {"preferred": preferred, "preferred_name": name, "streams": newsvideo.mock_streams(preferred)}
    return {"preferred": preferred, "preferred_name": name, "streams": await newsvideo.streams(request.app.state.client, preferred)}


@router.get("/api/news/find")
async def news_find(request: Request, url: str = ""):
    """Any website address -> its news feed (title, address, first headline)."""
    require_pin(request)
    from .sources.news import find_feed

    url = url.strip()
    if len(url) < 4:
        raise HTTPException(422, "paste a website or feed address")
    try:
        return await find_feed(request.app.state.client, url, home_network=_settings(request).mock)
    except LookupError as exc:
        raise HTTPException(404, str(exc))


@router.get("/api/scores/leagues")
async def scores_leagues(request: Request):
    from .sources import scores

    return {"leagues": scores.league_list(_settings(request)), "all": [{"key": k, "label": scores.label_for(k)} for k in scores.ALL_KEYS]}


@router.get("/api/scores")
async def scores_get(request: Request, league: str = "football/nfl"):
    """Every game today in one league, your teams first. Cached for 30 s while games are live."""
    from .sources import scores

    settings = _settings(request)
    if league != "all" and league not in scores.ALL_KEYS:
        raise HTTPException(404, "unknown league")
    if settings.mock:
        import json as _json

        def mock_one(key: str) -> dict[str, Any]:
            if key in scores.NSAA_SPORTS:
                fx_name = "nsaa_vb.html" if key == "nsaa/vb" else "nsaa_fb.html"
                d = scores.parse_nsaa((settings.fixtures_dir / fx_name).read_text(encoding="utf-8"), scores.high_schools(settings) or ["Norris"])
            else:
                fx = _json.loads((settings.fixtures_dir / "scoreboard.json").read_text(encoding="utf-8"))["leagues"]
                d = scores.parse_scoreboard(fx.get(key) or {"events": []}, scores.mine_for(settings, key) | {"158", "NEB"})
            d.update(league=key, label=scores.label_for(key))
            return d
        if league != "all":
            return mock_one(league)
        keys = scores.enabled_leagues(settings)
        games, sections = [], []
        for k in keys:
            d = mock_one(k)
            sections.append({"key": k, "label": d["label"], "count": len(d["games"]), "live": d.get("live", 0)})
            games.extend({**g, "league": k, "league_label": d["label"]} for g in d["games"])
        games.sort(key=lambda g: (not g["mine"], {"in": 0, "pre": 1, "post": 2}.get(g["state"], 3), g["date"] or ""))
        return {"league": "all", "label": "All", "games": games, "sections": sections, "errors": [], "live": sum(1 for g in games if g["state"] == "in"), "week": None}
    try:
        if league == "all":
            return await scores.fetch_all(request.app.state.client, settings)
        return await scores.fetch_any(request.app.state.client, settings, league)
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"the scores site did not answer: {exc}")


@router.get("/api/sports/search")
async def sports_search(request: Request, q: str = ""):
    from .sources.sports import HEADERS

    q = q.strip().lower()
    if len(q) < 2:
        return {"teams": []}
    leagues = ["football/nfl", "football/college-football", "basketball/nba", "basketball/wnba", "basketball/mens-college-basketball", "baseball/mlb", "hockey/nhl", "soccer/usa.1"]
    client: httpx.AsyncClient = request.app.state.client

    async def one(league: str):
        try:
            resp = await client.get(f"https://site.web.api.espn.com/apis/site/v2/sports/{league}/teams?limit=1000", headers=HEADERS, timeout=15)
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            log.warning("team search %s failed: %s", league, exc)
            return []
        hits = []
        for sport in data.get("sports", []):
            for lg in sport.get("leagues", []):
                for entry in lg.get("teams", []):
                    team = entry.get("team", {})
                    hay = f"{team.get('displayName', '')} {team.get('location', '')} {team.get('nickname', '')} {team.get('abbreviation', '')}".lower()
                    if q in hay:
                        sport_name, league_name = league.split("/", 1)
                        hits.append({"sport": sport_name, "league": league_name, "team": str(team.get("id")), "abbr": team.get("abbreviation"), "name": team.get("displayName"), "logo": (team.get("logos") or [{}])[0].get("href")})
        return hits

    results = await asyncio.gather(*(one(lg) for lg in leagues))
    teams = [t for group in results for t in group][:30]
    return {"teams": teams}


# ---------------------------------------------------------------------------------------------
# system
# ---------------------------------------------------------------------------------------------
def _run(cmd: list[str], timeout: int = 240) -> tuple[int, str]:
    try:
        proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=timeout)
        return proc.returncode, (proc.stdout + proc.stderr).strip()
    except FileNotFoundError:
        return 127, f"{cmd[0]} not found"
    except subprocess.TimeoutExpired:
        return 124, "timed out"


def _git_version() -> str:
    code, out = _run(["git", "rev-parse", "--short", "HEAD"], timeout=10)
    return out if code == 0 else "unknown"


def _lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return ""


def _machine() -> dict[str, str]:
    """A human name for this computer and which kind of system it is."""
    model = ""
    for path in ("/proc/device-tree/model", "/sys/devices/virtual/dmi/id/product_name"):
        try:
            model = Path(path).read_text(errors="replace").strip("\x00\n ")
            if model:
                break
        except OSError:
            continue
    if "raspberry pi" in model.lower():
        platform = "Raspberry Pi OS"
    elif Path("/etc/arch-release").exists():
        platform = "Omarchy / Arch Linux" if (Path.home() / ".config" / "hypr").exists() else "Arch Linux"
    elif Path("/etc/debian_version").exists():
        platform = "Debian / Ubuntu"
    else:
        platform = "Linux"
    if model.startswith("MacPro6"):
        model = "Mac Pro (2013)"
    return {"machine": model or "Linux PC", "platform": platform}


def _cpu_temp() -> float | None:
    try:
        return round(int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000, 1)
    except (OSError, ValueError):
        return None


@router.get("/api/system")
async def system_get(request: Request):
    settings = _settings(request)
    usage = shutil.disk_usage(ROOT)
    return {
        "version": await asyncio.to_thread(_git_version),
        "hostname": socket.gethostname(),
        "ip": _lan_ip(),
        "port": settings.cfg["server"]["port"],
        "uptime_seconds": round(time.time() - request.app.state.started),
        "disk_free_gb": round(usage.free / 1e9, 1),
        "cpu_temp_c": _cpu_temp(),
        "mock": settings.mock,
        "config_path": str(settings.config_path),
        "config_version": settings.version,
        "secrets_set": {k: bool(os.environ.get(k)) for k in SECRET_KEYS},
        "setup_needed": settings.setup_needed(),
        "heic_supported": HEIC_SUPPORTED,
        "python": sys.version.split()[0],
        **_machine(),
    }


def _exit_soon() -> None:
    time.sleep(0.5)
    os._exit(0)  # systemd (Restart=always) starts us again


@router.post("/api/system/restart")
async def system_restart(request: Request, background: BackgroundTasks):
    require_pin(request)
    background.add_task(_exit_soon)
    return {"ok": True, "message": "Restarting the dashboard service. The screen comes back in about 10 seconds."}


def _git_head() -> str:
    """The full id of the code on disk ("" when this is not a git checkout)."""
    code, out = _run(["git", "rev-parse", "HEAD"], timeout=10)
    return out.strip() if code == 0 else ""


def update_plan(before: str, after: str, running: str, pull_ok: bool, packages_ok: bool, changed: list[str]) -> dict[str, Any]:
    """What to tell the person after pressing Update, and whether to restart. (Pure, so it can be checked.)"""
    if not pull_ok:
        return {"ok": False, "restarting": False, "message": "The update could not be downloaded; nothing was changed. The lines below say why."}
    if not packages_ok:
        return {"ok": False, "restarting": False, "message": "The new code was downloaded, but a package it needs could not be installed. The dashboard is still running the version it had. Check the internet connection and press Update again."}
    restart = bool(after) and after != running  # also true when the code was fetched by hand earlier and never started
    if not restart:
        return {"ok": True, "restarting": False, "message": "Already up to date."}
    if before == after:
        message = "The newest code was already downloaded but not yet in use. Restarting now to use it."
    else:
        message = f"Updated from {before[:7] or 'an unknown version'} to {after[:7]}. Restarting now."
    if any(name.endswith(("deploy/dashboard.service", "deploy/install.sh")) for name in changed):
        message += " This update also changes how the dashboard is installed: when you are next at the computer, run  bash deploy/install.sh  once in a terminal."
    return {"ok": True, "restarting": True, "message": message}


@router.post("/api/system/update")
async def system_update(request: Request, background: BackgroundTasks):
    require_pin(request)
    running = getattr(request.app.state, "code_version", "")
    before = await asyncio.to_thread(_git_head)
    code, pull = await asyncio.to_thread(_run, ["git", "pull", "--ff-only"])
    log_lines = [f"$ git pull --ff-only\n{pull}"]
    after = await asyncio.to_thread(_git_head)
    packages_ok, changed = True, []
    if code == 0:
        code2, out = await asyncio.to_thread(_run, ["bash", str(ROOT / "deploy" / "packages.sh")], 900)
        log_lines.append(f"$ bash deploy/packages.sh\n{out or 'ok'}")
        packages_ok = code2 == 0
        if before and after and before != after:
            _, names = await asyncio.to_thread(_run, ["git", "diff", "--name-only", before, after], 20)
            changed = names.split()
    plan = update_plan(before, after, running, code == 0, packages_ok, changed)
    if plan["restarting"]:
        background.add_task(_exit_soon)
    return {**plan, "log": "\n".join(log_lines)}  # always answered in full, so the page can show the lines that say why


@router.post("/api/system/reboot")
async def system_reboot(request: Request):
    require_pin(request)
    code, out = await asyncio.to_thread(_run, ["sudo", "-n", "/sbin/reboot"], 20)
    if code != 0:
        raise HTTPException(500, f"Reboot not permitted on this machine: {out}")
    return {"ok": True, "message": "Rebooting the Pi."}


# ---------------------------------------------------------------------------------------------
# screen on/off
# ---------------------------------------------------------------------------------------------
@router.get("/api/display")
async def display_get(request: Request):
    from .screen import desired_mode, schedule_enabled

    settings = _settings(request)
    state = request.app.state.display
    return {
        **state.summary(), "schedule_enabled": schedule_enabled(settings), "desired_now": desired_mode(settings),
        "dashboard_window": "running" if await dashboard_window_running() else "closed", "display": settings.cfg["display"],
    }


@router.post("/api/display/{action}")
async def display_set(request: Request, action: str):
    require_pin(request)
    if action in ("on", "off"):
        ok, result = await run_screen(request.app.state.display, action)
        if not ok:
            raise HTTPException(500, f"Could not turn the screen {action}: {result}")
        return {"ok": True, "message": f"Screen {action}.", "result": result}
    if action == "desktop":
        ok, result = await close_dashboard()
        if not ok:
            raise HTTPException(500, f"Could not close the dashboard window: {result}")
        request.app.state.health.window_wanted(False)  # the family chose the desktop: don't reopen it
        return {"ok": True, "message": "The Pi is now showing its desktop. Open the dashboard again from the desktop icon or this page.", "result": result}
    if action == "dashboard":
        ok, result = await launch_dashboard(int(_settings(request).cfg["server"]["port"]))
        if not ok:
            raise HTTPException(500, f"Could not open the dashboard window: {result}")
        request.app.state.health.window_wanted(True)
        return {"ok": True, "message": "Opening the dashboard on the Pi's screen.", "result": result}
    raise HTTPException(404)


# ---------------------------------------------------------------------------------------------
# spotify
# ---------------------------------------------------------------------------------------------
async def _spotify_finish(request: Request, code: str, state: str) -> dict[str, Any]:
    settings = _settings(request)
    pending: dict = request.app.state.spotify_pending
    verifier = pending.pop(state, None)
    if not verifier:
        raise HTTPException(400, "That sign-in link has expired. Press Connect Spotify again and use the new link.")
    await spotify_src.exchange_code(request.app.state.client, settings, code, verifier)
    # Turn the panel on and reload so the now-playing poller starts.
    await asyncio.to_thread(write_config, settings.config_path, {"now_playing": {"provider": "spotify"}})
    from .main import reload_sources

    await reload_sources(request.app)
    return {"ok": True, "connected": True}


@router.get("/api/spotify/status")
async def spotify_status(request: Request):
    settings = _settings(request)
    tok = spotify_src.token_store(settings).read()
    source = request.app.state.sources.get("nowplaying")
    return {
        "configured": bool(settings.spotify_client_id),
        "connected": settings.mock or bool(tok.get("refresh_token")),
        "can_control": settings.mock or spotify_src.can_control(settings),
        "device_name": _device_name(settings),
        "provider": (settings.cfg.get("now_playing") or {}).get("provider", "off"),
        "redirect_uri": spotify_src.redirect_uri(settings),
        "now": source[0].envelope() if source else None,
    }


@router.get("/api/spotify/login")
async def spotify_login(request: Request):
    require_pin(request)
    settings = _settings(request)
    if not settings.spotify_client_id:
        raise HTTPException(422, "Add your Spotify Client ID first (Settings → Keys & links).")
    verifier, challenge = spotify_src.make_pkce()
    state = secrets.token_urlsafe(16)
    pending: dict = request.app.state.spotify_pending
    pending.clear()
    pending[state] = verifier
    return {"url": spotify_src.auth_url(settings, challenge, state), "redirect_uri": spotify_src.redirect_uri(settings)}


@router.get("/api/spotify/callback")
async def spotify_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    def failed(why: Any, status: int) -> HTMLResponse:  # the text comes from the link or from Spotify, so it is shown as text, never as markup
        return HTMLResponse(f"<h2>Spotify sign-in failed</h2><p>{html.escape(scrub(str(why))[:300])}</p>", status_code=status, headers={"Content-Security-Policy": "default-src 'none'"})

    if error or not code:
        return failed(error or "no code returned", 400)
    try:
        await _spotify_finish(request, code, state)
    except HTTPException as exc:
        return failed(exc.detail, exc.status_code)
    except Exception as exc:  # noqa: BLE001
        return failed(exc, 500)
    return HTMLResponse("<h2>Spotify connected</h2><p>You can close this page. The dashboard shows what's playing within a few seconds.</p><p><a href='/manage#music'>Back to settings</a></p>")


@router.post("/api/spotify/paste")
async def spotify_paste(request: Request):
    require_pin(request)
    body = await request.json()
    try:
        code, state = spotify_src.parse_pasted_url(str(body.get("url", "")))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    try:
        return await _spotify_finish(request, code, state)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, str(exc)) from exc


def _device_name(settings: Settings) -> str:
    return str((settings.cfg.get("now_playing") or {}).get("device_name") or "Dashboard")


PAIR_HINT = 'Pair the player once: open Spotify on your phone (same Wi-Fi), tap the speaker/devices icon and choose "{name}". After that the TV can play on its own.'


async def _target_device(request: Request, settings: Settings) -> dict[str, Any]:
    """The player on this computer as Spotify sees it, or a clear error about pairing."""
    if settings.mock:
        return {"id": "mock-device", "name": _device_name(settings), "active": True, "volume": 60}
    devs = await spotify_src.devices(request.app.state.client, settings)
    dev = spotify_src.find_device(devs, _device_name(settings))
    if not dev:
        from . import player

        st = player.status()
        if not st["enabled"]:
            raise HTTPException(409, 'The Spotify player is not running on this computer. Press "Keep the Spotify player running" on the Music tab first.')
        raise HTTPException(409, PAIR_HINT.format(name=_device_name(settings)))
    return dev


MOCK_LIBRARY = {
    "playlists": [{"uri": "spotify:playlist:1", "name": "Morning Coffee", "art": "/static/mock/art.png", "by": "you", "tracks": 42},
                  {"uri": "spotify:playlist:2", "name": "Husker Game Day", "art": "/static/mock/art.png", "by": "you", "tracks": 18},
                  {"uri": "spotify:playlist:3", "name": "Dinner Jazz", "art": "/static/mock/art.png", "by": "Spotify", "tracks": 60}],
    "albums": [{"uri": "spotify:album:1", "name": "Harvest Moon", "art": "/static/mock/art.png", "by": "Neil Young"},
               {"uri": "spotify:album:2", "name": "Rumours", "art": "/static/mock/art.png", "by": "Fleetwood Mac"}],
}


@router.get("/api/music/library")
async def music_library(request: Request):
    """Playlists and albums for the TV's Music panel, plus whether the player is paired."""
    settings = _settings(request)
    base: dict[str, Any] = {"device_name": _device_name(settings), "can_control": settings.mock or spotify_src.can_control(settings), "connected": settings.mock or bool(spotify_src.token_store(settings).read().get("refresh_token"))}
    if settings.mock:
        return {**base, **MOCK_LIBRARY, "device": {"id": "mock-device", "name": _device_name(settings), "active": True, "volume": 60}, "paired": True}
    if not base["connected"]:
        raise HTTPException(409, "Spotify is not connected yet (Music tab on the settings page)")
    if not base["can_control"]:
        raise HTTPException(409, "Spotify needs one more permission to play from the TV: press Reconnect on the Music tab")
    client = request.app.state.client
    try:
        pls, albs, devs = await asyncio.gather(spotify_src.playlists(client, settings), spotify_src.albums(client, settings), spotify_src.devices(client, settings))
    except spotify_src.SpotifyError as exc:
        raise HTTPException(502, str(exc))
    dev = spotify_src.find_device(devs, _device_name(settings))
    return {**base, "playlists": pls, "albums": albs, "device": dev, "paired": dev is not None, "other_devices": [d["name"] for d in devs if d is not dev]}


@router.post("/api/music/{action}")
async def music_action(request: Request, action: str):
    """play {uri} | play {liked: true} | pause | next | previous | volume {pct} | shuffle {on}."""
    require_pin(request)
    settings = _settings(request)
    body = await request.json() if int(request.headers.get("content-length") or 0) > 0 else {}
    if action not in ("play", "pause", "next", "previous", "volume", "shuffle"):
        raise HTTPException(404, "unknown music action")
    if settings.mock:
        return {"ok": True, "message": f"mock: {action} {body}"}
    client = request.app.state.client
    try:
        if action == "play":
            dev = await _target_device(request, settings)
            if body.get("liked"):
                uris = await spotify_src.liked_songs_uris(client, settings)
                if not uris:
                    raise HTTPException(404, "no liked songs yet")
                await spotify_src.play(client, settings, dev["id"], uris=uris)
            elif body.get("uri"):
                await spotify_src.play(client, settings, dev["id"], context_uri=str(body["uri"]))
            else:  # resume
                await spotify_src.play(client, settings, dev["id"])
        elif action == "pause":
            await spotify_src.pause(client, settings)
        elif action in ("next", "previous"):
            await spotify_src.skip(client, settings, action)
        elif action == "volume":
            await spotify_src.set_volume(client, settings, int(body.get("pct", 50)))
        elif action == "shuffle":
            await spotify_src.shuffle(client, settings, bool(body.get("on")))
    except spotify_src.SpotifyError as exc:
        raise HTTPException(502, str(exc))
    source = request.app.state.sources.get("nowplaying")
    if source:
        asyncio.create_task(refresh_once(source[0], source[1]))  # update the card right away
    return {"ok": True}


# ---- the player program on this computer (spotifyd) and where its sound goes --------------------
@router.get("/api/player")
async def player_get(request: Request):
    require_pin(request)
    from . import player

    settings = _settings(request)
    return {**player.status(), "device_name": _device_name(settings), "can_control": settings.mock or spotify_src.can_control(settings)}


@router.post("/api/player/autostart")
async def player_autostart(request: Request):
    require_pin(request)
    from . import player

    settings = _settings(request)
    body = await request.json()
    if not body.get("on"):
        return {"ok": True, "message": player.remove(), "enabled": False}
    try:
        return {"ok": True, "message": player.install(_device_name(settings)), "enabled": True}
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(422, str(exc))


MOCK_OUTPUTS = [{"card": "mock", "profile": "output:hdmi-stereo", "port": "", "available": True, "label": "TV / monitor over HDMI", "active": False},
                {"card": "mock", "profile": "output:analog-stereo", "port": "analog-output-headphones", "available": True, "label": "Headphone jack", "active": False},
                {"card": "mock", "profile": "output:analog-stereo", "port": "analog-output-lineout", "available": True, "label": "Line out", "active": False},
                {"card": "mock", "profile": "output:analog-stereo", "port": "analog-output-speaker", "available": True, "label": "Internal speaker", "active": True}]


@router.get("/api/audio/outputs")
async def audio_outputs(request: Request):
    require_pin(request)
    from . import audio

    if _settings(request).mock:
        return {"outputs": MOCK_OUTPUTS, "error": ""}
    return await asyncio.to_thread(audio.list_outputs)


@router.post("/api/audio/select")
async def audio_select(request: Request):
    require_pin(request)
    from . import audio

    settings = _settings(request)
    body = await request.json()
    card, profile, port = str(body.get("card", "")), str(body.get("profile", "")), str(body.get("port") or "")
    label = str(body.get("label") or port or profile)
    if settings.mock:
        for o in MOCK_OUTPUTS:
            o["active"] = o["profile"] == profile and o["port"] == port
        return {"ok": True, "message": f"mock: sound now goes to {label}"}
    if not card or not profile.startswith("output:"):
        raise HTTPException(422, "pick an output from the list")
    try:
        await asyncio.to_thread(audio.select_output, card, profile, port)
    except RuntimeError as exc:
        raise HTTPException(422, str(exc))
    await asyncio.to_thread(write_config, settings.config_path, {"audio": {"card": card, "profile": profile, "port": port}})  # re-applied at start-up
    from .main import reload_sources

    await reload_sources(request.app)
    return {"ok": True, "message": f"Sound now goes to: {label}. Press Test sound to check."}


@router.post("/api/audio/test")
async def audio_test(request: Request):
    require_pin(request)
    from . import audio

    settings = _settings(request)
    if settings.mock:
        return {"ok": True, "message": "mock: tone played"}
    try:
        return {"ok": True, "message": await asyncio.to_thread(audio.test_tone, settings.cache_dir)}
    except RuntimeError as exc:
        raise HTTPException(422, str(exc))


@router.post("/api/spotify/disconnect")
async def spotify_disconnect(request: Request):
    require_pin(request)
    settings = _settings(request)
    spotify_src.token_store(settings).path.unlink(missing_ok=True)
    await asyncio.to_thread(write_config, settings.config_path, {"now_playing": {"provider": "off"}})
    from .main import reload_sources

    await reload_sources(request.app)
    return {"ok": True}
