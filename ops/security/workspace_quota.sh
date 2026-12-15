#!/usr/bin/env bash
set -euo pipefail

# Reconcile per-workspace XFS project quotas on the loop-backed quota
# filesystem mounted at /data/oslab/ws. Run from host cron/systemd timer.
ROOT=/data/oslab/ws
MAP=/etc/ospilot/workspace-projects.tsv
QUOTA_BYTES="${WORKSPACE_QUOTA_BYTES:-1g}"
QUOTA_INODES="${WORKSPACE_QUOTA_INODES:-100000}"

if ! findmnt -no FSTYPE "$ROOT" 2>/dev/null | grep -qx 'xfs'; then
  echo "workspace quota: $ROOT is not an xfs mount" >&2
  exit 1
fi
if ! findmnt -no OPTIONS "$ROOT" 2>/dev/null | grep -q 'prjquota'; then
  echo "workspace quota: $ROOT is not mounted with prjquota" >&2
  exit 1
fi

mkdir -p /etc/ospilot /var/lock
exec 9>/var/lock/ospilot-workspace-quota.lock
flock -n 9 || exit 0
touch "$MAP"

find "$ROOT" -mindepth 1 -maxdepth 1 -type d -print0 | while IFS= read -r -d '' dir; do
  name="$(basename "$dir")"
  case "$name" in
    [0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]-[0-9a-f][0-9a-f][0-9a-f][0-9a-f]-[0-9a-f][0-9a-f][0-9a-f][0-9a-f]-[0-9a-f][0-9a-f][0-9a-f][0-9a-f]-[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]) ;;
    *) continue ;;
  esac
  id="$(awk -v n="$name" '$1 == n { print $2; exit }' "$MAP")"
  if [ -z "$id" ]; then
    id="$(awk 'BEGIN { m = 1000 } { if ($2 > m) m = $2 } END { print m + 1 }' "$MAP")"
    printf '%s\t%s\n' "$name" "$id" >> "$MAP"
  fi
  if ! xfs_quota -x -c "project -s -p $dir $id" "$ROOT" >/dev/null 2>&1; then
    echo "workspace quota: project setup failed for $name ($id)" >&2
    continue
  fi
  if ! xfs_quota -x -c "limit -p bhard=$QUOTA_BYTES ihard=$QUOTA_INODES $id" "$ROOT" >/dev/null 2>&1; then
    echo "workspace quota: limit failed for $name ($id)" >&2
    continue
  fi
done
