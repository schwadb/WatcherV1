"""Shared by every part of the settings API: who may do what, where the saved lists are, and a few names used in more than one place."""
from __future__ import annotations

import math
import logging
import re
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import HTTPException, Request

from .. import auth
from ..config import ROOT, Settings
from ..store import JsonStore

log = logging.getLogger("dashboard")

try:  # iPhone HEIC photos, when the optional package is present
    import pillow_heif

    pillow_heif.register_heif_opener()
    HEIC_SUPPORTED = True
except Exception:  # noqa: BLE001
    HEIC_SUPPORTED = False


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



CLOCK_STYLES = ("classic", "neon", "led", "hud", "rings")
PAGE_KEYS = ("home", "weather", "photos", "family", "sports", "news", "markets")
from ..sources.newsvideo import CHANNELS as _NEWS_CHANNELS  # noqa: E402
NEWS_VIDEO = {"off": "", **{k: v[1] for k, v in _NEWS_CHANNELS.items()}}  # YouTube channel ids of the free 24/7 news streams
