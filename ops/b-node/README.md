# B 节点（纯执行）

B 节点运行 `sandbox-agent`、`worker` 与私有 Nginx；不运行 API、PostgreSQL 或导出任务。
当前安全组只放行 22，A→B 的 agent 与 B→A 的 PostgreSQL 端口需在安全组放行，或临时使用 SSH 隧道验证。

## 文件

- `docker-compose.yml`：B 节点 agent/worker。
- `.env.agent` / `.env.worker`：运行期密钥，不提交（`.env.*` 已被忽略）。
- 镜像：`ospilot-agent:dev`、`ospilot-api:dev`（worker 使用）、`ospilot-toolchain:dev`、`ospilot-ide:dev`、`nginx:1.27-alpine`（B 私有入口）。

## 低权限数据库角色

脚本只授权 worker 判分需要的表/列；角色口令由部署机生成，不写入仓库。
完整授权见 `worker-b-grants.sql`。

## SSH 隧道（安全组未开放时的临时验证）

- 节点 fence：`POST /api/v1/teacher/nodes/B/fence` 写 `node_fences` 并终止 B 会话；B worker 领取前与结果提交前检查 fence，B 上已处理到提交前的 run 会标记 `cancelled`（`node_fenced`）。恢复后用 `/unfence`；B 角色需要 `SELECT ON node_fences`。
- 工作区配额：B 的 `/data/oslab/ws` 是 40 GiB loop XFS，`/etc/fstab` 使用 `loop,prjquota`；每 10 秒运行 `ospilot-workspace-quota.timer`，按 user_id 设置 1 GiB/100k inode。首次配置/迁移步骤见 [S13 工作区配额记录](../../docs/implementation/S13工作区配额记录.md)。
- 沙箱防火墙：安装 `ops/systemd/ospilot-firewall.service` 并启用；`ops/firewall.sh` 阻断 172.30.0.0/24 对 B 宿主的 INPUT 和转发。B Nginx 只监听 `127.0.0.1:8081`，B agent 只监听 `127.0.0.1:8100`；A→B 隧道仍连接 B 的 loopback 8081。
- 秘密隔离：B 运行服务只使用 `.env.agent` 和 `.env.worker`（均 600）；不要在 B 保存 A 的完整 `/opt/ospilot/.env`（含 JWT、数据库超级用户和 bootstrap 口令）。B worker 的 `DATABASE_URL` 只使用 `ospilot_worker_b`。
- 备份/单元健康：安装 `ops/monitoring/ospilot-backup-health.{service,timer}`，B node-exporter 启用 textfile collector，Prometheus 可抓取 B 最新加密备份时间。
- B→A PostgreSQL：在 B 上执行 `ssh -N -L 127.0.0.1:15432:127.0.0.1:5432 root@10.2.0.3`，worker 的 `DATABASE_URL` 使用 `127.0.0.1:15432`。已用 `ospilot-db-tunnel.service` 做成 systemd 服务。
- A→B agent：在 A 上执行 `ssh -N -L 172.18.0.1:18070:127.0.0.1:8081 root@10.2.4.11`，A API/worker 与 Nginx 使用 `172.18.0.1:18070`，由 B 私有 Nginx 8081 转发到 agent 8100。已用 `ospilot-agent-tunnel.service` 做成 systemd 服务。

正式运行前应改为安全组放行，不使用隧道。当前 A 控制面已按 `workspace.node_id`/`session.node_id` 路由 B，B 终端、IDE、提交与 B worker 判分已实机验证；已增加节点 health 检查、每节点 30 会话容量、并发节点预留和 60 终端并发 PoC-6。B 私有 Nginx 已部署在 8081，转发到 B agent 8100；A→B 隧道目标已改为 8081。已新增 `node-exporter`（`127.0.0.1:9100`），经 B 私有 Nginx `/node-metrics/`（仅 `127.0.0.1`）供 A Prometheus 抓取。容量报告和 100 判分队列已验证；节点容量档案、60 终端混合/长稳和正式安全组直连尚未完成。
