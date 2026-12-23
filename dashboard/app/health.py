"""Watching the dashboard: is the TV page alive, are the helpers running, is the data fresh, did the backup work.

Once a minute everything is checked. What is wrong is listed on the phone's settings page (a banner on every
tab) and, when a push topic is set, sent to the phone through ntfy. If the TV's browser window is open but
the page inside it has stopped answering, the window is closed and opened again (a few times a day at most).

Nothing personal is ever sent in a push: only a short line such as "The TV page stopped answering".
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import secrets
import shutil
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from . import auth, backup, cameras, tunnel
from .cache import describe
from .config import DEFAULTS, Settings
from .screen import close_dashboard, dashboard_window_running, launch_dashboard

log = logging.getLogger("dashboard")
router = APIRouter()

CHECK_SECONDS = 60
BEAT_SECONDS = 60             # how often the TV page says "still here"
SILENT_SECONDS = 6 * 60       # no word from an open TV page for this long = it is stuck
GONE_SECONDS = 3 * 60         # the window that should be open has been missing this long
RESTART_GAP = 10 * 60         # wait at least this long between two restarts of the window
RESTARTS_PER_DAY = 3
PUSH_AFTER = 10 * 60          # a problem must last this long before the phone is told
PUSH_AGAIN = 12 * 3600        # ...and is not repeated sooner than this
HELPER_GRACE = 10 * 60        # tunnel / camera bridge may be down this long (they restart themselves)
SOURCE_GRACE = 2 * 3600       # data may be this old before it is called a problem
LOW_DISK_GB = 1.0
TOPIC = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
LABELS = {"weather": "The weather", "alerts": "Weather alerts", "radar": "The radar", "roads": "The road conditions", "stocks": "Stocks", "calendar": "The calendar",
          "news": "The news", "sports": "Sports", "markets": "The Markets page", "photos": "The photo scan", "packages": "Package tracking",
          "nowplaying": "Now playing", "art": "The art prints", "album": "The shared photo album"}
QUIET_SOURCES = {"nowplaying", "art"}  # their gaps are normal (nothing playing, a once-a-day fetch)


@dataclass
class TvState:
    last_beat: float = 0.0             # last "still here" from the TV's own browser
    page: str = ""
    want_window: bool | None = None    # None = not known yet (nobody has opened or closed it since the start)
    gone_since: float = 0.0            # when the wanted window was first seen missing
    quiet_until: float = 0.0           # don't judge the page before this (the screen was just switched on)
    restarts: list[float] = field(default_factory=list)
    last_action: str = ""

    def summary(self, now: float) -> dict[str, Any]:
        return {"last_beat_seconds": round(now - self.last_beat) if self.last_beat else None, "page": self.page,
                "restarts_today": len([t for t in self.restarts if now - t < 86400]), "last_action": self.last_action}


def options(settings: Settings) -> dict[str, Any]:
    return {**DEFAULTS["health"], **(settings.cfg.get("health") or {})}


def ago(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 90 * 60:
        return f"{max(1, seconds // 60)} minutes"
    if seconds < 36 * 3600:
        return f"{round(seconds / 3600)} hours"
    return f"{round(seconds / 86400)} days"


# ---- deciding what is wrong (pure: given the facts, returns the list) -------------------------------
def watchdog_action(now: float, started: float, tv: TvState, window_running: bool, screen_mode: str, enabled: bool) -> str | None:
    """"relaunch" (the window is open but the page is stuck), "launch" (the window should be open and is not), or None."""
    if not enabled or now - started < SILENT_SECONDS or screen_mode == "off" or now < tv.quiet_until:
        return None
    recent = [t for t in tv.restarts if now - t < 86400]
    if len(recent) >= RESTARTS_PER_DAY or (recent and now - max(recent) < RESTART_GAP):
        return None
    if window_running:
        return "relaunch" if now - max(tv.last_beat, started) > SILENT_SECONDS else None
    if tv.want_window and tv.gone_since and now - tv.gone_since > GONE_SECONDS:
        return "launch"
    return None


def find_problems(facts: dict[str, Any]) -> list[dict[str, str]]:
    """What needs a look, most important first. Each is {"key", "text"}; keys stay the same while a problem lasts."""
    now, uptime = facts["now"], facts["uptime"]
    out: list[dict[str, str]] = []
    tv = facts.get("tv") or {}
    if uptime > SILENT_SECONDS and tv.get("screen_mode") != "off":
        if tv.get("window_running") and now - max(tv.get("last_beat") or 0, facts["started"]) > SILENT_SECONDS:
            text = "The TV's browser is open but the dashboard page inside it has stopped answering."
            if tv.get("restarts_today", 0) >= RESTARTS_PER_DAY:
                text += f" It was restarted {RESTARTS_PER_DAY} times today without luck; try Restart dashboard, or reboot the computer."
            out.append({"key": "tv", "text": text})
        elif tv.get("want_window") and not tv.get("window_running") and tv.get("gone_since") and now - tv["gone_since"] > GONE_SECONDS:
            out.append({"key": "tv", "text": "The dashboard window on the TV has closed and could not be opened again."})
    if facts.get("settings_problem"):
        out.append({"key": "settings", "text": str(facts["settings_problem"])})
    sources = facts.get("sources") or {}
    stuck = {n: s for n, s in sources.items() if n not in QUIET_SOURCES and s.get("error") and s.get("age") is not None and s.get("stale") and s["age"] > SOURCE_GRACE}
    offline = [n for n, s in stuck.items() if s.get("offline")]
    if offline and len(offline) >= max(2, len(stuck)):
        out.append({"key": "internet", "text": f"No internet connection: nothing has updated for {ago(min(stuck[n]['age'] for n in offline))}."})
    else:
        for name, s in sorted(stuck.items()):
            reason = "no internet connection" if s.get("offline") else str(s.get("error") or "")[:140]
            out.append({"key": f"source-{name}", "text": f"{LABELS.get(name, name.capitalize())} has not updated for {ago(s['age'])} ({reason})."})
    tun = facts.get("tunnel") or {}
    if tun.get("enabled") and tun.get("down_for", 0) > HELPER_GRACE:
        out.append({"key": "tunnel", "text": f"Remote access is set up but the tunnel has not been connected for {ago(tun['down_for'])}."})
    cam = facts.get("cameras") or {}
    if cam.get("count") and cam.get("down_for", 0) > HELPER_GRACE:
        out.append({"key": "cameras", "text": f"The camera bridge has not answered for {ago(cam['down_for'])}, so camera pictures are not updating."})
    bk = facts.get("backup") or {}
    if bk.get("enabled"):
        if bk.get("last_ok") is False:
            out.append({"key": "backup", "text": str(bk.get("last_message") or "The last backup failed.")})
        elif bk.get("newest_age") is not None and bk["newest_age"] > 3 * 86400:
            out.append({"key": "backup", "text": f"No backup has been made for {ago(bk['newest_age'])}."})
    free = facts.get("disk_free_gb")
    if free is not None and free < LOW_DISK_GB:
        out.append({"key": "disk", "text": f"The disk is nearly full ({free:.1f} GB left). Old photos or downloads may need clearing."})
    return out


def push_plan(problems: list[dict[str, str]], first_seen: dict[str, float], pushed: dict[str, float], now: float) -> tuple[list[dict[str, str]], bool]:
    """(problems to tell the phone about now, whether to say "all clear")."""
    keys = {p["key"] for p in problems}
    send = [p for p in problems if now - first_seen.get(p["key"], now) >= PUSH_AFTER and now - pushed.get(p["key"], 0) >= PUSH_AGAIN]
    all_clear = bool(pushed) and not keys
    return send, all_clear


# ---- the monitor ------------------------------------------------------------------------------
class Monitor:
    def __init__(self, app):
        self.app = app
        self.tv = TvState()
        self.problems: list[dict[str, Any]] = []
        self.first_seen: dict[str, float] = {}
        self.pushed: dict[str, float] = {}
        self.down_since: dict[str, float] = {}   # "tunnel" / "cameras": when it was first seen down
        self.checked_at = 0.0
        self.push_log: list[dict[str, Any]] = []  # the last few pushes (mock mode keeps them here instead of sending)
        self.last_push_error = ""

    @property
    def settings(self) -> Settings:
        return self.app.state.settings

    # -- the TV page --
    def beat(self, page: str) -> None:
        self.tv.last_beat = time.time()
        self.tv.page = page[:40]
        self.tv.want_window = True
        self.tv.gone_since = 0.0

    def window_wanted(self, wanted: bool) -> None:
        """The family chose Desktop (False) or asked for the dashboard (True)."""
        self.tv.want_window = wanted
        self.tv.gone_since = 0.0
        if wanted:
            self.tv.quiet_until = time.time() + SILENT_SECONDS  # give the new window time to load

    def _down_for(self, key: str, up: bool, now: float) -> float:
        if up:
            self.down_since.pop(key, None)
            return 0.0
        return now - self.down_since.setdefault(key, now)

    async def facts(self, now: float | None = None) -> dict[str, Any]:
        now = now if now is not None else time.time()
        settings, state = self.settings, self.app.state
        started = getattr(state, "started", now)
        window = await dashboard_window_running()
        if window:
            self.tv.gone_since = 0.0
        elif self.tv.want_window and not self.tv.gone_since:
            self.tv.gone_since = now
        screen_mode = state.display.mode
        if screen_mode == "off":
            self.tv.quiet_until = now + SILENT_SECONDS
        sources = {}
        for name, (cache, _) in list(state.sources.items()):
            sources[name] = {"age": cache.age_seconds, "stale": cache.stale, "error": cache.error, "offline": cache.offline}
        tun = {"enabled": False}
        if not settings.mock:
            svc = await asyncio.to_thread(tunnel.status)
            if svc.get("enabled"):
                up = bool(svc.get("running")) and await tunnel.connected()
                tun = {"enabled": True, "down_for": self._down_for("tunnel", up, now)}
        cam_count = len(cameras.camera_list(settings))
        mon = getattr(state, "camera_monitor", None)
        cam = {"count": cam_count, "down_for": self._down_for("cameras", not cam_count or bool(mon and mon.bridge_ok), now)}
        bstate: backup.BackupState = state.backup
        bopts = backup.options(settings)
        newest_age = None
        if bopts.get("enabled"):
            found = await asyncio.to_thread(backup.list_backups, backup.folder(settings))
            if found:
                try:
                    made = datetime.fromisoformat(found[0]["made"]).replace(tzinfo=ZoneInfo(settings.timezone))
                    newest_age = now - made.timestamp()
                except (ValueError, KeyError):
                    newest_age = None
            elif now - started > 2 * 86400:
                newest_age = now - started
        try:
            free = round(shutil.disk_usage(settings.root).free / 1e9, 2)
        except OSError:
            free = None
        return {
            "now": now, "started": started, "uptime": now - started,
            "tv": {"window_running": window, "last_beat": self.tv.last_beat, "want_window": self.tv.want_window, "gone_since": self.tv.gone_since,
                   "screen_mode": screen_mode, "restarts_today": len([t for t in self.tv.restarts if now - t < 86400])},
            "settings_problem": getattr(state, "reload_problem", "") or "",
            "sources": sources, "tunnel": tun, "cameras": cam,
            "backup": {"enabled": bool(bopts.get("enabled")), "last_ok": bstate.last_ok, "last_message": bstate.last_message, "newest_age": newest_age},
            "disk_free_gb": free,
        }

    async def check(self, now: float | None = None) -> list[dict[str, Any]]:
        """One round: look, restart the TV window if it is stuck, update the list, tell the phone."""
        now = now if now is not None else time.time()
        facts = await self.facts(now)
        settings = self.settings
        action = watchdog_action(now, facts["started"], self.tv, facts["tv"]["window_running"], facts["tv"]["screen_mode"], bool(options(settings).get("watchdog")))
        if action and (not settings.mock or os.environ.get("DASHBOARD_WINDOW_FAKE")):
            await self.restart_window(action, now)
            facts["tv"]["restarts_today"] = len([t for t in self.tv.restarts if now - t < 86400])
        found = find_problems(facts)
        keys = {p["key"] for p in found}
        self.first_seen = {k: v for k, v in self.first_seen.items() if k in keys}
        for p in found:
            p["since"] = self.first_seen.setdefault(p["key"], now)
        self.problems, self.checked_at = found, now
        send, all_clear = push_plan(found, self.first_seen, self.pushed, now)
        if send:
            if await self.push("Dashboard needs a look", " ".join(p["text"] for p in send), urgent=True):
                for p in send:
                    self.pushed[p["key"]] = now
        elif all_clear:
            await self.push("Dashboard is OK again", "Everything that was reported is working again.")
            self.pushed = {}
        self.pushed = {k: v for k, v in self.pushed.items() if k in keys} if keys else self.pushed
        return found

    async def restart_window(self, action: str, now: float) -> None:
        port = int(self.settings.cfg["server"]["port"])
        self.tv.restarts.append(now)
        self.tv.restarts = [t for t in self.tv.restarts if now - t < 86400]
        if action == "relaunch":
            await close_dashboard()
            await asyncio.sleep(0 if os.environ.get("DASHBOARD_WINDOW_FAKE") else 3)
        ok, note = await launch_dashboard(port)
        self.tv.quiet_until = now + SILENT_SECONDS
        self.tv.gone_since = 0.0
        self.tv.last_action = f"{datetime.fromtimestamp(now, ZoneInfo(self.settings.timezone)).strftime('%b %-d %-I:%M %p')}: " + (
            "the TV page had stopped answering, so its window was closed and opened again" if action == "relaunch" else "the dashboard window was missing, so it was opened again") + ("" if ok else f" (that failed: {note})")
        log.warning("health: %s", self.tv.last_action)

    async def push(self, title: str, text: str, urgent: bool = False) -> bool:
        """Send one line to the phone through ntfy. True when it went (or when no topic is set, so nothing is owed)."""
        opts = options(self.settings)
        topic = str(opts.get("ntfy_topic") or "")
        if not TOPIC.match(topic):
            return True
        entry = {"at": time.time(), "title": title, "text": text[:500]}
        self.push_log = (self.push_log + [entry])[-10:]
        if self.settings.mock:
            return True
        try:
            server = push_server(str(opts.get("ntfy_server") or ""))
            client: httpx.AsyncClient = self.app.state.client
            resp = await client.post(f"{server}/{topic}", content=text[:500].encode("utf-8"),
                                     headers={"Title": title, "Priority": "high" if urgent else "default", "Tags": "tv"}, timeout=15)
            resp.raise_for_status()
            self.last_push_error = ""
            return True
        except Exception as exc:  # noqa: BLE001 - a push that fails must not stop the checking
            self.last_push_error = describe(exc)
            log.warning("health: could not send the push message: %s", self.last_push_error)
            return False

    async def run(self) -> None:
        await asyncio.sleep(45)
        while True:
            try:
                await self.check()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - the watcher must never stop watching
                log.warning("health check: %s", describe(exc))
            await asyncio.sleep(CHECK_SECONDS)

    def summary(self) -> dict[str, Any]:
        now = time.time()
        return {"ok": not self.problems, "problems": [{"key": p["key"], "text": p["text"], "since": p.get("since")} for p in self.problems],
                "checked_at": self.checked_at or None, "tv": self.tv.summary(now)}


def push_server(value: str) -> str:
    """The ntfy server address, checked: https only, a plain host, no path."""
    value = (value or DEFAULTS["health"]["ntfy_server"]).strip().rstrip("/")
    if not re.fullmatch(r"https://[A-Za-z0-9.-]{1,200}(:\d{1,5})?", value):
        raise ValueError("The push server must be an https:// address with no path, like https://ntfy.sh")
    return value


def validate(body: dict[str, Any], settings: Settings) -> tuple[dict[str, Any], list[str]]:
    errors: list[str] = []
    current = options(settings)
    out = {"watchdog": bool(body.get("watchdog", current["watchdog"])),
           "ntfy_topic": str(body.get("ntfy_topic", current["ntfy_topic"]) or "").strip(),
           "ntfy_server": str(body.get("ntfy_server", current["ntfy_server"]) or "").strip() or DEFAULTS["health"]["ntfy_server"]}
    if out["ntfy_topic"] and not TOPIC.match(out["ntfy_topic"]):
        errors.append("The push topic must be 8 to 64 letters, numbers, - or _ (no spaces). Use Make one for me to get a good one.")
    try:
        out["ntfy_server"] = push_server(out["ntfy_server"])
    except ValueError as exc:
        errors.append(str(exc))
    return out, errors


# ---- routes -----------------------------------------------------------------------------------
def _monitor(request: Request) -> Monitor:
    return request.app.state.health


@router.post("/api/tv/heartbeat")
async def tv_heartbeat(request: Request):
    """The TV page says "still here" once a minute. Only the TV's own browser (on this computer) counts."""
    host = request.client.host if request.client else ""
    local = host in ("127.0.0.1", "::1", "localhost") and not auth.is_remote(request.headers)
    if local:
        page = ""
        try:
            body = await request.json()
            page = str(body.get("page") or "") if isinstance(body, dict) else ""
        except Exception:  # noqa: BLE001 - an empty body is fine
            pass
        _monitor(request).beat(page)
    return {"ok": True, "counted": local, "every": BEAT_SECONDS}


@router.get("/api/health/alerts")
async def health_alerts(request: Request):
    """What needs a look right now (shown as a banner on the settings page). No keys or addresses are in here."""
    return _monitor(request).summary()


@router.get("/api/health/settings")
async def health_settings_get(request: Request):
    from .manage import require_pin

    require_pin(request)
    mon = _monitor(request)
    return {**options(request.app.state.settings), **mon.summary(), "push_error": mon.last_push_error,
            "suggested_topic": "watcher-" + secrets.token_urlsafe(12).replace("_", "x").replace("-", "y")}


@router.put("/api/health/settings")
async def health_settings_put(request: Request):
    from .main import reload_sources
    from .manage import require_pin, write_config

    require_pin(request)
    settings: Settings = request.app.state.settings
    body = await request.json()
    clean, errors = validate(body if isinstance(body, dict) else {}, settings)
    if errors:
        return JSONResponse({"ok": False, "errors": errors}, status_code=422)
    async with request.app.state.save_lock:
        await asyncio.to_thread(write_config, settings.config_path, {"health": clean})
        await reload_sources(request.app)
    return {"ok": True, **clean}


@router.post("/api/health/test-push")
async def health_test_push(request: Request):
    from .manage import require_pin

    require_pin(request)
    mon = _monitor(request)
    if not TOPIC.match(str(options(request.app.state.settings).get("ntfy_topic") or "")):
        raise HTTPException(422, "Save a push topic first.")
    if not await mon.push("Dashboard test", "This is a test message from your dashboard. Alerts will arrive like this."):
        raise HTTPException(502, f"The message could not be sent: {mon.last_push_error}")
    return {"ok": True, "message": "Sent. It should arrive on your phone within a few seconds."}


@router.post("/api/health/check")
async def health_check_now(request: Request):
    from .manage import require_pin

    require_pin(request)
    mon = _monitor(request)
    await mon.check()
    return mon.summary()
