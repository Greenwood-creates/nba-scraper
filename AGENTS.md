# Project notes

## Commands

- Install deps / sync env: `uv sync`
- CLI: `uv run nba-scraper <command>` (see README.md for the full command list)
- Daily refresh + export: `./scripts/daily_update.sh`
- Python: `uv run python ...` (project venv, Python 3.12)

## Architecture

- `src/nba_scraper/client.py` — `NBAClient`, thin wrapper over
  `https://stats.nba.com/stats/` using `curl_cffi` Chrome impersonation.
  Akamai blocks plain HTTP clients, so do not swap `curl_cffi` for `requests`
  without re-testing. `team_page()` fetches `nba.com/stats/team/<id>` and
  parses `__NEXT_DATA__` for team info + roster in one request.
  `TEAM_IDS = range(1610612737, 1610612767)` — the 30 IDs are contiguous and
  hardcoded in nba.com's own JS bundle.
- `src/nba_scraper/scraper.py` — `scrape_player_boxscores()` → DataFrame;
  `parse_player_id()` / `parse_team_id()` accept nba.com URLs or bare IDs.
- `src/nba_scraper/db.py` — `StatsDB`, SQLite store at `data/nba_stats.db`
  (gitignored). Tables: `teams`, `players` (has `team_id`), `player_game_logs`.
  Upserts game logs by `(player_id, game_id)` — safe to re-run.
  `_migrate()` adds columns to older DBs.
- `src/nba_scraper/exporter.py` — `format_logs()` / `export_logs()` produce
  friendly CSV and formatted `.xlsx` (openpyxl: bold header, frozen panes,
  % number formats, MM:SS minutes).
- `src/nba_scraper/analysis.py` — windowed stats over stored logs:
  `recent_form()` (per-player averages over last N games),
  `hit_rates()` (prop over/under hit %), `auto_min_games()` (~60% of window
  default floor so small samples don't top lists), `filter_form()`/
  `filter_props()`, `form_display()`/`props_display()` for CLI/UI/export.
  `PROP_STATS` = fg3m/fg3a/pts/reb/ast/stl/blk; `STAT_LABELS` maps to
  display names.
- `src/nba_scraper/dk.py` — `DKClient.threes_props()` fetches DraftKings
  NBA "Three Pointers Made" milestone props from
  `sportsbook-nash.draftkings.com` via curl_cffi (works WITHOUT cookies —
  the main sportsbook.draftkings.com domain 403s, the -nash API host does
  not). League 42648, threes subcategory 16480. Props are milestone
  markets: selections "1+".."8+" each with american odds + implied_pct.
  Playwright was needed ONCE for recon (Akamai blocks headless); runtime
  fetching needs no browser.
- `src/nba_scraper/app.py` — Streamlit UI (`nba-scraper ui`). Reads only the
  DB; refresh button shells out to `python -m nba_scraper update`.
- `src/nba_scraper/__init__.py` — argparse CLI with subcommands:
  `scrape`, `add`, `add-team`, `update`, `teams`, `players`, `remove`,
  `remove-team`, `games`, `export`, `form`, `props`, `dk-props`, `stats`, `ui`.
- `NBA_STATS_DB` env var overrides the default `data/nba_stats.db` path
  (used by `ui --db` and the app's refresh subprocess).
- `scripts/daily_update.sh` — `update` + `export`; intended for cron/launchd.

## Gotchas

- The site does not serve HTML tables — the Next.js frontend calls
  `stats.nba.com/stats/playergamelogs/` client-side. SeasonType values the
  endpoint accepts: `Regular Season`, `Playoffs`, `PlayIn`, `Pre Season`,
  `All Star`, `IST` (`Play-In`/`All` return HTTP 400).
- `PORound=0` returns all playoff rounds; 1–4 filter to a round.
- `--last-n N` returns roughly N−1 rows (the site's own `LastNGames` semantics).
- `commonteamroster` API works per-team but `TeamID=0` returns nothing; the
  team page `__NEXT_DATA__` is the better source (info + roster, one request).
- Team names/IDs are NOT stable reference data in this dataset — always read
  them from `team_page()` info rather than hardcoding a name map.
- `players.team` reflects the *current* team; per-game `team_abbreviation` in
  `player_game_logs` preserves team-at-the-time history (players get traded).
- `update` fetches one `--season-type` per run (default Regular Season);
  playoff/IST rows already in the DB are untouched unless you pass the flag.
- `update` auto-syncs rosters for tracked teams first (`--no-sync` to skip);
  players who leave a roster stay tracked — there is no auto-prune.
- `remove-team` deletes the team AND its players + game logs; manually added
  players (team_id NULL) are unaffected.
- `form`/Recent Form windows are computed locally from stored logs by
  `game_date` — the API's `LastNGames` param returns ~N−1 rows, so don't use
  it for form analysis. `form --season/--season-type` default to ALL stored
  games (correct recency across season boundaries).
- `player_props` table stores DK milestone props as a SNAPSHOT —
  `replace_props()` deletes+reinserts per event_id on each `dk-props` run
  (lines move; no history kept). DK player names matched to `players` via
  `normalize_name()` (lowercase, strip periods) — unmatched stay player_id
  NULL. UI join only works for fg3m + Over + integer targets.
- `parlays.py` — `build_legs()` joins stored DK props to `hit_rates()`
  (per milestone, normalized-name merge) → leg candidates;
  `generate_parlays()` builds top-N safest parlays per milestone: legs
  rank by hit_pct desc (tiebreak gp, dec_odds, name), k-leg parlay = k
  safest legs, one leg per player within a parlay. Players MAY repeat
  across parlays — nested sizes overlap by design.
  Combined stats assume leg independence. `american_odds` from DK uses a
  UNICODE MINUS (U+2212) for negatives — `american_to_decimal()` normalizes
  dashes; plain `float()`/`int()` will fail on them.
- `parlays` CLI/UI view reads `player_props` + all stored logs (ignores
  sidebar season filters, same as DK Props view).
