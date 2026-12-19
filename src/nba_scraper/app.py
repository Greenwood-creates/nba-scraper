"""Streamlit UI for browsing stored NBA stats.

Run with:  uv run nba-scraper ui
   or:     uv run streamlit run src/nba_scraper/app.py

Reads only the local SQLite database — no live API calls except the explicit
"Refresh" button, which shells out to `nba-scraper update`.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

from nba_scraper.analysis import (
    PROP_STATS,
    STAT_LABELS,
    auto_min_games,
    filter_form,
    filter_props,
    form_display,
    hit_rates,
    props_display,
    recent_form,
)
from nba_scraper.db import DEFAULT_DB_PATH, StatsDB, normalize_name
from nba_scraper.parlays import (
    build_legs,
    generate_parlays,
)

DB_PATH = str(DEFAULT_DB_PATH)
PROJECT_ROOT = Path(__file__).resolve().parents[2]

st.set_page_config(page_title="NBA Stats", layout="wide")

STAT_COLUMNS = [
    "gp", "min", "fgm", "fga", "fg_pct", "fg3m", "fg3a", "fg3_pct",
    "ftm", "fta", "ft_pct", "oreb", "dreb", "reb", "ast", "tov", "stl",
    "blk", "pf", "pts", "plus_minus",
]

AVG_LABELS = {
    "gp": "GP", "min": "MIN", "pts": "PTS", "reb": "REB", "ast": "AST",
    "stl": "STL", "blk": "BLK", "tov": "TOV", "pf": "PF", "fgm": "FGM",
    "fga": "FGA", "fg_pct": "FG%", "fg3m": "3PM", "fg3a": "3PA",
    "fg3_pct": "3P%", "ftm": "FTM", "fta": "FTA", "ft_pct": "FT%",
    "oreb": "OREB", "dreb": "DREB", "plus_minus": "+/-",
}


MIN_GAMES_CHOICES = [
    "Auto (≥60% of window)", "Any (1+)", "3", "5", "8", "10", "15",
]


def resolve_min_games(choice: str, last_n: int | None) -> int:
    if choice.startswith("Auto"):
        return auto_min_games(last_n)
    if choice.startswith("Any"):
        return 1
    return int(choice)


def minutes_to_clock(minutes: float) -> str:
    if pd.isna(minutes):
        return ""
    total = int(round(minutes * 60))
    return f"{total // 60}:{total % 60:02d}"


def season_averages(df: pd.DataFrame) -> pd.DataFrame:
    """Per-player season averages from raw game log rows."""
    if df.empty:
        return pd.DataFrame()
    grouped = df.groupby(
        ["player_id", "player_name", "team_abbreviation"], sort=False
    )
    sums = grouped[[c for c in STAT_COLUMNS if c != "gp" and c != "min"]].sum()
    counts = grouped.size().rename("gp")
    mins = grouped["min"].sum().rename("min_total")
    out = pd.concat([counts, mins, sums], axis=1).reset_index()

    for col in STAT_COLUMNS:
        if col in ("gp", "min"):
            continue
        out[col] = out[col] / out["gp"]
    out["min"] = out["min_total"] / out["gp"]

    # Shot percentages from summed makes/attempts.
    out["fg_pct"] = (out["fgm"] / out["fga"]).where(out["fga"] > 0)
    out["fg3_pct"] = (out["fg3m"] / out["fg3a"]).where(out["fg3a"] > 0)
    out["ft_pct"] = (out["ftm"] / out["fta"]).where(out["fta"] > 0)
    return out


def display_averages(avg: pd.DataFrame) -> pd.DataFrame:
    """Rename/reformat an averages frame for display."""
    if avg.empty:
        return avg
    pct_labels = {"fg_pct": "FG%", "fg3_pct": "3P%", "ft_pct": "FT%"}
    out = pd.DataFrame(
        {
            "Player": avg["player_name"],
            "Team": avg["team_abbreviation"],
            "GP": avg["gp"].astype("Int64"),
            "MIN": avg["min"].map(minutes_to_clock),
        }
    )
    for col in STAT_COLUMNS:
        if col in ("gp", "min"):
            continue
        label = pct_labels.get(col, AVG_LABELS[col])
        values = avg[col]
        out[label] = (values * 100).round(1) if col in pct_labels else values.round(1)
    return out


def render_player_detail(player_id: int, name: str, logs_df: pd.DataFrame,
                         avg_row: pd.Series | None) -> None:
    st.subheader(name)
    if avg_row is not None:
        cols = st.columns(6)
        metrics = [
            ("GP", int(avg_row["gp"])),
            ("PPG", round(avg_row["pts"], 1)),
            ("RPG", round(avg_row["reb"], 1)),
            ("APG", round(avg_row["ast"], 1)),
            ("FG%", f"{avg_row['fg_pct'] * 100:.1f}" if pd.notna(avg_row["fg_pct"]) else "-"),
            ("3P%", f"{avg_row['fg3_pct'] * 100:.1f}" if pd.notna(avg_row["fg3_pct"]) else "-"),
        ]
        for col, (label, value) in zip(cols, metrics):
            col.metric(label, value)

    from nba_scraper.exporter import format_logs

    player_logs = logs_df[logs_df["player_id"] == player_id]
    if player_logs.empty:
        st.info(
            "No stored games for this player in the selected filters — "
            "try a different season or season type in the sidebar."
        )
        return

    chart_df = (
        player_logs.sort_values("game_date")[["game_date", "pts", "reb", "ast"]]
        .set_index("game_date")
        .rename(columns={"pts": "Points", "reb": "Rebounds", "ast": "Assists"})
    )
    st.line_chart(chart_df)

    st.dataframe(
        format_logs(player_logs),
        width="stretch",
        hide_index=True,
    )


def run_update(player_id: int | None = None) -> None:
    cmd = [sys.executable, "-m", "nba_scraper", "update", "--db", DB_PATH]
    if player_id is not None:
        cmd += ["--player", str(player_id)]
    env = {**os.environ, "NBA_STATS_DB": DB_PATH}
    with st.status("Running nba-scraper update...", expanded=True) as status:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, env=env,
            cwd=str(PROJECT_ROOT),
        )
        output = (proc.stdout + proc.stderr).strip().splitlines()
        for line in output[-15:]:
            status.write(line)
        if proc.returncode == 0:
            status.update(label="Update complete", state="complete")
        else:
            status.update(label="Update finished with errors", state="error")
    st.rerun()


def main() -> None:
    with StatsDB(DB_PATH) as db:
        filters = db.log_filters()
        summary = db.summary()

    seasons = filters["seasons"] or [""]
    season_types = filters["season_types"] or ["Regular Season"]
    # Alphabetical order puts "Playoffs" before "Regular Season" — default
    # to regular season and keep a sensible ordering for the rest.
    type_order = ["Regular Season", "Playoffs", "PlayIn", "Play-In",
                  "IST", "Pre Season", "All Star"]
    season_types = sorted(
        season_types,
        key=lambda t: (type_order.index(t) if t in type_order else len(type_order), t),
    )

    # ---- sidebar -------------------------------------------------------
    with st.sidebar:
        st.header("Filters")
        season = st.selectbox("Season", seasons, index=0)
        season_type = st.selectbox("Season type", season_types, index=0)
        st.divider()
        st.header("Refresh")
        st.caption(
            f"{summary['players']} players · {summary['games']} games · "
            f"last fetch {(summary['last_fetch'] or 'never')[:19]}"
        )
        if st.button("Refresh all data", width="stretch"):
            run_update()
        st.caption(
            "Runs `nba-scraper update` — syncs team rosters, then re-fetches "
            "every tracked player's logs. Takes several minutes for the full league."
        )

    # ---- load data -----------------------------------------------------
    with StatsDB(DB_PATH) as db:
        logs = db.query_logs(season=season, season_type=season_type)
        teams = db.list_teams()
        players = db.list_players()

    avg = season_averages(logs)
    avg_display = display_averages(avg) if not avg.empty else pd.DataFrame()

    view = st.radio(
        "View",
        ["Prop Hit %", "Parlays", "DK Props", "Recent Form",
         "Teams", "Players", "Leaderboards"],
        horizontal=True,
    )

    # ---- Teams view ----------------------------------------------------
    if view == "Teams":
        if not teams:
            st.info("No teams tracked yet — run `nba-scraper add-team <team>`.")
            return
        teams_df = pd.DataFrame([
            {
                "Team": f"{t['team_city']} {t['team_name']}".strip() or t["team_id"],
                "Abbr": t["team_abbreviation"],
                "Record": (
                    f"{t['wins']}-{t['losses']}"
                    if t.get("wins") is not None else ""
                ),
                "Conf": t["conference"],
                "Div": t["division"],
                "Players": t["players"],
            }
            for t in teams
        ])
        event = st.dataframe(
            teams_df,
            width="stretch",
            hide_index=True,
            on_select="rerun",
            selection_mode="single-row",
            key="teams_table",
        )
        selection = getattr(event, "selection", None)
        selected_rows = list(getattr(selection, "rows", None) or [])
        if not selected_rows:
            st.info("Click a team row above to see its players and stats.")
            return

        team = teams[selected_rows[0]]
        tid = team["team_id"]
        abbrev = team["team_abbreviation"] or ""
        record = (
            f"{team['wins']}-{team['losses']}"
            if team.get("wins") is not None else ""
        )
        st.subheader(
            f"{team['team_city']} {team['team_name']}"
            + (f"  ·  {record}" if record else "")
        )

        roster_players = [p for p in players if p.get("team_id") == tid]
        if not roster_players:
            st.info("No players stored for this team yet.")
            return

        # Full roster (including players with no games in the current
        # filters) left-joined with season averages.
        roster_raw = pd.DataFrame([
            {
                "player_id": p["player_id"],
                "player_name": p["display_name"] or f"Player {p['player_id']}",
                "team_abbreviation": abbrev or p["team"] or "",
            }
            for p in roster_players
        ])
        stat_cols = [c for c in ["gp", "min"] + STAT_COLUMNS]
        if avg.empty:
            for c in stat_cols:
                roster_raw[c] = float("nan")
            merged = roster_raw
        else:
            merged = roster_raw.merge(
                avg.drop(columns=["player_name", "team_abbreviation"]),
                on="player_id",
                how="left",
            )
            for c in stat_cols:
                if c not in merged.columns:
                    merged[c] = float("nan")

        roster_disp = display_averages(merged).sort_values(
            "PTS", ascending=False, na_position="last"
        )
        st.dataframe(roster_disp, width="stretch", hide_index=True)

        names = {
            p["player_id"]: p["display_name"] or f"Player {p['player_id']}"
            for p in roster_players
        }

        def _sort_pts(pid: int) -> float:
            if avg.empty:
                return -1.0
            rows = avg[avg["player_id"] == pid]
            return float(rows["pts"].iloc[0]) if len(rows) else -1.0

        pid = st.selectbox(
            "Player detail",
            sorted(names, key=_sort_pts, reverse=True),
            format_func=lambda x: names[x],
        )
        avg_row = (
            avg[avg["player_id"] == pid].iloc[0]
            if not avg.empty and (avg["player_id"] == pid).any()
            else None
        )
        render_player_detail(pid, names[pid], logs, avg_row)

    # ---- Players view --------------------------------------------------
    elif view == "Players":
        if not players:
            st.info("No players tracked yet — run `nba-scraper add <player>` "
                    "or `nba-scraper add-team <team>`.")
            return
        search = st.text_input("Search players", "")
        options = [
            p for p in players
            if not search
            or search.lower() in p["display_name"].lower()
        ]
        if not options:
            st.warning("No players match that search.")
            return
        labels = [
            f"{p['display_name']} — {p['team'] or '?'}" for p in options
        ]
        chosen = st.selectbox("Player", labels)
        player = options[labels.index(chosen)]
        pid = player["player_id"]

        avg_row = (
            avg[avg["player_id"] == pid].iloc[0]
            if not avg.empty and (avg["player_id"] == pid).any()
            else None
        )
        detail_logs = logs
        c1, c2 = st.columns([4, 1])
        with c1:
            st.caption(
                f"{player['position'] or '—'} · team_id {player.get('team_id') or '—'}"
            )
        with c2:
            if st.button("Refresh this player", width="stretch"):
                run_update(pid)
        render_player_detail(pid, player["display_name"], detail_logs, avg_row)

    # ---- Recent Form view ----------------------------------------------
    elif view == "Recent Form":
        c1, c2, c3 = st.columns(3)
        with c1:
            last_n = st.selectbox("Last N games", [5, 10, 15, 20], index=1)
        with c2:
            team_labels = {
                f"{t['team_city']} {t['team_name']} ({t['team_abbreviation']})".strip():
                t["team_id"]
                for t in teams
            }
            team_choice = st.selectbox(
                "Team", ["All teams"] + sorted(team_labels)
            )
        with c3:
            sort_label = st.selectbox(
                "Sort by",
                ["3PA/g", "3PM/g", "3P%", "PTS", "REB", "AST"],
            )

        with st.expander("Advanced filters"):
            a1, a2, a3 = st.columns(3)
            with a1:
                min_games_choice = st.selectbox(
                    "Min games played", MIN_GAMES_CHOICES
                )
            with a2:
                min_3pa = st.number_input("Min 3PA/g", 0.0, 20.0, 0.0, 0.5)
            with a3:
                scope = st.selectbox(
                    "Games counted",
                    ["Season/type filters", "All stored games"],
                )
        sort_col = {
            "3PA/g": "fg3a", "3PM/g": "fg3m", "3P%": "fg3_pct",
            "PTS": "pts", "REB": "reb", "AST": "ast",
        }[sort_label]

        if scope == "All stored games":
            with StatsDB(DB_PATH) as db:
                form_logs = db.query_logs()
            st.caption(
                "Window uses every stored game — sidebar season/type filters "
                "are ignored for this view."
            )
        else:
            form_logs = logs
            st.caption(
                f"Window uses {season} · {season_type} games only."
            )

        form = recent_form(form_logs, last_n=last_n)

        if team_choice != "All teams":
            tid = team_labels[team_choice]
            team_pids = {p["player_id"] for p in players if p.get("team_id") == tid}
            form = form[form["player_id"].isin(team_pids)]

        form = filter_form(
            form,
            min_games=resolve_min_games(min_games_choice, last_n),
            min_3pa=float(min_3pa),
            sort=sort_col,
        )
        if form.empty:
            st.info(
                "No players match those filters — lower the thresholds or "
                "widen the window scope."
            )
            return

        st.caption(f"{len(form)} players · last {last_n} games · sorted by {sort_label}")
        st.dataframe(
            form_display(form), width="stretch", hide_index=True
        )

        chart_col = {
            "3PA/g": "fg3a", "3PM/g": "fg3m", "3P%": "fg3_pct",
            "PTS": "pts", "REB": "reb", "AST": "ast",
        }[sort_label]
        top = form.nlargest(15, chart_col)
        st.bar_chart(top.set_index("player_name")[chart_col])

        detail_avg = season_averages(form_logs)
        names = dict(zip(form["player_id"], form["player_name"]))
        pid = st.selectbox(
            "Player detail",
            list(form["player_id"]),
            format_func=lambda x: names[x],
        )
        avg_row = (
            detail_avg[detail_avg["player_id"] == pid].iloc[0]
            if not detail_avg.empty and (detail_avg["player_id"] == pid).any()
            else None
        )
        render_player_detail(pid, names[pid], form_logs, avg_row)

    # ---- Prop Hit % view -------------------------------------------------
    elif view == "Prop Hit %":
        c1, c2, c3, c4 = st.columns(4)
        stat_labels = [STAT_LABELS[s] for s in PROP_STATS]
        stat_cols = dict(zip(stat_labels, PROP_STATS))
        with c1:
            stat_label = st.selectbox("Stat", stat_labels, index=0)
            stat = stat_cols[stat_label]
            target = st.number_input("Target", 0.0, 100.0, 2.0, 0.5)
        with c2:
            last_n_raw = st.selectbox("Last N games", [5, 10, 15, 20, "All"], index=1)
            last_n = None if last_n_raw == "All" else int(last_n_raw)
            direction = st.selectbox("Direction", ["Over", "Under"])
        with c3:
            team_labels = {
                f"{t['team_city']} {t['team_name']} ({t['team_abbreviation']})".strip():
                t["team_id"]
                for t in teams
            }
            team_choice = st.selectbox(
                "Team", ["All teams"] + sorted(team_labels)
            )
        with c4:
            sort_label = st.selectbox("Sort by", ["Hit%", "Avg", "GP"])

        with st.expander("Advanced filters"):
            a1, a2, a3 = st.columns(3)
            with a1:
                min_games_choice = st.selectbox(
                    "Min games played", MIN_GAMES_CHOICES
                )
            with a2:
                scope = st.selectbox(
                    "Games counted",
                    ["Season/type filters", "All stored games"],
                )
            with a3:
                min_avg = st.number_input("Min avg", 0.0, 100.0, 0.0, 0.1)

        if scope == "All stored games":
            with StatsDB(DB_PATH) as db:
                prop_logs = db.query_logs()
            st.caption(
                "Window uses every stored game — sidebar season/type filters "
                "are ignored for this view."
            )
        else:
            prop_logs = logs
            st.caption(
                f"Window uses {season} · {season_type} games only."
            )

        props = hit_rates(
            prop_logs,
            stat=stat,
            target=float(target),
            last_n=last_n,
            direction=direction.lower(),
        )

        if team_choice != "All teams":
            tid = team_labels[team_choice]
            team_pids = {p["player_id"] for p in players if p.get("team_id") == tid}
            props = props[props["player_id"].isin(team_pids)]

        sort_col = {"Hit%": "hit_pct", "Avg": "avg", "GP": "gp"}[sort_label]
        props = filter_props(
            props,
            min_games=resolve_min_games(min_games_choice, last_n),
            min_avg=float(min_avg) or None,
            sort=sort_col,
        )
        if props.empty:
            st.info(
                "No players match those filters — lower the target/min-games "
                "or widen the window."
            )
            return

        direction_sign = "≥" if direction == "Over" else "≤"
        st.caption(
            f"{stat_label} {direction_sign} {target:g} · "
            f"last {'all' if last_n is None else last_n} games · "
            f"{len(props)} players"
        )
        disp = props_display(
            props, stat=stat, target=float(target), direction=direction.lower()
        )

        # DraftKings 'X+ threes' milestone lines for this exact target —
        # only meaningful for fg3m Over with a whole-number target.
        if (
            stat == "fg3m"
            and direction == "Over"
            and float(target).is_integer()
        ):
            with StatsDB(DB_PATH) as db:
                dk_props = db.query_props(stat="fg3m")
            if not dk_props.empty:
                starts = pd.to_datetime(
                    dk_props["game_date"], utc=True, errors="coerce"
                )
                dk_props = dk_props[starts > pd.Timestamp.now(tz="UTC")]
            if not dk_props.empty:
                milestone = int(target)
                dk_sub = dk_props[dk_props["milestone"] == milestone].copy()
                dk_sub["_key"] = dk_sub["player_name"].map(normalize_name)
                # latest game per player
                dk_sub = (
                    dk_sub.sort_values("game_date").groupby("_key").tail(1)
                )
                dk_map = {r["_key"]: r for _, r in dk_sub.iterrows()}
                if dk_map:
                    hit_pcts = (props["hit_pct"] * 100).round(1)
                    dk_pct_l, dk_odds_l, edge_l = [], [], []
                    for name, hp in zip(props["player_name"], hit_pcts):
                        row = dk_map.get(normalize_name(name))
                        if row is not None and pd.notna(row["implied_pct"]):
                            dp = round(row["implied_pct"] * 100, 1)
                            dk_pct_l.append(dp)
                            dk_odds_l.append(row["american_odds"])
                            edge_l.append(round(hp - dp, 1))
                        else:
                            dk_pct_l.append(None)
                            dk_odds_l.append("")
                            edge_l.append(None)
                    disp["DK %"] = dk_pct_l
                    disp["DK Odds"] = dk_odds_l
                    disp["Edge"] = edge_l
                    st.caption(
                        "DK %/Odds from DraftKings 'X+ threes' milestones "
                        "(run `nba-scraper dk-props` to refresh). "
                        "Edge = your Hit% − DK implied % (includes vig)."
                    )

        st.dataframe(disp, width="stretch", hide_index=True)

        chart_col = {"Hit%": "Hit%", "Avg": "Avg", "GP": "GP"}[sort_label]
        top = disp.nlargest(15, chart_col)
        st.bar_chart(top.set_index("Player")[chart_col])

        # ---- player lookup --------------------------------------------
        st.subheader("Player lookup")
        search = st.text_input("Search player", key="prop_player_search")
        matches = [
            p for p in players
            if not search or search.lower() in p["display_name"].lower()
        ]
        if matches:
            labels = [
                f"{p['display_name']} — {p['team'] or '?'}" for p in matches
            ]
            chosen = st.selectbox("Player", labels, key="prop_player_pick")
            lookup = matches[labels.index(chosen)]
            lpid = lookup["player_id"]

            single = hit_rates(
                prop_logs[prop_logs["player_id"] == lpid],
                stat=stat,
                target=float(target),
                last_n=last_n,
                direction=direction.lower(),
            )
            if single.empty:
                st.info("No stored games for this player in the selected scope.")
            else:
                r = single.iloc[0]
                m1, m2, m3, m4 = st.columns(4)
                m1.metric("Hit%", f"{r['hit_pct'] * 100:.1f}%")
                m2.metric("GP", int(r["gp"]))
                m3.metric("Hits", int(r["hits"]))
                m4.metric(f"Avg {stat_label}", round(float(r["avg"]), 2))

                floor = resolve_min_games(min_games_choice, last_n)
                if int(r["gp"]) < floor:
                    st.caption(
                        f"Below the min-games floor ({floor}) — treat this "
                        "hit rate as a small sample."
                    )

                gl = prop_logs[prop_logs["player_id"] == lpid].sort_values(
                    ["game_date", "game_id"], ascending=[False, False]
                )
                if last_n:
                    gl = gl.head(last_n)
                stat_val = gl[stat]
                hit_mask = (
                    (stat_val >= float(target))
                    if direction == "Over"
                    else (stat_val <= float(target))
                )
                games = pd.DataFrame(
                    {
                        "Date": gl["game_date"],
                        "Matchup": gl["matchup"],
                        "W/L": gl["wl"],
                        stat_label: stat_val,
                        "Result": hit_mask.map({True: "Hit", False: "Miss"}),
                    }
                )
                st.dataframe(games, width="stretch", hide_index=True)
        else:
            st.warning("No players match that search.")

        detail_avg = season_averages(prop_logs)
        names = dict(zip(props["player_id"], props["player_name"]))
        pid = st.selectbox(
            "Player detail",
            list(props["player_id"]),
            format_func=lambda x: names[x],
        )
        avg_row = (
            detail_avg[detail_avg["player_id"] == pid].iloc[0]
            if not detail_avg.empty and (detail_avg["player_id"] == pid).any()
            else None
        )
        render_player_detail(pid, names[pid], prop_logs, avg_row)

    # ---- DK Props view ---------------------------------------------------
    elif view == "DK Props":
        with StatsDB(DB_PATH) as db:
            dk_props = db.query_props(stat="fg3m")
        if not dk_props.empty:
            starts = pd.to_datetime(
                dk_props["game_date"], utc=True, errors="coerce"
            )
            dk_props = dk_props[starts > pd.Timestamp.now(tz="UTC")]
        if dk_props.empty:
            st.info(
                "No upcoming DraftKings props stored — run "
                "`nba-scraper dk-props` to fetch tonight's board."
            )
            return

        c1, c2, c3 = st.columns(3)
        milestones = sorted(int(m) for m in dk_props["milestone"].dropna().unique())
        default_m = 2 if 2 in milestones else milestones[len(milestones) // 2]
        with c1:
            milestone = st.selectbox(
                "Milestone", [f"{m}+" for m in milestones],
                index=milestones.index(default_m),
            )
        with c2:
            last_n = st.selectbox("Last N games", [5, 10, 15, 20], index=1)
        with c3:
            sort_label = st.selectbox("Sort by", ["Edge", "DK %", "Hit%", "Player"])
            min_games_choice = st.selectbox("Min games played", MIN_GAMES_CHOICES)

        m = int(milestone.rstrip("+"))
        board = dk_props[dk_props["milestone"] == m].copy()
        board["_key"] = board["player_name"].map(normalize_name)

        # Our empirical hit rate for the same milestone over recent games.
        with StatsDB(DB_PATH) as db:
            all_logs = db.query_logs()
        hr = hit_rates(
            all_logs, stat="fg3m", target=float(m),
            last_n=int(last_n), direction="over",
        )
        hr["_key"] = hr["player_name"].map(normalize_name)
        merged = board.merge(
            hr[["_key", "gp", "hit_pct"]], on="_key", how="left"
        )
        # Small samples make hit rate meaningless (1 game = 0% or 100%) —
        # blank our side of the comparison below the min-games floor but
        # keep the DK line visible.
        floor = resolve_min_games(min_games_choice, int(last_n))
        below_floor = merged["gp"].fillna(0) < floor
        merged.loc[below_floor, "hit_pct"] = float("nan")
        merged["dk_pct"] = merged["implied_pct"] * 100
        merged["edge"] = merged["hit_pct"] * 100 - merged["dk_pct"]

        disp = pd.DataFrame(
            {
                "Game": merged["game"],
                "Tip (UTC)": merged["game_date"].str[:16].str.replace("T", " "),
                "Player": merged["player_name"],
                "DK %": merged["dk_pct"].round(1),
                "DK Odds": merged["american_odds"],
                "Hit%": (merged["hit_pct"] * 100).round(1),
                "GP": merged["gp"].astype("Int64"),
                "Edge": merged["edge"].round(1),
                "DK 3PM avg": merged["dk_avg_3pm"],
            }
        )
        sort_map = {
            "Edge": ("Edge", False), "DK %": ("DK %", False),
            "Hit%": ("Hit%", False), "Player": ("Player", True),
        }
        sort_col, asc = sort_map[sort_label]
        disp = disp.sort_values(sort_col, ascending=asc, na_position="last")

        st.caption(
            f"DraftKings '{milestone} threes' prices vs your last-{last_n}-game "
            f"hit rate (min {floor} games — smaller samples show blank "
            "Hit%/Edge). Edge = Hit% − DK implied % (vig included — treat "
            "as a lead, not a guarantee)."
        )
        st.dataframe(disp, width="stretch", hide_index=True)

        chart_df = disp.dropna(subset=["Edge"]).nlargest(15, "Edge")
        if not chart_df.empty:
            st.bar_chart(chart_df.set_index("Player")["Edge"])

        matched = merged[merged["player_id"].notna()]
        if not matched.empty:
            pid_name = {
                int(r["player_id"]): r["player_name"] for _, r in matched.iterrows()
            }
            pid = st.selectbox(
                "Player detail",
                list(pid_name),
                format_func=lambda x: pid_name[x],
            )
            detail_avg = season_averages(all_logs)
            avg_row = (
                detail_avg[detail_avg["player_id"] == pid].iloc[0]
                if not detail_avg.empty
                and (detail_avg["player_id"] == pid).any()
                else None
            )
            render_player_detail(pid, pid_name[pid], all_logs, avg_row)

    # ---- Parlays view ---------------------------------------------------
    elif view == "Parlays":
        with StatsDB(DB_PATH) as db:
            dk_props = db.query_props(stat="fg3m")
            all_logs = db.query_logs()
        if not dk_props.empty:
            starts = pd.to_datetime(
                dk_props["game_date"], utc=True, errors="coerce"
            )
            dk_props = dk_props[starts > pd.Timestamp.now(tz="UTC")]
        if dk_props.empty or all_logs.empty:
            st.info(
                "No upcoming DraftKings props or no game logs — run "
                "`nba-scraper dk-props` and `nba-scraper update` first."
            )
            return

        milestones_present = sorted(
            int(m) for m in dk_props["milestone"].dropna().unique()
        )
        default_m = (
            2 if 2 in milestones_present
            else milestones_present[len(milestones_present) // 2]
        )
        c1, c2, c3, c4 = st.columns(4)
        with c1:
            milestone_choice = st.selectbox(
                "Threes line",
                [f"{m}+" for m in milestones_present],
                index=milestones_present.index(default_m),
            )
        with c2:
            legs_count = st.selectbox(
                "Number of legs", [1, 2, 3, 4, 5, 6, 8, 10, 12, 15],
                index=4,
            )
        with c3:
            last_n = st.selectbox("Last N games", [5, 10, 15, 20], index=1)
        with c4:
            min_games_choice = st.selectbox("Min games played", MIN_GAMES_CHOICES)

        selected = [int(milestone_choice.rstrip("+"))]

        legs = build_legs(
            dk_props, all_logs,
            last_n=int(last_n),
            min_games=resolve_min_games(min_games_choice, int(last_n)),
            milestones=selected,
        )
        parlays, notes = generate_parlays(
            legs, milestones=selected, leg_counts=[int(legs_count)],
        )

        if not parlays:
            st.info("No parlays could be built with these settings.")
            return

        for i, p in enumerate(parlays):
            with st.expander(
                f"{p['name']} — {p['combined_hit_pct'] * 100:.1f}% hit · "
                f"{p['combined_odds_american']} · EV {p['ev'] * 100:+.1f}%",
                expanded=(i == 0),
            ):
                leg_disp = pd.DataFrame(
                    [
                        {
                            "Player": leg["player_name"],
                            "Line": leg["milestone_label"],
                            "Hit%": round(leg["hit_pct"] * 100, 1),
                            "GP": leg["gp"],
                            "3PM avg": (
                                round(leg["fg3m_avg"], 2)
                                if leg["fg3m_avg"] is not None else ""
                            ),
                            "Odds": leg["american_odds"],
                            "DK %": (
                                round(leg["dk_pct"], 1)
                                if leg["dk_pct"] is not None else ""
                            ),
                            "Game": leg["game"],
                        }
                        for leg in p["legs"]
                    ]
                )
                st.dataframe(leg_disp, width="stretch", hide_index=True)

    # ---- Leaderboards view ---------------------------------------------
    elif view == "Leaderboards":
        if avg_display.empty:
            st.info("No stats stored for the selected filters.")
            return
        st.dataframe(
            avg_display.sort_values("PTS", ascending=False),
            width="stretch",
            hide_index=True,
        )
        stat = st.selectbox(
            "Chart stat",
            ["PTS", "REB", "AST", "STL", "BLK", "3PM", "+/-"],
        )
        top = avg_display.nlargest(15, stat)
        st.bar_chart(top.set_index("Player")[stat])


main()
