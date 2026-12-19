"""Who may use the dashboard: PIN sign-in, a lockout after wrong tries, and a gate on outside visitors.

Three rules live here:

1. Signing in with the PIN gives the browser a random sign-in token (a cookie). The PIN itself is never stored in
   the browser, and changing the PIN signs everyone out.
2. Wrong PINs are counted. After a few, that visitor must wait, and the wait doubles each time. Many wrong tries
   from anywhere pause PIN entry for everyone (people already signed in are not affected).
3. Anything that arrives through the Cloudflare Tunnel (from outside the house) needs a sign-in, even to look.
   Requests that change something are refused when another website sent them.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import time
from pathlib import Path
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse, RedirectResponse

log = logging.getLogger("dashboard")

COOKIE = "dashboard_session"
SESSION_DAYS = 30
MAX_SESSIONS = 50

FREE_TRIES = 5              # wrong PINs before a visitor has to wait
FIRST_WAIT = 30.0           # seconds; doubles with each further wrong PIN
LONGEST_WAIT = 15 * 60.0
EVERYONE_TRIES = 20         # wrong PINs from anyone within EVERYONE_WINDOW pause PIN entry for all
EVERYONE_WINDOW = 15 * 60.0
EVERYONE_WAIT = 15 * 60.0

MIN_PIN = 4
MIN_PIN_REMOTE = 6          # a short PIN can be guessed from outside even with the waits above

SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
OPEN_REMOTE = ("/manage", "/api/pin", "/api/session", "/favicon.ico")  # what an outside visitor may reach before signing in
PAGES = ("/", "/upload", "/lists")                                       # sent to the sign-in page instead of refused


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def same(a: str, b: str) -> bool:
    """Compare two secrets without leaking, through timing, how much of them matched."""
    return secrets.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def is_remote(headers) -> bool:
    """True when the request came in through the Cloudflare Tunnel, from outside the house."""
    return bool(headers.get("cf-connecting-ip"))


def visitor(conn: HTTPConnection) -> str:
    """Who is asking, for counting wrong PINs: the outside address when there is one, else the device on the Wi-Fi."""
    outside = (conn.headers.get("cf-connecting-ip") or "").strip()[:64]
    return f"out:{outside}" if outside else f"in:{conn.client.host if conn.client else ''}"


def wait_words(seconds: float) -> str:
    if seconds < 90:
        return f"{max(1, round(seconds))} seconds"
    return f"{round(seconds / 60)} minutes"


class Limiter:
    """Counts wrong PINs per visitor and overall, and says how long each must wait."""

    def __init__(self, now=time.monotonic):
        self.now = now
        self.wrong: dict[str, int] = {}
        self.until: dict[str, float] = {}
        self.recent: list[float] = []
        self.everyone_until = 0.0

    def wait(self, who: str) -> float:
        """Seconds this visitor must wait before another try (0 = may try now)."""
        now = self.now()
        return max(0.0, self.until.get(who, 0.0) - now, self.everyone_until - now)

    def failed(self, who: str) -> None:
        now = self.now()
        count = self.wrong[who] = self.wrong.get(who, 0) + 1
        if count >= FREE_TRIES:
            self.until[who] = now + min(LONGEST_WAIT, FIRST_WAIT * 2 ** (count - FREE_TRIES))
        self.recent = [t for t in self.recent if now - t < EVERYONE_WINDOW] + [now]
        if len(self.recent) >= EVERYONE_TRIES:
            self.everyone_until = now + EVERYONE_WAIT
            self.recent = []
            log.warning("sign-in: %d wrong PINs in a short time; PIN entry is paused for %s", EVERYONE_TRIES, wait_words(EVERYONE_WAIT))
        if len(self.wrong) > 5000:  # an attacker cycling addresses must not fill the memory
            self.wrong.clear()
            self.until.clear()

    def succeeded(self, who: str) -> None:
        self.wrong.pop(who, None)
        self.until.pop(who, None)


class Sessions:
    """Sign-in tokens. Only their fingerprints are kept, in data/sessions.json, so a restart keeps people signed in."""

    def __init__(self, path: Path | None, pin: str = ""):
        self.path = path
        self.pin_mark = _hash("pin:" + pin) if pin else ""
        self.tokens: dict[str, float] = {}
        self._load()

    def _load(self) -> None:
        if not self.path or not self.pin_mark:
            return
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(saved, dict) and saved.get("pin") == self.pin_mark and isinstance(saved.get("tokens"), dict):
            now = time.time()
            self.tokens = {str(k): float(v) for k, v in saved["tokens"].items() if isinstance(v, (int, float)) and v > now}

    def _save(self) -> None:
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"pin": self.pin_mark, "tokens": self.tokens}, fh)
            os.replace(tmp, self.path)
        except OSError as exc:
            log.warning("sign-in: could not save sessions: %s", exc)

    def set_pin(self, pin: str) -> None:
        """Called whenever settings load. A different PIN (or none) signs everyone out."""
        mark = _hash("pin:" + pin) if pin else ""
        if mark != self.pin_mark:
            self.pin_mark, self.tokens = mark, {}
            self._save()

    def new(self) -> str:
        token = secrets.token_urlsafe(32)
        now = time.time()
        self.tokens = {k: v for k, v in self.tokens.items() if v > now}
        while len(self.tokens) >= MAX_SESSIONS:
            self.tokens.pop(min(self.tokens, key=self.tokens.get))
        self.tokens[_hash(token)] = now + SESSION_DAYS * 86400
        self._save()
        return token

    def valid(self, token: str) -> bool:
        if not token or not self.pin_mark:
            return False
        return self.tokens.get(_hash(token), 0.0) > time.time()


class Auth:
    def __init__(self, data_dir: Path | None, pin: str = ""):
        self.limiter = Limiter()
        self.sessions = Sessions(data_dir / "sessions.json" if data_dir else None, pin)

    def signed_in(self, conn: HTTPConnection) -> bool:
        return self.sessions.valid(conn.cookies.get(COOKIE, ""))

    def try_pin(self, conn: HTTPConnection, given: str, pin: str) -> tuple[bool, float]:
        """(right?, seconds to wait). While a visitor must wait, even the right PIN is refused."""
        who = visitor(conn)
        wait = self.limiter.wait(who)
        if wait > 0:
            return False, wait
        if given and same(given, pin):
            self.limiter.succeeded(who)
            return True, 0.0
        self.limiter.failed(who)
        log.warning("sign-in: wrong PIN from %s", who)
        return False, self.limiter.wait(who)

    def give_cookie(self, response, conn: HTTPConnection) -> None:
        response.set_cookie(COOKIE, self.sessions.new(), max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax", secure=is_remote(conn.headers))


def cross_site(method: str, headers, public_name: str = "") -> bool:
    """True when a request that changes something was sent by a page on another website.

    Browsers say which page sent a request (Origin). It must be the address this request was sent to: the Host,
    the name a proxy in front of us was asked for, or the public name set under Remote access.
    """
    if method in SAFE_METHODS:
        return False
    origin = (headers.get("origin") or "").strip().lower()
    if not origin:  # not a browser (a script on this computer), or a browser that only sends the newer header
        return (headers.get("sec-fetch-site") or "").lower() == "cross-site"
    if origin == "null":
        return True
    ours = {(headers.get("host") or "").strip().lower(), (headers.get("x-forwarded-host") or "").strip().lower(), public_name.strip().lower()} - {""}
    return urlsplit(origin).netloc not in ours


class Guard:
    """Runs before every request: refuses changes sent by other websites, and outside visitors who haven't signed in."""

    def __init__(self, app, state):
        self.app = app
        self.state = state  # the FastAPI app's state: .auth and .settings appear at start-up

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        refusal = self.refusal(scope, headers)
        if refusal is None:
            return await self.app(scope, receive, send)
        if scope["type"] == "websocket":
            return await send({"type": "websocket.close", "code": 1008})
        await refusal(scope, receive, send)

    def refusal(self, scope, headers):
        method = scope.get("method", "GET")
        settings = getattr(self.state, "settings", None)
        public_name = str(((settings.cfg.get("remote") or {}) if settings is not None else {}).get("hostname") or "")
        if scope["type"] == "http" and cross_site(method, headers, public_name):
            return JSONResponse({"detail": "Refused: this request was sent by a different website."}, status_code=403)
        if not is_remote(headers):
            return None
        path = scope.get("path", "")
        if path in OPEN_REMOTE or path.startswith("/static/"):
            return None
        auth: Auth | None = getattr(self.state, "auth", None)
        if auth is not None and settings is not None and settings.pin and auth.signed_in(HTTPConnection(scope)):
            return None
        if scope["type"] == "http" and method in ("GET", "HEAD") and path in PAGES:
            return RedirectResponse("/manage", status_code=307)
        if settings is not None and not settings.pin:
            return JSONResponse({"detail": "Remote access needs a PIN. Set one at home under Settings → Keys & links."}, status_code=403)
        return JSONResponse({"detail": "PIN required"}, status_code=401)
