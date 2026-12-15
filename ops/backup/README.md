# PostgreSQL / 快照备份

## 组成

- `pg_backup.sh`：每日逻辑 dump（`pg_dump -Fc`）+ 物理 base backup（`pg_basebackup -Ft -z -X fetch`），并强制切换 WAL；本地保留 7 天。
- `replicate.sh`：把 A 的 base/logical/WAL/labs 复制到独立 B 机，并双向复制不可变快照；B 保留 14 天。
- `ospilot-pg-backup.timer`：每日 03:00 运行 `pg_backup.sh`。
- `ospilot-replicate.timer`：每分钟运行 `replicate.sh`。
- WAL 归档由 PostgreSQL 的 `archive_mode=on` 直接写到 A 的 `/data/oslab/pgdata/wal_archive`。

## 启用 WAL 归档（A 机，一次性）

```bash
docker exec -u root ospilot-postgres mkdir -p /var/lib/postgresql/data/wal_archive
docker exec -u root ospilot-postgres chown postgres:postgres /var/lib/postgresql/data/wal_archive
docker exec -i ospilot-postgres psql -U ospilot -d ospilot <<'SQL'
ALTER SYSTEM SET archive_mode = 'on';
ALTER SYSTEM SET archive_command = 'test ! -f /var/lib/postgresql/data/wal_archive/%f && cp %p /var/lib/postgresql/data/wal_archive/%f';
ALTER SYSTEM SET archive_timeout = '900';
SQL
docker restart ospilot-postgres
```

`archive_timeout=900` 用于在低写入时也至少每 15 分钟产生一个可归档 WAL 段；归档副本随后由 `replicate.sh` 复制到 B。WAL 老于 7 天在 A 清理，老于 14 天在 B 清理。

## 安装 timer

```bash
install -m 0644 /opt/ospilot/ops/backup/ospilot-pg-backup.{service,timer} /etc/systemd/system/
install -m 0644 /opt/ospilot/ops/backup/ospilot-replicate.{service,timer} /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now ospilot-pg-backup.timer ospilot-replicate.timer
```

手工执行：`systemctl start ospilot-pg-backup.service` / `systemctl start ospilot-replicate.service`。

## 恢复验证

逻辑备份恢复到临时库：

```bash
docker exec ospilot-postgres dropdb -U ospilot --if-exists ospilot_restore_test
docker exec ospilot-postgres createdb -U ospilot ospilot_restore_test
docker exec -i ospilot-postgres pg_restore -U ospilot -d ospilot_restore_test < /data/backups/pg/logical/oslab-YYYY...dump
docker exec ospilot-postgres psql -U ospilot -d ospilot_restore_test -c "select count(*) from users;"
docker exec ospilot-postgres dropdb -U ospilot ospilot_restore_test
```

物理 base backup 恢复（临时容器，验证后删除）：

```bash
rm -rf /tmp/pg-base-restore && mkdir -p /tmp/pg-base-restore
tar -xzf /data/backups/pg/base/base-YYYY...tar.gz -C /tmp/pg-base-restore
docker run -d --name pg-base-restore -p 127.0.0.1:15433:5432 \
  -v /tmp/pg-base-restore:/var/lib/postgresql/data postgres:16-alpine
docker exec pg-base-restore psql -U ospilot -d ospilot -c "select count(*) from users;"
docker rm -f pg-base-restore && rm -rf /tmp/pg-base-restore
```

当前已完成 base/WAL 产出与 B 副本、逻辑恢复、物理 base 恢复和基于归档 WAL 的 PITR 冷恢复；详见 [PITR 恢复演练](../../docs/implementation/PITR恢复演练.md)。

## 孤儿快照清理

`gc_snapshots.sh` 每日清理 24 小时前、没有 submission 引用的 workspace snapshot，以及没有任何 workspace snapshot 引用的 snapshot blob；同时删除 A/B 两端的最终文件和 reliable 副本。安装 timer：

```bash
install -m 0644 /opt/ospilot/ops/backup/ospilot-snapshot-gc.{service,timer} /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now ospilot-snapshot-gc.timer
```

脚本不会删除已接受提交引用的快照；删除 DB 行前先逐个检查引用。若 B 端文件删除失败，脚本会报错退出，需要人工按日志清理 B 端对应文件。
