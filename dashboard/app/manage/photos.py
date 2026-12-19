"""Photos tab: list, upload and delete."""
from __future__ import annotations

import asyncio
import io
import logging
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, UploadFile
from PIL import Image

from ..cache import refresh_once
from ..sources import photos as photos_src

from .common import HEIC_SUPPORTED, MAX_UPLOAD_FILES, UPLOAD_EXTENSIONS, _settings, require_pin

log = logging.getLogger("dashboard")
router = APIRouter()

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
