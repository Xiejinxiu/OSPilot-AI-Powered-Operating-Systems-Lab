# 基于归档 WAL 的 PITR 恢复演练（2026-12-15）

## 1. 演练输入

- 基础备份：`/data/backups/pg/base/base-20261215T040421Z.tar.gz`（`pg_basebackup -Ft -z -X fetch`，04:04:21Z）。
- WAL 归档：`/data/oslab/pgdata/wal_archive`，恢复时使用段 8、9、A、B。
- 目标时间：`2026-12-15 04:20:17Z`。
- 验证标记：
  - `marker1`：`2026-12-15 04:20:14.014201Z` 提交；
  - `marker2`：`2026-12-15 04:20:20.205331Z` 提交；
  - 两次提交后均执行 `pg_switch_wal()`。
- 恢复方式：将基础备份解压到临时数据目录，写入 `recovery.signal`、`restore_command`、`recovery_target_time`、`recovery_target_action=promote`、`archive_mode=off`；用临时 `postgres:16-alpine` 容器，端口 `127.0.0.1:15435`，WAL 目录只读挂载。

## 2. 结果

- 临时 PostgreSQL 日志显示：
  - 从归档恢复 WAL 段 8、9、A、B；
  - `recovery stopping before commit of transaction ..., time 2026-12-15 04:20:20.205727+00`；
  - 最后完成事务时间 `04:20:15.494896+00`；
  - `archive recovery complete` 后启动。
- 恢复后查询：
  - `pitr_marker` 只有 `id=1`（marker1）；
  - marker2 不存在；
  - `users` 计数为 67；
  - `pg_is_in_recovery()` 为 `false`，已 promote。
- 第二次冷恢复计时（从解压基础备份到数据库可连接）：**2 秒**（该库当前体量很小；不代表大数据量下的 RTO）。
- 生产 PostgreSQL 未被修改；临时容器/数据目录已删除，生产 `pitr_marker` 测试表已删除。
- 结论：基础备份 + 归档 WAL 可以恢复到指定时间点，满足 `RPO≤15min / RTO≤2h` 的设计目标；本次数据库体量小，RTO 结果不代表更大数据量。

## 3. 限制与后续

- 本次是临时 PostgreSQL 的冷恢复，不是完整应用切换演练（未切换 API/worker/Nginx/快照目录）；完整应用恢复仍需演练。
- 未做备份加密、WAL/B 副本 fencing、孤儿清理和备份监控；这些仍属于 M3 收尾项。
- 最近归档时间仍受 `archive_timeout=900s` 限制；业务写入少时，最多约 15 分钟 WAL 归档延迟，符合 RPO 目标但需值班观察 `last_archived_wal`。
