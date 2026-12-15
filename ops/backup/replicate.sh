#!/usr/bin/env bash
set -euo pipefail

# Replicate backups/WAL/snapshots to the independent B node and B snapshots back to A.
SSH=(ssh -i /root/.ssh/oslab_a_to_b -o StrictHostKeyChecking=no -o BatchMode=yes)
RSYNC=(rsync -a --ignore-existing -e "ssh -i /root/.ssh/oslab_a_to_b -o StrictHostKeyChecking=no -o BatchMode=yes")
B=root@10.2.4.11

"${SSH[@]}" "$B" "mkdir -p /data/backups/pg/base /data/backups/pg/logical /data/backups/pg/wal /data/oslab/snapshots /data/oslab/labs"

# Offsite copies of PostgreSQL base/logical backups and archived WAL.
"${RSYNC[@]}" /data/backups/pg/base/ "$B":/data/backups/pg/base/
"${RSYNC[@]}" /data/backups/pg/logical/ "$B":/data/backups/pg/logical/
"${RSYNC[@]}" /data/oslab/pgdata/wal_archive/ "$B":/data/backups/pg/wal/

# Accepted snapshots are immutable; replicate both directions without overwriting.
"${RSYNC[@]}" /data/oslab/snapshots/ "$B":/data/oslab/snapshots/
"${RSYNC[@]}" "$B":/data/oslab/snapshots/ /data/oslab/snapshots/
"${RSYNC[@]}" /data/oslab/labs/ "$B":/data/oslab/labs/

# B keeps 14 days; A keeps 7 days.
"${SSH[@]}" "$B" "find /data/backups/pg/wal -maxdepth 1 -type f -mtime +14 ! -name '*.history' -delete; find /data/backups/pg/base -maxdepth 1 -type f -name 'base-*.tar.gz' -mtime +14 -delete; find /data/backups/pg/logical -maxdepth 1 -type f -name 'oslab-*.dump' -mtime +14 -delete"
