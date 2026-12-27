#!/usr/bin/env bash
set -euo pipefail

# Remove unreferenced snapshot rows/files older than 24h. Accepted submissions
# reference a workspace_snapshot -> submission chain, so only true orphans are
# removed.
ROOT=/data/oslab/snapshots
B=root@10.2.4.11
SSH=(ssh -i /root/.ssh/oslab_a_to_b -o StrictHostKeyChecking=no -o BatchMode=yes)

# Remove orphan workspace snapshots (no submitted submission references them).
docker exec -i ospilot-postgres psql -U ospilot -d ospilot -v ON_ERROR_STOP=1 >/dev/null <<'SQL'
BEGIN;
DELETE FROM workspace_snapshots ws
WHERE ws.created_at < now() - interval '24 hours'
  AND NOT EXISTS (SELECT 1 FROM submissions s WHERE s.snapshot_id = ws.id);
COMMIT;
SQL

# Remove expired HTTP idempotency records.  They carry a 24h expiry but were
# never deleted, so the table grew without bound on every write request.
docker exec -i ospilot-postgres psql -U ospilot -d ospilot -v ON_ERROR_STOP=1 >/dev/null <<'SQL'
BEGIN;
DELETE FROM idempotency_records
WHERE expires_at IS NOT NULL AND expires_at < now();
COMMIT;
SQL

# Defense in depth: one-time credentials must never sit in the idempotency
# cache even if a future endpoint forgets to opt out of caching.  The API
# already excludes these paths and credential fields.
docker exec -i ospilot-postgres psql -U ospilot -d ospilot -v ON_ERROR_STOP=1 >/dev/null <<'SQL'
BEGIN;
DELETE FROM idempotency_records
WHERE scope LIKE '%|/api/v1/users/%/reset-password'
   OR scope LIKE '%|/api/v1/admin/users'
   OR scope LIKE '%|/api/v1/courses/%/roster/import'
   OR response::text ~* '"(temporaryPassword|initialPassword)"[[:space:]]*:';
COMMIT;
SQL

# Remove blobs that are no longer referenced by any workspace snapshot.
SHAS="$(docker exec -i ospilot-postgres psql -U ospilot -d ospilot -v ON_ERROR_STOP=1 -At <<'SQL'
WITH deleted AS (
  DELETE FROM snapshot_blobs sb
  WHERE sb.created_at < now() - interval '24 hours'
    AND NOT EXISTS (SELECT 1 FROM workspace_snapshots ws WHERE ws.blob_id = sb.id)
  RETURNING sb.sha256
)
SELECT sha256 FROM deleted;
SQL
)"

if [ -n "$SHAS" ]; then
  COUNT=0
  while IFS= read -r sha; do
    [ -z "$sha" ] && continue
    case "$sha" in
      *[!0-9a-f]*|"") echo "snapshot gc: skip invalid sha '$sha'" >&2; continue ;;
    esac
    if [ "${#sha}" -ne 64 ]; then
      echo "snapshot gc: skip invalid sha length '$sha'" >&2
      continue
    fi
    rm -f "$ROOT/$sha.tar.zst" "$ROOT/reliable/$sha.tar.zst"
    "${SSH[@]}" "$B" "rm -f '$ROOT/$sha.tar.zst' '$ROOT/reliable/$sha.tar.zst'"
    COUNT=$((COUNT + 1))
  done <<< "$SHAS"
  echo "snapshot gc: removed $COUNT orphan blobs/files"
else
  echo "snapshot gc: no orphan blobs"
fi

# Also remove old files with no DB row at all (for example, a DB delete that
# succeeded while the peer file deletion previously failed).
LIVE="$(docker exec -i ospilot-postgres psql -U ospilot -d ospilot -Atc "SELECT sha256 FROM snapshot_blobs;" || true)"
LIVE_FILE="$(mktemp)"
trap 'rm -f "$LIVE_FILE"' EXIT
printf '%s\n' "$LIVE" > "$LIVE_FILE"

FILE_COUNT=0
for dir in "$ROOT" "$ROOT/reliable"; do
  while IFS= read -r -d '' f; do
    sha="$(basename "$f" .tar.zst)"
    if ! grep -qxF "$sha" "$LIVE_FILE"; then
      rm -f "$f"
      FILE_COUNT=$((FILE_COUNT + 1))
    fi
  done < <(find "$dir" -maxdepth 1 -type f -name '*.tar.zst' -mmin +1440 -print0 2>/dev/null)
done

printf '%s\n' "$LIVE" | "${SSH[@]}" "$B" 'cat > /tmp/ospilot-live-sha.txt'
"${SSH[@]}" "$B" 'bash -s' <<'REMOTE'
ROOT=/data/oslab/snapshots
for dir in "$ROOT" "$ROOT/reliable"; do
  [ -d "$dir" ] || continue
  for f in "$dir"/*.tar.zst; do
    [ -f "$f" ] || continue
    [ -n "$(find "$f" -mmin +1440 -print -quit)" ] || continue
    sha="$(basename "$f" .tar.zst)"
    if ! grep -qxF "$sha" /tmp/ospilot-live-sha.txt; then rm -f "$f"; fi
  done
done
rm -f /tmp/ospilot-live-sha.txt
REMOTE

echo "snapshot gc: removed $FILE_COUNT old file-only orphans on A"
