#!/bin/sh
# Daily NBA stats refresh: update all tracked players, then refresh the
# formatted Excel export. Safe to run repeatedly — game logs upsert by
# (player_id, game_id), so only new/changed games are written.
#
# Schedule examples:
#   cron:      0 9 * * * /path/to/nba/scripts/daily_update.sh >> /path/to/nba/data/update.log 2>&1
#   launchd:   wrap in a plist, or run `crontab -e` on macOS.
set -eu

cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$PATH"

uv run nba-scraper update
uv run nba-scraper export
