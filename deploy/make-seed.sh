#!/usr/bin/env bash
# Build the demo's starting dataset from the local development library (macOS).
# Output: data/seed/ (ignored by Git) with seed.sql plus each ready video's upload and frames.
# Needs the development database from compose.yaml running.
set -euo pipefail
cd "$(dirname "$0")/.."

out=data/seed
psql_dev() { docker compose exec -T db psql -U prism -d prism -v ON_ERROR_STOP=1 -At "$@"; }

not_ready=$(psql_dev -c "SELECT count(*) FROM videos WHERE status <> 'ready'")
if [ "$not_ready" != "0" ]; then
  echo "Every video must be ready before seeding; $not_ready are not." >&2
  exit 1
fi

rm -rf "$out"
mkdir -p "$out/uploads" "$out/frames"
count=0
for id in $(psql_dev -c "SELECT id FROM videos ORDER BY created_at"); do
  # -c makes APFS clones: the copies share storage with the originals.
  cp -cR "data/uploads/$id" "$out/uploads/"
  [ -d "data/frames/$id" ] && cp -cR "data/frames/$id" "$out/frames/"
  count=$((count + 1))
done

# Library tables only: no collections, research runs, or queue state.
docker compose exec -T db pg_dump -U prism -d prism --data-only --no-owner --disable-triggers \
  -t videos -t transcript_segments -t passages -t frames -t stage_checkpoints \
  | sed "s#$(pwd)/data/#/app/data/#g" > "$out/seed.sql"  # Keep local paths out of the seed.

echo "Seed ready in $out: $count videos, $(du -sh "$out" | cut -f1) (clones share disk with data/)."
