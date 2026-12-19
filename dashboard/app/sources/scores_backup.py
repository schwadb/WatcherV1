"""A second place to get scores, used only when the usual one (ESPN) does not answer.

Two leagues publish their own free scoreboards that need no key or sign-up: the NHL and MLB.
Both are read into the same shape app/sources/scores.py builds, so the Scores page cannot tell
the difference. The other leagues have no free feed of their own that could be checked, so when
ESPN is down they simply show their error, as before.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable
from zoneinfo import ZoneInfo

import httpx

from ..config import Settings
from .sports import HEADERS

NHL_URL = "https://api-web.nhle.com/v1/score/now"
MLB_URL = "https://statsapi.mlb.com/api/v1/schedule"
MLB_LOGO = "https://www.mlbstatic.com/team-logos/{id}.svg"
# The leagues' own short names, where they differ from the ones ESPN uses (which is what Settings > Sports teams stores).
NHL_ALIASES = {"TBL": "TB", "SJS": "SJ", "NJD": "NJ", "LAK": "LA", "UTA": "UTAH"}
MLB_ALIASES = {"CWS": "CHW", "AZ": "ARI"}
_ORDER = {"in": 0, "pre": 1, "post": 2}
_NO_SITUATION = {"down": "", "possession": "", "red_zone": False}


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _is_mine(abbrs: list[str], aliases: dict[str, str], mine: set[str]) -> bool:
    names = {a.upper() for a in abbrs if a} | {aliases[a.upper()] for a in abbrs if a and a.upper() in aliases}
    return bool(names & mine)


def _board(games: list[dict[str, Any]]) -> dict[str, Any]:
    games.sort(key=lambda g: (not g["mine"], _ORDER.get(g["state"], 3), g["date"] or ""))
    return {"games": games, "week": None, "live": sum(1 for g in games if g["state"] == "in"), "fetched_at": datetime.now(timezone.utc).isoformat()}


# ---- NHL ------------------------------------------------------------------------------------------
def _nhl_side(team: dict[str, Any], winner: bool) -> dict[str, Any]:
    name = team.get("name")
    return {"id": str(team.get("id") or ""), "abbr": str(team.get("abbrev") or ""), "name": str((name.get("default") if isinstance(name, dict) else name) or team.get("abbrev") or ""),
            "logo": team.get("logo") or None, "color": None, "score": _int(team.get("score")), "record": str(team.get("record") or ""), "rank": None, "winner": winner, "lines": []}


def _nhl_detail(game: dict[str, Any], state: str) -> str:
    period = game.get("periodDescriptor") if isinstance(game.get("periodDescriptor"), dict) else {}
    kind = str(period.get("periodType") or "REG")
    number = _int(period.get("number")) or _int(game.get("period")) or 0
    name = "OT" if kind == "OT" else "SO" if kind == "SO" else _ordinal(number) if number else ""
    if state == "post":
        last = str((game.get("gameOutcome") or {}).get("lastPeriodType") or kind) if isinstance(game.get("gameOutcome"), dict) else kind
        return "Final" + (f"/{last}" if last in ("OT", "SO") else "")
    if state == "in":
        clock = game.get("clock") if isinstance(game.get("clock"), dict) else {}
        if clock.get("inIntermission"):
            return f"End of {name}" if name else "Intermission"
        left = str(clock.get("timeRemaining") or "")
        return " - ".join(x for x in (left, name) if x)
    return ""


def parse_nhl(raw: dict[str, Any], mine: set[str] | None = None) -> dict[str, Any]:
    mine = mine or set()
    games = []
    for g in raw.get("games") or []:
        if not isinstance(g, dict):
            continue
        home, away = g.get("homeTeam"), g.get("awayTeam")
        if not isinstance(home, dict) or not isinstance(away, dict):
            continue
        code = str(g.get("gameState") or "").upper()
        state = "in" if code in ("LIVE", "CRIT") else "post" if code in ("OFF", "FINAL", "OVER") else "pre"
        schedule = str(g.get("gameScheduleState") or "OK").upper()
        hs, as_ = _int(home.get("score")), _int(away.get("score"))
        decided = state == "post" and hs is not None and as_ is not None
        venue = g.get("venue")
        tv = [str(b.get("network")) for b in g.get("tvBroadcasts") or [] if isinstance(b, dict) and b.get("countryCode") == "US" and b.get("network")]
        detail = _nhl_detail(g, state)
        if schedule in ("PPD", "CNCL", "SUSP"):
            state, detail = "post", {"PPD": "Postponed", "CNCL": "Cancelled", "SUSP": "Suspended"}[schedule]
        games.append({
            "id": str(g.get("id") or ""), "date": g.get("startTimeUTC"), "state": state, "time_tbd": schedule == "TBD", "detail": detail, "completed": state == "post",
            "tv": ", ".join(tv[:2]), "venue": str((venue.get("default") if isinstance(venue, dict) else venue) or ""), "odds": "", "situation": dict(_NO_SITUATION),
            "home": _nhl_side(home, bool(decided and hs > as_)), "away": _nhl_side(away, bool(decided and as_ > hs)),
            "mine": _is_mine([str(home.get("abbrev") or ""), str(away.get("abbrev") or "")], NHL_ALIASES, mine),
        })
    return _board(games)


async def fetch_nhl(client: httpx.AsyncClient, settings: Settings, mine: set[str]) -> dict[str, Any]:
    resp = await client.get(NHL_URL, headers=HEADERS, timeout=20, follow_redirects=True)  # it answers with a redirect to today's date
    resp.raise_for_status()
    return parse_nhl(resp.json(), mine)


# ---- MLB ------------------------------------------------------------------------------------------
def _mlb_side(side: dict[str, Any], innings: list[Any], which: str) -> dict[str, Any]:
    team = side.get("team") if isinstance(side.get("team"), dict) else {}
    record = side.get("leagueRecord") if isinstance(side.get("leagueRecord"), dict) else {}
    lines = [_int(((inning or {}).get(which) or {}).get("runs")) for inning in innings if isinstance(inning, dict)]
    return {"id": str(team.get("id") or ""), "abbr": str(team.get("abbreviation") or ""), "name": str(team.get("clubName") or team.get("teamName") or team.get("name") or ""),
            "logo": MLB_LOGO.format(id=team["id"]) if _int(team.get("id")) else None, "color": None, "score": _int(side.get("score")),
            "record": f"{record['wins']}-{record['losses']}" if _int(record.get("wins")) is not None and _int(record.get("losses")) is not None else "",
            "rank": None, "winner": side.get("isWinner") is True, "lines": [v for v in lines if v is not None]}


def parse_mlb(raw: dict[str, Any], mine: set[str] | None = None) -> dict[str, Any]:
    mine = mine or set()
    games = []
    for day in raw.get("dates") or []:
        for g in (day.get("games") if isinstance(day, dict) else None) or []:
            if not isinstance(g, dict):
                continue
            teams = g.get("teams") if isinstance(g.get("teams"), dict) else {}
            home, away = teams.get("home"), teams.get("away")
            if not isinstance(home, dict) or not isinstance(away, dict):
                continue
            status = g.get("status") if isinstance(g.get("status"), dict) else {}
            line = g.get("linescore") if isinstance(g.get("linescore"), dict) else {}
            phase, said = str(status.get("abstractGameState") or "Preview"), str(status.get("detailedState") or "")
            state = "in" if phase == "Live" else "post" if phase == "Final" else "pre"
            inning, planned = _int(line.get("currentInning")), _int(line.get("scheduledInnings")) or 9
            if state == "in":
                detail = " ".join(x for x in (str(line.get("inningState") or ""), str(line.get("currentInningOrdinal") or "")) if x) or said
            elif state == "post":
                detail = said if said and not said.startswith(("Final", "Game Over", "Completed")) else "Final" + (f"/{inning}" if inning and inning != planned else "")
            else:
                detail = said if said and said not in ("Scheduled", "Pre-Game", "Warmup") else ""
            innings = line.get("innings") if isinstance(line.get("innings"), list) else []
            h, a = _mlb_side(home, innings, "home"), _mlb_side(away, innings, "away")
            games.append({
                "id": str(g.get("gamePk") or ""), "date": g.get("gameDate"), "state": state, "time_tbd": status.get("startTimeTBD") is True, "detail": detail, "completed": state == "post",
                "tv": "", "venue": str((g.get("venue") or {}).get("name") or "") if isinstance(g.get("venue"), dict) else "", "odds": "", "situation": dict(_NO_SITUATION),
                "home": h, "away": a, "mine": _is_mine([h["abbr"], a["abbr"]], MLB_ALIASES, mine),
            })
    return _board(games)


def mlb_day(settings: Settings, now: datetime | None = None) -> str:
    """Which day's games to ask for: today, or still yesterday until 5 in the morning (a late game is "tonight's")."""
    tz = ZoneInfo(settings.timezone)
    return ((now or datetime.now(tz=tz)).astimezone(tz) - timedelta(hours=5)).date().isoformat()


async def fetch_mlb(client: httpx.AsyncClient, settings: Settings, mine: set[str]) -> dict[str, Any]:
    resp = await client.get(MLB_URL, params={"sportId": "1", "date": mlb_day(settings), "hydrate": "linescore,team"}, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    return parse_mlb(resp.json(), mine)


# league key -> (who it comes from, how to fetch it)
SOURCES: dict[str, tuple[str, Callable[[httpx.AsyncClient, Settings, set[str]], Awaitable[dict[str, Any]]]]] = {
    "hockey/nhl": ("NHL.com", fetch_nhl),
    "baseball/mlb": ("MLB.com", fetch_mlb),
}
