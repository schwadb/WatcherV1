"""Screen schedule: turn the TV output off at night and on in the morning by running deploy/screen.sh."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import ROOT, Settings
from .procs import stop_process

log = logging.getLogger("dashboard")
_HHMM = re.compile(r"^(\d{1,2}):(\d{2})$")
WINDOW_PATTERN = "--class=watcher-dashboard"   # set by deploy/kiosk.sh
AUTOSTART_LINE_MARK = "deploy/kiosk.sh"


@dataclass
class DisplayState:
    mode: str = "unknown"          # on | off | unknown
    last_desired: str | None = None
    last_command: str | None = None
    last_result: str | None = None
    last_run: float | None = None
    enabled: bool = False
    available: bool = True         # False while the script reports no display tool (tried again every few minutes)
    retry_at: float = 0.0          # after a failed run, don't try again before this time
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def summary(self) -> dict:
        return {
            "mode": self.mode, "enabled": self.enabled, "available": self.available,
            "last_command": self.last_command, "last_result": self.last_result, "last_run": self.last_run,
        }


def _minutes(hm: str) -> int | None:
    m = _HHMM.match((hm or "").strip())
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def in_window(now_min: int, start: int | None, end: int | None) -> bool:
    if start is None or end is None or start == end:
        return False
    return start <= now_min < end if start < end else (now_min >= start or now_min < end)


def desired_mode(settings: Settings, now: datetime | None = None) -> str:
    d = settings.cfg["display"]
    now = now or datetime.now(ZoneInfo(settings.timezone))
    now_min = now.hour * 60 + now.minute
    return "off" if in_window(now_min, _minutes(d.get("screen_off", "")), _minutes(d.get("screen_on", ""))) else "on"


def schedule_enabled(settings: Settings) -> bool:
    d = settings.cfg["display"]
    return str(d.get("control", "auto")).lower() != "off" and _minutes(d.get("screen_off", "")) is not None and _minutes(d.get("screen_on", "")) is not None


def script_path() -> Path:
    return Path(os.environ.get("DASHBOARD_SCREEN_CMD") or ROOT / "deploy" / "screen.sh")


async def run_screen(state: DisplayState, action: str) -> tuple[bool, str]:
    """Run deploy/screen.sh on|off and record the result."""
    script = script_path()
    async with state.lock:
        state.last_command = action
        state.last_run = time.time()
        if not script.exists():
            state.last_result = f"{script.name} not found"
            state.available = False
            return False, state.last_result
        proc = None
        try:
            proc = await asyncio.create_subprocess_exec(
                "bash", str(script), action, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                start_new_session=True,  # its own group, so a stuck script can be stopped with everything it started
            )
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=SCRIPT_TIMEOUT)
            text = (out or b"").decode(errors="replace").strip()
            ok = proc.returncode == 0
            state.available = proc.returncode != 2
            state.last_result = text or ("ok" if ok else f"exit {proc.returncode}")
            if ok:
                state.mode = action
            return ok, state.last_result
        except asyncio.TimeoutError:
            await stop_process(proc)  # don't leave it running: the next try would fight it for the screen
            state.last_result = f"the screen script did not finish within {SCRIPT_TIMEOUT:.0f} seconds and was stopped"
            return False, state.last_result
        except OSError as exc:
            state.last_result = f"{type(exc).__name__}: {exc}"
            return False, state.last_result
        except asyncio.CancelledError:
            if proc is not None:
                await asyncio.shield(stop_process(proc))
            raise


# ---- dashboard window (desktop mode = the window is closed) ---------------------------------
async def dashboard_window_running() -> bool:
    fake = os.environ.get("DASHBOARD_WINDOW_FAKE")  # tests on a machine without a desktop
    if fake:
        return fake == "running"
    try:
        proc = await asyncio.create_subprocess_exec("pgrep", "-f", "--", WINDOW_PATTERN, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        return await proc.wait() == 0
    except OSError:
        return False


async def launch_dashboard(port: int) -> tuple[bool, str]:
    if os.environ.get("DASHBOARD_WINDOW_FAKE"):
        os.environ["DASHBOARD_WINDOW_FAKE"] = "running"
        return True, "fake dashboard window opened"
    script = ROOT / "deploy" / "kiosk.sh"
    if not script.exists():
        return False, "deploy/kiosk.sh not found"
    try:
        await asyncio.create_subprocess_exec(
            "bash", str(script), env={**os.environ, "DASHBOARD_PORT": str(port)},
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, start_new_session=True,
        )
        return True, "dashboard window opening"
    except OSError as exc:
        return False, str(exc)


# ---- extra dashboard windows (Hyprland) ------------------------------------------------------
# Before the dashboard had its own browser profile, its window could land in Omarchy's hidden
# "prewarm" browser, which saves it with your browsing session and brings it back later. Those
# leftovers are app windows on localhost titled like the dashboard, owned by another browser
# process; the scheduler closes them while the real dashboard window is open.
STRAY_CLASS = re.compile(r"^chrome-(localhost|127\.0\.0\.1)__")
STRAY_TITLES = {"Watcher Dashboard", "Dashboard settings"}
_ADDRESS = re.compile(r"^0x[0-9a-fA-F]{1,16}$")


def stray_dashboard_windows(clients: list[dict], own_pids: set[int]) -> list[str]:
    """Addresses of dashboard app windows that do not belong to the dashboard's own browser."""
    out = []
    for c in clients if isinstance(clients, list) else []:
        if not isinstance(c, dict):
            continue
        classes = (str(c.get("initialClass") or ""), str(c.get("class") or ""))
        titles = (str(c.get("title") or ""), str(c.get("initialTitle") or ""))
        try:
            pid = int(c.get("pid") or -1)
        except (TypeError, ValueError):
            pid = -1
        if any(STRAY_CLASS.match(x) for x in classes) and any(t in STRAY_TITLES for t in titles) \
                and pid not in own_pids and _ADDRESS.match(str(c.get("address") or "")):
            out.append(str(c["address"]))
    return out


def _hyprland_env() -> dict | None:
    env = dict(os.environ)
    runtime = env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    if not env.get("HYPRLAND_INSTANCE_SIGNATURE"):
        try:
            sigs = sorted((Path(runtime) / "hypr").iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            return None
        if not sigs:
            return None
        env["HYPRLAND_INSTANCE_SIGNATURE"] = sigs[0].name
    return env


async def _run(args: list[str], env: dict | None = None, timeout: float = 5) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(*args, env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        return -1, "timed out"
    return proc.returncode or 0, (out or b"").decode(errors="replace").strip()


async def tidy_windows() -> int:
    """Close leftover dashboard windows owned by another browser; returns how many were closed."""
    if os.environ.get("DASHBOARD_WINDOW_FAKE") or not shutil.which("hyprctl") or not shutil.which("pgrep"):
        return 0
    env = _hyprland_env()
    if not env:
        return 0
    code, out = await _run(["pgrep", "-f", "--", WINDOW_PATTERN])
    own = {int(x) for x in out.split() if x.isdigit()} if code == 0 else set()
    if not own:  # the dashboard's own window is not open: nothing counts as an extra
        return 0
    code, out = await _run(["hyprctl", "clients", "-j"], env)
    try:
        clients = json.loads(out) if code == 0 else []
    except ValueError:
        return 0
    closed = 0
    for address in stray_dashboard_windows(clients, own):
        # Lua dispatcher (Hyprland 0.55+, Omarchy 4), then the classic one for older Hyprland
        for command in (f'hl.dsp.window.close({{ window = "address:{address}" }})', f"closewindow address:{address}"):
            if (await _run(["hyprctl", "dispatch", command], env))[1] == "ok":
                closed += 1
                break
    if closed:
        log.info("closed %d extra dashboard window(s) left over in the everyday browser", closed)
    return closed


async def close_dashboard() -> tuple[bool, str]:
    if os.environ.get("DASHBOARD_WINDOW_FAKE"):
        os.environ["DASHBOARD_WINDOW_FAKE"] = "closed"
        return True, "fake dashboard window closed"
    try:
        proc = await asyncio.create_subprocess_exec("pkill", "-f", "--", WINDOW_PATTERN, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        code = await proc.wait()
        return code in (0, 1), "dashboard window closed" if code == 0 else "no dashboard window was open"
    except OSError as exc:
        return False, str(exc)


def autostart_target(home: Path | None = None) -> tuple[str, Path]:
    """Which login-autostart mechanism this desktop uses: (kind, file)."""
    home = home or Path(os.environ.get("DASHBOARD_HOME") or Path.home())
    hypr = home / ".config" / "hypr"
    if (hypr / "autostart.lua").exists() or (hypr / "hyprland.lua").exists():
        return "omarchy", hypr / "autostart.lua"              # Omarchy 4+: Lua config
    if (hypr / "hyprland.conf").exists():
        return "hyprland", hypr / "autostart.conf"            # plain Hyprland / Omarchy 3: exec-once
    if (home / ".config" / "labwc").exists():
        return "labwc", home / ".config" / "labwc" / "autostart"   # Raspberry Pi OS
    return "xdg", home / ".config" / "autostart" / "watcher-dashboard.desktop"  # GNOME, KDE, XFCE, Cinnamon


def set_autostart(enabled: bool, port: int, home: Path | None = None) -> str:
    """Make the dashboard open at login (or not) using this desktop's own mechanism. Idempotent."""
    kind, path = autostart_target(home)
    script = ROOT / "deploy" / "kiosk.sh"
    command = f"DASHBOARD_PORT={port} {script}"
    if kind == "xdg":
        if enabled:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                "[Desktop Entry]\nType=Application\nName=Watcher Dashboard\n"
                f"Exec=env {command}\nIcon={ROOT / 'static' / 'icon.png'}\nTerminal=false\n"
                "X-GNOME-Autostart-enabled=true\n", encoding="utf-8")
        else:
            path.unlink(missing_ok=True)
        how = "desktop autostart entry"
    else:
        if not path.parent.exists():
            return "no desktop session found here, so nothing was set to open at login"
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        kept = [ln for ln in lines if AUTOSTART_LINE_MARK not in ln]
        if enabled:
            if kind == "omarchy":
                kept.append(f'o.exec_on_start("{command}")')
            elif kind == "hyprland":
                kept.append(f"exec-once = {command}")
            else:
                kept.append(f"{command} &")
        path.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
        how = {"omarchy": "Omarchy autostart.lua", "hyprland": "Hyprland autostart.conf", "labwc": "Raspberry Pi desktop autostart"}[kind]
    return f"dashboard will open at login ({how})" if enabled else f"dashboard will not open at login ({how} entry removed; the launcher still works)"


RETRY_SECONDS = 300
SCRIPT_TIMEOUT = 40.0  # seconds the screen script may take  # a failed screen command is tried again this often until it works


async def schedule_step(state: DisplayState, settings: Settings, now: float | None = None) -> None:
    """One look at the schedule: if the wanted state changed (or at startup), run the script once.

    A run that fails is tried again every few minutes. It used to be given up on until the next
    restart, so a server that started before the desktop was ready never switched the screen again.
    """
    now = time.time() if now is None else now
    wanted = schedule_enabled(settings)
    if wanted and not state.available and now >= state.retry_at:
        state.available = True  # the display may be reachable by now
    state.enabled = wanted and state.available
    if not state.enabled:
        if not wanted:
            state.last_desired = None
        return
    desired = desired_mode(settings)
    if desired == state.last_desired or now < state.retry_at:  # edge-triggered so a manual override holds until the next change
        return
    if desired == "off" and not await dashboard_window_running():
        state.last_desired = desired
        log.info("screen schedule: skipping 'off' because the desktop is in use")
        return
    first_try = state.retry_at == 0
    ok, result = await run_screen(state, desired)
    if ok:
        state.last_desired, state.retry_at = desired, 0.0
        log.info("screen schedule -> %s: ok", desired)
    else:
        state.retry_at = now + RETRY_SECONDS
        (log.info if first_try else log.debug)("screen schedule -> %s did not work (%s); trying again every %d minutes", desired, result, RETRY_SECONDS // 60)


async def display_scheduler(app) -> None:
    """Every 30 s, follow the screen on/off schedule."""
    state: DisplayState = app.state.display
    while True:
        try:
            settings: Settings = app.state.settings
            if not settings.mock:
                await tidy_windows()
            await schedule_step(state, settings)
        except Exception as exc:  # noqa: BLE001
            log.warning("screen scheduler: %s", exc)
        await asyncio.sleep(30)
