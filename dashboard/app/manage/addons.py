"""Optional extras that run beside the dashboard: ChronAlert, the globe and remote access."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request

from .. import auth, globe, tunnel
from ..config import DEFAULTS, Settings

from .common import _settings, require_pin
from .settings import _chron_status, save_secret, secret_problem, write_config

log = logging.getLogger("dashboard")
router = APIRouter()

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
    from .. import chronalert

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
    from .. import chronalert
    from ..main import reload_sources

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
    from ..main import reload_sources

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
    from .. import globe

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
    from .. import globe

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
