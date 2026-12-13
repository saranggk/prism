#!/usr/bin/env bash
# Nightly reset: remove what visitors created (collections and research runs).
# Videos never change in the demo, so the library itself is untouched.
# Schedule at midnight UTC so it lines up with the daily research-run cap, e.g. crontab:
#   0 0 * * * /path/to/Prism/deploy/reset-demo.sh /path/to/Prism/deploy/demo.env
set -euo pipefail
cd "$(dirname "$0")/.."

env_file=${1:-deploy/demo.env}
docker compose -f compose.demo.yaml --env-file "$env_file" exec -T db \
  psql -U prism -d prism -v ON_ERROR_STOP=1 -q \
  -c "TRUNCATE research_runs, collections, pgqueuer CASCADE;"
echo "$(date -u +%FT%TZ) demo reset: collections and research runs cleared."
