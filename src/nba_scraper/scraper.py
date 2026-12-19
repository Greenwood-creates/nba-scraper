"""High-level scraping helpers built on the NBA stats API client."""

from __future__ import annotations

import re
from typing import Any

import pandas as pd

from nba_scraper.client import NBAClient, current_season, TEAM_URL_RE

PLAYER_URL_RE = re.compile(r"/stats/player/(\d+)", re.IGNORECASE)

# Traditional box score columns, in display order. Rank/flag columns from the
# API response are dropped to keep the output readable.
TRADITIONAL_COLUMNS = [
    "SEASON_YEAR",
    "PLAYER_ID",
    "PLAYER_NAME",
    "TEAM_ABBREVIATION",
    "GAME_ID",
    "GAME_DATE",
    "MATCHUP",
    "WL",
    "MIN",
    "FGM",
    "FGA",
    "FG_PCT",
    "FG3M",
    "FG3A",
    "FG3_PCT",
    "FTM",
    "FTA",
    "FT_PCT",
    "OREB",
    "DREB",
    "REB",
    "AST",
    "TOV",
    "STL",
    "BLK",
    "PF",
    "PTS",
    "PLUS_MINUS",
]


def parse_player_id(source: str) -> str:
    """Extract a player ID from an nba.com stats URL or return a bare ID."""
    match = PLAYER_URL_RE.search(source)
    if match:
        return match.group(1)
    if source.strip().isdigit():
        return source.strip()
    raise ValueError(
        f"Cannot find a player ID in {source!r}. "
        "Pass an nba.com player URL or a numeric player ID."
    )


def parse_team_id(source: str) -> str:
    """Extract a team ID from an nba.com stats team URL or return a bare ID."""
    match = TEAM_URL_RE.search(source)
    if match:
        return match.group(1)
    if source.strip().isdigit():
        return source.strip()
    raise ValueError(
        f"Cannot find a team ID in {source!r}. "
        "Pass an nba.com team URL, a numeric team ID, or 'all'."
    )


def scrape_player_boxscores(
    source: str,
    season: str | None = None,
    season_type: str = "Regular Season",
    last_n_games: int = 0,
    poround: int = 0,
    full: bool = False,
    client: NBAClient | None = None,
    **extra_params: Any,
) -> pd.DataFrame:
    """Scrape a player's traditional box score game log into a DataFrame.

    `source` may be an nba.com stats player URL (any section) or a player ID.
    """
    client = client or NBAClient()
    player_id = parse_player_id(source)

    headers, rows = client.player_game_logs(
        player_id=player_id,
        season=season,
        season_type=season_type,
        last_n_games=last_n_games,
        poround=poround,
        **extra_params,
    )

    df = pd.DataFrame(rows, columns=headers)
    if df.empty:
        return df

    # GAME_DATE arrives as an ISO timestamp; keep just the date.
    df["GAME_DATE"] = pd.to_datetime(df["GAME_DATE"]).dt.strftime("%Y-%m-%d")

    if full:
        return df.reset_index(drop=True)

    keep = [c for c in TRADITIONAL_COLUMNS if c in df.columns]
    return df[keep].reset_index(drop=True)


def season_choices() -> list[str]:
    """Return recent NBA season labels, newest first."""
    start = int(current_season()[:4])
    return [f"{y}-{str(y + 1)[2:]}" for y in range(start, start - 6, -1)]
