#!/usr/bin/env bash
# Build the city tiles (buildings and trees) on the server, in the "tiles" job
# container (docker-compose.prod.yml): low CPU priority, its own memory limit.
#
#   scripts/build-tiles.sh                    build a new version and switch to it
#   scripts/build-tiles.sh --list             show the versions on disk
#   scripts/build-tiles.sh --use VERSION      switch back to an earlier version
#
# cron runs it monthly at night New York time (scripts/deploy.sh adds the line).
# The live tiles only change when a new set is complete and checked; the one
# before stays for a rollback. Output goes to logs/build-tiles.log.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p city-tiles logs

# One build at a time: a second start (cron and a hand run) just stops.
exec 9> logs/build-tiles.lock
if ! flock -n 9; then
  echo "A tile build is already running."
  exit 0
fi

started=$(date +%s)
echo "== $(date -u '+%Y-%m-%d %H:%M UTC') tiles $*"
status=0
# --user: the job writes its files as us (the deploy user), so we can tidy
# them up; the website and Caddy only read them.
nice -n 19 docker compose --profile jobs run --rm --user "$(id -u):$(id -g)" \
  tiles python -m nyc_pulse.city.build "$@" || status=$?
echo "== finished with status $status after $(( ($(date +%s) - started) / 60 )) min; disk: $(df -h --output=avail . | tail -1 | tr -d ' ') free"
exit $status
