# OSPilot API 修复验证与 A/B 部署记录

> 日期：2026-12-21  
> 对应问题：AUDIT-011、AUDIT-012、AUDIT-013  
> 实现方案：[18_修复方案.md](18_修复方案.md)  
> 修复前接口核对：[17_API接口实机核对报告.md](17_API接口实机核对报告.md)

## 1. 结论

- 使用修复后的代码，在 A 机隔离测试库和与生产一致的镜像上运行强化后的 100 操作 harness，**100/100 操作通过，`failedCalls=[]`、`logicalFailures=[]`、`missingOperations=[]`**。
- 原 `17` 报告中 13 个“通过*”端点全部在“run 终态必须 done”的强化断言下通过；初次判分、自动重判、手动重判、申诉重判和自动重判批次均为真实 `done`（批次测试中人为置错的记录除外，重试后批次恢复 `done`）。
- Golden-run 与 publish 在没有预置 golden 夹具的情况下成功；internal terminal-auth 的 204 keep-alive 探针未再触发 ASGI 异常。
- 修复后的 API、Worker、Agent 镜像已部署到 A/B 两台生产节点；部署后健康检查、代码哈希、生产 Agent golden-run 验证均通过。
- 测试数据库、测试容器、测试 labs/workspaces/snapshots/exports 和临时凭证文件均已清理。

## 2. 隔离测试库验证

### 2.1 测试环境

- 节点：A（`81.70.224.98`）。
- 测试数据库：`ospilot_fix_e2e`，独立于生产库 `ospilot`；完成 Alembic 全量迁移、bootstrap 和 `seed_questions`（5 题、5 个版本、`cpp-toolchain` 环境档案）。
- 测试镜像：由修复后的 `services/api` 和 `services/agent` 构建：
  - `ospilot-api:fixtest`：`ad221063e57a`
  - `ospilot-agent:fixtest`：`419a2cb10a95`
- 测试服务：临时 `ospilot-api-fixtest`、`ospilot-worker-fixtest`、`ospilot-agent-fixtest`；API/Worker 通过测试库连接，API/Worker 的 `AGENT_URL` 指向测试 Agent；`PUBLIC_ORIGIN=http://127.0.0.1:18000`，`COOKIE_SECURE=false`。
- 测试期间未向生产库写入业务数据；production 库保持 7 用户、21 个历史 grade run、5 题。
- 测试完成后已删除测试容器、测试数据库、A/B 上的测试题包 labs、测试工作区、测试快照、测试导出文件和临时 env 文件；临时 `:fixtest` 镜像标签也已在 A 删除，测试构建目录已清理。

### 2.2 Harness 结果

- 运行号：`144a3dca`
- `operationsAttempted=100`、`operationsTotal=100`
- `missingOperations=[]`
- `failedCalls=[]`
- `logicalFailures=[]`
- 初次提交 SSE 最终事件：`done`
- 13 个原先“通过*”的接口均通过强化后的终态断言：

| 接口 | 本次实际结果 |
|---|---|
| `POST /api/v1/submissions` | 202；SSE 最终 `done`；初始 run `done` |
| `GET /api/v1/submissions/{submission_id}` | 200；run 状态 `done` |
| `GET /api/v1/submissions/{submission_id}/events` | 200；事件流最终 `done` |
| `GET /api/v1/grade-runs/{run_id}` | 200；run 状态 `done` |
| `GET /api/v1/teacher/submissions` | 200 |
| `POST /api/v1/teacher/submissions/{submission_id}/regrades` | 200；手动重判 run `done` |
| `PUT /api/v1/teacher/assignments/{assignment_id}/questions/{aq_id}` | 200；自动重判批次 `done` |
| `GET /api/v1/teacher/regrade-batches/{batch_id}` | 200；批次 `done` |
| `POST /api/v1/teacher/regrade-batches/{batch_id}/retry` | 200；重试后批次 `done` |
| `POST /api/v1/teacher/appeals/{appeal_id}`（regrade） | 200；申诉重判 run `done` |
| `GET /api/v1/teacher/courses/{course_id}/gradebook` | 200 |
| `GET /api/v1/courses/{course_id}/my-grade` | 200 |
| `GET /api/v1/assignments/{assignment_id}/progress` | 200 |
- 测试库判分结果：

```text
initial          done    1
auto_regrade     done    1
regrade          done    2
auto_regrade     audit_forced_failure 1   # 为测试批次重试人为置错，重试后批次 done
auto_regrade batch  done  1
export           done    2
session          terminated 1
event seq anomalies 0
```

- 事件序号检查：所有 run 的 `grade_events` 满足 `min(seq)=1`、`max(seq)=count(*)`，无 `uq_grade_event` 冲突。
- golden-run 两次均成功；两个 publish 别名在未预置 golden 记录时均返回 200；archive 及后续清理正常。
- internal terminal-auth 返回 204，同连接后续请求未再被重置。
- 除测试用人为置错的 run 外，无 `worker_error`、无 `snapshot_extract_failed`，无其他错误终态。

### 2.3 测试证据

- [api_audit_results_fixed.json](服务器实机证据/api_audit_results_fixed.json)
- [api_audit_fixed_console.txt](服务器实机证据/api_audit_fixed_console.txt)
- [api_audit_fixed_db_evidence.txt](服务器实机证据/api_audit_fixed_db_evidence.txt)
- 测试 harness：[api_audit_harness.py](服务器实机证据/api_audit_harness.py)

## 3. 生产部署

### 3.1 备份与回滚点

- A 生产库备份：
  - logical：`/data/backups/pg/logical/oslab-20261221T013040Z.dump`
  - base：`/data/backups/pg/base/base-20261221T013040Z.tar.gz`
- A/B 源码备份：`/root/ospilot-source-predeploy-20261221.tar.gz`。
- 修复前镜像标签（A/B 均有）：
  - `ospilot-api:predeploy-20261221`：`fbe9ea49e338`
  - `ospilot-agent:predeploy-20261221`：`3c6b8448d73e`

### 3.2 部署内容

- 部署镜像：
  - `ospilot-api:dev`：`ad221063e57a`（与隔离测试使用的 API 镜像相同）
  - `ospilot-agent:dev`：`419a2cb10a95`（与隔离测试使用的 Agent 镜像相同）
- A：`/opt/ospilot` 下 `api`、`worker`、`agent` 三个服务重建。
- B：将 A 的同一 API/Agent 镜像传输到 B，重建 `worker`、`agent` 服务；Nginx 未变。
- 无数据库迁移；没有改变数据库 schema。
- 源码同步：`worker.py`、`main.py`、`agent/app.py`、两处 compose 文件、CI 文件及测试文件均已同步到 `/opt/ospilot`；关键文件 SHA-256 与本地修复版本一致。
- 部署后 A/B `GOLDEN_TMP_ROOT` 环境为 `/data/oslab/tmp/golden`。

### 3.3 部署后验证

- A：API `/api/v1/healthz` 返回 200；Agent `/healthz` 返回 200；Nginx 8080 的 `/api/v1/healthz` 返回 200。
- B：Agent `/healthz` 返回 200；Nginx 8081 的 `/healthz` 返回 200。
- A/B 容器内的 `worker.py`、`main.py`、`agent/app.py` SHA-256 与修复版一致。
- A/B 新启动后日志中未出现 `uq_grade_event`、`snapshot_extract_failed`、`internal/terminal-auth` 的 ASGI Content-Length 异常或 Traceback（按部署后日志过滤）。
- 生产 A 的 Agent 已执行一次直接 `/v1/golden-runs` 验证（不写 DB）：返回 `exitCode=0, status=done, score=100`，无临时目录/容器残留。
- 生产库数量在部署前后一致：7 用户、21 个历史 grade run、5 题；活跃 session 0；测试库已不存在。
- B Worker 已启动且无错误日志，B Worker 与 A Worker 使用同一镜像和代码；本次未向生产库提交新的业务判分数据。

### 3.4 回滚方式

如需回退到修复前版本：

1. 在 A 执行 `docker tag ospilot-api:predeploy-20261221 ospilot-api:dev`、`docker tag ospilot-agent:predeploy-20261221 ospilot-agent:dev`，然后执行 `cd /opt/ospilot && docker compose --env-file .env -f ops/docker-compose.yml up -d --no-deps api worker agent`。
2. 在 B 将 `ospilot-api:predeploy-20261221`、`ospilot-agent:predeploy-20261221` 分别重新标记为 `:dev`，再执行 `docker compose -p b-node -f ops/b-node/docker-compose.yml up -d --no-deps agent worker`。
3. 如需同时回退源码，恢复 `/root/ospilot-source-predeploy-20261221.tar.gz`。

本次未引入数据库迁移；镜像回滚即可恢复运行版本。

## 4. 操作备注

- 隔离测试库第一次 bootstrap 时，测试 env 文件漏写了 `BOOTSTRAP_CREDENTIALS_FILE`，导致 bootstrap 覆盖了共享数据根下的生产 `/data/oslab/bootstrap-credentials.json`。已立即按生产 `.env` 和生产库中的 7 个账号重建该文件，并验证 admin/teacher/students 的密码均与生产 env 一致；文件保持 `root:root 0600`。该文件不是 API/Worker 运行时读取的认证文件，生产数据库的认证数据未受影响。测试 env 之后已补上 `BOOTSTRAP_CREDENTIALS_FILE`，测试未再写入该生产文件。
- 测试库第一次迁移 bootstrap 时因缺少 `/questions` 挂载失败，已删除重建测试库后重新完成完整迁移、bootstrap、seed；未对生产库产生影响。
- 生产环境仍有独立的既有安全/运维问题未在本轮关闭：AUDIT-001、AUDIT-002、AUDIT-003、AUDIT-007、AUDIT-010 等。本轮关闭的是 AUDIT-011、AUDIT-012、AUDIT-013。

## 5. 当前状态

- AUDIT-011（P1，Worker 判分事件序号）：已修复并部署；真实服务与测试库验证通过。
- AUDIT-012（P1，golden 共享临时目录）：已修复并部署；隔离 harness 和生产 Agent golden-run 验证通过。
- AUDIT-013（P2，internal terminal-auth 204）：已修复并部署；隔离 harness 与单元测试验证通过。
- 修复前的 43/100 评分和“核心判分/题目发布不可用”结论对应 2026-12-20 22:34 的实例状态，不再作为当前版本状态；当前剩余上线阻断回到原有安全/运维项。
