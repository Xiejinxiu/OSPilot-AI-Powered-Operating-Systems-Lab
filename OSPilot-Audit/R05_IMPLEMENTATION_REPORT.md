# OSPilot R-05 实施报告：M12 Fence 直接修改 M06/M09 状态机

> 实施基线：分支 `M2`，HEAD `cbb91e5d054985ac58eb7cc8daa69464d8887ade`（R-02 实施报告提交，R-02 已冻结）
>
> 范围：仅 R-05（M06 节点会话终止命令、M09 fence 取消命令、M12 fence 调用改造）；R-04 暂缓，未并行实施；未修改六份模块文档。
>
> 实施提交：`e23519155dc28297f51e3c297f4c240295653d96`（`refactor(fencing): route node fence state changes through M06/M09`，8 files changed, 560 insertions(+), 65 deletions(-)）
>
> 报告提交：本报告在实现与测试完成后单独提交（提交信息见 `git log`；不把报告提交号写进自身内容）。
>
> 状态说明：本文件仅为实施记录。R-05 的独立验收与正式冻结由后续人工/独立任务决定；本报告不给出验收通过或冻结结论。

## 1. 实施概述

按 `OSPilot-Audit/P1_BOUNDARY_REMEDIATION_DESIGN.md` 第 6 节及已批准的 R-05 方案完成实施：

- **M06 新增节点会话终止命令**：新建 `services/api/app/modules/sessions/fence_service.py`，提供 `terminate_sessions_for_node_fence(db, node_id, now) -> tuple[int, int]`。命令处理活动会话的 best-effort `stop_sandbox`、标记 `terminated`、清 ticket，并将该节点 `creating/running/stopped` 状态实例标记为 `stopped`；不提交、不回滚、不吞 DB 异常。
- **M09 新增 fence 取消命令**：在 `services/api/app/services/regrade_service.py` 新增 `cancel_unfinished_runs_for_node_fence(db, node_id, now) -> int`。按 id 顺序锁定 `queued/preparing/running` 的 GradeRun，设置 `cancelled`、`node_fenced`、`finished_at`，清理 lease；不修改 NodeFence，不提交。
- **M12 改为同事务派发**：[node_scheduler.py](D:/projects/沙箱实验加智能体/services/api/app/services/node_scheduler.py) 的 `set_node_fence` 删除直接对 LabSession/SandboxInstance/GradeRun 状态字段的写入、`clear_terminal_ticket`/`stop_sandbox` 循环；fenced 时先调用 M06 终止命令，再调用 M09 取消命令，保留 NodeFence 行锁、generation 递增、审计、返回字段和唯一 `db.commit()`。
- **兼容性**：`set_node_fence` 的参数/返回值结构、audit 字段、HTTP 权限路径、NodeFence schema、Worker claim/final-commit 逻辑未改；unfence 仍为计数 0 且不调用状态命令。
- **R-04 暂缓**：未修改 R-04 相关文件或开始 R-04 实施。

## 2. 修改文件与函数

### 2.1 `services/api/app/modules/sessions/fence_service.py`（新增，M06）

| 内容 | 说明 |
|---|---|
| 新增 `terminate_sessions_for_node_fence(db, node_id, now) -> tuple[int, int]`（L15–L58） | 查询 `ACTIVE_SESSION_STATES`（creating/ready/idle/stopped）中该节点会话；逐个 best-effort 调 `stop_sandbox`，异常仅捕获 `Exception` 并继续；每会话设 `status="terminated"`、`updated_at=now`、`clear_terminal_ticket`；查询该节点 `SandboxInstance.status in ("creating","running","stopped")` 并设 `status="stopped"`、`updated_at=now`；返回 `(terminated_count, stopped_count)`；无 commit/rollback |
| 依赖边界 | 只导入 Agent `stop_sandbox`、模型、session constants/rules；不导入 `sessions.service` 或 `node_scheduler`，避免循环导入 |

### 2.2 `services/api/app/services/regrade_service.py`（M09）

| 内容 | 说明 |
|---|---|
| 新增 `cancel_unfinished_runs_for_node_fence(db, node_id, now) -> int`（L98–L125） | 查询该节点 `GradeRun.status in ("queued","preparing","running")`，`order_by(GradeRun.id.asc())`、`with_for_update()`、`populate_existing()`；逐行设置 `status="cancelled"`、`error_code="node_fenced"`、`finished_at=now`、`lease_token=None`、`lease_expires_at=None`；返回取消数量；不 commit/rollback、不修改 NodeFence |
| 保留 | 原有 `enqueue_auto_regrade`、`enqueue_manual_regrade` 实现、签名与行为未改 |

### 2.3 `services/api/app/services/node_scheduler.py`（M12）

| 内容 | 说明 |
|---|---|
| 导入调整 | 移除 `stop_sandbox`、`GradeRun`、`SandboxInstance`、`ACTIVE_SESSION_STATES`、`clear_terminal_ticket` 导入；保留 `LabSession`、`NodeFence`、`LIVE_SESSION_STATES` 供节点选择只读统计使用；新增导入 M06 `terminate_sessions_for_node_fence` 与 M09 `cancel_unfinished_runs_for_node_fence` |
| 修改 `set_node_fence`（L138–L183） | fenced 分支仅执行 `now = now_utc()`、调用 M06 终止命令、调用 M09 取消命令；删除直接查询/更新 sessions、instances、GradeRun 状态的代码；保留 `lock_node_fence`、generation、fenced/reason/updated_by/updated_at、audit、`db.commit()`、返回 dict |
| 保持 | unfence 不调用两个状态命令，`terminated/stopped/cancelled=0`；返回 `nodeId/fenced/generation/terminatedSessions/cancelledRuns` 不变；audit `terminatedSessions/stoppedContainers/cancelledRuns` 仍来自命令返回 |

### 2.4 测试文件

| 文件 | 变更 |
|---|---|
| `tests/test_p1_r05_fence_dispatch.py`（新增） | 6 项单元/架构测试：M06 命令 stop 成功/失败计数、ticket 清理、实例 stopped、无 commit；空对象 no-op；M09 命令锁/排序/lease 清理/无 commit；M12 fenced 派发与返回/审计计数；unfence 不派发；M12 不再暴露直接状态写入/旧导入，M06 fence 文件无反向导入 |
| `tests/postgres/test_r05_fence_commands_postgres.py`（新增） | 2 项真实 PostgreSQL：M06 命令对活动/终止会话的过滤、ticket/实例状态、未提交对外不可见、回滚与提交后的状态；M09 命令仅取消 queued/preparing/running、保留 done/error/cancelled、清理 lease、无 commit、不创建 NodeFence |
| `tests/postgres/test_m03_p0_fence_cleanup.py`（修改） | 将 `stop_sandbox` monkeypatch 从 `node_scheduler` 迁移到新 M06 `fence_service`（含 T-07 子进程脚本）；断言不变 |
| `tests/postgres/test_m03_p0_fence_session.py`（修改） | 将两处 `stop_sandbox` monkeypatch 迁移到 `fence_service`；断言不变 |
| `tests/postgres/test_m03_p0_fence_worker.py`（修改） | 更新 `_patch_worker` 的 `stop_sandbox` patch 目标及文档说明；断言不变 |

## 3. 新旧调用链

### 3.1 改造前

```text
M12 set_node_fence（事务协调者）
  ├─ lock_node_fence + generation
  ├─ 直接查询 LabSession + stop_sandbox + status=terminated + clear ticket
  ├─ 直接查询 SandboxInstance + status=stopped
  ├─ 直接查询/锁 GradeRun（FOR UPDATE + populate_existing）+ cancelled/node_fenced/lease 清理
  ├─ audit
  └─ db.commit()
```

### 3.2 改造后

```text
M12 set_node_fence（NodeFence Owner / 唯一提交者）
  ├─ lock_node_fence + generation
  ├─ M06 terminate_sessions_for_node_fence(db, node_id, now)（不提交）
  │     ├─ ACTIVE_SESSION_STATES 会话：best-effort stop_sandbox
  │     ├─ status=terminated / updated_at / clear ticket
  │     └─ creating/running/stopped SandboxInstance → stopped
  ├─ M09 cancel_unfinished_runs_for_node_fence(db, node_id, now)（不提交）
  │     └─ GradeRun id 顺序 FOR UPDATE + populate_existing
  │        queued/preparing/running → cancelled/node_fenced/finished_at/lease 清理
  ├─ audit（沿用 M12 audit 契约）
  └─ db.commit() / 异常由请求 Session 生命周期回滚
```

## 4. 事务、锁与并发语义

- **唯一提交者**：M12 `set_node_fence` 保留唯一 `db.commit()`；M06/M09 新命令不 commit/rollback。
- **锁顺序**：保持 `lock_node_fence`（NodeFence 行锁）→ M06 会话/实例查询更新（按现有逻辑，不新增 session FOR UPDATE）→ M09 GradeRun 按 id 顺序 `FOR UPDATE` + `populate_existing` → audit → commit。M09 新命令不重复锁 NodeFence，M06 新命令不接触 NodeFence。
- **并发与 generation**：M12 仍先锁 NodeFence 并维护 generation；Worker claim/final-commit 逻辑未改。所有原 PostgreSQL fence 并发/清理测试在迁移测试接缝后通过。
- **失败语义**：M06 的 `stop_sandbox` 失败仍按现有 `except Exception` 捕获后继续标记会话并返回 stopped 计数；`BaseException`（如测试中的进程退出模拟）仍向上传播；外部 Agent stop 继续作为非事务 best-effort 副作用。M09 的 GradeRun 锁/更新异常向上抛出，由 M12 事务回滚。
- **unfence**：不调用 M06/M09 命令，不改变 generation，计数为 0，audit action 为 `node.unfence`；既有 T-01 回归通过。

## 5. 行为兼容与测试接缝迁移

- `set_node_fence` 签名、返回字段、HTTP 权限与 NodeFence schema 未改；既有 API `fence_node` / `unfence_node` 调用方不变。
- `stoppedContainers` 仍记录成功 `stop_sandbox` 次数并进入 audit；`terminatedSessions` / `cancelledRuns` 仍来自返回计数。
- NodeFence 行锁和 `generation` 递增/不复活旧 generation 语义未变。
- 未修改 Worker `claim_run`/`process_run` 的 generation 检查、Agent `stop_sandbox` 协议。
- 现有 3 个 fence 测试文件中，测试断言未变，仅将 `stop_sandbox` monkeypatch 目标从 `node_scheduler` 迁移至新 M06 `fence_service`；这是因为 Agent stop 调用已按 R-05 设计迁移到 M06 命令。新增测试覆盖迁移后的真实执行路径。

## 6. 测试结果

### 6.1 环境

- Windows；项目虚拟环境 Python `3.12.14`（`.venv\Scripts\python.exe`）。
- 隔离临时真实 PostgreSQL `16.2`（`127.0.0.1:55436`）。
- 测试库：`ospilot_r05_test`（UTF8；本次 3 个 fence 测试文件与新增 PostgreSQL 命令测试均使用该隔离库；`pg_env` 每项测试重建/truncate 测试 schema；不触碰开发库）。
- 环境变量：

```powershell
$env:TEST_DATABASE_URL='postgresql+psycopg2://postgres@127.0.0.1:55436/ospilot_r05_test'
$env:REQUIRE_POSTGRES_TESTS='1'
```

- 未执行 Alembic 迁移；未修改模型或 API schema；`JWT_SECRET`/`AGENT_TOKEN` 为测试临时值。

### 6.2 实际命令与结果

| 序号 | 实际命令（项目根目录执行） | 结果 |
|---|---|---|
| 1 | `.venv\Scripts\python.exe -m pytest -q tests\test_p1_r05_fence_dispatch.py` | `6 passed`（约 1.11s） |
| 2 | `.venv\Scripts\python.exe -m pytest -q tests\postgres\test_r05_fence_commands_postgres.py`（带上述环境变量） | `2 passed`（约 3.25s） |
| 3 | `.venv\Scripts\python.exe -m pytest -q -rs tests\postgres\test_m03_p0_fence_cleanup.py tests\postgres\test_m03_p0_fence_session.py tests\postgres\test_m03_p0_fence_worker.py`（带上述环境变量） | `18 passed`（约 15.42s） |
| 4 | `.venv\Scripts\python.exe -m pytest -q -rs tests\test_agent_ws_registry.py tests\test_api_permissions.py tests\test_worker_current_guard.py` | `9 passed`（约 2.15s） |
| 5 | `.venv\Scripts\python.exe -m pytest -q -rs -m postgres`（带上述环境变量） | `66 passed, 148 deselected`（约 56.58s） |
| 6 | `.venv\Scripts\python.exe -m pytest -q -rs`（带上述环境变量，含 PostgreSQL） | `212 passed, 2 skipped`（约 68.47s） |

- 第 3 项 `18 passed` 包括：T-06 参数化 3 例、T-07 commit/crash 2 例（cleanup 共 5）、session 3 例、worker 10 例。
- 全量测试 2 个 skipped 为既有 Windows 平台限制：`tests\test_bootstrap_credentials.py:37`（POSIX file modes）与 `tests\test_grader_isolation.py:58`（symlink creation on Windows），与 R-05 无关。
- 基线对照：R-02 冻结时全量 `204 passed, 2 skipped`、PostgreSQL `64 passed`；本次分别增至 `212 passed, 2 skipped`、`66 passed`，增量为 R-05 新增测试（6 单元 + 2 PostgreSQL 命令测试；3 个既有 fence 文件为接缝迁移，不改变数量）。
- 现有 18 项 fence 测试（Agent stop 失败/进程退出、fence vs 会话创建/恢复、worker claim/final-commit/generation 竞争等）全部在迁移后通过。
- 未跳过 R-05 相关测试；未修改任何断言。

## 7. 范围核验与依赖影响

实现提交 `e23519155dc28297f51e3c297f4c240295653d96` 仅包含：

- `services/api/app/modules/sessions/fence_service.py`（新增）
- `services/api/app/services/node_scheduler.py`
- `services/api/app/services/regrade_service.py`
- `tests/test_p1_r05_fence_dispatch.py`（新增）
- `tests/postgres/test_r05_fence_commands_postgres.py`（新增）
- `tests/postgres/test_m03_p0_fence_cleanup.py`
- `tests/postgres/test_m03_p0_fence_session.py`
- `tests/postgres/test_m03_p0_fence_worker.py`

`git diff --check` 通过。

未修改：

- R-01 实现/测试（M01/M02）；
- R-02 实现/测试（`modules/sessions/service.py` 的 R-02 用量命令、`submissions/router.py`、R-02 测试）；
- R-03 实现/测试（M10/M11、导出、R-03 测试）；
- R-04 相关文件（本项暂缓）；
- `models.py`、Alembic 迁移、配置、API schema、Agent 协议、Worker claim/process 代码；
- 六份模块架构文档、第一轮审查报告、`P1_BOUNDARY_REMEDIATION_DESIGN.md`、R-01/R-02/R-03 实施/验收报告。

依赖方向：

- 新增 M12 → M06 `fence_service`、M12 → M09 `regrade_service`、M06 → 基础设施/模型/常量的命令依赖；
- `fence_service.py` 不导入 `sessions.service` 或 `node_scheduler`；当前 `sessions/service.py` 仍导入 `node_scheduler`（既有），但未形成新的循环；
- 保持 `sessions/service.py` 的 R-02 冻结内容不变。

## 8. 剩余事项与风险说明

1. **模块文档同步延后**：六份模块架构文档尚未同步 R-05 新边界；后续统一更新时至少记录：
   - M06 `modules/sessions/fence_service.py::terminate_sessions_for_node_fence` 为节点终止命令；
   - M09 `services/regrade_service.py::cancel_unfinished_runs_for_node_fence` 为 fence 取消命令；
   - M12 `set_node_fence` 不再直接写 LabSession/SandboxInstance/GradeRun 状态，TX-04/M12 边界改为“M12 协调，M06/M09 命令写各自状态”。
2. **测试接缝迁移**：3 个既有 fence 测试文件的 `stop_sandbox` patch 目标已迁移到 M06 `fence_service`；验收时需确认这是测试接缝迁移而非行为断言变更（断言均未改）。独立验收时建议核对三文件 diff。
3. **既有 best-effort 语义保留**：Agent `stop_sandbox` 失败会被捕获并继续标记 terminated、统计 stopped=0；没有新增持久的失败清理重试队列。这是 R-05 设计明确要求保持的现有语义，不是本次新增缺陷。
4. **外部副作用非事务**：Agent 容器停止在数据库事务之外，M12 事务回滚时外部停止效果无法回滚；与改造前一致；DB 状态与外部副作用按现有设计分别处理。
5. **锁顺序不变**：未新增/改变锁顺序，避免引入死锁风险；R-04 暂缓，后续实施时仍需确保不改动 M09 现有 `enqueue_auto_regrade` 行为。
6. **独立验收待进行**：本报告不代替独立验收；R-05 尚未冻结。

## 9. Git 提交记录

- 分支：`M2`
- 实施基线（R-02 实施报告提交）：`cbb91e5d054985ac58eb7cc8daa69464d8887ade`
- 实施提交：`e23519155dc28297f51e3c297f4c240295653d96`
  - 提交信息：`refactor(fencing): route node fence state changes through M06/M09`
  - 提交内容：M06 fence_service、M09 fence 取消命令、M12 调用改造、R-05 新增单元/PostgreSQL 测试、3 个既有 fence 测试接缝迁移
- 报告提交：实现/测试完成后的独立文档提交（包含本文件，见后续 `git log`）。
- R-04 暂缓，未开始；R-05 等待独立验收与人工冻结决定。
