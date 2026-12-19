"""DraftKings sportsbook client — NBA player props.

The sportsbook SPA calls `sportsbook-nash.draftkings.com` (Akamai-protected,
but `curl_cffi` Chrome impersonation + an Accept: application/json header
gets through — verified 2026-12; the main sportsbook.draftkings.com domain
still 403s, which is why recon needed a headed browser once).

Props are "milestone" markets: a player has one market per game (e.g.
"Jamal Murray Three Pointers Made") containing selections "1+", "2+", ...
each with American odds and an implied probability. Milestone "X+" means
"X or more" — directly comparable to our hit-rate windows.
"""

from __future__ import annotations

import pandas as pd
from curl_cffi import requests

BASE_URL = "https://sportsbook-nash.draftkings.com"
MARKETS_URL = (
    BASE_URL
    + "/sites/US-SB/api/sportscontent/controldata/league/"
      "leagueSubcategory/v1/markets"
)

LEAGUE_ID = "42648"            # NBA
THREES_SUBCATEGORY_ID = "16480"  # 'Three Pointers Made' milestone markets

_HEADERS = {"Accept": "application/json"}


class DKClient:
    """Thin client for DraftKings' controldata markets endpoint."""

    def __init__(self) -> None:
        self.session = requests.Session(impersonate="chrome")

    def threes_props(self) -> pd.DataFrame:
        """All currently-posted NBA '3+ made threes' milestone props."""
        params = {
            "isBatchable": "false",
            "templateVars": LEAGUE_ID,
            "eventsQuery": (
                f"$filter=leagueId eq '{LEAGUE_ID}' AND "
                "clientMetadata/Subcategories/any(s: s/Id eq "
                f"'{THREES_SUBCATEGORY_ID}')"
            ),
            "marketsQuery": (
                f"$filter=clientMetadata/subCategoryId eq "
                f"'{THREES_SUBCATEGORY_ID}' AND "
                "tags/all(t: t ne 'SportcastBetBuilder')"
            ),
            "include": "Events",
            "entity": "events",
        }
        resp = self.session.get(
            MARKETS_URL, params=params, headers=_HEADERS, timeout=30
        )
        resp.raise_for_status()
        df = parse_threes_props(resp.json())
        # Props for games that already tipped are stale — keep only
        # upcoming events (game_date is UTC ISO).
        if df.empty:
            return df
        starts = pd.to_datetime(df["game_date"], utc=True, errors="coerce")
        df = df[starts > pd.Timestamp.now(tz="UTC")]
        return df.reset_index(drop=True)


def _pct_to_float(pct: str | None) -> float | None:
    """'79%' -> 0.79"""
    if not pct:
        return None
    try:
        return float(str(pct).rstrip("%")) / 100
    except ValueError:
        return None


def parse_threes_props(data: dict) -> pd.DataFrame:
    """Normalize the markets payload into one row per (player, milestone)."""
    events = {e.get("id"): e for e in data.get("events", [])}
    markets = {m.get("id"): m for m in data.get("markets", [])}

    rows = []
    for sel in data.get("selections", []):
        market = markets.get(sel.get("marketId"))
        if not market:
            continue
        event = events.get(market.get("eventId"), {})
        parts = sel.get("participants") or []
        player = parts[0] if parts else {}
        stat = player.get("statistic") or {}
        odds = sel.get("displayOdds") or {}
        rows.append(
            {
                "event_id": market.get("eventId"),
                "game": event.get("name", ""),
                "game_date": event.get("startEventDate", ""),
                "player_name": player.get("name", ""),
                "player_dkid": player.get("id"),
                "stat": "fg3m",
                "milestone": sel.get("milestoneValue"),
                "milestone_label": sel.get("label", ""),
                "american_odds": odds.get("american", ""),
                "implied_pct": _pct_to_float(odds.get("percentage")),
                "dk_avg_3pm": stat.get("value"),
            }
        )
    return pd.DataFrame(rows)
