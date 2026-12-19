#!/usr/bin/env bash
# Refresh nyc_pulse/web/cloudflare_ips.txt from Cloudflare's official list.
# Cloudflare rarely changes its ranges and announces it well ahead. After
# running this, commit the file and deploy; on the server, also run
# scripts/server-setup.sh again so the firewall gets the same list.
set -euo pipefail
cd "$(dirname "$0")/.."

v4="$(curl -fsS https://www.cloudflare.com/ips-v4)"
v6="$(curl -fsS https://www.cloudflare.com/ips-v6)"
# Sanity check: a short or odd answer must never replace a good list.
[[ "$(echo "$v4" | grep -cE '^[0-9.]+/[0-9]+$')" -ge 10 ]] || { echo "unexpected IPv4 list" >&2; exit 1; }
[[ "$(echo "$v6" | grep -cE '^[0-9a-f:]+/[0-9]+$')" -ge 5 ]] || { echo "unexpected IPv6 list" >&2; exit 1; }

{
  echo "# Cloudflare's IP ranges, from https://www.cloudflare.com/ips/ (checked $(date -u +%F))."
  echo "# Requests from these addresses may tell us the visitor's real IP in the"
  echo "# CF-Connecting-IP header. scripts/server-setup.sh opens ports 80/443 only to them."
  echo "# They change rarely; scripts/update-cloudflare-ips.sh refreshes this file."
  echo "$v4"
  echo "$v6"
} > nyc_pulse/web/cloudflare_ips.txt
echo "Updated nyc_pulse/web/cloudflare_ips.txt"
