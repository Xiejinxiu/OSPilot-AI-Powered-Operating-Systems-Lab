#!/usr/bin/env bash
set -euo pipefail

# Daily logical dump + physical base backup for the OSPilot PostgreSQL cluster.
# WAL archiving is configured separately in PostgreSQL (archive_mode=on).
ROOT=/data/backups/pg
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$ROOT/base" "$ROOT/logical"

tmp_logical="$ROOT/logical/oslab-$STAMP.dump.tmp"
docker exec ospilot-postgres pg_dump -U ospilot -Fc ospilot > "$tmp_logical"
mv "$tmp_logical" "$ROOT/logical/oslab-$STAMP.dump"

tmp_base="$ROOT/base/base-$STAMP.tar.gz.tmp"
docker exec ospilot-postgres pg_basebackup -U ospilot -D - -Ft -z -X fetch > "$tmp_base"
mv "$tmp_base" "$ROOT/base/base-$STAMP.tar.gz"

# Force a WAL segment switch so the current tail is archived promptly.
docker exec ospilot-postgres psql -U ospilot -d ospilot -Atc "select pg_switch_wal();" >/dev/null

# Keep local base/logical backups for 7 days; B keeps 14 days.
find "$ROOT/base" -maxdepth 1 -type f -name 'base-*.tar.gz' -mtime +7 -delete
find "$ROOT/logical" -maxdepth 1 -type f -name 'oslab-*.dump' -mtime +7 -delete
find /data/oslab/pgdata/wal_archive -maxdepth 1 -type f -mtime +7 ! -name '*.history' -delete

echo "backup complete: base-$STAMP.tar.gz oslab-$STAMP.dump"
