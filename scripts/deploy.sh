#!/usr/bin/env bash
# Update the live site to the newest code on GitHub (branch main).
# Run on the server as the deploy user:
#
#   cd /srv/nyc-pulse && scripts/deploy.sh
#
# The old version keeps serving while the new image builds. Only the restart
# at the end takes a few seconds, and Caddy holds requests during it
# (lb_try_duration in deploy/Caddyfile), so visitors see a slow page rather
# than an error.
set -euo pipefail
cd "$(dirname "$0")/.."

fail() { echo "ERROR: $*" >&2; exit 1; }

[[ -f .env ]] || fail "no .env here. Copy .env.production.example to .env and fill it in (docs/DEPLOY.md)."
grep -q '^COMPOSE_FILE=docker-compose.prod.yml' .env || fail ".env must contain COMPOSE_FILE=docker-compose.prod.yml"
[[ -f deploy/certs/origin.pem && -f deploy/certs/origin.key ]] || fail "certificate missing in deploy/certs/ (docs/DEPLOY.md, step 2)"

echo "1/6 Getting the newest code"
if [[ "${SKIP_GIT_PULL:-}" == "1" ]]; then
  echo "    skipped (SKIP_GIT_PULL=1; CI tests this script on the commit it checked out)"
else
  git fetch --quiet origin main
  # --ff-only refuses if someone changed files on the server: we never want to
  # overwrite those silently.
  git merge --ff-only origin/main
fi
echo "    now at: $(git log --oneline -1)"

echo "2/6 Building the new image (the site keeps running meanwhile)"
docker compose build --pull

echo "3/6 Starting the database (if it isn't running)"
docker compose up -d --wait postgres

echo "4/6 Database migrations"
docker compose run --rm migrate

echo "5/6 Restarting with the new version"
docker compose up -d --wait --remove-orphans

echo "6/6 Housekeeping"
docker image prune -f > /dev/null
# The nightly backup (03:30 UTC). Added once; running deploy again changes nothing.
cron_line="30 3 * * * cd $PWD && scripts/backup.sh >> $PWD/backups/backup.log 2>&1"
mkdir -p backups && chmod 700 backups
if command -v crontab > /dev/null && ! grep -qF "scripts/backup.sh" <<< "$(crontab -l 2>/dev/null || true)"; then
  (crontab -l 2>/dev/null || true; echo "$cron_line") | crontab -
  echo "    nightly backup scheduled (03:30 UTC)"
fi

echo
echo "Health check:"
curl -s http://127.0.0.1:8000/health || true
echo
echo "Deployed. Logs: docker compose logs -f --tail 50"
