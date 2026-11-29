"""Reolink cameras on the dashboard, through Neolink.NET (deploy/cameras.sh builds it).

Reolink battery cameras (Argus) and the basic E1 don't offer a standard video stream; they only
speak Reolink's own app protocol. Neolink.NET, a free open-source bridge, speaks it and serves each
camera as live fragmented MP4 over a WebSocket, which the TV plays straight into a <video>.

* The bridge runs as a user service bound to 127.0.0.1, so only this computer reaches it.
* Camera passwords live in data/camera_secrets.json (readable only by this user) and in the
  bridge's own config file (same), never in config.yaml, the browser or the repository.
* A monitor polls the bridge every 2 s: online / asleep / battery, and remembers when a battery
  camera wakes up (its motion sensor fired), which the TV turns into a full-screen pop-up.
* Stills: the bridge's snapshot never wakes a sleeping camera; the last good picture is kept here
  so a sleeping Argus still shows what it last saw.
* Nothing here is reachable through the Cloudflare tunnel: camera routes answer only at home.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from .config import ROOT, Settings
from .userservice import UserService, home

log = logging.getLogger("dashboard.cameras")
router = APIRouter()

SERVICE_NAME = "cameras"
SCRIPT = ROOT / "deploy" / "cameras.sh"
RTSP_PORT = 8654
WEB_PORT = 8655          # the bridge's HTTP + WebSocket API (the TV connects to ws://127.0.0.1:8655)
MAX_CAMERAS = 8
POLL_SECONDS = 2.0
STILL_EVERY = 60.0       # wired cameras: refresh the still once a minute
KINDS = ("wired", "battery")
_NAME_RE = re.compile(r"^[^<>\"\\]{1,30}$")
_UID_RE = re.compile(r"^[A-Za-z0-9]{8,32}$")
_HOST_RE = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?(:\d{1,5})?$")


# ---- where things live -------------------------------------------------------------------------
def bin_dir(h: Path | None = None) -> Path:
    return Path(os.environ.get("CAMERA_BRIDGE_DIR") or (home(h) / ".local/share/watcher-dashboard/neolink"))


def binary(h: Path | None = None) -> Path:
    return bin_dir(h) / "neolink.net"


def installed(h: Path | None = None) -> bool:
    return binary(h).exists()


def version(h: Path | None = None) -> str:
    try:
        return (bin_dir(h) / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def bridge_config_path(h: Path | None = None) -> Path:
    return home(h) / ".local/share/watcher-dashboard/neolink-config/config.json"


def secrets_path(settings: Settings) -> Path:
    return settings.data_dir / "camera_secrets.json"


def stills_dir(settings: Settings) -> Path:
    return settings.cache_dir / "cameras"


# ---- settings ---------------------------------------------------------------------------------
def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return s[:24] or "camera"


def camera_list(settings: Settings) -> list[dict[str, Any]]:
    out = []
    for row in ((settings.cfg.get("cameras") or {}).get("list") or []):
        if isinstance(row, dict) and row.get("name"):
            out.append({"slug": slug(str(row["name"])), "name": str(row["name"]), "kind": row.get("kind") if row.get("kind") in KINDS else "wired",
                        "address": str(row.get("address") or ""), "uid": str(row.get("uid") or ""), "username": str(row.get("username") or "admin"),
                        "popup": bool(row.get("popup", row.get("kind") == "battery"))})
    return out[:MAX_CAMERAS]


def popup_seconds(settings: Settings) -> int:
    try:
        return max(10, min(120, int((settings.cfg.get("cameras") or {}).get("popup_seconds") or 30)))
    except (TypeError, ValueError):
        return 30


def read_secrets(settings: Settings) -> dict[str, str]:
    try:
        data = json.loads(secrets_path(settings).read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_secrets(settings: Settings, data: dict[str, str]) -> None:
    path = secrets_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    os.replace(tmp, path)


def validate(body: dict[str, Any], existing_secrets: dict[str, str]) -> tuple[dict[str, Any], dict[str, str], list[str]]:
    """Phone form -> (config.yaml "cameras" section, passwords by slug, errors)."""
    errors: list[str] = []
    rows, secrets, seen = [], {}, set()
    raw = body.get("list") or []
    if len(raw) > MAX_CAMERAS:
        errors.append(f"at most {MAX_CAMERAS} cameras")
    for i, r in enumerate(raw[:MAX_CAMERAS]):
        r = r or {}
        name = str(r.get("name") or "").strip()
        label = f"camera {i + 1}" + (f" ({name})" if name else "")
        if not name or not _NAME_RE.match(name):
            errors.append(f"{label}: give it a name (up to 30 characters)")
            continue
        s = slug(name)
        if s in seen:
            errors.append(f"{label}: two cameras can't share a name")
            continue
        seen.add(s)
        kind = str(r.get("kind") or "wired")
        if kind not in KINDS:
            errors.append(f"{label}: type must be wired or battery")
            continue
        address = str(r.get("address") or "").strip()
        uid = str(r.get("uid") or "").strip().upper()
        if address and not _HOST_RE.match(address):
            errors.append(f"{label}: the IP address should look like 192.168.1.50")
        if uid and not _UID_RE.match(uid):
            errors.append(f"{label}: the UID is the letters-and-digits code from the Reolink app (Device info)")
        if kind == "battery" and not uid:
            errors.append(f"{label}: a battery camera is found by its UID (Reolink app → the camera → Device info)")
        if kind == "wired" and not address:
            errors.append(f"{label}: a plugged-in camera needs its IP address (Reolink app → the camera → Network or Wi-Fi info)")
        username = str(r.get("username") or "admin").strip() or "admin"
        password = str(r.get("password") or "")
        if password:
            if len(password) < 6 or len(password) > 31 or " " in password:
                errors.append(f"{label}: the camera password is 6 to 31 characters, no spaces")
            secrets[s] = password
        elif existing_secrets.get(s):
            secrets[s] = existing_secrets[s]
        else:
            errors.append(f"{label}: enter the camera's password (the one you use in the Reolink app)")
        rows.append({"name": name, "kind": kind, "address": address, "uid": uid, "username": username[:32], "popup": bool(r.get("popup", kind == "battery"))})
    try:
        secs = int(body.get("popup_seconds") or 30)
    except (TypeError, ValueError):
        secs = 30
    if not 10 <= secs <= 120:
        errors.append("cameras.popup_seconds must be between 10 and 120")
    return {"list": rows, "popup_seconds": max(10, min(120, secs))}, secrets, errors


def bridge_config(settings: Settings, secrets: dict[str, str]) -> dict[str, Any]:
    """Neolink.NET's config.json: loopback only, API without its own web UI, one entry per camera."""
    cams = []
    for c in camera_list(settings):
        entry: dict[str, Any] = {"name": c["slug"], "username": c["username"], "password": secrets.get(c["slug"], "")}
        if c["kind"] == "battery":
            entry.update(uid=c["uid"], udp=True, wake_capture=True)  # Argus: found by UID over UDP, left to sleep between events
        else:
            entry["address"] = c["address"]
            if c["uid"]:
                entry["uid"] = c["uid"]
        cams.append(entry)
    return {"bind": "127.0.0.1", "bind_port": RTSP_PORT, "web_port": WEB_PORT, "webui": False, "ptz_port": 0, "cameras": cams}


def write_bridge_config(settings: Settings, h: Path | None = None) -> Path:
    path = bridge_config_path(h)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(bridge_config(settings, read_secrets(settings)), fh, indent=1)
    os.replace(tmp, path)
    return path


def service(settings: Settings | None = None, h: Path | None = None) -> UserService:
    tz = settings.timezone if settings else "UTC"
    extra = f"Environment=DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1\nEnvironment=TZ={tz}\nWorkingDirectory={bridge_config_path(h).parent}\n"
    return UserService(SERVICE_NAME, "Reolink camera bridge (Neolink.NET)", f"{binary(h)} --config {bridge_config_path(h)}", extra, h)


def apply(settings: Settings, h: Path | None = None) -> str:
    """Write the bridge's config and (re)start it; stop it when no cameras are left."""
    if not camera_list(settings):
        service(settings, h).remove()
        return "No cameras: the camera bridge is stopped."
    if not installed(h):
        return "Cameras saved. Install the camera bridge to see them."
    write_bridge_config(settings, h)
    svc = service(settings, h)
    if svc.status()["enabled"]:
        svc.install()  # rewrite the unit (time zone may have changed) and make sure it runs
        svc.restart()
    else:
        svc.install()
    return "Cameras saved. The camera bridge is restarting with them (about 10 seconds)."


# ---- monitor ----------------------------------------------------------------------------------
def summarize(raw: list[dict[str, Any]], previous: dict[str, dict[str, Any]], now: float | None = None) -> dict[str, dict[str, Any]]:
    """The bridge's /api/cameras -> state by slug. A sleeping camera that comes online gets woke_at=now."""
    now = now or time.time()
    out: dict[str, dict[str, Any]] = {}
    for c in raw or []:
        name = str(c.get("name") or "")
        if not name:
            continue
        prev = previous.get(name) or {}
        online, asleep, sleeps = bool(c.get("online")), bool(c.get("asleep")), bool(c.get("sleeps"))
        awake = online and not asleep
        woke_at = prev.get("woke_at")
        if sleeps and awake and not prev.get("awake", False) and prev:
            woke_at = now  # asleep -> awake: the camera woke itself (PIR) or someone opened it in the app
        streams = {s.get("kind"): {"ready": bool(s.get("ready")), "codec": s.get("codec"), "width": s.get("width"), "height": s.get("height")} for s in c.get("streams") or []}
        battery = c.get("battery") or None
        out[name] = {"online": online, "asleep": asleep, "awake": awake, "sleeps": sleeps, "woke_at": woke_at,
                     "battery": {"percent": battery.get("percent"), "charging": bool(battery.get("charging"))} if isinstance(battery, dict) else None,
                     "streams": streams, "seen_at": now}
    return out


class Monitor:
    """Polls the bridge, keeps per-camera state and the last good still."""

    def __init__(self, state: Any, client: httpx.AsyncClient, fixtures: Path | None = None):
        self.app_state, self.client, self.fixtures = state, client, fixtures  # app.state: settings change on every save
        self.state: dict[str, dict[str, Any]] = {}
        self.bridge_ok = False
        self.error = ""
        self._last_still: dict[str, float] = {}
        self._mock_raw: list[dict[str, Any]] | None = None

    async def run(self) -> None:
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - the monitor must never die
                self.bridge_ok, self.error = False, str(exc)
            await asyncio.sleep(POLL_SECONDS)

    @property
    def settings(self) -> Settings:
        return self.app_state.settings

    async def tick(self) -> None:
        if not camera_list(self.settings):
            self.state, self.bridge_ok, self.error = {}, False, ""
            return
        if self.settings.mock and not os.environ.get("CAMERA_BRIDGE_LIVE"):  # tests can point a mock dashboard at a real bridge
            raw = self.mock_raw()
        else:
            resp = await self.client.get(f"http://127.0.0.1:{WEB_PORT}/api/cameras", timeout=5)
            resp.raise_for_status()
            raw = resp.json()
        self.state = summarize(raw, self.state)
        self.bridge_ok, self.error = True, ""
        for name, st in self.state.items():
            due = time.time() - self._last_still.get(name, 0) > (STILL_EVERY if not st["sleeps"] else 20)
            if st["awake"] and due:
                await self.fetch_still(name)

    async def fetch_still(self, name: str) -> None:
        self._last_still[name] = time.time()
        if self.settings.mock and not os.environ.get("CAMERA_BRIDGE_LIVE"):
            return
        try:
            resp = await self.client.get(f"http://127.0.0.1:{WEB_PORT}/api/cameras/{name}/snapshot.jpg", params={"maxStale": 120}, timeout=10)
        except httpx.HTTPError:
            return
        if resp.status_code == 200 and resp.content[:2] == b"\xff\xd8":
            save_still(self.settings, name, resp.content)

    # mock mode: state from fixtures/cameras/status.json; POST /api/cameras/mock-wake flips a camera awake
    def mock_raw(self) -> list[dict[str, Any]]:
        if self._mock_raw is None:
            try:
                self._mock_raw = json.loads((self.fixtures / "status.json").read_text(encoding="utf-8"))  # type: ignore[operator]
            except (OSError, ValueError, TypeError):
                self._mock_raw = []
        known = {c["slug"] for c in camera_list(self.settings)}
        return [c for c in self._mock_raw if c.get("name") in known]

    def mock_set(self, name: str, awake: bool) -> bool:
        for c in self.mock_raw():
            if c.get("name") == name:
                c["asleep"] = not awake
                c["online"] = awake or not c.get("sleeps")  # a battery camera is reachable only while awake
                return True
        return False


def save_still(settings: Settings, name: str, jpeg: bytes) -> None:
    d = stills_dir(settings)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f"{name}.jpg.tmp"
    tmp.write_bytes(jpeg)
    os.replace(tmp, d / f"{name}.jpg")


# ---- routes -----------------------------------------------------------------------------------
def at_home_only(request: Request) -> None:
    """Camera pictures never leave the house: refuse anything that came in through the tunnel."""
    if request.headers.get("cf-connecting-ip"):
        raise HTTPException(403, "Cameras can only be viewed at home.")


def _monitor(request: Request) -> Monitor | None:
    return getattr(request.app.state, "camera_monitor", None)


@router.get("/api/cameras/status")
async def cameras_status(request: Request):
    """For the TV (every 2 s while cameras are configured) and the phone."""
    at_home_only(request)
    settings: Settings = request.app.state.settings
    mon = _monitor(request)
    state = mon.state if mon else {}
    cams = []
    for c in camera_list(settings):
        st = state.get(c["slug"]) or {}
        still = stills_dir(settings) / f"{c['slug']}.jpg"
        cams.append({"slug": c["slug"], "name": c["name"], "kind": c["kind"], "popup": c["popup"],
                     "online": st.get("online", False), "asleep": st.get("asleep", c["kind"] == "battery"), "awake": st.get("awake", False),
                     "woke_at": st.get("woke_at"), "battery": st.get("battery"), "streams": st.get("streams", {}),
                     "still_at": still.stat().st_mtime if still.exists() else None})
    return {"installed": settings.mock or installed(), "bridge_ok": bool(mon and mon.bridge_ok), "error": mon.error if mon else "",
            "ws_port": WEB_PORT, "popup_seconds": popup_seconds(settings), "cameras": cams, "now": time.time()}


@router.get("/api/cameras/{name}/still.jpg")
async def camera_still(request: Request, name: str):
    at_home_only(request)
    settings: Settings = request.app.state.settings
    if not re.match(r"^[a-z0-9-]{1,24}$", name):
        raise HTTPException(404)
    path = stills_dir(settings) / f"{name}.jpg"
    if not path.exists():
        mock = settings.fixtures_dir / "cameras" / f"{name}.jpg" if settings.mock else None
        if mock and mock.exists():
            return FileResponse(mock, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
        raise HTTPException(404, "no picture from this camera yet")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.put("/api/cameras/{name}/still")
async def camera_still_put(request: Request, name: str):
    """The TV saves the last frame it showed of a camera (so a sleeping Argus keeps its picture)."""
    at_home_only(request)
    settings: Settings = request.app.state.settings
    if not request.client or request.client.host not in ("127.0.0.1", "::1"):
        raise HTTPException(403, "only the TV itself saves camera pictures")
    if name not in {c["slug"] for c in camera_list(settings)}:
        raise HTTPException(404, "unknown camera")
    body = await request.body()
    if not body.startswith(b"\xff\xd8") or len(body) > 3_000_000:
        raise HTTPException(422, "expected a JPEG")
    save_still(settings, name, body)
    return {"ok": True}


@router.post("/api/cameras/mock-wake")
async def cameras_mock_wake(request: Request, name: str = "", awake: bool = True):
    """Mock mode only: pretend a battery camera woke up (or went back to sleep)."""
    settings: Settings = request.app.state.settings
    mon = _monitor(request)
    if not settings.mock or not mon:
        raise HTTPException(404)
    if not mon.mock_set(name, awake):
        raise HTTPException(404, "unknown camera")
    await mon.tick()
    return {"ok": True}


# ---- setup (phone settings page, PIN) ----------------------------------------------------------
@router.get("/api/cameras/setup")
async def cameras_setup_get(request: Request):
    from .globe import script_status
    from .manage import require_pin

    require_pin(request)
    settings: Settings = request.app.state.settings
    secrets = read_secrets(settings)
    info = {"installed": False, "version": ""} if settings.mock else await asyncio.to_thread(script_status, SCRIPT, {"installed": installed(), "version": version()})
    svc = service(settings).status()
    mon = _monitor(request)
    return {**info, "service_running": svc["running"], "autostart": svc["enabled"], "bridge_ok": bool(mon and mon.bridge_ok),
            "install": request.app.state.camera_install.summary(), "popup_seconds": popup_seconds(settings),
            "cameras": [{**{k: v for k, v in c.items() if k != "slug"}, "slug": c["slug"], "password_set": bool(secrets.get(c["slug"]))} for c in camera_list(settings)]}


@router.put("/api/cameras/setup")
async def cameras_setup_put(request: Request):
    from .main import reload_sources
    from .manage import require_pin, write_config

    require_pin(request)
    settings: Settings = request.app.state.settings
    body = await request.json()
    section, secrets, errors = validate(body or {}, read_secrets(settings))
    if errors:
        return JSONResponse({"ok": False, "errors": errors}, status_code=422)
    await asyncio.to_thread(write_secrets, settings, secrets)
    await asyncio.to_thread(write_config, settings.config_path, {"cameras": section})
    settings = await reload_sources(request.app)
    if settings.mock:
        message = "Cameras saved (mock: the bridge is not started)."
    else:
        try:
            message = await asyncio.to_thread(apply, settings)
        except RuntimeError as exc:
            message = f"Cameras saved, but the bridge could not be started: {exc}"
    return {"ok": True, "message": message, "count": len(section["list"])}


@router.post("/api/cameras/install")
async def cameras_install(request: Request):
    """Build the camera bridge in the background (deploy/cameras.sh install)."""
    from .manage import require_pin

    require_pin(request)
    installer = request.app.state.camera_install
    try:
        installer.begin()
    except RuntimeError as exc:
        raise HTTPException(409, str(exc))
    return {"ok": True, "message": "Building the camera bridge. It takes 5 to 10 minutes; the log below shows progress.", "install": installer.summary()}
