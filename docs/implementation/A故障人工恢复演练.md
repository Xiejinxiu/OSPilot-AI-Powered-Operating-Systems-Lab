# A 故障人工恢复演练（2026-12-15）

## 1. 目标

验证“A 控制面不可用、B 保留备份与镜像时，可以从 B 的加密备份恢复数据库并启动 API 控制面”。不承诺自动 HA，不停止生产 A。

## 2. 步骤与结果

1. 将 `postgres:16-alpine` 镜像复制到 B。
2. 用 B 的 GPG 私钥解密最新逻辑备份：
   - `oslab-20261215T051340Z.dump.gpg`
   - 解密后恢复到一个临时 PostgreSQL 容器（独立网络、B 本地 5432 不冲突）。
3. 恢复结果（临时库）：
   - users=7、submissions=3、grade_runs=21；
   - `pg_restore` 对 `ospilot_worker_b` 角色 GRANT 报 warning（临时库没有该角色），数据表已恢复。
4. 启动临时 API 容器：
   - 使用 B 的 `/opt/ospilot/.env`、`ospilot-api:dev` 镜像；
   - `DATABASE_URL` 指向临时恢复库；
   - 挂载 `/data/oslab` 与 `/opt/ospilot/questions`；
   - 本地端口 18087。
5. 验证：
   - `GET /api/v1/healthz` 返回 ok；
   - 教师账号（已改用重置后的临时口令，口令不写入文档）登录 200；
   - `gradebook` 返回 5 名学生；
   - `questions` 返回 5 道题。
6. 清理：临时 API、临时 PostgreSQL、临时网络、解密 dump；保留 `postgres:16-alpine` 镜像供后续人工恢复。

## 3. 边界

- 本次恢复的是**逻辑备份 + API 控制面**；RPO 为最近逻辑备份，不是持续 WAL 时间点。基于 WAL 的 PITR 已有独立演练（见 [PITR 恢复演练](PITR恢复演练.md)）。
- 未在 B 启动完整前端/worker/判分队列，也未执行生产切流；A 故障按运行手册仍为全站维护、人工恢复，不宣称自动 HA。
- B 的 `/opt/ospilot/.env` 使用现有配置；生产恢复还需确认密钥、域名/HTTPS、安全组和备份副本完整性。
- 临时容器/数据已删除，生产 A/B 未受影响。
- **2026-12-15 安全事件后的现状**：B 的完整 `/opt/ospilot/.env` 已移除，B 仅保留 `.env.agent`/`.env.worker` 所需配置；后续 A 故障恢复需从离线介质提供 API/JWT/超级用户配置，不能把 B 当作可长期保存 A 全量秘密的介质。
