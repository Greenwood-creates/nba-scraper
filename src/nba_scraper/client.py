"""Client for the NBA stats API (stats.nba.com) used by nba.com/stats pages."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from curl_cffi import requests

BASE_URL = "https://stats.nba.com/stats/"
SITE_URL = "https://www.nba.com"
REFERER = "https://www.nba.com/"

# The 30 NBA team IDs are contiguous and hardcoded in nba.com's own JS bundle.
TEAM_IDS = list(range(1610612737, 1610612767))
TEAM_URL_RE = re.compile(r"/stats/team/(\d+)", re.IGNORECASE)

# SeasonType values accepted by the playergamelogs endpoint
# (mirrors the dropdown options on nba.com/stats).
SEASON_TYPES = (
    "Regular Season",
    "Playoffs",
    "PlayIn",
    "Pre Season",
    "All Star",
    "IST",
)


class NBAAPIError(Exception):
    """Raised when the NBA stats API returns an unexpected response."""


def current_season(today: date | None = None) -> str:
    """Return the NBA season label (e.g. '2026-27') for a given date.

    The NBA season spans Oct-Jun, so months Oct-Dec belong to the season
    starting that year and Jan-Sep belong to the season started last year.
    """
    today = today or date.today()
    start_year = today.year if today.month >= 10 else today.year - 1
    return f"{start_year}-{str(start_year + 1)[2:]}"


@dataclass
class NBAClient:
    """HTTP client for stats.nba.com with browser impersonation."""

    timeout: int = 30
    _session: requests.Session | None = None

    def __post_init__(self) -> None:
        self._session = requests.Session(impersonate="chrome")

    def _get(self, resource: str, params: dict[str, Any]) -> dict[str, Any]:
        assert self._session is not None
        response = self._session.get(
            f"{BASE_URL}{resource}",
            params=params,
            headers={"Referer": REFERER},
            timeout=self.timeout,
        )
        if response.status_code != 200:
            raise NBAAPIError(
                f"{resource} returned HTTP {response.status_code}: {response.text[:200]}"
            )
        payload = response.json()
        if "resultSets" not in payload:
            raise NBAAPIError(f"{resource} returned no resultSets: {payload}")
        return payload

    def player_info(self, player_id: int | str) -> dict[str, Any]:
        """Fetch basic player info (name, team, position) via commonplayerinfo."""
        payload = self._get(
            "commonplayerinfo",
            {"LeagueID": "00", "PlayerID": player_id},
        )
        rows = payload["resultSets"][0]["rowSet"]
        if not rows:
            raise NBAAPIError(f"No player found for PLAYER_ID={player_id}")
        headers = payload["resultSets"][0]["headers"]
        return dict(zip(headers, rows[0]))

    def player_game_logs(
        self,
        player_id: int | str,
        season: str | None = None,
        season_type: str = "Regular Season",
        date_from: str = "",
        date_to: str = "",
        last_n_games: int = 0,
        poround: int = 0,
        **extra_params: Any,
    ) -> tuple[list[str], list[list[Any]]]:
        """Fetch a player's per-game traditional box score log.

        Returns (column_names, rows) from the PlayerGameLogs result set —
        the same data shown on nba.com/stats/player/<id>/boxscores-traditional.
        """
        params: dict[str, Any] = {
            "MeasureType": "Base",
            "PerMode": "Totals",
            "LeagueID": "00",
            "Season": season or current_season(),
            "SeasonType": season_type,
            "TeamID": "",
            "PlayerID": player_id,
            "Outcome": "",
            "Location": "",
            "Month": 0,
            "SeasonSegment": "",
            "DateFrom": date_from,
            "DateTo": date_to,
            "OppTeamID": 0,
            "VsConference": "",
            "VsDivision": "",
            "GameSegment": "",
            "Period": 0,
            "ShotClockRange": "",
            "LastNGames": last_n_games,
            "PORound": poround,
            **extra_params,
        }
        payload = self._get("playergamelogs", params)
        result_set = next(
            (rs for rs in payload["resultSets"] if rs.get("name") == "PlayerGameLogs"),
            payload["resultSets"][0],
        )
        return result_set["headers"], result_set["rowSet"]

    def team_page(self, team_id: int | str) -> dict[str, Any]:
        """Fetch a team's stats page and extract embedded Next.js data.

        Returns {"info": {...}, "roster": [...]} — team.info has TEAM_ID,
        TEAM_CITY, TEAM_NAME, TEAM_ABBREVIATION, conference/division, record;
        team.roster lists players with PLAYER_ID, PLAYER, POSITION, NUM, etc.
        """
        assert self._session is not None
        response = self._session.get(
            f"{SITE_URL}/stats/team/{team_id}",
            headers={"Referer": REFERER},
            timeout=self.timeout,
        )
        if response.status_code != 200:
            raise NBAAPIError(
                f"team page returned HTTP {response.status_code} for team {team_id}"
            )
        match = re.search(
            r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
            response.text,
            re.S,
        )
        if not match:
            raise NBAAPIError(f"no __NEXT_DATA__ found on team page {team_id}")
        team = json.loads(match.group(1))["props"]["pageProps"]["team"]
        return {"info": team.get("info", {}), "roster": team.get("roster", [])}
