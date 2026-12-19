#!/usr/bin/env bash
# Back up the PostgreSQL database to a file, and delete backups older than
# 7 days. cron runs this every night at 03:30 UTC (scripts/deploy.sh sets
# that up). Run it by hand any time, for example before a risky change:
#
#   scripts/backup.sh
#
# A backup is a pg_dump in PostgreSQL's compressed "custom" format. Restore
# one with scripts/restore.sh.
set -euo pipefail
cd "$(dirname "$0")/.."

# Read one setting from .env without running the file as a script.
env_value() { grep -E "^$1=" .env 2>/dev/null | tail -n 1 | cut -d= -f2- || true; }

backup_dir="$(env_value BACKUP_DIR)"
backup_dir="${backup_dir:-$PWD/backups}"
keep_days="$(env_value BACKUP_KEEP_DAYS)"
keep_days="${keep_days:-7}"

umask 077  # backups hold all our data: only the deploy user may read them
mkdir -p "$backup_dir"

file="$backup_dir/nyc_pulse-$(date -u +%Y%m%d-%H%M%S).dump"
# Write to a temporary name first, so a half-written file never looks like a backup.
docker compose exec -T postgres pg_dump -U nyc_pulse -d nyc_pulse --format=custom > "$file.partial"
mv "$file.partial" "$file"
echo "$(date -u +%FT%TZ) backup written: $file ($(du -h "$file" | cut -f1))"

# Keep the last $keep_days days. (-mtime +6 = older than 7 full days.)
find "$backup_dir" -name 'nyc_pulse-*.dump' -mtime +"$((keep_days - 1))" -print -delete
find "$backup_dir" -name '*.partial' -mmin +60 -delete
