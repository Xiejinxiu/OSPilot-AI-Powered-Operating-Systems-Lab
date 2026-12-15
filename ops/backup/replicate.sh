#!/usr/bin/env bash
set -euo pipefail

# Replicate backups/WAL/snapshots to the independent B node and B snapshots back to A.
SSH=(ssh -i /root/.ssh/oslab_a_to_b -o StrictHostKeyChecking=no -o BatchMode=yes)
RSYNC=(rsync -a --ignore-existing -e "ssh -i /root/.ssh/oslab_a_to_b -o StrictHostKeyChecking=no -o BatchMode=yes")
B=root@10.2.4.11

# Serialize overlapping timer runs.
exec 9>/var/lock/ospilot-replicate.lock
flock -n 9 || exit 0

# Encrypt local backups with B's public key; only ciphertext leaves for B.
/opt/ospilot/ops/backup/encrypt_backups.sh

"${SSH[@]}" "$B" "mkdir -p /data/backups/pg/encrypted/base /data/backups/pg/encrypted/logical /data/backups/pg/encrypted/wal /data/oslab/snapshots /data/oslab/labs"

# Offsite copies of PostgreSQL base/logical backups and archived WAL are ciphertext.
"${RSYNC[@]}" /data/backups/pg/encrypted/ "$B":/data/backups/pg/encrypted/

# Accepted snapshots are immutable; replicate both directions without overwriting.
"${RSYNC[@]}" /data/oslab/snapshots/ "$B":/data/oslab/snapshots/
"${RSYNC[@]}" "$B":/data/oslab/snapshots/ /data/oslab/snapshots/
"${RSYNC[@]}" /data/oslab/labs/ "$B":/data/oslab/labs/

# B keeps 14 days; A keeps 7 days of plaintext and 14 days of ciphertext.
"${SSH[@]}" "$B" "find /data/backups/pg/encrypted/wal -maxdepth 1 -type f -name '*.gpg' -mtime +14 -delete; find /data/backups/pg/encrypted/base -maxdepth 1 -type f -name '*.gpg' -mtime +14 -delete; find /data/backups/pg/encrypted/logical -maxdepth 1 -type f -name '*.gpg' -mtime +14 -delete"
