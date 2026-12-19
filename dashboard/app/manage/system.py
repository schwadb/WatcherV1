"""System tab: status, restart, update, reboot, and turning the screen on and off."""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request

from ..config import ROOT
from ..screen import close_dashboard, dashboard_window_running, launch_dashboard, run_screen

from .common import HEIC_SUPPORTED, SECRET_KEYS, _settings, require_pin

log = logging.getLogger("dashboard")
router = APIRouter()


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
    from ..screen import desired_mode, schedule_enabled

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
