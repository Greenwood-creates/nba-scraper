"""Recent-form analysis over stored game logs.

`recent_form` computes each player's stats over their most recent N games —
useful for spotting shooting volume/efficiency trends (e.g. 3-point betting
form). All windows are computed locally from player_game_logs, so they are
exact regardless of the API's own LastNGames quirks.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

# Per-game stats averaged inside the recent-games window.
FORM_MEAN_STATS = ["fg3m", "fg3a", "pts", "reb", "ast", "min"]

SORT_COLUMNS = ["fg3a", "fg3m", "fg3_pct", "pts", "reb", "ast"]

# Counting stats usable as prop targets.
PROP_STATS = ["fg3m", "fg3a", "pts", "reb", "ast", "stl", "blk"]

STAT_LABELS = {
    "fg3m": "3PM", "fg3a": "3PA", "pts": "PTS", "reb": "REB",
    "ast": "AST", "stl": "STL", "blk": "BLK", "min": "MIN",
}


def auto_min_games(last_n: int | None) -> int:
    """Default minimum games in a window — ~60% of it, so players with only
    a handful of games (injuries, call-ups) don't top small-sample lists."""
    if not last_n:
        return 10
    return max(1, -(-last_n * 3 // 5))  # ceil(0.6 * last_n)


def recent_form(logs_df: pd.DataFrame, last_n: int = 10) -> pd.DataFrame:
    """Per-player averages over each player's most recent `last_n` games.

    Input rows come from StatsDB.query_logs (lowercase column names).
    Output columns: player_id, player_name, team_abbreviation, gp (games in
    window), fg3m/fg3a/pts/reb/ast/min (per-game averages in window),
    fg3_pct (window 3P%), fg3m_delta/fg3a_delta (window avg minus the
    player's average across ALL rows in logs_df).
    """
    if logs_df.empty or last_n < 1:
        return pd.DataFrame()

    df = logs_df.sort_values(
        ["player_id", "game_date", "game_id"],
        ascending=[True, False, False],
        kind="mergesort",
    )
    window = df.groupby("player_id", group_keys=False).head(last_n)

    grouped = window.groupby("player_id")
    out = pd.DataFrame(
        {
            "gp": grouped.size(),
            "player_name": grouped["player_name"].first(),
            "team_abbreviation": grouped["team_abbreviation"].first(),
        }
    )
    for col in FORM_MEAN_STATS:
        out[col] = grouped[col].sum() / out["gp"]
    out["fg3_pct"] = (
        grouped["fg3m"].sum() / grouped["fg3a"].sum().replace(0, np.nan)
    )

    # Deltas vs the player's average across the whole input frame.
    all_grouped = df.groupby("player_id")
    season_3pm = all_grouped["fg3m"].sum() / all_grouped.size()
    season_3pa = all_grouped["fg3a"].sum() / all_grouped.size()
    out["fg3m_delta"] = out["fg3m"] - season_3pm.reindex(out.index)
    out["fg3a_delta"] = out["fg3a"] - season_3pa.reindex(out.index)

    return out.reset_index()


def filter_form(
    form_df: pd.DataFrame,
    *,
    min_games: int = 1,
    min_3pa: float = 0.0,
    sort: str = "fg3a",
    ascending: bool = False,
) -> pd.DataFrame:
    """Apply thresholds and sorting to a recent_form result."""
    if form_df.empty:
        return form_df
    df = form_df[form_df["gp"] >= min_games]
    df = df[df["fg3a"] >= min_3pa]
    if sort in df.columns:
        df = df.sort_values(sort, ascending=ascending, na_position="last")
    return df.reset_index(drop=True)


def form_display(form_df: pd.DataFrame) -> pd.DataFrame:
    """Human-friendly labels/formatting for a recent_form result."""
    if form_df.empty:
        return form_df
    rename = {
        "player_name": "Player",
        "team_abbreviation": "Team",
        "gp": "GP",
        "fg3m": "3PM",
        "fg3a": "3PA",
        "fg3_pct": "3P%",
        "pts": "PTS",
        "reb": "REB",
        "ast": "AST",
        "min": "MIN",
        "fg3m_delta": "3PM Δ",
        "fg3a_delta": "3PA Δ",
    }
    order = [
        "Player", "Team", "GP", "3PM", "3PA", "3P%", "3PM Δ", "3PA Δ",
        "PTS", "REB", "AST", "MIN",
    ]
    out = form_df.rename(columns=rename)
    out = out[[c for c in order if c in out.columns]]
    out["3P%"] = (out["3P%"] * 100).round(1)
    out["MIN"] = out["MIN"].map(
        lambda m: (
            f"{int(round(m * 60)) // 60}:{int(round(m * 60)) % 60:02d}"
            if pd.notna(m)
            else ""
        )
    )
    for col in ("3PM", "3PA", "PTS", "REB", "AST", "3PM Δ", "3PA Δ"):
        if col in out.columns:
            out[col] = out[col].round(1)
    return out


def hit_rates(
    logs_df: pd.DataFrame,
    stat: str = "fg3m",
    target: float = 1.0,
    last_n: int | None = None,
    direction: str = "over",
) -> pd.DataFrame:
    """Per-player hit rate for a prop target over recent games.

    `direction="over"` counts games where stat >= target; "under" counts
    stat <= target. `last_n=None` uses every row in logs_df. Output columns:
    player_id, player_name, team_abbreviation, gp, hits, hit_pct, avg.
    """
    if logs_df.empty or stat not in logs_df.columns:
        return pd.DataFrame()

    df = logs_df.sort_values(
        ["player_id", "game_date", "game_id"],
        ascending=[True, False, False],
        kind="mergesort",
    )
    if last_n:
        df = df.groupby("player_id", group_keys=False).head(last_n)

    hit = df[stat] >= target if direction == "over" else df[stat] <= target
    work = df.assign(_hit=hit)
    grouped = work.groupby("player_id")
    out = pd.DataFrame(
        {
            "gp": grouped.size(),
            "hits": grouped["_hit"].sum().astype(int),
            "player_name": grouped["player_name"].first(),
            "team_abbreviation": grouped["team_abbreviation"].first(),
            "avg": grouped[stat].mean(),
        }
    )
    out["hit_pct"] = out["hits"] / out["gp"]
    return out.reset_index()


def filter_props(
    props_df: pd.DataFrame,
    *,
    min_games: int = 1,
    min_avg: float | None = None,
    sort: str = "hit_pct",
    ascending: bool = False,
) -> pd.DataFrame:
    """Apply thresholds and sorting to a hit_rates result."""
    if props_df.empty:
        return props_df
    df = props_df[props_df["gp"] >= min_games]
    if min_avg is not None:
        df = df[df["avg"] >= min_avg]
    if sort in df.columns:
        df = df.sort_values(sort, ascending=ascending, na_position="last")
    return df.reset_index(drop=True)


def props_display(
    props_df: pd.DataFrame,
    stat: str = "fg3m",
    target: float = 1.0,
    direction: str = "over",
) -> pd.DataFrame:
    """Human-friendly labels/formatting for a hit_rates result."""
    if props_df.empty:
        return props_df
    sign = "≥" if direction == "over" else "≤"
    target_str = f"{target:g}"
    out = pd.DataFrame(
        {
            "Player": props_df["player_name"],
            "Team": props_df["team_abbreviation"],
            "Line": f"{STAT_LABELS.get(stat, stat)} {sign} {target_str}",
            "GP": props_df["gp"],
            "Hits": props_df["hits"],
            "Hit%": (props_df["hit_pct"] * 100).round(1),
            "Avg": props_df["avg"].round(2),
        }
    )
    return out
