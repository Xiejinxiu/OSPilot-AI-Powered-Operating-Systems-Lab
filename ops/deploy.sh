#!/usr/bin/env bash
set -euo pipefail

cd /opt/ospilot

chmod +x ops/backup/pg_backup.sh ops/backup/replicate.sh ops/backup/encrypt_backups.sh ops/backup/backup-gpg-setup.sh ops/backup/gc_snapshots.sh ops/security/generate_image_sbom.py ops/security/workspace_quota.sh ops/monitoring/install.sh ops/monitoring/backup_health.sh

install -m 0644 ops/security/ospilot-workspace-quota.service /etc/systemd/system/
install -m 0644 ops/security/ospilot-workspace-quota.timer /etc/systemd/system/
install -m 0644 ops/monitoring/ospilot-backup-health.service /etc/systemd/system/
install -m 0644 ops/monitoring/ospilot-backup-health.timer /etc/systemd/system/
install -m 0644 ops/systemd/ospilot-firewall.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now ospilot-workspace-quota.timer ospilot-backup-health.timer ospilot-firewall.service

docker run --rm -v /opt/ospilot/apps/web:/app -w /app node:22-alpine@sha256:2dcba0c1231f6aeb65339ab6c76a46f4c1e5f697de5a48243abdcbf50edbc498 \
  sh -c "npm ci --no-audit --no-fund && npm run build"

docker build -t ospilot-toolchain:dev -f ops/images/toolchain.Dockerfile .
docker build -t ospilot-ide:dev -f ops/images/ide.Dockerfile .
docker build -t ospilot-nginx:dev -f ops/images/nginx.Dockerfile .
docker compose --env-file .env -f ops/docker-compose.yml build api agent
python3 ops/security/generate_image_sbom.py /opt/ospilot/artifacts/sbom
docker compose --env-file .env -f ops/docker-compose.yml up -d postgres

for i in $(seq 1 30); do
  if docker exec ospilot-postgres pg_isready -U "${POSTGRES_USER:-ospilot}" -d "${POSTGRES_DB:-ospilot}" >/dev/null 2>&1; then
    break
  fi
  sleep 2
done

docker compose --env-file .env -f ops/docker-compose.yml run --rm --no-deps api alembic upgrade head
if docker exec ospilot-postgres psql -U "${POSTGRES_USER:-ospilot}" -d "${POSTGRES_DB:-ospilot}" -Atc "select 1 from pg_roles where rolname='ospilot_worker_b'" 2>/dev/null | grep -q 1; then
  docker exec -i ospilot-postgres psql -U "${POSTGRES_USER:-ospilot}" -d "${POSTGRES_DB:-ospilot}" -v ON_ERROR_STOP=1 < ops/b-node/worker-b-grants.sql
fi
docker compose --env-file .env -f ops/docker-compose.yml up -d
docker compose --env-file .env -f ops/docker-compose.yml exec -T api python -m app.bootstrap
docker compose --env-file .env -f ops/docker-compose.yml exec -T api python -m app.seed_questions
