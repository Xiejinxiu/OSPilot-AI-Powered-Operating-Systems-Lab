# OSPilot R-05 正式冻结记录：M12 Fence 状态机治理

> 正式冻结审批结论：**批准冻结**
>
> 项目分支：`M2`
>
> 冻结日期：2027-01-02
>
> 冻结前 HEAD：`dff26335faaba58fe5fcdf28d6c16e341895e6a5`
>
> R-05 实施提交：`e23519155dc28297f51e3c297f4c240295653d96`
>
> R-05 实施报告提交：`dff26335faaba58fe5fcdf28d6c16e341895e6a5`
>
> 独立验收报告：`OSPilot-Audit/R05_ACCEPTANCE_REPORT.md`（结论：**PASS**）
>
> 冻结记录提交：本文件作为独立归档提交，提交 SHA 见 `git log`（不在本文件内伪写自身提交号）

## 1. 冻结审批结论

根据 `OSPilot-Audit/R05_ACCEPTANCE_REPORT.md` 的独立验收结论 **PASS**，现正式批准：

**R-05（M12 Fence 直接修改 M06/M09 状态机）完成并正式冻结。**

- R-05 已由独立验收确认：M06、M09、M12 的职责分离、事务边界、锁顺序、状态机语义、generation、审计与返回结构符合批准设计。
- 独立验收未发现 P0/P1/P2 问题；P3 事项共 3 项，均非阻断，保留为本记录第 5 节的后续事项。
- R-01、R-02、R-03 的既有冻结内容保持完整；R-04 继续暂缓，未实施、未并行开发。
- 本次归档任务仅新增冻结记录，不进行生产代码、测试、配置、迁移或 API 修改。

## 2. 冻结依据与提交基线

| 项目 | 值 |
|---|---|
| 项目分支 | `M2` |
| R-05 实施基线（R-02 实施报告提交） | `cbb91e5d054985ac58eb7cc8daa69464d8887ade` |
| R-05 实施与测试提交 | `e23519155dc28297f51e3c297f4c240295653d96` |
| R-05 实施报告提交 | `dff26335faaba58fe5fcdf28d6c16e341895e6a5` |
| 独立验收报告 | `OSPilot-Audit/R05_ACCEPTANCE_REPORT.md` |
| 独立验收结论 | PASS（R-05 独立验收通过，建议提交正式冻结审批） |
| 验收日期 | 2027-01-02 |
| 冻结日期 | 2027-01-02 |
| 冻结记录 | `OSPilot-Audit/R05_FREEZE_RECORD.md` |

提交父子关系核对：实施提交父提交为 `cbb91e5d...`；R-05 实施报告提交父提交为实施提交 `e23519155...`；历史未被合并或改写。

## 3. 冻结范围

以下 R-05 文件、接口和语义自本记录提交后正式冻结：

### 3.1 M06 会话终止命令

- 文件：`services/api/app/modules/sessions/fence_service.py`
- 命令：`terminate_sessions_for_node_fence(db, node_id, now) -> tuple[int, int]`
- 冻结语义：
  - 仅处理 Fence 场景下的活动会话终止与 `SandboxInstance` 状态更新；
  - 活动会话标记 `terminated`、更新 `updated_at`、清理 terminal ticket；
  - `creating/running/stopped` 的该节点实例标记 `stopped`；
  - Agent `stop_sandbox` 保持既有 best-effort：仅捕获该外部调用的 `Exception`，失败不阻止 DB 状态更新，`stopped` 计数仅计成功次数；
  - 不 commit、不 rollback、不吞数据库异常；
  - 不导入 `sessions.service` 或 `node_scheduler`，不形成反向依赖或循环依赖。

### 3.2 M09 Fence 取消命令

- 文件：`services/api/app/services/regrade_service.py`
- 命令：`cancel_unfinished_runs_for_node_fence(db, node_id, now) -> int`
- 冻结语义：
  - 仅取消 `queued/preparing/running` 三种非终态 GradeRun；
  - 按 `GradeRun.id` 升序，使用 `with_for_update()` + `populate_existing()`；
  - 设 `status="cancelled"`、`error_code="node_fenced"`、`finished_at=now`，清理 `lease_token`/`lease_expires_at`；
  - 不 commit、不 rollback，不修改 NodeFence；
  - `enqueue_auto_regrade`、`enqueue_manual_regrade` 的签名与既有行为不属于本次 R-05 修改范围，保持原样。

### 3.3 M12 Fence 调度入口

- 文件：`services/api/app/services/node_scheduler.py`
- 入口：`set_node_fence` 及 R-05 涉及的 Fence 调度逻辑
- 冻结语义：
  - M12 保持 NodeFence/generation Owner 与唯一提交者；
  - 先获 NodeFence 行锁并维护 generation，再依次调用 M06 终止命令、M09 取消命令，最后审计并唯一 `commit()`；
  - 锁顺序保持：NodeFence 行锁 → 会话/实例更新 → GradeRun 按 ID 加锁 → 审计 → 提交；
  - fenced 路径返回及审计计数来自命令返回值；unfence 不调用状态命令、计数为 0、generation 不重置；
  - 返回键 `nodeId/fenced/generation/terminatedSessions/cancelledRuns` 与 audit 字段保持不变；
  - M12 不再直接写 LabSession/SandboxInstance/GradeRun 状态字段；保留的 LabSession 读取仅用于节点选择只读统计。

### 3.4 R-05 测试

以下测试纳入 R-05 冻结范围：

- `tests/test_p1_r05_fence_dispatch.py`（R-05 单元/架构测试）
- `tests/postgres/test_r05_fence_commands_postgres.py`（R-05 PostgreSQL 命令测试）
- `tests/postgres/test_m03_p0_fence_cleanup.py`（仅 `stop_sandbox` monkeypatch 接缝迁移到 M06 `fence_service`，断言保持原样）
- `tests/postgres/test_m03_p0_fence_session.py`（仅同上接缝迁移，断言保持原样）
- `tests/postgres/test_m03_p0_fence_worker.py`（仅同上接缝迁移，断言保持原样）

### 3.5 文档归档

- `OSPilot-Audit/R05_IMPLEMENTATION_REPORT.md`：R-05 实施报告（只读归档，不修改）。
- `OSPilot-Audit/R05_ACCEPTANCE_REPORT.md`：R-05 独立验收报告（只读归档，不修改）。
- `OSPilot-Audit/R05_FREEZE_RECORD.md`：本冻结记录。

### 3.6 边界之外

- 本次冻结不改变 R-01、R-02、R-03 已冻结内容；
- 不冻结或启动 R-04（继续暂缓）；
- 不修改模型、迁移、配置、API、前端；
- 不改变 Worker claim/process 的 NodeFence 锁与 generation 校验、Agent `stop_sandbox` 协议。

## 4. 独立验收与测试结果

独立验收报告：`OSPilot-Audit/R05_ACCEPTANCE_REPORT.md`，结论 **PASS**。

独立复核环境：分支 `M2`、Windows、Python `3.12.14`、临时真实 PostgreSQL `16.2`（隔离验收库 `ospilot_r05_accept_test`）。

| 测试范围 | 独立验收实际结果 |
|---|---|
| R-05 单元/架构测试 | `6 passed` |
| R-05 PostgreSQL 命令测试 | `2 passed` |
| 既有 Fence PostgreSQL 测试 | `18 passed` |
| 相关非 PostgreSQL 回归 | `9 passed` |
| 完整 PostgreSQL 套件 | `66 passed, 148 deselected` |
| 全量测试 | `212 passed, 2 skipped` |
| R-01/R-02/R-03 冻结回归 | `32 passed` |

- 全量测试 2 个 skipped 为既有 Windows 平台限制：
  - `tests\test_bootstrap_credentials.py:37`：POSIX file modes；
  - `tests\test_grader_isolation.py:58`：symlink creation on Windows。
- R-05 相关测试无跳过；P0/P1/P2 问题为 0。

## 5. P3 遗留事项（保留，不在本次处理）

以下 3 项为独立验收记录的非阻断 P3 遗留事项，本次冻结任务不处理，不扩大 R-05 范围：

1. **模块架构文档尚未同步 R-05 新归属**
   - 六份既有模块架构文档仍需在后续统一文档维护中同步：M06 `modules/sessions/fence_service.py` 的节点终止命令、M09 `services/regrade_service.py` 的 fence 取消命令、M12 `set_node_fence` 的委派边界及 TX-04/文件所有权表述。
   - 属文档维护任务，不改变本次冻结代码语义。

2. **外部 `stop_sandbox` 保持既有 best-effort 非事务语义**
   - `stop_sandbox` 失败仍被捕获并继续标记 DB 状态，`stoppedContainers` 只统计成功次数；数据库事务回滚不会撤销已发生的外部容器停止/未停止结果。
   - 这是 R-05 设计明确保留的既有行为，不新增 durable cleanup/retry 队列；后续若改变该语义需走独立变更审批。

3. **连续两次 `fenced=true` 的专项测试可作为后续增补**
   - 当前 generation 递增与 fence/unfence、worker 并发测试通过；连续两次 fenced=true 的专项用例未纳入本次冻结范围。
   - 后续可按变更流程补充测试，不得借补充测试修改已冻结的状态机语义。

## 6. 后续修改审批规则

自本冻结记录提交起：

1. 未经独立变更审批，不得修改本记录第 3 节列出的冻结文件、接口、事务边界、锁顺序和状态机语义。
2. 不允许借后续模块重构、文档同步、测试补充或其他 P1/P2 任务绕过 R-05 冻结边界。
3. 任何对 M06 fence 命令、M09 fence 取消命令、M12 `set_node_fence` 的事务/锁/状态字段/返回或审计语义的修改，必须先形成独立变更申请，说明影响范围、并发与回滚风险、测试方案，并重新进行独立验收。
4. P3 事项如需处理，按后续独立文档维护或变更任务实施；不得在本冻结记录之后直接顺手修改冻结代码。
5. R-04 仍暂缓，待 R-05 正式冻结后按既定流程另行启动；不得在本归档中实施 R-04 或其他 P1。

## 7. 归档提交与工作区状态

- 冻结依据提交保持不变：
  - 实施提交：`e23519155dc28297f51e3c297f4c240295653d96`
  - 实施报告提交：`dff26335faaba58fe5fcdf28d6c16e341895e6a5`
- 本冻结记录 `OSPilot-Audit/R05_FREEZE_RECORD.md` 作为独立归档文档提交永久保留。
- 本次归档未修改生产代码、测试代码、模型、迁移、配置、API、R-01/R-02/R-03 冻结内容或任何既有实施/验收报告；未启动 R-04；未改写 Git 历史。
- 归档前工作区无已跟踪文件改动；存在既有未跟踪架构/设计文档及既有验收报告，本次仅新增本冻结记录，不清理、不覆盖既有未跟踪文件。
