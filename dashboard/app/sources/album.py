"""Photos from an iCloud Shared Album, so nobody has to upload them by hand.

In the Photos app a shared album can be given a "Public Website" link (icloud.com/sharedalbum/#...).
Apple's web page for that link asks two small services for the album's contents; this module asks the
same two:

    POST https://pNN-sharedstreams.icloud.com/<token>/sharedstreams/webstream      the list of photos
    POST https://pNN-sharedstreams.icloud.com/<token>/sharedstreams/webasseturls   where each file is

The photos are saved into a folder inside the dashboard's photo folder, so the normal slideshow shows
them. That folder mirrors the album: a photo removed from the album is removed here too. Photos uploaded
from the phone live outside that folder and are never touched.

Apple does not document these services; if they change, the last photos fetched stay on the TV and the
settings page says the album could not be read.
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from PIL import Image

from ..cache import describe
from ..config import Settings

log = logging.getLogger("dashboard")
router = APIRouter()

FOLDER = "Shared album"            # inside the photo folder
STATE = "album.json"               # inside data/: what was fetched last time
TOKEN = re.compile(r"^[A-Za-z0-9]{12,40}$")
GUID = re.compile(r"^[A-Za-z0-9-]{8,64}$")
STREAM_HOST = re.compile(r"^p\d{1,3}-sharedstreams\.icloud\.com$")
ASSET_HOST = re.compile(r"^[A-Za-z0-9.-]{1,120}\.(icloud-content\.com|icloud\.com|apple\.com)$")
BASE62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
MAX_PHOTOS = 1000                  # of one album
MAX_BYTES = 40 * 1024 * 1024       # of one photo
MAX_EDGE = 2600                    # the largest size worth fetching for a TV
REFRESH_MINUTES = 30
PER_SYNC = 60                      # new photos fetched in one go (the rest follow on the next rounds)
EXIF_IFD, TAG_DATETIME_ORIGINAL = 0x8769, 0x9003


class AlbumError(RuntimeError):
    pass


def parse_link(text: str) -> str:
    """The album's token from what was pasted: the whole link, or just the part after the #. "" for nothing; raises ValueError."""
    text = (text or "").strip()
    if not text:
        return ""
    if re.search(r"photos\.app\.goo\.gl|photos\.google\.com|goo\.gl/photos", text, re.I):
        raise ValueError("That is a Google Photos link. Google closed the door apps like this one used to follow an album (in 2025), so only an iCloud Shared Album link works here.")
    if "#" in text:
        text = text.rsplit("#", 1)[1]
    text = text.strip().strip("/").split(";")[0].split("?")[0]
    if not TOKEN.match(text):
        raise ValueError("That does not look like an iCloud shared album link. It should look like https://www.icloud.com/sharedalbum/#B0a5qXGF1Gabcde")
    return text


def link_for(token: str) -> str:
    return f"https://www.icloud.com/sharedalbum/#{token}" if token else ""


def token_of(settings: Settings) -> str:
    try:
        return parse_link(str((settings.cfg.get("photos") or {}).get("album_link") or ""))
    except ValueError:
        return ""


def stream_host(token: str) -> str:
    """Which of Apple's servers holds this album (worked out from the token, as Apple's own page does)."""
    def value(chars: str) -> int:
        n = 0
        for ch in chars:
            n = n * 62 + BASE62.index(ch)
        return n

    part = value(token[1]) if token[0] == "A" else value(token[1:3])
    return f"p{part:02d}-sharedstreams.icloud.com"


def best_derivative(derivatives: dict[str, Any]) -> dict[str, Any] | None:
    """The largest version of a photo that is not bigger than a TV needs."""
    best, best_edge = None, -1
    smallest, smallest_edge = None, 10 ** 9
    for d in (derivatives or {}).values():
        if not isinstance(d, dict) or not d.get("checksum"):
            continue
        try:
            edge = max(int(d.get("width") or 0), int(d.get("height") or 0))
        except (TypeError, ValueError):
            continue
        if edge <= MAX_EDGE and edge > best_edge:
            best, best_edge = d, edge
        if edge < smallest_edge:
            smallest, smallest_edge = d, edge
    return best or smallest


def parse_stream(raw: dict[str, Any]) -> dict[str, Any]:
    """{"name", "photos": [{"guid", "checksum", "taken", "caption"}]} from the webstream answer. Videos are left out."""
    photos = []
    for p in (raw or {}).get("photos") or []:
        if not isinstance(p, dict) or str(p.get("mediaAssetType") or "").lower() == "video":
            continue
        guid = str(p.get("photoGuid") or "")
        best = best_derivative(p.get("derivatives") or {})
        if not GUID.match(guid) or not best:
            continue
        taken = ""
        try:
            taken = datetime.fromisoformat(str(p.get("dateCreated") or "").replace("Z", "+00:00")).strftime("%Y:%m:%d %H:%M:%S")
        except ValueError:
            taken = ""
        photos.append({"guid": guid, "checksum": str(best["checksum"]), "taken": taken, "caption": " ".join(str(p.get("caption") or "").split())[:200]})
    return {"name": " ".join(str((raw or {}).get("streamName") or "").split())[:80], "photos": photos[:MAX_PHOTOS]}


async def _post(client: httpx.AsyncClient, host: str, token: str, what: str, body: dict[str, Any]) -> httpx.Response:
    return await client.post(f"https://{host}/{token}/sharedstreams/{what}", json=body, timeout=30, headers={"Accept": "application/json"})


async def fetch_stream(client: httpx.AsyncClient, token: str) -> tuple[str, dict[str, Any]]:
    """Ask for the album's contents, following Apple's "ask that server instead" answer. Returns (host, parsed album)."""
    host = stream_host(token)
    for _ in range(4):
        resp = await _post(client, host, token, "webstream", {"streamCtag": None})
        if resp.status_code == 330:  # Apple's own kind of redirect: the right server is named in the answer
            try:
                moved = str(resp.json().get("X-Apple-MMe-Host") or "")
            except ValueError:
                moved = ""
            if not STREAM_HOST.match(moved) or moved == host:
                raise AlbumError("Apple pointed to a server the dashboard does not recognise")
            host = moved
            continue
        if resp.status_code == 404:
            raise AlbumError("Apple says this album does not exist. Check the link, and that Public Website is switched on for the album")
        resp.raise_for_status()
        try:
            return host, parse_stream(resp.json())
        except ValueError as exc:
            raise AlbumError("Apple's answer could not be read") from exc
    raise AlbumError("Apple kept pointing to another server")


async def fetch_urls(client: httpx.AsyncClient, host: str, token: str, guids: list[str]) -> dict[str, str]:
    """{checksum: download address} for these photos."""
    out: dict[str, str] = {}
    for i in range(0, len(guids), 25):
        resp = await _post(client, host, token, "webasseturls", {"photoGuids": guids[i:i + 25]})
        resp.raise_for_status()
        for checksum, item in ((resp.json() or {}).get("items") or {}).items():
            if not isinstance(item, dict):
                continue
            where, path = str(item.get("url_location") or ""), str(item.get("url_path") or "")
            if ASSET_HOST.match(where) and path.startswith("/"):
                out[str(checksum)] = f"https://{where}{path}"
    return out


def folder(settings: Settings) -> Path:
    return settings.photo_dir / FOLDER


def state_path(settings: Settings) -> Path:
    return settings.data_dir / STATE


def read_state(settings: Settings) -> dict[str, Any]:
    try:
        data = json.loads(state_path(settings).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_photo(dest: Path, blob: bytes, taken: str) -> None:
    """Write one downloaded photo. When Apple tells us the day it was taken and the file itself does not, stamp it in,
    so the slideshow can caption it and bring it back "on this day"."""
    with Image.open(io.BytesIO(blob)) as im:
        im.load()
        exif = im.getexif()
        has_date = bool(exif.get_ifd(EXIF_IFD).get(TAG_DATETIME_ORIGINAL))
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f".{dest.stem}.{os.getpid()}.part")
        try:
            if taken and not has_date and im.format == "JPEG":
                exif.get_ifd(EXIF_IFD)[TAG_DATETIME_ORIGINAL] = taken
                im.save(tmp, "JPEG", quality=93, exif=exif)
            elif im.format == "JPEG":
                tmp.write_bytes(blob)
            else:
                im.convert("RGB").save(tmp, "JPEG", quality=93)
            os.replace(tmp, dest)
        finally:
            tmp.unlink(missing_ok=True)


def tidy(dest: Path, keep: set[str]) -> int:
    """Remove photos that are no longer in the album (only ever inside the album's own folder). Returns how many."""
    removed = 0
    if not dest.is_dir():
        return 0
    for path in dest.iterdir():
        if path.is_file() and path.suffix == ".jpg" and path.stem not in keep and GUID.match(path.stem):
            path.unlink(missing_ok=True)
            removed += 1
        elif path.is_file() and path.name.endswith(".part") and time.time() - path.stat().st_mtime > 3600:
            path.unlink(missing_ok=True)
    return removed


async def sync(client: httpx.AsyncClient, settings: Settings) -> dict[str, Any]:
    """Bring the album's folder up to date. Returns {"name", "count", "have", "added", "removed", "waiting"}."""
    token = token_of(settings)
    if not token:
        raise AlbumError("no shared album link is set")
    host, album = await fetch_stream(client, token)
    dest = folder(settings)
    wanted = {p["guid"]: p for p in album["photos"]}
    removed = await asyncio.to_thread(tidy, dest, set(wanted))
    previous = (read_state(settings).get("checksums") or {}) if read_state(settings).get("token") == token else {}
    missing = [p for p in album["photos"] if not (dest / f"{p['guid']}.jpg").exists() or previous.get(p["guid"]) not in (None, p["checksum"])]
    batch = missing[:PER_SYNC]
    added, failed = 0, 0
    checksums = {g: c for g, c in previous.items() if g in wanted}
    if batch:
        urls = await fetch_urls(client, host, token, [p["guid"] for p in batch])
        for p in batch:
            url = urls.get(p["checksum"])
            if not url:
                failed += 1
                continue
            try:
                resp = await client.get(url, timeout=60, follow_redirects=False)
                resp.raise_for_status()
                if len(resp.content) > MAX_BYTES:
                    raise AlbumError("the photo is larger than the dashboard accepts")
                await asyncio.to_thread(save_photo, dest / f"{p['guid']}.jpg", resp.content, p["taken"])
                checksums[p["guid"]] = p["checksum"]
                added += 1
            except Exception as exc:  # noqa: BLE001 - one bad photo must not stop the rest
                failed += 1
                log.info("album: skipped one photo: %s", describe(exc))
    for p in album["photos"]:
        if (dest / f"{p['guid']}.jpg").exists():
            checksums.setdefault(p["guid"], p["checksum"])
    have = sum(1 for g in wanted if (dest / f"{g}.jpg").exists())
    result = {"name": album["name"], "count": len(wanted), "have": have, "added": added, "removed": removed,
              "waiting": max(0, len(missing) - added), "failed": failed, "synced_at": time.time()}
    from ..store import write_private

    await asyncio.to_thread(write_private, state_path(settings), json.dumps({"token": token, "checksums": checksums, **result}))
    if added or removed:
        log.info("album: %s: %d photos (%d new, %d removed)", album["name"] or "shared album", have, added, removed)
    return result


def interval_seconds(cache: Any) -> float:
    """Every half hour; every two minutes while a big album is still coming in."""
    data = getattr(cache, "data", None) or {}
    return 120.0 if data.get("waiting") else REFRESH_MINUTES * 60.0


def forget(settings: Settings) -> int:
    """The link was removed: take the album's photos off the dashboard."""
    removed = tidy(folder(settings), set())
    try:
        state_path(settings).unlink()
    except OSError:
        pass
    try:
        folder(settings).rmdir()
    except OSError:
        pass
    return removed


# ---- the settings page ------------------------------------------------------------------------
def overview(request: Request) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    token = token_of(settings)
    source = request.app.state.sources.get("album")
    cache = source[0] if source else None
    state = read_state(settings) if token else {}
    data = (cache.data if cache and cache.data else None) or {k: state.get(k) for k in ("name", "count", "have", "waiting", "synced_at") if k in state}
    return {"link": link_for(token), "set": bool(token), "name": data.get("name") or "", "count": data.get("count"), "have": data.get("have"),
            "waiting": data.get("waiting") or 0, "synced_at": data.get("synced_at"), "error": (cache.error if cache else None),
            "folder": FOLDER, "mock": settings.mock}


@router.get("/api/album")
async def album_get(request: Request):
    from ..manage import require_pin

    require_pin(request)
    return overview(request)


@router.put("/api/album")
async def album_put(request: Request):
    from ..main import reload_sources
    from ..manage import require_pin, write_config

    require_pin(request)
    settings: Settings = request.app.state.settings
    body = await request.json()
    try:
        token = parse_link(str((body if isinstance(body, dict) else {}).get("link") or ""))
    except ValueError as exc:
        return JSONResponse({"ok": False, "errors": [str(exc)]}, status_code=422)
    was = token_of(settings)
    async with request.app.state.save_lock:
        await asyncio.to_thread(write_config, settings.config_path, {"photos": {"album_link": link_for(token)}})
        if was and was != token:
            await asyncio.to_thread(forget, settings)  # a different album, or none: the old one's photos go
        await reload_sources(request.app)
    if was and was != token and "photos" in request.app.state.sources:
        from ..cache import refresh_once

        asyncio.create_task(refresh_once(*request.app.state.sources["photos"]))
    message = "Shared album saved. Its photos start arriving within a minute." if token else "Shared album removed; its photos were taken off the dashboard."
    return {"ok": True, "message": message, **overview(request)}


@router.post("/api/album/sync")
async def album_sync(request: Request):
    from ..cache import refresh_once
    from ..manage import require_pin

    require_pin(request)
    source = request.app.state.sources.get("album")
    if not source:
        raise HTTPException(422, "Save a shared album link first.")
    await refresh_once(*source)
    if source[0].error:
        raise HTTPException(502, f"The album could not be read: {source[0].error}")
    return {"ok": True, "message": "Album checked.", **overview(request)}
