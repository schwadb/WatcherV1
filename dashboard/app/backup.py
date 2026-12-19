"""Backups: a nightly copy of the settings, keys and family data, and a way to put one back.

What goes in a backup: config.yaml, .env (the keys and links) and everything in data/ (to-do list, notes,
messages, events, chores, packages, camera passwords, the Spotify sign-in). Photos are large, so they are not
put in the file; with "photos" on they are copied next to it (new and changed ones only, nothing is deleted).

A backup holds keys and passwords, so the folder and the files are readable by this account only.
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import re
import shutil
import tarfile
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from .cache import describe
from .config import DEFAULTS, Settings
from .userservice import home

log = logging.getLogger("dashboard")
router = APIRouter()

NAME = re.compile(r"^watcher-backup-(\d{8})-(\d{6})(?:-(nightly|manual|before-restore))?\.tar\.gz$")
MEMBER = re.compile(r"^(?:backup\.json|config\.yaml|\.env|data(?:/[A-Za-z0-9][A-Za-z0-9._-]{0,80}){1,3})$")
SKIP_DATA = {"sessions.json"}            # sign-ins are not worth keeping, and old ones should not come back
MAX_MEMBER = 25 * 1024 * 1024             # one file inside a backup
MAX_TOTAL = 250 * 1024 * 1024             # everything inside a backup
MAX_FILES = 2000
RETRY_SECONDS = 3600                      # after a failed nightly backup, try again in an hour
TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


@dataclass
class BackupState:
    last_at: float = 0.0          # when the last attempt finished
    last_ok: bool | None = None   # None = nothing tried since the dashboard started
    last_message: str = ""
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def summary(self) -> dict[str, Any]:
        return {"at": self.last_at or None, "ok": self.last_ok, "message": self.last_message}


# ---- settings ---------------------------------------------------------------------------------
def options(settings: Settings) -> dict[str, Any]:
    out = {**DEFAULTS["backup"], **(settings.cfg.get("backup") or {})}
    t = out.get("time")
    if isinstance(t, int) and not isinstance(t, bool) and 0 <= t < 1440:  # 03:15 typed without quotes is read as a number
        out["time"] = f"{t // 60:02d}:{t % 60:02d}"
    return out


def folder(settings: Settings) -> Path:
    raw = str(options(settings).get("folder") or DEFAULTS["backup"]["folder"]).strip()
    if raw == "~" or raw.startswith("~/"):
        return home() / raw[2:]
    return Path(raw)


def validate(body: dict[str, Any], settings: Settings) -> tuple[dict[str, Any], list[str]]:
    """Check what the Backups card sent. Returns (clean settings, problems)."""
    errors: list[str] = []
    current = options(settings)
    out = {
        "enabled": bool(body.get("enabled", current["enabled"])),
        "photos": bool(body.get("photos", current["photos"])),
        "folder": " ".join(str(body.get("folder", current["folder"]) or "").split()) or DEFAULTS["backup"]["folder"],
        "time": str(body.get("time", current["time"]) or "").strip() or DEFAULTS["backup"]["time"],
        "keep": current["keep"],
    }
    try:
        out["keep"] = int(body.get("keep", current["keep"]))
        if not 1 <= out["keep"] <= 365:
            raise ValueError
    except (TypeError, ValueError):
        errors.append("Backups to keep must be a whole number from 1 to 365.")
    if not TIME.match(out["time"]):
        errors.append("The backup time must look like 03:15 (24-hour clock).")
    text = out["folder"]
    if len(text) > 300 or any(ord(ch) < 32 for ch in text) or "${" in text:
        errors.append("The backup folder is not a usable folder name.")
    elif not (text == "~" or text.startswith("~/") or text.startswith("/")):
        errors.append("The backup folder must start with / or ~/ (for example ~/WatcherBackups or /run/media/you/USB/WatcherBackups).")
    else:
        problem = folder_problem(settings, folder(_with(settings, out)))
        if problem:
            errors.append(problem)
    return out, errors


def _with(settings: Settings, backup: dict[str, Any]) -> Settings:
    """A copy of the settings with a different backup section (for checking a folder before it is saved)."""
    import copy

    clone = copy.copy(settings)
    clone.cfg = {**settings.cfg, "backup": backup}
    return clone


def _inside(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except (ValueError, OSError):
        return False


def folder_problem(settings: Settings, dest: Path) -> str | None:
    """Why this folder must not hold backups, or None."""
    for bad, why in ((settings.data_dir, "the dashboard's own data folder"), (settings.cache_dir, "the dashboard's cache folder"), (settings.photo_dir, "the photo folder")):
        if _inside(dest, bad):
            return f"The backup folder can't be inside {why}."
    if _inside(settings.data_dir, dest) or _inside(settings.photo_dir, dest):
        return "The backup folder can't be a folder that holds the dashboard itself."
    return None


# ---- making a backup --------------------------------------------------------------------------
def _local_now(settings: Settings, now: float | None = None) -> datetime:
    return datetime.fromtimestamp(now if now is not None else time.time(), ZoneInfo(settings.timezone))


def _data_files(data_dir: Path) -> list[tuple[Path, str]]:
    out = []
    if not data_dir.is_dir():
        return out
    for path in sorted(data_dir.rglob("*")):
        rel = path.relative_to(data_dir).as_posix()
        if not path.is_file() or path.is_symlink() or path.name.endswith(".tmp") or rel in SKIP_DATA:
            continue
        name = f"data/{rel}"
        if MEMBER.match(name):
            out.append((path, name))
    return out


def make_backup(settings: Settings, reason: str = "manual", now: float | None = None) -> dict[str, Any]:
    """Write one backup file into the backup folder. Returns {"name", "size", "files", "photos_copied"}; raises OSError/RuntimeError."""
    dest = folder(settings)
    problem = folder_problem(settings, dest)
    if problem:
        raise RuntimeError(problem)
    dest.mkdir(parents=True, exist_ok=True)
    try:
        dest.chmod(0o700)
    except OSError:
        pass  # a USB stick's file system may not have permissions at all
    stamp = _local_now(settings, now).strftime("%Y%m%d-%H%M%S")
    name = f"watcher-backup-{stamp}-{reason}.tar.gz"
    members: list[tuple[Path, str]] = []
    if settings.config_path.is_file():
        members.append((settings.config_path, "config.yaml"))
    if (settings.root / ".env").is_file():
        members.append((settings.root / ".env", ".env"))
    members += _data_files(settings.data_dir)
    if not members:
        raise RuntimeError("there is nothing to back up yet")
    manifest = {"made": _local_now(settings, now).isoformat(timespec="seconds"), "reason": reason, "files": [m[1] for m in members]}
    tmp = dest / f".{name}.{os.getpid()}.tmp"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as raw, tarfile.open(fileobj=raw, mode="w:gz") as tar:
            blob = json.dumps(manifest, indent=1).encode()
            info = tarfile.TarInfo("backup.json")
            info.size, info.mtime, info.mode = len(blob), int(now if now is not None else time.time()), 0o600
            tar.addfile(info, io.BytesIO(blob))
            for path, arc in members:
                try:
                    data = path.read_bytes()  # read whole, so a file changed mid-backup can't corrupt the archive
                except OSError as exc:
                    log.warning("backup: skipping %s: %s", arc, exc)
                    continue
                info = tarfile.TarInfo(arc)
                info.size, info.mtime, info.mode = len(data), int(path.stat().st_mtime), 0o600
                tar.addfile(info, io.BytesIO(data))
            raw.flush()
            os.fsync(raw.fileno())
        check_archive(tmp)  # never keep a backup that could not be put back
        os.replace(tmp, dest / name)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    copied = 0
    if options(settings).get("photos"):
        copied = mirror_photos(settings.photo_dir, dest / "photos")
    return {"name": name, "size": (dest / name).stat().st_size, "files": len(members), "photos_copied": copied}


def mirror_photos(source: Path, dest: Path) -> int:
    """Copy new and changed photos into the backup folder. Nothing is ever deleted there. Returns how many were copied."""
    if not source.is_dir():
        return 0
    copied = 0
    for path in sorted(source.rglob("*")):
        if not path.is_file() or path.is_symlink() or path.name.startswith("."):
            continue
        target = dest / path.relative_to(source)
        try:
            st = path.stat()
            if target.exists() and target.stat().st_size == st.st_size and int(target.stat().st_mtime) >= int(st.st_mtime):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            part = target.with_name(f".{target.name}.{os.getpid()}.part")
            shutil.copy2(path, part)
            os.replace(part, target)
            copied += 1
        except OSError as exc:
            log.warning("backup: could not copy the photo %s: %s", path.name, exc)
    return copied


def list_backups(dest: Path) -> list[dict[str, Any]]:
    """Newest first."""
    out = []
    try:
        entries = list(dest.iterdir())
    except OSError:
        return out
    for path in entries:
        m = NAME.match(path.name)
        if not m or not path.is_file():
            continue
        try:
            made = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
        except ValueError:
            continue
        out.append({"name": path.name, "size": path.stat().st_size, "made": made.isoformat(timespec="seconds"), "reason": m.group(3) or "manual"})
    return sorted(out, key=lambda b: b["name"], reverse=True)


def prune(dest: Path, keep: int) -> list[str]:
    """Remove the oldest nightly backups beyond `keep`. Ones made by hand or before a restore are kept (the newest 10 of each)."""
    removed = []
    by_reason: dict[str, list[dict[str, Any]]] = {}
    for b in list_backups(dest):
        by_reason.setdefault(b["reason"], []).append(b)
    for reason, group in by_reason.items():
        limit = max(1, keep) if reason == "nightly" else 10
        for b in group[limit:]:
            try:
                (dest / b["name"]).unlink()
                removed.append(b["name"])
            except OSError:
                pass
    return removed


# ---- reading a backup back --------------------------------------------------------------------
def check_archive(path: Path) -> dict[str, bytes]:
    """Read a backup file fully and safely. Returns {name inside: contents}; raises ValueError when it can't be trusted.

    Nothing is ever unpacked straight to disk: each entry must be a plain file with an expected name
    (no folders that climb out with "..", no links, no devices), and sizes are capped.
    """
    files: dict[str, bytes] = {}
    total = 0
    try:
        with tarfile.open(path, mode="r:gz") as tar:
            for member in tar:
                if member.isdir():
                    continue
                if not member.isfile() or not MEMBER.match(member.name):
                    raise ValueError(f"it holds something that does not belong in a backup ({member.name[:60]!r})")
                if member.size > MAX_MEMBER:
                    raise ValueError(f"{member.name} is larger than a backup file should be")
                total += member.size
                if total > MAX_TOTAL or len(files) >= MAX_FILES:
                    raise ValueError("it is larger than a backup should be")
                handle = tar.extractfile(member)
                files[member.name] = handle.read() if handle else b""
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise ValueError(f"the file is damaged or is not a backup ({describe(exc)})") from exc
    if "config.yaml" in files:
        import yaml

        try:
            if not isinstance(yaml.safe_load(files["config.yaml"].decode("utf-8")), dict):
                raise ValueError("its settings file is empty")
        except (yaml.YAMLError, UnicodeDecodeError) as exc:
            raise ValueError("its settings file can't be read") from exc
    for name, blob in files.items():
        if name.startswith("data/") and name.endswith(".json"):
            try:
                json.loads(blob.decode("utf-8"))
            except (ValueError, UnicodeDecodeError) as exc:
                raise ValueError(f"{name} inside it can't be read") from exc
    if not any(n != "backup.json" for n in files):
        raise ValueError("it is empty")
    return files


def restore(settings: Settings, name: str) -> dict[str, Any]:
    """Put a backup back: first save what is there now, then replace the settings, keys and data files."""
    if not NAME.match(name):
        raise ValueError("that is not a backup file name")
    source = folder(settings) / name
    if not source.is_file():
        raise ValueError("that backup is no longer in the backup folder")
    files = check_archive(source)
    try:
        safety = make_backup(settings, "before-restore")
    except (OSError, RuntimeError) as exc:
        raise RuntimeError(f"The dashboard could not save its present state first ({describe(exc)}), so nothing was changed.") from exc
    from .manage import _CONFIG_LOCK  # the same lock every settings save takes

    restored = []
    try:
        with _CONFIG_LOCK:
            for arc, blob in sorted(files.items()):
                if arc == "backup.json":
                    continue
                if arc == "config.yaml":
                    target = settings.config_path
                elif arc == ".env":
                    target = settings.root / ".env"
                else:
                    rel = arc[len("data/"):]
                    if rel in SKIP_DATA:
                        continue
                    target = settings.data_dir / rel
                _write_bytes(target, blob)
                restored.append(arc)
    except OSError as exc:
        raise RuntimeError(f"The backup was only partly put back ({describe(exc)}). What was there before is saved as {safety['name']}; restore that one to go back.") from exc
    return {"restored": restored, "safety_copy": safety["name"]}


def _write_bytes(path: Path, blob: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.restore.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(blob)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


# ---- when to run ------------------------------------------------------------------------------
def due(settings: Settings, backups: list[dict[str, Any]], state: BackupState, now: float | None = None) -> bool:
    """True when tonight's backup should be made now: it is past the set time, none was made today, and the last try was not just now."""
    opts = options(settings)
    if not opts.get("enabled"):
        return False
    now = now if now is not None else time.time()
    local = _local_now(settings, now)
    m = TIME.match(str(opts.get("time") or ""))
    hour, minute = (int(m.group(1)), int(m.group(2))) if m else (3, 15)
    if (local.hour, local.minute) < (hour, minute):
        return False
    today = local.strftime("%Y%m%d")
    if any(b["reason"] == "nightly" and b["name"].split("-")[2] == today for b in backups):
        return False
    return state.last_ok is not False or now - state.last_at >= RETRY_SECONDS


async def run_backup(app, reason: str) -> dict[str, Any]:
    """Make a backup now and tidy old ones; records the result for the settings page and the health check. Never raises."""
    state: BackupState = app.state.backup
    settings: Settings = app.state.settings
    async with state.lock:
        try:
            result = await asyncio.to_thread(make_backup, settings, reason)
            removed = await asyncio.to_thread(prune, folder(settings), int(options(settings)["keep"]))
            photos = f", {result['photos_copied']} new photo(s) copied" if result["photos_copied"] else ""
            state.last_ok, state.last_message = True, f"Saved {result['name']} ({result['files']} files{photos})."
            log.info("backup: %s%s", state.last_message, f" Removed {len(removed)} old one(s)." if removed else "")
            return {"ok": True, **result}
        except Exception as exc:  # noqa: BLE001 - report it; the dashboard carries on
            if isinstance(exc, OSError):  # nearly always the folder: a drive that is not plugged in, or no permission
                why = f"the folder {folder(settings)} can't be written to ({exc.strerror or type(exc).__name__}). If it is on a USB drive, check that the drive is plugged in"
            else:
                why = describe(exc)
            state.last_ok, state.last_message = False, f"The backup could not be made: {why}."
            log.warning("backup: %s", state.last_message)
            return {"ok": False, "message": state.last_message}
        finally:
            state.last_at = time.time()


async def scheduler(app) -> None:
    """Once a minute: make the nightly backup when it is due."""
    await asyncio.sleep(90)  # let the dashboard start first
    while True:
        try:
            settings: Settings = app.state.settings
            if options(settings).get("enabled") and not app.state.backup.lock.locked():
                backups = await asyncio.to_thread(list_backups, folder(settings))
                if due(settings, backups, app.state.backup):
                    await run_backup(app, "nightly")
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - never stop checking
            log.warning("backup scheduler: %s", describe(exc))
        await asyncio.sleep(60)


# ---- the settings page ------------------------------------------------------------------------
def overview(settings: Settings, state: BackupState) -> dict[str, Any]:
    dest = folder(settings)
    free = None
    note = ""
    try:
        probe = dest if dest.exists() else next((p for p in dest.parents if p.exists()), None)
        if probe is not None:
            free = round(shutil.disk_usage(probe).free / 1e9, 1)
        if dest.exists() and not os.access(dest, os.W_OK):
            note = "The dashboard is not allowed to write in this folder."
        elif not dest.exists():
            note = "This folder does not exist yet; it is made by the first backup."
    except OSError as exc:
        note = describe(exc)
    same_disk = False
    try:
        probe = dest if dest.exists() else next((p for p in dest.parents if p.exists()), dest)
        same_disk = os.stat(probe).st_dev == os.stat(settings.root).st_dev
    except OSError:
        pass
    return {**options(settings), "folder_path": str(dest), "folder_note": note, "free_gb": free, "same_disk": same_disk,
            "backups": list_backups(dest)[:40], "last": state.summary(), "running": state.lock.locked()}


def _need_pin(request: Request) -> Settings:
    from .manage import require_pin

    require_pin(request)
    return request.app.state.settings


@router.get("/api/backup")
async def backup_get(request: Request):
    settings = _need_pin(request)
    return await asyncio.to_thread(overview, settings, request.app.state.backup)


@router.put("/api/backup")
async def backup_put(request: Request):
    from .main import reload_sources
    from .manage import write_config

    settings = _need_pin(request)
    body = await request.json()
    clean, errors = validate(body if isinstance(body, dict) else {}, settings)
    if errors:
        return JSONResponse({"ok": False, "errors": errors}, status_code=422)
    async with request.app.state.save_lock:
        await asyncio.to_thread(write_config, settings.config_path, {"backup": clean})
        settings = await reload_sources(request.app)
    return {"ok": True, **await asyncio.to_thread(overview, settings, request.app.state.backup)}


@router.post("/api/backup/now")
async def backup_now(request: Request):
    _need_pin(request)
    if request.app.state.backup.lock.locked():
        raise HTTPException(409, "A backup is already being made.")
    result = await run_backup(request.app, "manual")
    if not result["ok"]:
        raise HTTPException(500, result["message"])
    return {"ok": True, "message": request.app.state.backup.last_message, "name": result["name"],
            **await asyncio.to_thread(overview, request.app.state.settings, request.app.state.backup)}


@router.post("/api/backup/restore")
async def backup_restore(request: Request):
    from .main import reload_sources

    settings = _need_pin(request)
    body = await request.json()
    name = str((body if isinstance(body, dict) else {}).get("name") or "")
    state: BackupState = request.app.state.backup
    if state.lock.locked():
        raise HTTPException(409, "A backup is being made; try again in a moment.")
    async with request.app.state.save_lock, state.lock:
        try:
            result = await asyncio.to_thread(restore, settings, name)
        except ValueError as exc:
            raise HTTPException(422, f"That backup can't be used: {exc}.")
        except RuntimeError as exc:
            raise HTTPException(500, str(exc))
        except OSError as exc:
            raise HTTPException(500, f"The backup could not be read: {describe(exc)}. Nothing was changed.")
        new_settings = await reload_sources(request.app)
    log.info("backup: restored %s (%d files); the state before it is in %s", name, len(result["restored"]), result["safety_copy"])
    return {"ok": True, "message": f"Put back {len(result['restored'])} files from {name}. What was there before is saved as {result['safety_copy']}.",
            "config_version": new_settings.version, **result}
