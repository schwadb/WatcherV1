"""Watcher Dashboard server: serves the page and keeps every data source fresh in the background.

Run:  uvicorn app.main:app --host 0.0.0.0 --port 8080
"""
from __future__ import annotations

import asyncio
from datetime import datetime
import hashlib
import json
import logging
import re
import time
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import auth, backup, cameras, globe, health, manage, mock, tunnel
from .pages import page_response, tv_script_response
from .cache import SourceCache, describe, first_wait, next_interval, refresh_once, run_poller
from .config import Settings, load_settings
from .sources import album as album_src
from .sources import alerts as alerts_src
from .sources import calendar as calendar_src
from .sources import news as news_src
from .sources import packages as packages_src
from .sources import photos as photos_src
from .screen import DisplayState, display_scheduler
from .sources import radar as radar_src
from .sources import roads as roads_src
from .sources import spotify as spotify_src
from .sources import sports as sports_src
from .sources import stocks as stocks_src
from .sources import markets as markets_src
from .sources import weather as weather_src

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("dashboard")
# The web library would otherwise write the full address of every request into the log, and those
# addresses carry keys: the stock key, private calendar links, the shared album's link.
for _noisy in ("httpx", "httpcore"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
STARTED = time.time()
_PHOTO_ID = re.compile(r"^[0-9a-f]{20}\.jpg$")


FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
PERSISTED_SOURCES = ("weather", "alerts", "stocks", "sports", "calendar", "news", "markets")  # not radar (frame links expire), photos, nowplaying


def build_sources(settings: Settings, client: httpx.AsyncClient) -> dict[str, tuple[SourceCache, object]]:
    """Wire each source to its cache and fetch function (real or mock)."""
    minutes = settings.minutes
    if settings.mock:
        fetchers = {
            "weather": partial(mock.weather, settings),
            "alerts": partial(mock.alerts, settings),
            "radar": partial(mock.radar, settings),
            "roads": partial(mock.roads, settings),
            "stocks": partial(mock.stocks, settings),
            "calendar": partial(mock.calendar, settings),
            "news": partial(mock.news, settings),
            "sports": partial(mock.sports, settings),
            "nowplaying": partial(mock.nowplaying, settings),
        }
    else:
        fetchers = {
            "weather": partial(weather_src.fetch, client, settings),
            "alerts": partial(alerts_src.fetch, client, settings),
            "radar": partial(radar_src.fetch, client, settings),
            "roads": partial(roads_src.fetch, client, settings),
            "stocks": partial(stocks_src.fetch, client, settings),
            "calendar": partial(calendar_src.fetch, client, settings),
            "news": partial(news_src.fetch, client, settings),
            "sports": partial(sports_src.fetch, client, settings),
            "nowplaying": partial(spotify_src.fetch, client, settings),
        }
    fetchers["photos"] = partial(photos_src.fetch, settings)
    if settings.panel("todo"):  # packages share the to-do panel
        fetchers["packages"] = partial(packages_src.fetch, None, settings, FIXTURES / "track17.json") if settings.mock else partial(packages_src.fetch, client, settings)
    if "markets" in ((settings.cfg.get("pages") or {}).get("list") or []) and markets_src.symbols(settings):
        fetchers["markets"] = partial(markets_src.mock_fetch, settings, FIXTURES / "markets") if settings.mock else partial(markets_src.fetch, client, settings)
    if not settings.mock and settings.panel("photos") and settings.cfg["photos"].get("art", True):
        from .sources import art as art_src

        fetchers["art"] = partial(art_src.refresh, client, settings)

    if not settings.mock and album_src.token_of(settings):  # photos from an iCloud shared album
        fetchers["album"] = partial(album_src.sync, client, settings)

    # Optional sources: skip entirely when the panel is off or nothing is configured.
    if not (settings.panel("alerts") and settings.cfg["weather"].get("alerts", True)):
        fetchers.pop("alerts")
    if not (settings.panel("sports") and sports_src.teams(settings)):
        fetchers.pop("sports")
    if not (settings.panel("nowplaying") and str((settings.cfg.get("now_playing") or {}).get("provider", "off")).lower() == "spotify"):
        fetchers.pop("nowplaying")
    for name in ("radar", "stocks", "calendar", "news", "photos"):
        if not settings.panel(name):
            fetchers.pop(name, None)
    if "radar" not in fetchers or roads_src.show(settings) == "off":  # the road lines are drawn on the radar map
        fetchers.pop("roads", None)
    if "photos" not in fetchers:
        fetchers.pop("album", None)

    intervals = {
        "weather": lambda: minutes("weather") * 60,
        "alerts": lambda: minutes("weather", "alerts_refresh_minutes") * 60,
        "radar": lambda: minutes("radar") * 60,
        "roads": lambda: roads_src.REFRESH_MINUTES * 60.0,
        "stocks": lambda: stocks_src.interval_seconds(settings),
        "calendar": lambda: minutes("calendar") * 60,
        "news": lambda: minutes("news") * 60,
        "photos": lambda: minutes("photos", "rescan_minutes") * 60,
        "sports": lambda: sports_src.refresh_minutes(settings) * 60,
        "nowplaying": lambda: 60.0,
        "art": lambda: 24 * 3600.0,
        "packages": lambda: packages_src.REFRESH_MINUTES * 60.0,
        "markets": lambda: markets_src.interval_seconds(settings),
        "album": lambda: album_src.REFRESH_MINUTES * 60.0,
    }
    sources = {name: (SourceCache(name, intervals[name]), fetchers[name]) for name in fetchers}
    for name in PERSISTED_SOURCES:  # remembered across restarts so a reboot shows last night's data, not "no data"
        if name in sources and not settings.mock:
            sources[name][0].persist_path = settings.cache_dir / "sources" / f"{name}.json"
    if "markets" in sources:  # the snapshot may be reused after a restart or settings save, so it needs its cache
        m_cache, m_fetch = sources["markets"]
        sources["markets"] = (m_cache, partial(m_fetch, cache=m_cache))
        m_cache.max_age = lambda: markets_src.max_age_seconds(settings)  # the wait for the next snapshot is not its age limit
    if "alerts" in sources:  # a saved warning must not outlive its end time
        sources["alerts"][0].live = alerts_src.current
    if "roads" in sources:  # with the internet down, this morning's snow must not stay on the map as "now"
        sources["roads"][0].live = roads_src.current
    if "stocks" in sources:  # the wait is cut short at the bell, so judge "out of date" by the plain refresh time
        sources["stocks"][0].max_age = lambda: 3 * 60 * float(settings.cfg["stocks"]["refresh_minutes_open" if stocks_src.market_open() else "refresh_minutes_closed"])
    if "album" in sources:  # new album photos should reach the slideshow straight away, not at the next scan
        a_cache, a_fetch = sources["album"]
        p_cache, p_fetch = sources["photos"]

        async def album_then_scan() -> dict:
            result = await a_fetch()
            if result.get("added") or result.get("removed"):
                asyncio.create_task(refresh_once(p_cache, p_fetch), name="photos-after-album")
            return result

        sources["album"] = (a_cache, album_then_scan)
        a_cache.interval = lambda: album_src.interval_seconds(a_cache)
    if "sports" in sources:  # poll faster while a game is live
        cache = sources["sports"][0]
        cache.interval = lambda: sports_src.interval_seconds(settings, cache)
    if "nowplaying" in sources:  # poll fast while music plays, slowly when idle
        np_cache = sources["nowplaying"][0]
        np_cache.interval = lambda: spotify_src.interval_seconds(settings, np_cache)
    return sources


async def reapply_audio_output(settings: Settings) -> None:
    """Put the sound back where the user chose it (jack sensing on some machines flips it to the internal speaker)."""
    choice = settings.cfg.get("audio") or {}
    if settings.mock or not choice.get("card"):
        return
    from . import audio

    try:
        await asyncio.to_thread(audio.select_output, str(choice["card"]), str(choice["profile"]), str(choice.get("port") or ""))
        log.info("audio: output set to %s", choice.get("port") or choice.get("profile"))
    except Exception as exc:  # noqa: BLE001 - never block start-up over sound
        log.warning("audio: could not re-apply the saved output: %s", exc)


# Which settings each source depends on. After a save, a source whose settings did not change keeps its
# data and its place in the queue, so saving one card does not make the dashboard re-ask every service.
COMMON_SETTINGS = ("location", "units", "clock", "panels", "pages")
SOURCE_SETTINGS = {
    "weather": ("weather",), "alerts": ("weather",), "radar": ("radar",), "roads": ("roads",), "stocks": ("stocks",),
    "calendar": ("calendars", "calendar", "countdowns"), "news": ("news",), "photos": ("photos",), "art": ("photos",),
    "sports": ("sports",), "nowplaying": ("now_playing",), "packages": ("todo",), "markets": ("markets",), "album": ("photos",),
}
SOURCE_KEYS = {"stocks": ("finnhub_key",), "calendar": ("ics_url",), "nowplaying": ("spotify_client_id",), "packages": ("track17_key",)}


def source_signature(name: str, settings: Settings) -> str:
    """A fingerprint of everything in the settings that this source reads."""
    parts = {section: settings.cfg.get(section) for section in COMMON_SETTINGS + SOURCE_SETTINGS.get(name, ())}
    keys = [getattr(settings, key, "") for key in SOURCE_KEYS.get(name, ())]
    text = json.dumps([parts, keys, settings.mock], sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()


def carry_over(sources: dict, previous: dict | None, signatures: dict[str, str], old_signatures: dict[str, str], now: float | None = None) -> dict[str, float]:
    """Give each rebuilt source the data its predecessor had. Returns how long each may wait before fetching again."""
    now = now if now is not None else time.time()
    delays: dict[str, float] = {}
    for name, (cache, _) in sources.items():
        old = (previous or {}).get(name)
        if old is None or old[0].data is None:
            continue
        before = old[0]
        cache.data, cache.fetched_at, cache.error = before.data, before.fetched_at, before.error
        if signatures.get(name) != old_signatures.get(name):
            continue  # its settings changed: fetch straight away
        cache.failures, cache.offline, cache.last_attempt = before.failures, before.offline, before.last_attempt
        cache.rate_limited, cache.retry_after = before.rate_limited, before.retry_after
        if cache.error and cache.rate_limited and cache.last_attempt:  # still asked to slow down: keep waiting
            delays[name] = max(0.0, next_interval(cache) - (now - cache.last_attempt))
        else:
            delays[name] = first_wait(cache, now)
    return delays


def launch_sources(app: FastAPI, settings: Settings, sources: dict, delays: dict[str, float] | None = None) -> None:
    """Make these sources the live ones and start their refresh loops. Nothing in here waits or can fail half-way."""
    delays = delays or {}
    app.state.settings = settings
    app.state.sources = sources
    app.state.signatures = {name: source_signature(name, settings) for name in sources}
    app.state.tasks = [
        asyncio.create_task(run_poller(cache, fetch, wait_network=not settings.mock and name != "photos", first_delay=delays.get(name, 0.0)), name=f"poll-{name}")
        for name, (cache, fetch) in sources.items()
    ]


async def start_sources(app: FastAPI, settings: Settings) -> None:
    """First start: build the sources, show what was saved before the restart, begin refreshing."""
    asyncio.create_task(reapply_audio_output(settings), name="audio-reapply")
    sources = build_sources(settings, app.state.client)
    for name, (cache, _) in sources.items():
        if cache.load_persisted():
            log.info("%s: showing saved data from %s until the first fetch", name, datetime.fromtimestamp(cache.fetched_at).strftime("%b %d %H:%M"))
    app.state.auth.sessions.set_pin(settings.pin)
    launch_sources(app, settings, sources)


async def stop_sources(app: FastAPI) -> None:
    tasks = getattr(app.state, "tasks", [])
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    app.state.tasks = []


async def reload_sources(app: FastAPI) -> Settings:
    """Apply edited config.yaml / .env without restarting the process.

    The new set-up is built completely before the old one is stopped. If the new settings can't be used,
    the dashboard carries on with the ones it had and says so on the settings page; this never raises.
    """
    async with app.state.reload_lock:
        current: Settings = app.state.settings
        previous = app.state.sources
        try:
            settings = load_settings(override_env=True, version=current.version + 1)
            sources = build_sources(settings, app.state.client)
            signatures = {name: source_signature(name, settings) for name in sources}
        except Exception as exc:  # noqa: BLE001 - keep the screen running on the settings it had
            log.exception("settings: the new settings could not be applied; still using the previous ones")
            app.state.reload_problem = f"The last change could not be applied ({describe(exc)}). The dashboard is still running on the settings it had before."
            return current
        app.state.reload_problem = ""
        for problem in settings.errors:
            log.warning(problem)
        delays = carry_over(sources, previous, signatures, getattr(app.state, "signatures", {}))
        await stop_sources(app)
        try:
            app.state.auth.sessions.set_pin(settings.pin)  # a changed PIN signs everyone out
        except Exception:  # noqa: BLE001 - the refresh loops below must start whatever happens here
            log.exception("settings: could not update the PIN sign-ins")
        launch_sources(app, settings, sources, delays)
        log.info("settings reloaded (version %d); %d of %d sources kept their place in the queue", settings.version,
                 sum(1 for d in delays.values() if d > 0), len(sources))
        return settings


async def globe_installed(app: FastAPI, code: int) -> None:
    """After a successful install: start the globe as a user service and show its button on the TV."""
    installer = app.state.globe_install
    if code != 0:
        installer.lines.append("[globe] the install did not finish; see the lines above")
        return
    settings = app.state.settings
    port = int((settings.cfg.get("globe") or {}).get("port") or globe.DEFAULT_PORT)
    if settings.mock:
        installer.lines.append("[globe] (mock) the globe would be started now")
    else:
        try:
            installer.lines.append("[globe] " + await asyncio.to_thread(globe.start, None, port))
        except (ValueError, RuntimeError) as exc:
            installer.lines.append(f"[globe] could not start it: {exc}")
    if not (settings.cfg.get("globe") or {}).get("enabled"):
        await asyncio.to_thread(manage.write_config, settings.config_path, {"globe": {"enabled": True}})
        await reload_sources(app)
        installer.lines.append("[globe] the Globe button is now on the TV's menu")


async def cameras_installed(app: FastAPI, code: int) -> None:
    """After the camera bridge is built: write its config and start it when cameras are set up."""
    installer = app.state.camera_install
    if code != 0:
        installer.lines.append("[cameras] the build did not finish; see the lines above")
        return
    settings = app.state.settings
    if settings.mock:
        installer.lines.append("[cameras] (mock) the bridge would be started now")
        return
    try:
        installer.lines.append("[cameras] " + await asyncio.to_thread(cameras.apply, settings))
    except RuntimeError as exc:
        installer.lines.append(f"[cameras] could not start it: {exc}")


async def tunnel_installed(app: FastAPI, code: int) -> None:
    """After cloudflared is in place: start the tunnel as a user service when a token is known."""
    installer = app.state.tunnel_install
    if code != 0:
        installer.lines.append("[tunnel] the install did not finish; see the lines above")
        return
    settings = app.state.settings
    if not settings.tunnel_token:
        installer.lines.append("[tunnel] cloudflared is ready; paste the tunnel token and press Install & start again")
        return
    if settings.mock:
        installer.lines.append("[tunnel] (mock) the tunnel would be started now")
        return
    try:
        installer.lines.append("[tunnel] " + await asyncio.to_thread(tunnel.start, settings.tunnel_token))
    except (ValueError, RuntimeError) as exc:
        installer.lines.append(f"[tunnel] could not start it: {exc}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = load_settings()
    for problem in settings.errors:
        log.warning(problem)
    log.info("mock mode: %s | photos: %s | port: %s", settings.mock, settings.photo_dir, settings.cfg["server"]["port"])
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    manage.keep_private(settings.data_dir, 0o700)  # notes, messages, sign-ins and saved keys: this account only
    manage.keep_private(settings.root / ".env")
    manage.keep_private(settings.data_dir / "spotify.json")
    app.state.auth = auth.Auth(settings.data_dir, settings.pin)
    app.state.client = httpx.AsyncClient(headers={"User-Agent": "Mozilla/5.0 (compatible; WatcherDashboard/1.0)"})
    app.state.reload_lock = asyncio.Lock()
    app.state.save_lock = asyncio.Lock()   # one settings save at a time
    app.state.reload_problem = ""
    app.state.sources = {}
    app.state.display = DisplayState()
    app.state.spotify_pending = {}
    app.state.globe_install = globe.Installer(settings.mock)
    app.state.globe_install.on_done = partial(globe_installed, app)
    app.state.tunnel_install = globe.Installer(settings.mock, ["bash", str(tunnel.SCRIPT), "install"], ("[tunnel] downloading cloudflared (mock)", "[tunnel] installed cloudflared (mock)"))
    app.state.tunnel_install.on_done = partial(tunnel_installed, app)
    app.state.camera_install = globe.Installer(settings.mock, ["bash", str(cameras.SCRIPT), "install"], ("[cameras] downloading the .NET 10 build tools (mock)", "[cameras] building the bridge (mock)", "[cameras] installed Neolink.NET (mock)"))
    app.state.camera_install.on_done = partial(cameras_installed, app)
    app.state.camera_monitor = cameras.Monitor(app.state, app.state.client, FIXTURES / "cameras")
    camera_task = asyncio.create_task(app.state.camera_monitor.run(), name="camera-monitor")
    app.state.code_version = await asyncio.to_thread(manage._git_head)  # which code this run started from
    app.state.backup = backup.BackupState()
    app.state.health = health.Monitor(app)
    await start_sources(app, settings)
    helpers = [
        asyncio.create_task(display_scheduler(app), name="display-scheduler"), camera_task,
        asyncio.create_task(backup.scheduler(app), name="backup-scheduler"),
        asyncio.create_task(app.state.health.run(), name="health-monitor"),
    ]
    try:
        yield
    finally:
        for task in helpers:
            task.cancel()
        await asyncio.gather(*helpers, return_exceptions=True)
        await stop_sources(app)
        await app.state.client.aclose()


app = FastAPI(title="Watcher Dashboard", lifespan=lifespan)
app.state.started = STARTED
app.include_router(manage.router)  # literal routes first; the /api/{name} catch-all below comes last
app.include_router(cameras.router)
app.include_router(backup.router)
app.include_router(health.router)
app.include_router(album_src.router)
app.add_middleware(
    globe.GlobeProxy, client_getter=lambda: app.state.client,
    port_getter=lambda: int((app.state.settings.cfg.get("globe") or {}).get("port") or globe.DEFAULT_PORT),
)  # http://globe.localhost:<port>/ shows God's Eye View inside the TV page
app.add_middleware(auth.Guard, state=app.state)  # added last, so it runs first: nothing is reached before it agrees


def _cache(name: str) -> SourceCache:
    try:
        return app.state.sources[name][0]
    except (AttributeError, KeyError) as exc:
        raise HTTPException(404, f"unknown source {name}") from exc


@app.get("/api/config")
async def api_config():
    # "started" changes when the server restarts (an update), so the TV knows to load the new page
    return {**app.state.settings.public(), "started": round(STARTED)}


@app.get("/api/health")
async def api_health():
    sources = {name: cache.summary() for name, (cache, _) in app.state.sources.items()}
    return {
        "ok": all(s["ok"] for s in sources.values()),
        "uptime_seconds": round(time.time() - STARTED),
        "config_version": app.state.settings.version,
        "sources": sources,
    }


# NOTE: literal /api/... routes must be declared above this catch-all or they are swallowed by it.
@app.get("/api/{name}")
async def api_source(name: str):
    return JSONResponse(_cache(name).envelope())


@app.post("/api/{name}/refresh")
async def api_refresh(name: str):
    """Force a refresh now (handy after adding photos or changing .env)."""
    if name not in app.state.sources:
        raise HTTPException(404, f"unknown source {name}")
    cache, fetch = app.state.sources[name]
    await refresh_once(cache, fetch)
    return JSONResponse(cache.envelope())


_ART_ID = re.compile(r"^(?:[a-z]{3}-)?[0-9]{1,9}\.jpg$")


@app.get("/art/{filename}")
async def art_image(filename: str):
    if not _ART_ID.match(filename):
        raise HTTPException(404)
    path = app.state.settings.cache_dir / "art" / filename
    if not path.exists():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=604800"})


@app.get("/photos/{filename}")
async def photo(filename: str):
    if not _PHOTO_ID.match(filename):
        raise HTTPException(404)
    path = app.state.settings.cache_dir / filename
    if not path.exists():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/")
async def index():
    return page_response("index.html")


@app.get("/sw.js")
async def service_worker():
    """The TV page's safety net (static/sw.js). It has to be served from the top folder to cover the whole page."""
    return FileResponse(STATIC_DIR / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/static/app.js")
async def tv_page_script(request: Request):
    """The TV page's script, joined from the parts in static/tv/ (see app/pages.py)."""
    return tv_script_response(request)


class FreshStaticFiles(StaticFiles):
    """Static files are always re-checked by the browser (ETag keeps it cheap), so an update shows up on the next load."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


app.mount("/static", FreshStaticFiles(directory=STATIC_DIR), name="static")
