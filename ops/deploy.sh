#!/usr/bin/env bash
set -euo pipefail

cd /opt/ospilot

chmod +x ops/backup/pg_backup.sh ops/backup/replicate.sh ops/backup/encrypt_backups.sh ops/backup/backup-gpg-setup.sh ops/backup/gc_snapshots.sh ops/monitoring/install.sh

docker run --rm -v /opt/ospilot/apps/web:/app -w /app node:22-alpine \
  sh -c "npm ci --no-audit --no-fund && npm run build"

docker build -t ospilot-toolchain:dev -f ops/images/toolchain.Dockerfile .
docker build -t ospilot-ide:dev -f ops/images/ide.Dockerfile .
docker compose --env-file .env -f ops/docker-compose.yml build api agent
docker compose --env-file .env -f ops/docker-compose.yml up -d postgres

for i in $(seq 1 30); do
  if docker exec ospilot-postgres pg_isready -U "${POSTGRES_USER:-ospilot}" -d "${POSTGRES_DB:-ospilot}" >/dev/null 2>&1; then
    break
  fi
  sleep 2
done

docker compose --env-file .env -f ops/docker-compose.yml run --rm --no-deps api alembic upgrade head
docker compose --env-file .env -f ops/docker-compose.yml up -d
docker compose --env-file .env -f ops/docker-compose.yml exec -T api python -m app.bootstrap
docker compose --env-file .env -f ops/docker-compose.yml exec -T api python -m app.seed_questions
