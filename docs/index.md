# NBA Scraper

Scrape NBA player game logs, analyze recent form and prop hit rates, pull
DraftKings "threes made" lines, and build top-N safest parlays — all stored
locally in SQLite with a Streamlit dashboard on top.

[View on GitHub](https://github.com/Greenwood-creates/nba-scraper) ·
[README](https://github.com/Greenwood-creates/nba-scraper#readme)

---

## Features

- **Game logs** — full traditional box scores for any player or all 30 team
  rosters, stored in SQLite and exportable to formatted CSV/XLSX
- **Recent Form** — per-player averages over the last 5/10/15/20 games with
  3-point volume deltas vs season average
- **Prop Hit %** — how often any stat (3PM, PTS, REB, AST, ...) clears a
  target line over recent games, with over/under direction
- **DK Props** — DraftKings "X+ threes made" milestone board: implied
  probability, American odds, and your edge vs the market
- **Parlays** — top-N safest-leg parlays per line, with combined hit%,
  odds, and EV
- **Web UI** — seven Streamlit views: Prop Hit %, Parlays, DK Props,
  Recent Form, Teams, Players, Leaderboards

## See it in action

Screenshots from the live Streamlit dashboard:

### Prop Hit %
How often each player clears a target line (e.g. 3PM ≥ 2) over recent games,
with DraftKings odds and edge columns when props are stored.

![Prop Hit % view](screenshots/prop-hit.png)

### Parlays
Top-N safest-leg parlays per threes line — combined hit%, odds, and EV.

![Parlays view](screenshots/parlays.png)

### DK Props
DraftKings' "X+ threes" board for tonight's games: implied % vs your
hit rate, sortable by edge.

![DK Props view](screenshots/dk-props.png)

### Recent Form
Per-player averages over the last 5/10/15/20 games with 3-point deltas.

![Recent Form view](screenshots/recent-form.png)

### Teams & Players
Browse rosters, season averages, game logs, and PTS/REB/AST charts.

![Teams view](screenshots/teams.png)
![Players view](screenshots/players.png)

### Leaderboards
Sortable season averages plus top-15 charts.

![Leaderboards view](screenshots/leaderboards.png)

## Quickstart

```sh
git clone https://github.com/Greenwood-creates/nba-scraper.git
cd nba-scraper
uv sync

# Track every team and import all rostered players' logs
uv run nba-scraper add-team all

# Launch the dashboard
uv run nba-scraper ui
```

### Betting workflow

```sh
# Refresh stats + tonight's DraftKings board
uv run nba-scraper update
uv run nba-scraper dk-props

# Top-5 safest 2+ threes parlay for tonight's slate
uv run nba-scraper parlays --milestones 2 --legs 1,3,5,10
```

## Stack

Python 3.12 · `curl_cffi` (Akamai-compatible HTTP) · SQLite · pandas ·
Streamlit · `uv` for deps

## Notes

- Requires `curl_cffi` Chrome impersonation for stats.nba.com — plain
  `requests` gets blocked by Akamai
- DK props are fetched from DraftKings' internal controldata API and stored
  as a snapshot (re-run `dk-props` to refresh lines)
- Data lives in `data/nba_stats.db` (gitignored)
