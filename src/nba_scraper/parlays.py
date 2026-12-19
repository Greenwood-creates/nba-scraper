"""Parlay generation over DraftKings threes props + empirical hit rates.

Builds "top-N safest" parlays: legs rank by empirical hit% descending and a
k-leg parlay is the k safest eligible legs for that milestone — nested, so
the 3-leg parlay is a subset of the 5-leg. Players may repeat across
parlays; overlap is inherent to the top-N model. Combined probabilities
assume leg independence (same-game legs correlate) — approximations.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from nba_scraper.analysis import auto_min_games, hit_rates
from nba_scraper.db import normalize_name


def american_to_decimal(american) -> float | None:
    """American odds ('+150', '-2300', 'EVEN') -> decimal odds.

    DK emits a Unicode minus (U+2212) for negatives — normalize dashes
    before parsing or every favorite gets dropped.
    """
    if american is None:
        return None
    s = (
        str(american)
        .strip()
        .upper()
        .replace("−", "-")  # U+2212 minus
        .replace("–", "-")  # en dash
        .replace("—", "-")  # em dash
    )
    if s in ("EVEN", "EVS"):
        return 2.0
    if not s:
        return None
    try:
        a = float(s.replace("+", ""))
    except ValueError:
        return None
    if a > 0:
        return 1 + a / 100
    if a < 0:
        return 1 + 100 / abs(a)
    return None


def decimal_to_american(dec: float) -> str:
    """Decimal odds -> American odds string ('+1234' / '-250')."""
    if dec >= 2.0:
        return f"+{int(round((dec - 1) * 100))}"
    if dec > 1.0:
        return f"{int(round(-100 / (dec - 1)))}"
    return ""


def build_legs(
    props_df: pd.DataFrame,
    logs_df: pd.DataFrame,
    *,
    last_n: int = 10,
    min_games: int | None = None,
    milestones: list[int] | None = None,
) -> pd.DataFrame:
    """Join DK milestone props to empirical 'X+ threes' hit rates.

    One row per (player, milestone): hit_pct/gp come from `logs_df` over the
    last `last_n` games (0/None = all stored). Players below the min-games
    floor (default ~60% of last_n) or without a parseable price are dropped.
    """
    if props_df.empty or logs_df.empty:
        return pd.DataFrame()
    window = last_n or None
    floor = min_games if min_games is not None else auto_min_games(last_n)

    props = props_df.copy()
    props["milestone"] = props["milestone"].astype(int)
    if milestones is not None:
        props = props[props["milestone"].isin(milestones)]
    props["_key"] = props["player_name"].map(normalize_name)
    props = props.dropna(subset=["_key"]).drop_duplicates(
        subset=["_key", "milestone"], keep="first"
    )

    # Empirical hit rate for every milestone on the board.
    hr_frames = []
    for m in sorted(props["milestone"].unique()):
        hr = hit_rates(
            logs_df, stat="fg3m", target=float(m),
            last_n=window, direction="over",
        )
        if not hr.empty:
            hr["milestone"] = int(m)
            hr_frames.append(hr)
    if not hr_frames:
        return pd.DataFrame()
    hr_all = pd.concat(hr_frames, ignore_index=True)
    hr_all["_key"] = hr_all["player_name"].map(normalize_name)

    legs = props.merge(
        hr_all[[
            "_key", "milestone", "player_id", "gp", "hits",
            "hit_pct", "avg", "team_abbreviation",
        ]].rename(columns={
            "player_id": "nba_player_id",
            "avg": "fg3m_avg",
        }),
        on=["_key", "milestone"],
        how="inner",
    )
    legs["dec_odds"] = legs["american_odds"].map(american_to_decimal)
    legs = legs[
        legs["dec_odds"].notna()
        & legs["hit_pct"].notna()
        & (legs["gp"] >= floor)
        & (legs["hit_pct"] > 0)
    ].copy()
    return legs.reset_index(drop=True)


def _make_parlay(label: str, k: int, picked: list[pd.Series]) -> dict:
    hit = np.array([float(r["hit_pct"]) for r in picked])
    dec = np.array([float(r["dec_odds"]) for r in picked])
    prob = float(np.prod(hit))
    dec_all = float(np.prod(dec))
    legs = []
    for r in picked:
        hits = r.get("hits")
        dk_pct = r.get("implied_pct")
        legs.append(
            {
                "player_name": r["player_name"],
                "milestone_label": f"{int(r['milestone'])}+",
                "hit_pct": float(r["hit_pct"]),
                "gp": int(r["gp"]),
                "hits": int(hits) if pd.notna(hits) else None,
                "fg3m_avg": r.get("fg3m_avg"),
                "american_odds": r["american_odds"],
                "dec_odds": float(r["dec_odds"]),
                "dk_pct": float(dk_pct) * 100 if pd.notna(dk_pct) else None,
                "game": r.get("game", ""),
            }
        )
    return {
        "name": f"{label} threes · {k} legs",
        "milestone_label": label,
        "legs": legs,
        "n_legs": len(legs),
        "combined_hit_pct": prob,
        "combined_odds_decimal": dec_all,
        "combined_odds_american": decimal_to_american(dec_all),
        "ev": prob * dec_all - 1,
    }


def generate_parlays(
    legs: pd.DataFrame,
    *,
    milestones: list[int] | None = None,
    leg_counts: list[int] | tuple[int, ...] = (5,),
) -> tuple[list[dict], list[str]]:
    """Build top-N safest-leg parlays per milestone.

    Legs rank by hit_pct desc (tiebreak: gp, dec_odds, name); a k-leg
    parlay takes the k safest legs — one leg per player within a parlay.
    Players may repeat across parlays (nested sizes overlap by design).
    Parlays with no eligible legs are skipped; short pools shrink with a
    note. Returns (parlays, notes).
    """
    notes: list[str] = []
    if legs.empty:
        return [], ["No eligible prop legs — need DK props plus enough "
                    "game history for hit rates."]

    parlays: list[dict] = []
    for m in sorted(milestones or []):
        label = f"{int(m)}+"
        pool = legs[legs["milestone"] == int(m)]
        ranked = pool.sort_values(
            ["hit_pct", "gp", "dec_odds", "player_name"],
            ascending=[False, False, False, True],
            kind="mergesort",
        )
        for k in leg_counts:
            k = int(k)
            if k < 1:
                continue
            picked: list[pd.Series] = []
            local: set[str] = set()
            for _, row in ranked.iterrows():
                if len(picked) >= k:
                    break
                if row["_key"] in local:
                    continue
                picked.append(row)
                local.add(row["_key"])
            if not picked:
                notes.append(f"{label} · {k} legs: no eligible players")
                continue
            if len(picked) < k:
                notes.append(
                    f"{label} · {k} legs: shrunk to {len(picked)} "
                    "— player pool exhausted"
                )
            parlays.append(_make_parlay(label, k, picked))
    return parlays, notes


def parlays_summary(parlays: list[dict]) -> pd.DataFrame:
    """One row per parlay for display/export."""
    return pd.DataFrame(
        [
            {
                "Parlay": p["name"],
                "Legs": p["n_legs"],
                "Combined Hit%": round(p["combined_hit_pct"] * 100, 1),
                "Odds": p["combined_odds_american"],
                "EV %": round(p["ev"] * 100, 1),
            }
            for p in parlays
        ]
    )


def parlays_legs(parlays: list[dict]) -> pd.DataFrame:
    """Flat leg-level frame for CSV/XLSX export."""
    rows = []
    for p in parlays:
        for leg in p["legs"]:
            rows.append(
                {
                    "Parlay": p["name"],
                    "Player": leg["player_name"],
                    "Line": leg["milestone_label"],
                    "Hit%": round(leg["hit_pct"] * 100, 1),
                    "GP": leg["gp"],
                    "Hits": leg["hits"],
                    "3PM avg": (
                        round(leg["fg3m_avg"], 2)
                        if leg["fg3m_avg"] is not None else ""
                    ),
                    "Odds": leg["american_odds"],
                    "DK %": leg["dk_pct"],
                    "Game": leg["game"],
                    "Combined Hit%": round(p["combined_hit_pct"] * 100, 1),
                    "Parlay Odds": p["combined_odds_american"],
                    "Parlay EV %": round(p["ev"] * 100, 1),
                }
            )
    return pd.DataFrame(rows)
