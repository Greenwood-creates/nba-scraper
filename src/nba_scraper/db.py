"""SQLite storage for scraped NBA game logs.

Schema is deliberately simple: one row per (player, game) so re-fetching a
season upserts in place and never duplicates. `season_type` is stored per row
so regular season, playoff, and IST games can coexist for the same player.
"""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import pandas as pd

DEFAULT_DB_PATH = Path(os.environ.get("NBA_STATS_DB", "data/nba_stats.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS teams (
    team_id          INTEGER PRIMARY KEY,
    team_name        TEXT,
    team_abbreviation TEXT,
    team_city        TEXT,
    conference       TEXT,
    division         TEXT,
    wins             INTEGER,
    losses           INTEGER,
    added_at         TEXT NOT NULL,
    last_roster_fetch TEXT
);

CREATE TABLE IF NOT EXISTS players (
    player_id      INTEGER PRIMARY KEY,
    team_id        INTEGER,
    display_name   TEXT,
    team           TEXT,
    position       TEXT,
    added_at       TEXT NOT NULL,
    last_fetched_at TEXT
);

CREATE TABLE IF NOT EXISTS player_game_logs (
    player_id        INTEGER NOT NULL,
    season_year      TEXT NOT NULL,
    season_type      TEXT NOT NULL,
    player_name      TEXT,
    team_abbreviation TEXT,
    game_id          TEXT NOT NULL,
    game_date        TEXT,
    matchup          TEXT,
    wl               TEXT,
    min              REAL,
    fgm              INTEGER,
    fga              INTEGER,
    fg_pct           REAL,
    fg3m             INTEGER,
    fg3a             INTEGER,
    fg3_pct          REAL,
    ftm              INTEGER,
    fta              INTEGER,
    ft_pct           REAL,
    oreb             INTEGER,
    dreb             INTEGER,
    reb              INTEGER,
    ast              INTEGER,
    tov              INTEGER,
    stl              INTEGER,
    blk              INTEGER,
    pf               INTEGER,
    pts              INTEGER,
    plus_minus       REAL,
    fetched_at       TEXT NOT NULL,
    PRIMARY KEY (player_id, game_id)
);

CREATE INDEX IF NOT EXISTS idx_logs_player_date
    ON player_game_logs (player_id, game_date DESC);

CREATE TABLE IF NOT EXISTS player_props (
    event_id        TEXT NOT NULL,
    game            TEXT,
    game_date       TEXT,
    player_name     TEXT NOT NULL,
    player_dkid     TEXT,
    player_id       INTEGER,
    stat            TEXT NOT NULL,
    milestone       INTEGER NOT NULL,
    milestone_label TEXT,
    american_odds   TEXT,
    implied_pct     REAL,
    dk_avg_3pm      REAL,
    book            TEXT NOT NULL DEFAULT 'draftkings',
    fetched_at      TEXT NOT NULL,
    PRIMARY KEY (event_id, player_name, stat, milestone)
);
"""

# API column name -> DB column name (all are already lowercase-safe).
LOG_COLUMNS = [
    "season_year",
    "player_name",
    "team_abbreviation",
    "game_id",
    "game_date",
    "matchup",
    "wl",
    "min",
    "fgm",
    "fga",
    "fg_pct",
    "fg3m",
    "fg3a",
    "fg3_pct",
    "ftm",
    "fta",
    "ft_pct",
    "oreb",
    "dreb",
    "reb",
    "ast",
    "tov",
    "stl",
    "blk",
    "pf",
    "pts",
    "plus_minus",
]

UPSERT_SQL = f"""
INSERT INTO player_game_logs
    (player_id, season_type, {", ".join(LOG_COLUMNS)}, fetched_at)
VALUES ({", ".join(["?"] * (len(LOG_COLUMNS) + 3))})
ON CONFLICT(player_id, game_id) DO UPDATE SET
    {", ".join(f"{c} = excluded.{c}" for c in LOG_COLUMNS)},
    season_type = excluded.season_type,
    fetched_at = excluded.fetched_at
"""


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize_name(name: Any) -> str:
    """Loose name key for matching DK player names to our players table."""
    return " ".join(str(name).lower().replace(".", "").split())


class StatsDB:
    """Thin wrapper around the SQLite store."""

    def __init__(self, path: str | Path = DEFAULT_DB_PATH) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._migrate()
        self._conn.commit()

    def _migrate(self) -> None:
        """Add columns introduced after the initial schema."""
        player_cols = {r[1] for r in self._conn.execute("PRAGMA table_info(players)")}
        if "team_id" not in player_cols:
            self._conn.execute("ALTER TABLE players ADD COLUMN team_id INTEGER")
        team_cols = {r[1] for r in self._conn.execute("PRAGMA table_info(teams)")}
        for col in ("wins", "losses"):
            if col not in team_cols:
                self._conn.execute(f"ALTER TABLE teams ADD COLUMN {col} INTEGER")

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "StatsDB":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- teams -------------------------------------------------------------

    def upsert_team(
        self,
        team_id: int | str,
        team_name: str = "",
        team_abbreviation: str = "",
        team_city: str = "",
        conference: str = "",
        division: str = "",
        wins: int | None = None,
        losses: int | None = None,
    ) -> None:
        now = _utcnow()
        self._conn.execute(
            """
            INSERT INTO teams (team_id, team_name, team_abbreviation,
                               team_city, conference, division,
                               wins, losses, added_at, last_roster_fetch)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(team_id) DO UPDATE SET
                team_name = excluded.team_name,
                team_abbreviation = excluded.team_abbreviation,
                team_city = excluded.team_city,
                conference = excluded.conference,
                division = excluded.division,
                wins = COALESCE(excluded.wins, teams.wins),
                losses = COALESCE(excluded.losses, teams.losses),
                last_roster_fetch = excluded.last_roster_fetch
            """,
            (
                int(team_id), team_name, team_abbreviation, team_city,
                conference, division, wins, losses, now, now,
            ),
        )
        self._conn.commit()

    def list_teams(self) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            """
            SELECT t.*,
                   (SELECT COUNT(*) FROM players p
                     WHERE p.team_id = t.team_id) AS players
            FROM teams t
            ORDER BY t.team_name
            """
        ).fetchall()
        return [dict(r) for r in rows]

    def remove_team(self, team_id: int | str) -> bool:
        """Remove a tracked team plus its players and their stored games."""
        tid = int(team_id)
        with self._conn:
            self._conn.execute(
                """DELETE FROM player_game_logs WHERE player_id IN
                   (SELECT player_id FROM players WHERE team_id = ?)""",
                (tid,),
            )
            self._conn.execute("DELETE FROM players WHERE team_id = ?", (tid,))
            cur = self._conn.execute("DELETE FROM teams WHERE team_id = ?", (tid,))
        return cur.rowcount > 0

    # -- players ---------------------------------------------------------

    def get_player(self, player_id: int | str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM players WHERE player_id = ?", (int(player_id),)
        ).fetchone()
        return dict(row) if row else None

    def upsert_player(
        self,
        player_id: int | str,
        display_name: str,
        team: str = "",
        position: str = "",
        team_id: int | str | None = None,
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO players (player_id, team_id, display_name, team,
                                 position, added_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(player_id) DO UPDATE SET
                team_id = COALESCE(excluded.team_id, players.team_id),
                display_name = excluded.display_name,
                team = excluded.team,
                position = excluded.position
            """,
            (
                int(player_id),
                int(team_id) if team_id is not None else None,
                display_name,
                team,
                position,
                _utcnow(),
            ),
        )
        self._conn.commit()

    def remove_player(self, player_id: int | str) -> bool:
        """Remove a tracked player and all their stored games."""
        with self._conn:
            cur = self._conn.execute(
                "DELETE FROM player_game_logs WHERE player_id = ?", (int(player_id),)
            )
            removed_games = cur.rowcount
            cur = self._conn.execute(
                "DELETE FROM players WHERE player_id = ?", (int(player_id),)
            )
        return cur.rowcount > 0 or removed_games > 0

    def list_players(self) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            """
            SELECT p.player_id, p.team_id, p.display_name, p.team, p.position,
                   p.added_at, p.last_fetched_at,
                   (SELECT COUNT(*) FROM player_game_logs g
                     WHERE g.player_id = p.player_id) AS games
            FROM players p
            ORDER BY p.display_name
            """
        ).fetchall()
        return [dict(r) for r in rows]

    # -- game logs ---------------------------------------------------------

    def upsert_game_logs(
        self, player_id: int | str, season_type: str, df: pd.DataFrame
    ) -> int:
        """Insert or update game log rows. Returns number of rows written."""
        pid = int(player_id)
        now = _utcnow()
        rows = []
        for record in df.to_dict("records"):
            values = [record.get(c.upper(), record.get(c)) for c in LOG_COLUMNS]
            rows.append((pid, season_type, *values, now))

        with self._conn:
            self._conn.executemany(UPSERT_SQL, rows)
            self._conn.execute(
                "UPDATE players SET last_fetched_at = ? WHERE player_id = ?",
                (now, pid),
            )
        return len(rows)

    def query_logs(
        self,
        player_ids: Iterable[int | str] | None = None,
        team_id: int | str | None = None,
        season: str | None = None,
        season_type: str | None = None,
    ) -> pd.DataFrame:
        """Fetch stored game logs, optionally filtered."""
        query = f"""
            SELECT g.player_id, g.season_year, g.season_type, g.player_name,
                   g.team_abbreviation, g.game_id, g.game_date, g.matchup, g.wl,
                   g.min, g.fgm, g.fga, g.fg_pct, g.fg3m, g.fg3a, g.fg3_pct,
                   g.ftm, g.fta, g.ft_pct, g.oreb, g.dreb, g.reb, g.ast, g.tov,
                   g.stl, g.blk, g.pf, g.pts, g.plus_minus
            FROM player_game_logs g
        """
        clauses: list[str] = []
        params: list[Any] = []
        if player_ids:
            ids = [int(p) for p in player_ids]
            clauses.append(f"g.player_id IN ({','.join('?' * len(ids))})")
            params.extend(ids)
        if team_id is not None:
            clauses.append(
                "g.player_id IN (SELECT player_id FROM players WHERE team_id = ?)"
            )
            params.append(int(team_id))
        if season:
            clauses.append("g.season_year = ?")
            params.append(season)
        if season_type:
            clauses.append("g.season_type = ?")
            params.append(season_type)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY g.player_id, g.game_date DESC, g.game_id"
        return pd.read_sql_query(query, self._conn, params=params)

    def log_filters(self) -> dict[str, list[str]]:
        """Distinct season_year and season_type values present in the logs."""
        seasons = [
            r[0]
            for r in self._conn.execute(
                "SELECT DISTINCT season_year FROM player_game_logs "
                "ORDER BY season_year DESC"
            )
        ]
        types = [
            r[0]
            for r in self._conn.execute(
                "SELECT DISTINCT season_type FROM player_game_logs "
                "ORDER BY season_type"
            )
        ]
        return {"seasons": seasons, "season_types": types}

    PROP_COLUMNS = [
        "event_id", "game", "game_date", "player_name", "player_dkid",
        "player_id", "stat", "milestone", "milestone_label", "american_odds",
        "implied_pct", "dk_avg_3pm", "book", "fetched_at",
    ]

    def replace_props(self, df: pd.DataFrame) -> int:
        """Snapshot-replace sportsbook props for the book/stat pairs in `df`.

        Each fetch is the complete current board, so all rows for those
        book/stat pairs are deleted and re-inserted — stale events from
        prior fetches don't accumulate. Returns rows stored.
        """
        if df.empty:
            return 0
        df = df.dropna(subset=["event_id", "player_name", "milestone"]).copy()
        if df.empty:
            return 0
        df["milestone"] = df["milestone"].astype(int)
        df["book"] = df.get("book", pd.Series("draftkings", index=df.index))
        df["book"] = df["book"].fillna("draftkings")
        df["fetched_at"] = _utcnow()
        df = df.reindex(columns=self.PROP_COLUMNS)
        records = [
            tuple(None if pd.isna(v) else v for v in row)
            for row in df.itertuples(index=False, name=None)
        ]
        # Each fetch is the complete current board — replace all rows for
        # the book/stat pairs present so stale events don't accumulate.
        pairs = df[["book", "stat"]].drop_duplicates()
        with self._conn:
            for book, stat in pairs.itertuples(index=False):
                self._conn.execute(
                    "DELETE FROM player_props WHERE book = ? AND stat = ?",
                    (book, stat),
                )
            self._conn.executemany(
                f"INSERT INTO player_props ({', '.join(self.PROP_COLUMNS)}) "
                f"VALUES ({', '.join('?' * len(self.PROP_COLUMNS))})",
                records,
            )
        return len(records)

    def query_props(self, stat: str | None = None) -> pd.DataFrame:
        """Fetch stored sportsbook props, optionally filtered by stat."""
        query = "SELECT * FROM player_props"
        params: list[Any] = []
        if stat:
            query += " WHERE stat = ?"
            params.append(stat)
        query += " ORDER BY game_date, player_name, milestone"
        return pd.read_sql_query(query, self._conn, params=params)

    def summary(self) -> dict[str, Any]:
        players = self._conn.execute("SELECT COUNT(*) FROM players").fetchone()[0]
        teams = self._conn.execute("SELECT COUNT(*) FROM teams").fetchone()[0]
        games = self._conn.execute(
            "SELECT COUNT(*) FROM player_game_logs"
        ).fetchone()[0]
        last = self._conn.execute(
            "SELECT MAX(fetched_at) FROM player_game_logs"
        ).fetchone()[0]
        return {
            "players": players,
            "teams": teams,
            "games": games,
            "last_fetch": last,
        }
