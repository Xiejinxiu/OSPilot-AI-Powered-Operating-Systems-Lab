#!/usr/bin/env bash
set -euo pipefail

OUTDIR=/var/lib/node_exporter/textfile_collector
OUT="$OUTDIR/ospilot_backup_health.prom"
mkdir -p "$OUTDIR"

if [ -d /data/backups/pg/encrypted/logical ]; then
  BACKUP_DIR=/data/backups/pg/encrypted/logical
else
  BACKUP_DIR=/data/backups/pg/logical
fi

latest=$(ls -t "$BACKUP_DIR"/*.dump* 2>/dev/null | head -1 || true)
backup_ts=0
if [ -n "$latest" ] && [ -f "$latest" ]; then
  backup_ts=$(stat -c %Y "$latest")
fi

now=$(date +%s)
units=(ospilot-pg-backup.service ospilot-replicate.service ospilot-snapshot-gc.service ospilot-firewall.service ospilot-db-tunnel.service)

tmp=$(mktemp "$OUT.XXXXXX")
{
  echo "# HELP ospilot_backup_last_success_timestamp_seconds Unix time of the latest database backup file."
  echo "# TYPE ospilot_backup_last_success_timestamp_seconds gauge"
  echo "ospilot_backup_last_success_timestamp_seconds $backup_ts"
  echo "# HELP ospilot_healthcheck_last_run_timestamp_seconds Unix time this backup health check last completed."
  echo "# TYPE ospilot_healthcheck_last_run_timestamp_seconds gauge"
  echo "ospilot_healthcheck_last_run_timestamp_seconds $now"
  echo "# HELP ospilot_unit_failed Whether an OSPilot systemd unit is in failed state."
  echo "# TYPE ospilot_unit_failed gauge"
  for unit in "${units[@]}"; do
    failed=0
    if systemctl is-failed --quiet "$unit" 2>/dev/null; then
      failed=1
    fi
    echo "ospilot_unit_failed{unit=\"$unit\"} $failed"
  done
} > "$tmp"
chmod 0644 "$tmp"
mv "$tmp" "$OUT"
