"""Plain HTTP helpers (Python's built-in urllib). These calls are slow by
nature, so they only ever run on background threads, never in the engine."""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .config import Secrets

DATA_URL = "https://data.alpaca.markets"
PAPER_URL = "https://paper-api.alpaca.markets"
LIVE_URL = "https://api.alpaca.markets"
USER_AGENT = "sentinel-scanner/1.0"


class HTTPError(Exception):
    def __init__(self, status: int, body: str, url: str):
        super().__init__(f"HTTP {status} from {url.split('?')[0]}: {body[:200]}")
        self.status = status


def http_json(url: str, params: dict | None = None, headers: dict | None = None,
              data: dict | None = None, timeout: float = 10.0):
    if params:
        url = url + "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    body = None
    h = {"User-Agent": USER_AGENT, "Accept": "application/json", **(headers or {})}
    if data is not None:
        body = json.dumps(data).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=h, method="POST" if body else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        raise HTTPError(exc.code, exc.read().decode("utf-8", "replace"), url) from None
    return json.loads(raw) if raw else None


class RateLimiter:
    """Keeps REST calls under Alpaca's per-minute limit (200 on the free plan)."""

    def __init__(self, per_minute: int):
        self.interval = 60.0 / max(1, per_minute)
        self.next = 0.0
        self.lock = threading.Lock()

    def wait(self) -> None:
        with self.lock:
            now = time.monotonic()
            delay = self.next - now
            self.next = max(now, self.next) + self.interval
        if delay > 0:
            time.sleep(delay)


class AlpacaREST:
    def __init__(self, secrets: Secrets, per_minute: int = 180):
        self.secrets = secrets
        self.limiter = RateLimiter(per_minute)
        self.headers = {"APCA-API-KEY-ID": secrets.alpaca_key, "APCA-API-SECRET-KEY": secrets.alpaca_secret}

    def data_get(self, path: str, params: dict | None = None):
        self.limiter.wait()
        return http_json(DATA_URL + path, params, self.headers)

    def trading_get(self, path: str, params: dict | None = None):
        self.limiter.wait()
        base = PAPER_URL if self.secrets.alpaca_paper else LIVE_URL
        return http_json(base + path, params, self.headers)

    def data_get_all(self, path: str, params: dict, key: str) -> dict:
        """Follow next_page_token and merge the ``key`` dict of lists (bars)."""
        merged: dict = {}
        params = dict(params)
        for _ in range(100):
            page = self.data_get(path, params) or {}
            for sym, rows in (page.get(key) or {}).items():
                merged.setdefault(sym, []).extend(rows or [])
            token = page.get("next_page_token")
            if not token:
                break
            params["page_token"] = token
        return merged
