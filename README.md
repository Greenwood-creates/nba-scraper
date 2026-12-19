# nba-scraper

Scrape NBA player **traditional box score** game logs — the same data shown on
[nba.com/stats/player/<id>/boxscores-traditional](https://www.nba.com/stats/) —
using Python and the underlying `stats.nba.com` JSON API.

No browser or HTML parsing needed: the site is a Next.js frontend that calls
`https://stats.nba.com/stats/playergamelogs/`, so this project calls that API
directly via `curl_cffi` (Chrome TLS impersonation, which gets past Akamai bot
protection that blocks plain `requests`/`curl`). Team pages are read the same
way — team info and rosters are embedded in the page's `__NEXT_DATA__`.

Game logs are stored in a local SQLite database (`data/nba_stats.db`) and can
be exported to formatted CSV or Excel files. Re-running updates only adds new
games — rows upsert by `(player_id, game_id)`, so nothing is duplicated.

## Setup

```sh
uv sync
```

## Daily workflow

```sh
# 1. Track teams and/or players (once)
nba-scraper add-team "https://www.nba.com/stats/team/1610612738"   # one team
nba-scraper add-team all                                          # whole league
nba-scraper add 1629029                                           # single player

# 2. Every day: refresh rosters + all tracked players, regenerate the export
./scripts/daily_update.sh
# (equivalent to: nba-scraper update && nba-scraper export)

# 3. Browse the data in the web UI
nba-scraper ui          # opens http://localhost:8501
# or: uv run streamlit run src/nba_scraper/app.py
```

To schedule it, add to `crontab -e` (example: 9am daily):

```
0 9 * * * /Users/you/Desktop/github\ projects/nba/scripts/daily_update.sh >> /Users/you/Desktop/github\ projects/nba/data/update.log 2>&1
```

`update` automatically re-fetches rosters for tracked teams first, so players
called up, traded, or signed mid-season get picked up on the next run.
Players who leave a roster stay tracked (their history remains valid).

## Commands

| Command | What it does |
|---|---|
| `scrape <url-or-id>` | One-off fetch — print to stdout or `-o file.csv` (no database) |
| `add <url-or-id>` | Track a player and import their game logs |
| `add-team <url-or-id\|all>` | Track a team (or all 30) and import every rostered player's logs |
| `update` | Sync tracked teams' rosters, then re-fetch logs for all players |
| `teams` | List tracked teams with player counts and last roster refresh |
| `players` | List tracked players, teams, and stored game counts |
| `remove <id>` | Stop tracking a player and delete their stored games |
| `remove-team <id\|all>` | Stop tracking a team and delete its players' stored games |
| `games [player-id] [--team id]` | Print stored game logs |
| `export` | Write stored logs to formatted `.xlsx` (default `data/boxscores.xlsx`) or `.csv` |
| `form` | Per-player averages over their most recent N games (3-point focus) |
| `props` | Player prop hit rates — how often a stat clears a target over recent games |
| `dk-props` | Fetch DraftKings NBA "threes made" milestone props into the DB |
| `parlays` | Build top-N safest-leg DraftKings threes parlays |
| `stats` | Show database summary |
| `ui` | Launch the Streamlit web UI |

### Web UI

`nba-scraper ui` starts a local Streamlit app with seven views:

- **Teams** — all tracked teams with records; select one for its roster's
  season averages, then a player for their game log and PTS/REB/AST chart
- **Players** — search any tracked player for the same detail view
- **Recent Form** — per-player averages over their last 5/10/15/20 games:
  3PM, 3PA, 3P%, deltas vs season average, plus PTS/REB/AST context. Filter by
  minimum 3PA volume, team, and window scope (sidebar filters or all stored
  games), then drill into any player's game log
- **Prop Hit %** — how often each player clears a target line (e.g. 3PM ≥ 2,
  PTS ≤ 30) over their last N games or all stored games. Works for 3PM, 3PA,
  PTS, REB, AST, STL, BLK with over/under direction; min-games floor keeps
  small samples (injuries, call-ups) out of the top of the list. The player
  lookup searches any tracked player and shows their hit rate plus a
  game-by-game hit/miss breakdown for the current line. For 3PM over
  targets, DK milestone lines (american odds + implied %) and an Edge
  column appear when `nba-scraper dk-props` data is stored
- **DK Props** — DraftKings' "X+ threes" board for tonight's games: pick a
  milestone (1+–8+), see every player's DK implied % and american odds next
  to your last-N-game hit rate, GP, and Edge (Hit% − DK%), sortable and
  charted, with player drill-down
- **Parlays** — top-N safest-leg parlays built from tonight's DK board:
  pick a threes line (1+–10+) and a leg count, get the N highest-hit-rate
  players as one parlay (nested — the 3-leg is a subset of the 5-leg).
  Shows combined hit%, odds, and EV; assumes leg independence
- **Leaderboards** — sortable season averages for every tracked player,
  plus a top-15 bar chart

Filters (season, season type) live in the sidebar alongside a **Refresh**
button that runs `nba-scraper update` from the UI. The app reads only the
local database — no API calls unless you hit refresh.

### Common options

| Flag | Default | Description |
|---|---|---|
| `--season` | current NBA season | Season label like `2026-27` |
| `--season-type` | `Regular Season` | `Regular Season`, `Playoffs`, `PlayIn`, `Pre Season`, `All Star`, `IST` |
| `--last-n N` | all games | Only fetch the most recent N games (`scrape`/`add`/`add-team`) |
| `--poround N` | `0` (all rounds) | Playoff round filter 1–4 |
| `--player ID` | all | Filter `update`/`export` to specific players (repeatable) |
| `--team ID` | all | Filter `games`/`export` to one team |
| `--delay SEC` | `0.25` | Pause between player fetches (`0` to disable) |
| `--no-sync` | off | `update` only: skip roster re-fetch |
| `--db PATH` | `data/nba_stats.db` | Use a different database file |

### Examples

```sh
# Import a team's whole roster, then keep everything fresh daily
nba-scraper add-team all
nba-scraper update --season-type Playoffs   # also refresh playoff logs

# Export one team's games to Excel
nba-scraper export --team 1610612738 -o celtics.xlsx

# Export a single player across all stored seasons/types
nba-scraper export --player 2544 -o lebron.xlsx

# Quick look at what's stored
nba-scraper games --team 1610612738 --season 2026-27

# Who is shooting the most threes lately? (last 10 games, >= 5 3PA/g)
nba-scraper form --last-n 10 --min-3pa 5 -o hot-shooters.csv

# Prop hit rates: how often each player makes 2+ threes (last 10 games)
nba-scraper props --stat fg3m --target 2 --last-n 10

# Unders too: games where a player scores 30 or fewer (last 20 games)
nba-scraper props --stat pts --target 30 --direction under --last-n 20

# DraftKings 3PM milestone props board (stores lines for the UI join)
nba-scraper dk-props

# Top-N safest parlays: one parlay per leg count per milestone
nba-scraper parlays --milestones 2 --legs 1,3,5,10
nba-scraper parlays --milestones 1,2,3 --last-n 10 -o parlays.csv
nba-scraper stats
```

## Data layout

`data/nba_stats.db` (gitignored) contains:

- `teams` — tracked teams (id, name, abbreviation, city, conference, division,
  roster fetch timestamp)
- `players` — tracked players (id, `team_id`, name, team, position, timestamps)
- `player_game_logs` — one row per player per game: date, matchup, result,
  minutes, shooting splits, rebounds, assists, steals, blocks, turnovers,
  fouls, points, plus/minus — plus `season_year`, `season_type`, `game_id`,
  and `fetched_at`

Exports use friendly headers (`FG%`, `3P%`, `+/-`), `MM:SS` minutes, and
percentage formatting; the `.xlsx` output also gets frozen headers, bold
column titles, and auto-sized columns.

## Python API

```python
from nba_scraper.client import NBAClient
from nba_scraper.db import StatsDB
from nba_scraper.scraper import scrape_player_boxscores

client = NBAClient()
page = client.team_page(1610612738)   # {"info": {...}, "roster": [...]}

df = scrape_player_boxscores("1629029", season="2026-27")

with StatsDB() as db:
    db.upsert_player(1629029, "Luka Dončić", "LAL", "Forward-Guard",
                     team_id=1610612747)
    db.upsert_game_logs(1629029, "Regular Season", df)
    stored = db.query_logs(team_id=1610612747)
```

## Notes

- `stats.nba.com` blocks datacenter IPs and non-browser TLS fingerprints;
  `curl_cffi` with `impersonate="chrome"` handles this. If requests start
  failing, the impersonation target may need updating.
- `GAME_ID` is stored in the database so rows can be joined to full box scores
  (`boxscoretraditionalv2`) or play-by-play endpoints later.
- A full `add-team all` import is ~500 requests and takes several minutes;
  per-player failures are reported but don't stop the run.
