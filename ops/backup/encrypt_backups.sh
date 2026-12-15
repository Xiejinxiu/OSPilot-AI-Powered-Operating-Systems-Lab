#!/usr/bin/env bash
set -euo pipefail

# Encrypt new PostgreSQL backup/WAL files with the public key held on A.
# The matching private key lives on B. B therefore stores only ciphertext.
ROOT=/data/backups/pg
SRC_WAL=/data/oslab/pgdata/wal_archive
RECIPIENT_FILE=/etc/ospilot/backup-gpg.recipient
RECIPIENT="${BACKUP_GPG_RECIPIENT:-$(cat "$RECIPIENT_FILE" 2>/dev/null || true)}"

if [ -z "$RECIPIENT" ]; then
  echo "backup encryption: no recipient configured" >&2
  exit 1
fi
if ! gpg --batch --list-keys "$RECIPIENT" >/dev/null 2>&1; then
  echo "backup encryption: public key not found for $RECIPIENT" >&2
  exit 1
fi

encrypt_dir() {
  local src="$1" dst="$2" f base out
  mkdir -p "$dst"
  for f in "$src"/*; do
    [ -f "$f" ] || continue
    case "$f" in
      *.tmp|*.partial) continue ;;
    esac
    base="$(basename "$f")"
    out="$dst/$base.gpg"
    if [ -e "$out" ] && [ "$out" -nt "$f" ]; then
      continue
    fi
    gpg --batch --yes --trust-model always --recipient "$RECIPIENT" \
      --output "$out.tmp" --encrypt "$f"
    mv -f "$out.tmp" "$out"
  done
}

encrypt_dir "$ROOT/base" "$ROOT/encrypted/base"
encrypt_dir "$ROOT/logical" "$ROOT/encrypted/logical"
encrypt_dir "$SRC_WAL" "$ROOT/encrypted/wal"

# Keep A's ciphertext for the same 14-day window as B.
find "$ROOT/encrypted" -type f -name '*.gpg' -mtime +14 -delete

echo "backup encryption: synced ciphertext for $RECIPIENT"
