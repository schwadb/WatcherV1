"""Settings for the scanner.

Everything you might want to tune lives in one TOML file (see
``scanner.example.toml``). Secrets (API keys, tokens) never go in that file:
they come from environment variables, or from a ``.env`` file next to it.
"""
from __future__ import annotations

import dataclasses
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

STREAM_URLS = {
    "iex": "wss://stream.data.alpaca.markets/v2/iex",
    "sip": "wss://stream.data.alpaca.markets/v2/sip",
    "test": "wss://stream.data.alpaca.markets/v2/test",
}


@dataclass
class StreamSettings:
    # "iex" = free Basic feed (Stage 1), "sip" = Algo Trader Plus (Stage 2),
    # "test" = Alpaca's always-on test stream (symbol FAKEPACA).
    feed: str = "iex"
    # "shortlist" = stream the best `max_symbols` candidates (Stage 1).
    # "all" = subscribe to every symbol (Stage 2, needs feed = "sip").
    universe: str = "shortlist"
    max_symbols: int = 30
    # Leave empty to use the official Alpaca URL for the feed. Set it to
    # point at the local fake server (`python -m sentinel_scanner fake-alpaca`).
    url: str = ""
    # Also subscribe to trading statuses (halts / resumes).
    statuses: bool = True
    queue_size: int = 100_000
    reconnect_max_seconds: float = 60.0


@dataclass
class DiscoverySettings:
    poll_seconds: float = 10.0
    movers_top: int = 50
    actives_top: int = 50
    tradingview: bool = True          # used only if tradingview-screener is installed
    tradingview_poll_seconds: float = 60.0
    hold_minutes: float = 10.0         # a symbol stays subscribed at least this long
    min_price: float = 2.0
    max_price: float = 1000.0
    always_watch: list[str] = field(default_factory=list)
    baseline_days: int = 10


@dataclass
class RuleSettings:
    regular_hours_only: bool = True
    hod_warmup_minutes: float = 5.0     # no new-high alerts in the first minutes after the open
    hod_min_step_pct: float = 0.0       # new high must beat the old one by this much
    spike_multiple: float = 5.0         # last-60s volume vs usual 60s pace
    spike_min_volume: int = 2_000
    gap_pct: float = 4.0
    change_from_open_step_pct: float = 5.0
    vwap_band_pct: float = 0.15         # must be this far below VWAP before a reclaim counts
    # Trade conditions that do not reflect the current price (out-of-sequence,
    # average-price, official open/close re-prints...). Their volume still
    # counts; their price is ignored. Odd lots ("I") are kept on purpose:
    # on the IEX feed many real trades are odd lots.
    ignore_price_conditions: list[str] = field(default_factory=lambda: [
        "W", "Z", "U", "4", "7", "9", "C", "N", "R", "H", "P", "M", "Q", "V", "G",
    ])


@dataclass
class AlertSettings:
    cooldown_seconds: float = 300.0
    telegram: bool = True               # sends only if TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are set
    finnhub_news: bool = True           # tags only if FINNHUB_API_KEY is set
    # The link to SentinelBot's paper trader. OFF until you turn it on.
    paper_trader_link: bool = False
    paper_trader_outbox: str = "data/paper_trader_outbox.jsonl"
    paper_trader_webhook: str = ""


@dataclass
class HealthSettings:
    stale_seconds: float = 30.0
    degraded_ms: float = 1000.0
    # "alpaca" = ask Alpaca's calendar (falls back to the built-in one),
    # "builtin" = built-in NYSE calendar, "always-open" = for testing at night.
    calendar: str = "alpaca"
    extended_hours: bool = False        # watch for stale data in pre/post market too


@dataclass
class DashboardSettings:
    host: str = "127.0.0.1"
    port: int = 8765


@dataclass
class StorageSettings:
    db_path: str = "data/scanner.sqlite3"


@dataclass
class Secrets:
    alpaca_key: str = ""
    alpaca_secret: str = ""
    alpaca_paper: bool = True
    telegram_token: str = ""
    telegram_chat_id: str = ""
    finnhub_key: str = ""

    @property
    def has_alpaca(self) -> bool:
        return bool(self.alpaca_key and self.alpaca_secret)


@dataclass
class Settings:
    stream: StreamSettings = field(default_factory=StreamSettings)
    discovery: DiscoverySettings = field(default_factory=DiscoverySettings)
    rules: RuleSettings = field(default_factory=RuleSettings)
    alerts: AlertSettings = field(default_factory=AlertSettings)
    health: HealthSettings = field(default_factory=HealthSettings)
    dashboard: DashboardSettings = field(default_factory=DashboardSettings)
    storage: StorageSettings = field(default_factory=StorageSettings)
    secrets: Secrets = field(default_factory=Secrets)
    base_dir: Path = field(default_factory=Path.cwd)

    @property
    def stream_url(self) -> str:
        return self.stream.url or STREAM_URLS[self.stream.feed]

    @property
    def max_symbols(self) -> int:
        return self.stream.max_symbols

    def path(self, p: str) -> Path:
        q = Path(p)
        return q if q.is_absolute() else self.base_dir / q

    def check(self) -> list[str]:
        """Return a list of problems with these settings (empty = fine)."""
        problems = []
        if self.stream.feed not in STREAM_URLS:
            problems.append(f"stream.feed must be one of {sorted(STREAM_URLS)}")
        if self.stream.universe not in ("shortlist", "all"):
            problems.append('stream.universe must be "shortlist" or "all"')
        if self.stream.universe == "all" and self.stream.feed != "sip":
            problems.append('stream.universe = "all" needs stream.feed = "sip" (the $99 feed)')
        if self.stream.feed == "iex" and self.stream.max_symbols > 30:
            problems.append("the free IEX feed allows at most 30 symbols")
        if self.health.calendar not in ("alpaca", "builtin", "always-open"):
            problems.append('health.calendar must be "alpaca", "builtin" or "always-open"')
        return problems


def _apply(obj, values: dict, where: str) -> None:
    names = {f.name: f for f in dataclasses.fields(obj)}
    for key, value in values.items():
        if key not in names:
            raise ValueError(f"unknown setting {where}{key}")
        setattr(obj, key, value)


def load_dotenv(path: Path) -> None:
    """Minimal .env reader: KEY=value lines; existing env vars win."""
    if not path.is_file():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().removeprefix("export ").strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


def load_settings(path: str | Path | None = None, env: dict | None = None) -> Settings:
    settings = Settings()
    if path:
        p = Path(path)
        settings.base_dir = p.resolve().parent
        data = tomllib.loads(p.read_text())
        for section, values in data.items():
            if section == "secrets":
                raise ValueError("put secrets in environment variables or .env, not the TOML file")
            target = getattr(settings, section, None)
            if target is None or not dataclasses.is_dataclass(target):
                raise ValueError(f"unknown settings section [{section}]")
            _apply(target, values, f"{section}.")
        load_dotenv(settings.base_dir / ".env")
    else:
        load_dotenv(Path.cwd() / ".env")
    e = os.environ if env is None else env
    s = settings.secrets
    s.alpaca_key = e.get("APCA_API_KEY_ID", "") or e.get("ALPACA_API_KEY", "")
    s.alpaca_secret = e.get("APCA_API_SECRET_KEY", "") or e.get("ALPACA_SECRET_KEY", "")
    s.alpaca_paper = e.get("ALPACA_PAPER", "true").lower() not in ("0", "false", "no")
    s.telegram_token = e.get("TELEGRAM_BOT_TOKEN", "")
    s.telegram_chat_id = e.get("TELEGRAM_CHAT_ID", "")
    s.finnhub_key = e.get("FINNHUB_API_KEY", "")
    s.alpaca_key, s.alpaca_secret = s.alpaca_key.strip(), s.alpaca_secret.strip()
    settings.discovery.always_watch = [x.upper() for x in settings.discovery.always_watch]
    return settings
