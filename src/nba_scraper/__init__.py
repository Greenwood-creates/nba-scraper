"""nba-scraper: scrape and store NBA player box score data."""

from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

import pandas as pd

from nba_scraper.analysis import (
    PROP_STATS,
    auto_min_games,
    filter_form,
    filter_props,
    form_display,
    hit_rates,
    props_display,
    recent_form,
)
from nba_scraper.client import (
    SEASON_TYPES,
    TEAM_IDS,
    NBAClient,
    current_season,
)
from nba_scraper.db import DEFAULT_DB_PATH, StatsDB, normalize_name
from nba_scraper.dk import DKClient
from nba_scraper.exporter import export_logs, format_logs
from nba_scraper.parlays import (
    build_legs,
    generate_parlays,
    parlays_legs,
)
from nba_scraper.scraper import (
    parse_player_id,
    parse_team_id,
    scrape_player_boxscores,
)


def _season(s: str) -> str:
    if not re.fullmatch(r"\d{4}-\d{2}", s):
        raise argparse.ArgumentTypeError(f"expected season like 2026-27, got {s!r}")
    return s


def _add_fetch_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--season",
        type=_season,
        default=current_season(),
        metavar="YYYY-YY",
        help=f"NBA season label like 2026-27 (default: {current_season()})",
    )
    parser.add_argument(
        "--season-type",
        dest="season_type",
        default="Regular Season",
        choices=SEASON_TYPES,
        help="season type filter (default: Regular Season)",
    )
    parser.add_argument(
        "--last-n",
        dest="last_n_games",
        type=int,
        default=0,
        metavar="N",
        help="only fetch the most recent N games",
    )
    parser.add_argument(
        "--poround",
        type=int,
        default=0,
        metavar="N",
        help="playoff round filter for --season-type Playoffs (0 = all rounds)",
    )


def _add_db_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--db",
        default=str(DEFAULT_DB_PATH),
        help=f"SQLite database path (default: {DEFAULT_DB_PATH})",
    )


def _add_delay_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--delay",
        type=float,
        default=0.25,
        metavar="SECONDS",
        help="pause between player fetches (default: 0.25; use 0 to disable)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nba-scraper",
        description="Scrape NBA player traditional box scores and store them locally.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser(
        "scrape", help="fetch game logs and print them or write a one-off CSV"
    )
    p.add_argument(
        "source",
        help="nba.com stats player URL or numeric player ID",
    )
    _add_fetch_args(p)
    p.add_argument("--output", "-o", help="write results to a CSV file")
    p.add_argument("--full", action="store_true", help="include all API columns")
    p.set_defaults(func=cmd_scrape)

    p = sub.add_parser(
        "add", help="track a player and import their game logs into the database"
    )
    p.add_argument("source", help="nba.com stats player URL or numeric player ID")
    _add_fetch_args(p)
    _add_db_args(p)
    _add_delay_arg(p)
    p.set_defaults(func=cmd_add)

    p = sub.add_parser(
        "add-team",
        help="track a team and import game logs for every player on its roster",
    )
    p.add_argument(
        "source",
        help="nba.com stats team URL, numeric team ID, or 'all' for every team",
    )
    _add_fetch_args(p)
    _add_db_args(p)
    _add_delay_arg(p)
    p.set_defaults(func=cmd_add_team)

    p = sub.add_parser(
        "update", help="re-fetch game logs for all tracked players (daily job)"
    )
    p.add_argument(
        "--player",
        action="append",
        metavar="ID",
        help="only update this player ID (repeatable; default: all tracked)",
    )
    p.add_argument("--season", type=_season, default=current_season(), metavar="YYYY-YY")
    p.add_argument(
        "--season-type",
        dest="season_type",
        default="Regular Season",
        choices=SEASON_TYPES,
    )
    p.add_argument("--poround", type=int, default=0, metavar="N")
    p.add_argument(
        "--no-sync",
        action="store_true",
        help="skip re-fetching rosters for tracked teams before updating",
    )
    _add_db_args(p)
    _add_delay_arg(p)
    p.set_defaults(func=cmd_update)

    p = sub.add_parser("teams", help="list tracked teams")
    _add_db_args(p)
    p.set_defaults(func=cmd_teams)

    p = sub.add_parser(
        "remove-team",
        help="stop tracking a team and delete its players' stored games",
    )
    p.add_argument("team", help="numeric team ID, team URL, or 'all'")
    _add_db_args(p)
    p.set_defaults(func=cmd_remove_team)

    p = sub.add_parser("players", help="list tracked players")
    _add_db_args(p)
    p.set_defaults(func=cmd_players)

    p = sub.add_parser("remove", help="stop tracking a player and delete their games")
    p.add_argument("player_id", help="numeric player ID")
    _add_db_args(p)
    p.set_defaults(func=cmd_remove)

    p = sub.add_parser("games", help="print stored game logs for a player or team")
    p.add_argument("player_id", nargs="?", help="numeric player ID")
    p.add_argument("--team", metavar="ID", help="show this team's players instead")
    p.add_argument("--season", type=_season, metavar="YYYY-YY")
    p.add_argument(
        "--season-type",
        dest="season_type",
        choices=SEASON_TYPES,
    )
    _add_db_args(p)
    p.set_defaults(func=cmd_games)

    p = sub.add_parser(
        "export", help="write stored game logs to a formatted .csv or .xlsx file"
    )
    p.add_argument(
        "--player",
        action="append",
        metavar="ID",
        help="only export this player ID (repeatable; default: all)",
    )
    p.add_argument("--team", metavar="ID", help="only export this team's players")
    p.add_argument("--season", type=_season, metavar="YYYY-YY")
    p.add_argument("--season-type", dest="season_type", choices=SEASON_TYPES)
    p.add_argument(
        "--output",
        "-o",
        default="data/boxscores.xlsx",
        help="output file; .xlsx gets formatting, anything else is CSV "
        "(default: data/boxscores.xlsx)",
    )
    _add_db_args(p)
    p.set_defaults(func=cmd_export)

    p = sub.add_parser(
        "form",
        help="per-player averages over their most recent N games "
        "(3-point volume/efficiency focus)",
    )
    p.add_argument("--last-n", dest="last_n", type=int, default=10, metavar="N",
                   help="games in the recent-form window (default: 10)")
    p.add_argument("--min-games", dest="min_games", type=int, default=None,
                   help="minimum games played inside the window "
                        "(default: ~60%% of --last-n)")
    p.add_argument("--min-3pa", dest="min_3pa", type=float, default=0.0,
                   help="minimum average 3PA per game in the window")
    p.add_argument("--sort", default="fg3a",
                   choices=["fg3a", "fg3m", "fg3_pct", "pts", "reb", "ast"],
                   help="sort column (default: fg3a = 3PA per game)")
    p.add_argument("--season", type=_season, metavar="YYYY-YY",
                   help="restrict to a season (default: all stored)")
    p.add_argument("--season-type", dest="season_type", choices=SEASON_TYPES,
                   help="restrict to a season type (default: all stored)")
    p.add_argument("--team", metavar="ID",
                   help="only this team's players (ID or team URL)")
    p.add_argument("--player", action="append", metavar="ID",
                   help="only this player ID (repeatable)")
    p.add_argument("--output", "-o", help="write results to a .csv or .xlsx file")
    _add_db_args(p)
    p.set_defaults(func=cmd_form)

    p = sub.add_parser(
        "props",
        help="player prop hit rates — how often a stat clears a target "
        "over recent games",
    )
    p.add_argument("--stat", default="fg3m", choices=PROP_STATS,
                   help="stat to target (default: fg3m = 3PM)")
    p.add_argument("--target", type=float, required=True, metavar="N",
                   help="target line, e.g. 2 for '2+ made threes'")
    p.add_argument("--direction", choices=["over", "under"], default="over",
                   help="over = stat >= target (default), under = stat <= target")
    p.add_argument("--last-n", dest="last_n", type=int, default=10, metavar="N",
                   help="games in the window; 0 = all stored games (default: 10)")
    p.add_argument("--min-games", dest="min_games", type=int, default=None,
                   help="minimum games in the window "
                        "(default: ~60%% of --last-n, or 10 for --last-n 0)")
    p.add_argument("--min-avg", dest="min_avg", type=float, default=None,
                   help="minimum per-game average of --stat")
    p.add_argument("--sort", default="hit_pct",
                   choices=["hit_pct", "avg", "gp", "hits"],
                   help="sort column (default: hit_pct)")
    p.add_argument("--season", type=_season, metavar="YYYY-YY",
                   help="restrict to a season (default: all stored)")
    p.add_argument("--season-type", dest="season_type", choices=SEASON_TYPES,
                   help="restrict to a season type (default: all stored)")
    p.add_argument("--team", metavar="ID",
                   help="only this team's players (ID or team URL)")
    p.add_argument("--player", action="append", metavar="ID",
                   help="only this player ID (repeatable)")
    p.add_argument("--output", "-o", help="write results to a .csv or .xlsx file")
    _add_db_args(p)
    p.set_defaults(func=cmd_props)

    p = sub.add_parser(
        "dk-props",
        help="fetch DraftKings NBA 'threes made' milestone props and store them",
    )
    p.add_argument("--output", "-o", help="write raw prop rows to .csv/.xlsx")
    _add_db_args(p)
    p.set_defaults(func=cmd_dk_props)

    p = sub.add_parser(
        "parlays",
        help="build diversified DraftKings threes parlays "
        "(safe/balanced/longshot tiers per milestone + mixed)",
    )
    p.add_argument("--milestones", default="1,2,3", metavar="LIST",
                   help="comma-separated 'X+' milestones to build parlays "
                        "for (default: 1,2,3)")
    p.add_argument("--last-n", dest="last_n", type=int, default=10,
                   metavar="N",
                   help="games in the hit-rate window; 0 = all stored "
                        "(default: 10)")
    p.add_argument("--min-games", dest="min_games", type=int, default=None,
                   help="minimum games in the window "
                        "(default: ~60%% of --last-n, or 10 for --last-n 0)")
    p.add_argument("--legs", default="5", metavar="COUNTS",
                   help="comma-separated leg counts — one top-N safest "
                        "parlay per count (default: 5)")
    p.add_argument("--season", type=_season, metavar="YYYY-YY",
                   help="restrict hit-rate logs to a season (default: all)")
    p.add_argument("--season-type", dest="season_type", choices=SEASON_TYPES,
                   help="restrict hit-rate logs to a season type")
    p.add_argument("--team", metavar="ID",
                   help="only this team's players (ID or team URL)")
    p.add_argument("--player", action="append", metavar="ID",
                   help="only this player ID (repeatable)")
    p.add_argument("--output", "-o", help="write leg-level rows to .csv/.xlsx")
    _add_db_args(p)
    p.set_defaults(func=cmd_parlays)

    p = sub.add_parser("stats", help="show database summary")
    _add_db_args(p)
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("ui", help="launch the Streamlit web UI")
    _add_db_args(p)
    p.set_defaults(func=cmd_ui)

    return parser


def _print_df(df: pd.DataFrame) -> None:
    pd.set_option("display.max_columns", None)
    pd.set_option("display.width", 250)
    print(format_logs(df).to_string(index=False))


# -- commands ---------------------------------------------------------------


def cmd_scrape(args: argparse.Namespace) -> None:
    df = scrape_player_boxscores(
        args.source,
        season=args.season,
        season_type=args.season_type,
        last_n_games=args.last_n_games,
        poround=args.poround,
        full=args.full,
    )
    if df.empty:
        print(
            f"No games found for {args.source} "
            f"({args.season}, {args.season_type}).",
            file=sys.stderr,
        )
        sys.exit(1)
    if args.output:
        if args.full:
            df.to_csv(args.output, index=False)
        else:
            # Match the formatted style of `export` output.
            df["season_type"] = args.season_type
            df.columns = df.columns.str.lower()
            export_logs(df, args.output)
        print(f"Wrote {len(df)} games to {args.output}", file=sys.stderr)
    else:
        pd.set_option("display.max_columns", None)
        pd.set_option("display.width", 250)
        print(df.to_string(index=False))


def _fetch_and_store(
    db: StatsDB,
    source: str,
    args: argparse.Namespace,
    meta: dict | None = None,
    client: NBAClient | None = None,
) -> int:
    """Fetch logs for one player and upsert them. Returns rows stored.

    `meta` may supply display_name/team/position/team_id (e.g. from a team
    roster) to skip the extra commonplayerinfo lookup.
    """
    client = client or NBAClient()
    player_id = parse_player_id(source)
    df = scrape_player_boxscores(
        player_id,
        season=args.season,
        season_type=args.season_type,
        last_n_games=getattr(args, "last_n_games", 0),
        poround=getattr(args, "poround", 0),
        client=client,
    )

    meta = meta or {}
    existing = db.get_player(player_id) or {}
    name = meta.get("name") or existing.get("display_name") or ""
    team = meta.get("team") or existing.get("team") or ""
    position = meta.get("position") or existing.get("position") or ""
    team_id = meta.get("team_id", existing.get("team_id"))

    if not name:
        try:
            info = client.player_info(player_id)
            name = info.get("DISPLAY_FIRST_LAST", "")
            team = team or info.get("TEAM_ABBREVIATION", "")
            position = position or info.get("POSITION", "")
        except Exception:
            pass
    if not name and not df.empty:
        name = str(df["PLAYER_NAME"].iloc[0])
        team = team or str(df["TEAM_ABBREVIATION"].iloc[0])

    db.upsert_player(
        player_id, name or f"Player {player_id}", team, position, team_id=team_id
    )
    return db.upsert_game_logs(player_id, args.season_type, df)


def _maybe_delay(args: argparse.Namespace) -> None:
    delay = getattr(args, "delay", 0)
    if delay:
        time.sleep(delay)


def cmd_add(args: argparse.Namespace) -> None:
    with StatsDB(args.db) as db:
        count = _fetch_and_store(db, args.source, args, client=NBAClient())
    player_id = parse_player_id(args.source)
    print(f"Tracking player {player_id}: stored {count} games "
          f"({args.season}, {args.season_type}).")


def _resolve_team_ids(source: str) -> list[int]:
    if source.strip().lower() == "all":
        return TEAM_IDS
    return [int(parse_team_id(source))]


def _sync_team_rosters(db: StatsDB, client: NBAClient) -> None:
    """Re-fetch rosters for tracked teams; registers new players."""
    for team in db.list_teams():
        tid = team["team_id"]
        label = team.get("team_name") or f"team {tid}"
        try:
            page = client.team_page(tid)
        except Exception as e:
            print(f"roster sync failed for {label}: {e}", file=sys.stderr)
            continue
        info = page["info"]
        abbrev = info.get("TEAM_ABBREVIATION", team.get("team_abbreviation", ""))
        db.upsert_team(
            tid,
            info.get("TEAM_NAME", team.get("team_name", "")),
            abbrev,
            info.get("TEAM_CITY", team.get("team_city", "")),
            info.get("TEAM_CONFERENCE", team.get("conference", "")),
            info.get("TEAM_DIVISION", team.get("division", "")),
            wins=info.get("W"),
            losses=info.get("L"),
        )
        added = 0
        for p in page["roster"]:
            pid = p.get("PLAYER_ID")
            if not pid:
                continue
            if db.get_player(pid) is None:
                added += 1
            db.upsert_player(
                pid,
                p.get("PLAYER", ""),
                abbrev,
                p.get("POSITION", ""),
                team_id=tid,
            )
        suffix = f" ({added} new)" if added else ""
        print(f"roster sync: {label}: {len(page['roster'])} players{suffix}")


def cmd_add_team(args: argparse.Namespace) -> None:
    client = NBAClient()
    team_ids = _resolve_team_ids(args.source)
    total_games = 0
    with StatsDB(args.db) as db:
        for tid in team_ids:
            try:
                page = client.team_page(tid)
            except Exception as e:
                print(f"team {tid}: FAILED - {e}", file=sys.stderr)
                continue
            info = page["info"]
            abbrev = info.get("TEAM_ABBREVIATION", "")
            label = f"{info.get('TEAM_CITY', '')} {info.get('TEAM_NAME', '')}".strip()
            db.upsert_team(
                tid,
                info.get("TEAM_NAME", ""),
                abbrev,
                info.get("TEAM_CITY", ""),
                info.get("TEAM_CONFERENCE", ""),
                info.get("TEAM_DIVISION", ""),
                wins=info.get("W"),
                losses=info.get("L"),
            )
            print(f"{label or tid}: {len(page['roster'])} players on roster")
            for p in page["roster"]:
                pid = p.get("PLAYER_ID")
                if not pid:
                    continue
                meta = {
                    "name": p.get("PLAYER", ""),
                    "team": abbrev,
                    "position": p.get("POSITION", ""),
                    "team_id": tid,
                }
                try:
                    count = _fetch_and_store(
                        db, str(pid), args, meta=meta, client=client
                    )
                    total_games += count
                    print(f"  {meta['name']}: {count} games")
                except Exception as e:
                    print(f"  {meta['name']}: FAILED - {e}", file=sys.stderr)
                _maybe_delay(args)
    print(f"Done: stored {total_games} game logs.")


def cmd_teams(args: argparse.Namespace) -> None:
    with StatsDB(args.db) as db:
        teams = db.list_teams()
    if not teams:
        print("No tracked teams. Use `nba-scraper add-team <team>` first.")
        return
    rows = [
        {
            "ID": t["team_id"],
            "Team": f"{t['team_city']} {t['team_name']}".strip() or t["team_id"],
            "Abbr": t["team_abbreviation"],
            "Conf": t["conference"],
            "Div": t["division"],
            "Players": t["players"],
            "Roster fetched (UTC)": (t["last_roster_fetch"] or "")[:19],
        }
        for t in teams
    ]
    print(pd.DataFrame(rows).to_string(index=False))


def cmd_remove_team(args: argparse.Namespace) -> None:
    team_ids = _resolve_team_ids(args.team)
    removed = 0
    with StatsDB(args.db) as db:
        for tid in team_ids:
            if db.remove_team(tid):
                removed += 1
                print(f"Removed team {tid} and its players' stored games.")
            else:
                print(f"Team {tid} was not tracked.", file=sys.stderr)
    if not removed:
        sys.exit(1)


def cmd_update(args: argparse.Namespace) -> None:
    client = NBAClient()
    with StatsDB(args.db) as db:
        if not args.no_sync and db.list_teams():
            _sync_team_rosters(db, client)

        players = db.list_players()
        if args.player:
            wanted = {int(p) for p in args.player}
            players = [p for p in players if p["player_id"] in wanted]
            missing = wanted - {p["player_id"] for p in players}
            for pid in missing:
                print(f"warning: player {pid} is not tracked; skipping",
                      file=sys.stderr)
        if not players:
            print("No tracked players. Use `nba-scraper add` or "
                  "`nba-scraper add-team` first.", file=sys.stderr)
            sys.exit(1)

        failures = 0
        for p in players:
            try:
                count = _fetch_and_store(
                    db, str(p["player_id"]), args, client=client
                )
                print(f"{p['display_name']}: {count} games "
                      f"({args.season}, {args.season_type})")
            except Exception as e:
                failures += 1
                print(f"{p['display_name']}: FAILED - {e}", file=sys.stderr)
            _maybe_delay(args)

    if failures:
        sys.exit(1)


def cmd_players(args: argparse.Namespace) -> None:
    with StatsDB(args.db) as db:
        players = db.list_players()
    if not players:
        print("No tracked players.")
        return
    rows = [
        {
            "ID": p["player_id"],
            "Name": p["display_name"],
            "Team": p["team"],
            "TeamID": p.get("team_id") or "",
            "Position": p["position"],
            "Games": p["games"],
            "Last fetch (UTC)": (p["last_fetched_at"] or "")[:19],
        }
        for p in players
    ]
    print(pd.DataFrame(rows).to_string(index=False))


def cmd_remove(args: argparse.Namespace) -> None:
    with StatsDB(args.db) as db:
        if db.remove_player(args.player_id):
            print(f"Removed player {args.player_id} and their stored games.")
        else:
            print(f"Player {args.player_id} was not tracked.", file=sys.stderr)
            sys.exit(1)


def cmd_games(args: argparse.Namespace) -> None:
    if not args.player_id and not args.team:
        print("Provide a player ID or --team.", file=sys.stderr)
        sys.exit(2)
    with StatsDB(args.db) as db:
        player_ids = [args.player_id] if args.player_id else None
        team_id = int(parse_team_id(args.team)) if args.team else None
        df = db.query_logs(
            player_ids=player_ids,
            team_id=team_id,
            season=args.season,
            season_type=args.season_type,
        )
    if df.empty:
        print("No stored games match those filters.", file=sys.stderr)
        sys.exit(1)
    _print_df(df)


def cmd_export(args: argparse.Namespace) -> None:
    with StatsDB(args.db) as db:
        df = db.query_logs(
            player_ids=args.player,
            team_id=int(parse_team_id(args.team)) if args.team else None,
            season=args.season,
            season_type=args.season_type,
        )
    if df.empty:
        print("No stored games match those filters.", file=sys.stderr)
        sys.exit(1)
    path = export_logs(df, args.output)
    print(f"Wrote {len(df)} games to {path}")


def cmd_form(args: argparse.Namespace) -> None:
    with StatsDB(args.db) as db:
        logs = db.query_logs(
            player_ids=args.player,
            team_id=int(parse_team_id(args.team)) if args.team else None,
            season=args.season,
            season_type=args.season_type,
        )
    if logs.empty:
        print("No stored games match those filters.", file=sys.stderr)
        sys.exit(1)

    form = filter_form(
        recent_form(logs, last_n=args.last_n),
        min_games=(
            args.min_games
            if args.min_games is not None
            else auto_min_games(args.last_n)
        ),
        min_3pa=args.min_3pa,
        sort=args.sort,
    )
    if form.empty:
        print(
            "No players match those form filters "
            "(try lowering --min-games/--min-3pa).",
            file=sys.stderr,
        )
        sys.exit(1)

    out = form_display(form)
    if args.output:
        path = Path(args.output)
        if path.suffix.lower() in (".xlsx", ".xls"):
            out.to_excel(path, index=False)
        else:
            out.to_csv(path, index=False)
        print(f"Wrote {len(out)} players to {path}")
    else:
        pd.set_option("display.max_columns", None)
        pd.set_option("display.width", 250)
        print(out.to_string(index=False))


def _export_table(df: pd.DataFrame, output: str | None) -> None:
    if not output:
        return
    path = Path(output)
    if path.suffix.lower() in (".xlsx", ".xls"):
        df.to_excel(path, index=False)
    else:
        df.to_csv(path, index=False)


def cmd_props(args: argparse.Namespace) -> None:
    last_n = args.last_n or None  # 0 -> all stored games
    min_games = (
        args.min_games
        if args.min_games is not None
        else auto_min_games(last_n)
    )
    with StatsDB(args.db) as db:
        logs = db.query_logs(
            player_ids=args.player,
            team_id=int(parse_team_id(args.team)) if args.team else None,
            season=args.season,
            season_type=args.season_type,
        )
    if logs.empty:
        print("No stored games match those filters.", file=sys.stderr)
        sys.exit(1)

    props = filter_props(
        hit_rates(
            logs,
            stat=args.stat,
            target=args.target,
            last_n=last_n,
            direction=args.direction,
        ),
        min_games=min_games,
        min_avg=args.min_avg,
        sort=args.sort,
    )
    if props.empty:
        print(
            "No players match those prop filters "
            "(try lowering --min-games or widening --last-n).",
            file=sys.stderr,
        )
        sys.exit(1)

    out = props_display(props, stat=args.stat, target=args.target,
                        direction=args.direction)
    if args.output:
        _export_table(out, args.output)
        print(f"Wrote {len(out)} players to {args.output}")
    else:
        pd.set_option("display.max_columns", None)
        pd.set_option("display.width", 250)
        print(out.to_string(index=False))


def cmd_dk_props(args: argparse.Namespace) -> None:
    df = DKClient().threes_props()
    if df.empty:
        print("No threes props posted right now.")
        return

    with StatsDB(args.db) as db:
        players = db.list_players()
        id_map = {
            normalize_name(p["display_name"]): p["player_id"]
            for p in players
            if p.get("display_name")
        }
        df["player_id"] = df["player_name"].map(
            lambda n: id_map.get(normalize_name(n))
        )
        matched = int(df["player_id"].notna().sum())
        stored = db.replace_props(df)

    print(
        f"Stored {stored} prop rows "
        f"({matched}/{len(df)} matched to tracked players)."
    )

    disp = df.copy()
    disp["odds"] = disp.apply(
        lambda r: (
            f"{r['american_odds']} ({r['implied_pct'] * 100:.0f}%)"
            if pd.notna(r["implied_pct"])
            else str(r["american_odds"])
        ),
        axis=1,
    )
    pivot = disp.pivot_table(
        index=["game", "game_date", "player_name"],
        columns="milestone",
        values="odds",
        aggfunc="first",
    )
    pivot = pivot[sorted(pivot.columns)]
    pivot.columns = [f"{c}+" for c in pivot.columns]
    print(pivot.to_string())

    if args.output:
        _export_table(df, args.output)
        print(f"Wrote raw rows to {args.output}")


def _parse_leg_counts(raw: str) -> list[int]:
    """'3,5,10' -> [3, 5, 10]."""
    return [int(x) for x in raw.split(",") if x.strip()]


def cmd_parlays(args: argparse.Namespace) -> None:
    with StatsDB(args.db) as db:
        props = db.query_props(stat="fg3m")
        if not props.empty:
            starts = pd.to_datetime(
                props["game_date"], utc=True, errors="coerce"
            )
            props = props[starts > pd.Timestamp.now(tz="UTC")]
        logs = db.query_logs(
            player_ids=args.player,
            team_id=int(parse_team_id(args.team)) if args.team else None,
            season=args.season,
            season_type=args.season_type,
        )
    if props.empty:
        print(
            "No upcoming DK props stored — run `nba-scraper dk-props` first.",
            file=sys.stderr,
        )
        sys.exit(1)
    if logs.empty:
        print("No stored games for hit rates.", file=sys.stderr)
        sys.exit(1)

    milestones = [int(x) for x in args.milestones.split(",") if x.strip()]
    if not milestones:
        print("--milestones produced no values.", file=sys.stderr)
        sys.exit(2)

    legs = build_legs(
        props, logs,
        last_n=args.last_n,
        min_games=args.min_games,
        milestones=milestones,
    )
    parlays, notes = generate_parlays(
        legs,
        milestones=milestones,
        leg_counts=_parse_leg_counts(args.legs),
    )

    for note in notes:
        print(f"note: {note}", file=sys.stderr)
    if not parlays:
        print("No parlays could be built with these settings.")
        sys.exit(1)

    for p in parlays:
        print("=" * 78)
        print(p["name"].upper())
        print(
            f"  Combined hit: {p['combined_hit_pct'] * 100:.1f}% | "
            f"Odds: {p['combined_odds_american']} | "
            f"EV: {p['ev'] * 100:+.1f}%"
        )
        leg_rows = [
            {
                "Player": leg["player_name"],
                "Line": leg["milestone_label"],
                "Hit%": f"{leg['hit_pct'] * 100:.0f}%",
                "GP": leg["gp"],
                "Odds": leg["american_odds"],
            }
            for leg in p["legs"]
        ]
        print(pd.DataFrame(leg_rows).to_string(index=False))

    if args.output:
        flat = parlays_legs(parlays)
        _export_table(flat, args.output)
        print(f"Wrote {len(flat)} legs to {args.output}")


def cmd_stats(args: argparse.Namespace) -> None:
    with StatsDB(args.db) as db:
        s = db.summary()
    print(f"Database: {args.db}")
    print(f"Tracked teams: {s['teams']}")
    print(f"Tracked players: {s['players']}")
    print(f"Stored game logs: {s['games']}")
    print(f"Last fetch (UTC): {s['last_fetch'] or 'never'}")


def cmd_ui(args: argparse.Namespace) -> None:
    import os
    import subprocess

    app_path = Path(__file__).with_name("app.py")
    env = {**os.environ, "NBA_STATS_DB": str(Path(args.db).resolve())}
    raise SystemExit(
        subprocess.call(
            [sys.executable, "-m", "streamlit", "run", str(app_path),
             "--server.headless", "true"],
            env=env,
        )
    )


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
