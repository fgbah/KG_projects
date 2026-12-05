#!/usr/bin/env sh
# Scheduled update for a server or VPS. Example crontab (every 6 hours):
#
#   17 */6 * * *  /path/to/motm-tracker/scripts/update.sh >> /var/log/motm.log 2>&1
#
# The key is read from the environment; keep it in a file only the cron user can read.
set -eu
cd "$(dirname "$0")/.."
[ -f .env ] && . ./.env
python3 -m ingest run --trigger schedule
