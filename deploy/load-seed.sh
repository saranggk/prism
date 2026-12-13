#!/usr/bin/env bash
# Load the starting dataset into the demo containers, replacing the library.
# Usage: deploy/load-seed.sh deploy/demo.env [seed-dir, default data/seed]
# Run once at setup (after downloading models), or to restore the library.
set -euo pipefail
cd "$(dirname "$0")/.."

env_file=${1:?usage: deploy/load-seed.sh <env-file> [seed-dir]}
seed=$(cd "${2:-data/seed}" && pwd)
[ -f "$seed/seed.sql" ] || { echo "No seed.sql in $seed; run deploy/make-seed.sh first." >&2; exit 1; }

dc() { docker compose -f compose.demo.yaml --env-file "$env_file" "$@"; }
psql_demo() { dc exec -T db psql -U prism -d prism -v ON_ERROR_STOP=1 -q "$@"; }

dc up -d --wait db
dc run --rm migrate
# The API removes upload folders no video row points to, so it stays down until
# both the rows and the files are in place.
dc stop api worker

psql_demo -c "TRUNCATE videos, research_runs, collections, pgqueuer CASCADE;"
psql_demo < "$seed/seed.sql"
# Stored paths come from the machine that made the seed; point them at the container's data.
psql_demo -c "UPDATE videos SET source_path = regexp_replace(source_path, '^.*?/data/', '/app/data/');"
psql_demo -c "UPDATE frames SET path = regexp_replace(path, '^.*?/data/', '/app/data/');"

dc run --rm --no-deps -v "$seed:/seed:ro" worker \
  sh -c 'rm -rf /app/data/uploads /app/data/frames && cp -R /seed/uploads /seed/frames /app/data/'

dc up -d
echo "Loaded $(psql_demo -At -c 'SELECT count(*) FROM videos') videos."
