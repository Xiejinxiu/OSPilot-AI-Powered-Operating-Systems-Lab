#!/usr/bin/env bash
set -euo pipefail

cd /opt/ospilot
MON=/opt/ospilot/ops/monitoring

if [ ! -f "$MON/.env.monitoring" ]; then
  umask 077
  PW="$(openssl rand -hex 24)"
  printf 'MONITOR_DB_PASSWORD=%s\n' "$PW" > "$MON/.env.monitoring"
fi
# shellcheck disable=SC1091
source "$MON/.env.monitoring"

docker exec -i ospilot-postgres psql -U ospilot -d ospilot -v ON_ERROR_STOP=1 <<SQL
DO \$\$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'ospilot_monitor') THEN
    CREATE ROLE ospilot_monitor LOGIN PASSWORD '$MONITOR_DB_PASSWORD';
  ELSE
    ALTER ROLE ospilot_monitor WITH LOGIN PASSWORD '$MONITOR_DB_PASSWORD';
  END IF;
END
\$\$;
GRANT CONNECT ON DATABASE ospilot TO ospilot_monitor;
GRANT pg_monitor TO ospilot_monitor;
SQL

install -d -m 0750 /var/log/ospilot
install -m 0644 "$MON/ospilot-alert-sink.service" /etc/systemd/system/ospilot-alert-sink.service
systemctl daemon-reload
systemctl enable --now ospilot-alert-sink.service
systemctl restart ospilot-alert-sink.service

docker compose --env-file "$MON/.env.monitoring" -f "$MON/docker-compose.yml" up -d
