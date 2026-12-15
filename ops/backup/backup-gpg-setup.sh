#!/usr/bin/env bash
set -euo pipefail

# Run on B. Creates an encryption key if this email has none, then exports
# the public key to /tmp for installation on A. Pass a new email to rotate.
EMAIL="${1:-backup@ospilot.local}"
NAME="OSPilot Backup"

if ! gpg --list-keys "$EMAIL" >/dev/null 2>&1; then
  batch="$(mktemp)"
  cat >"$batch" <<EOF
%no-protection
Key-Type: RSA
Key-Length: 4096
Key-Usage: encrypt
Name-Real: $NAME
Name-Email: $EMAIL
Expire-Date: 2y
%commit
EOF
  gpg --batch --generate-key "$batch"
  rm -f "$batch"
fi

FPR="$(gpg --list-keys --with-colons "$EMAIL" | awk -F: '$1=="fpr"{print $10; exit}')"
if [ -z "$FPR" ]; then
  echo "backup gpg: could not determine fingerprint" >&2
  exit 1
fi
gpg --armor --export "$FPR" > /tmp/ospilot-backup-pub.asc
echo "fingerprint=$FPR"
echo "public_key=/tmp/ospilot-backup-pub.asc"
