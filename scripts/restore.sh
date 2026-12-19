#!/usr/bin/env bash
# Put a backup made by scripts/backup.sh back into the database.
# This REPLACES everything in the database with the contents of the backup.
#
#   scripts/restore.sh backups/nyc_pulse-20270104-033000.dump
#
# It stops the website and fetcher, restores in one transaction (all or
# nothing), runs the migrations (in case the backup is from older code) and
# starts everything again.
set -euo pipefail
cd "$(dirname "$0")/.."

file="${1:-}"
if [[ -z "$file" || ! -f "$file" ]]; then
  echo "Usage: scripts/restore.sh <backup file>"
  echo "Newest backups:"; find backups -name "*.dump" 2>/dev/null | sort -r | head -n 10
  exit 1
fi

if [[ "${2:-}" != "--yes" ]]; then
  echo "This replaces ALL data in the database with: $file"
  read -r -p "Type 'restore' to continue: " answer
  [[ "$answer" == "restore" ]] || { echo "Stopped, nothing changed."; exit 1; }
fi

echo "1/4 Stopping the website and fetcher"
docker compose stop web fetcher

echo "2/4 Restoring $file"
# --clean --if-exists: drop what's there first. --single-transaction: if
# anything fails, the database stays exactly as it was.
docker compose exec -T postgres pg_restore -U nyc_pulse -d nyc_pulse \
  --clean --if-exists --no-owner --single-transaction < "$file"

echo "3/4 Bringing the tables up to date"
docker compose run --rm migrate

echo "4/4 Starting the website and fetcher"
docker compose up -d web fetcher
echo "Done. Check: curl -s http://127.0.0.1:8000/health"
