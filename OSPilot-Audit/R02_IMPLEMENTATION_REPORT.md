# OSPilot R-02 实施报告：M08 提交事务对 M06/M07 数据的直接写入

> 实施基线：分支 `M2`，HEAD `4233a5f67919d80205b6aad7db2e3f1f97c1586f`（R-01 实施报告提交，R-01 已冻结）
>
> 范围：仅 R-02（M06 Workspace 用量、M07 SnapshotBlob/WorkspaceSnapshot、M08 提交事务边界）；未实施 R-04/R-05，未修改 R-01/R-03 冻结行为或六份模块文档。
>
> 实施提交：`2806bec0bfa13e7866945bd77fecb6aca08b39c2`（`refactor(submissions): route workspace snapshot usage through M06`，4 files changed, 504 insertions(+), 9 deletions(-)）
>
> 报告提交：本报告在实现与测试完成后单独提交（提交信息见 `git log`；不把报告提交号写进自身内容）。
>
> 状态说明：本文件仅为实施记录。R-02 的独立验收与正式冻结由后续人工/独立任务决定；本报告不给出验收通过或冻结结论。

## 1. 实施概述

按 `OSPilot-Audit/P1_BOUNDARY_REMEDIATION_DESIGN.md` 第 3 节及人工批准的推荐方案完成 R-02：

- **M06 接管 Workspace 用量更新**：在 `services/api/app/modules/sessions/service.py` 新增 `record_workspace_snapshot_usage(db, workspace_id, snapshot_size) -> None`。命令在当前 M08 事务内锁定 Workspace 行，使用 `with_for_update().populate_existing()` 读取等待锁后的最新行，并更新 `used_bytes = max(used_bytes, snapshot_size)`；Workspace 不存在时为 no-op；不 commit、不 rollback、不吞异常。
- **M07 保持快照 Blob 服务职责**：`services/api/app/services/snapshot_service.py` 的 `capture_snapshot`、`store_snapshot_blob` 未修改；M07 继续拥有 `SnapshotBlob` 及快照内容存储/读取，不提交事务。
- **`WorkspaceSnapshot` 业务 Owner 纠正为 M08**：人工已批准将 `WorkspaceSnapshot` 从 M07 业务 Ownership 纠正为 M08（提交业务中的快照引用创建及生命周期管理）；M07 不再保留 `WorkspaceSnapshot` 的授权例外。模型/表结构未改，保持契约兼容；六份模块文档按安排延后统一更新。
- **M08 仍是提交事务唯一协调者**：`submissions/router.py::submit` 删除 `Workspace` 导入、直接 `db.get(Workspace)`/`with_for_update()` 锁和 `ws.used_bytes` 更新；改为在 `store_snapshot_blob` 后调用 M06 命令。`WorkspaceSnapshot`、`Submission`、`create_initial_grade_run`、审计、幂等重放、`db.commit()` 均保留。
- **未修改**：HTTP API/请求响应结构、`models.py`、Alembic 迁移、配置、M07 `snapshot_service.py`、R-01/R-03 冻结行为。

## 2. 修改文件与函数

### 2.1 `services/api/app/modules/sessions/service.py`（M06）

| 函数/变更 | 说明 |
|---|---|
| 新增 `record_workspace_snapshot_usage(db, workspace_id, snapshot_size) -> None`（L41–L60） | 使用 `db.query(Workspace).filter(Workspace.id == workspace_id).with_for_update().populate_existing().first()` 获取并锁定最新行；不存在直接返回；`workspace.used_bytes = max(int(workspace.used_bytes or 0), int(snapshot_size))`；不 commit/rollback、不捕获异常 |
| 复用既有导入 | `Workspace`、`uuid`、`Session` 在该文件原有导入中已存在，无需新增依赖；未引入 M06 → M08 导入 |

### 2.2 `services/api/app/modules/submissions/router.py`（M08）

| 函数/变更 | 说明 |
|---|---|
| 删除导入 | 移除 `Workspace` 模型导入 |
| 新增导入（L37） | `from ..sessions.service import record_workspace_snapshot_usage` |
| 修改 `submit`（L97–L129） | `store_snapshot_blob` 后调用 `record_workspace_snapshot_usage(db, session.workspace_id, blob.size)`；删除原 `db.get(Workspace)`、`with_for_update()` 行锁和 `ws.used_bytes = max(...)` 直接更新 |
| 保留 | `WorkspaceSnapshot(...)` 构造（成为 M08 拥有的提交快照引用）、`Submission`、`create_initial_grade_run`、`audit`、`db.commit()`，以及 `IntegrityError` 幂等重放路径（异常捕获/返回 duplicate 语义未改） |

### 2.3 测试文件（新增）

| 文件 | 覆盖 |
|---|---|
| `tests/test_p1_r02_submission_boundary.py` | M06 命令的锁/刷新顺序断言、max 高水位、不 commit/rollback、`used_bytes=None` 处理、Workspace 缺失 no-op；M08 引用 M06 命令且不再暴露 `Workspace` 或出现直接 `used_bytes`/`with_for_update` 写入 |
| `tests/postgres/test_r02_submission_workspace_usage_postgres.py` | 真实 PostgreSQL 16.2：命令不提交（外部连接不可见且 rollback 后保持原值）、缺失 Workspace no-op、既有 Session identity map 旧值场景下等待/更新后刷新并保持最大值；完整 HTTP 提交成功与 `WorkspaceSnapshot` 关联；幂等重放不重复写入/消耗；GradeRun 创建失败和 audit 失败注入后的整体回滚；同 Workspace 两个并发提交（CommitGate 控制）后 `used_bytes` 为最大 Blob 大小而非覆盖/回退，`attempt_no` 与快照/判分关联正确 |

### 2.4 M07 文件

`services/api/app/services/snapshot_service.py` 未修改。`capture_snapshot` / `store_snapshot_blob` 原有只读/写入语义保持；`store_snapshot_blob` 仍不 commit，继续由 M08 事务统一提交。

## 3. 新旧调用链

### 3.1 改造前

```text
M08 POST /api/v1/submissions → submit（事务协调者）
  ├─ 校验 … / 外部 capture_snapshot
  ├─ M07 store_snapshot_blob（不提交）
  ├─ db.get(Workspace) + db.query(Workspace).with_for_update()   ← M08 直接操作 M06
  ├─ M08 WorkspaceSnapshot(...)（实际唯一构造入口）
  ├─ M08 Submission
  ├─ M09 create_initial_grade_run（不提交）
  ├─ ws.used_bytes = max(...)                                    ← M08 直接写 M06
  ├─ M08 audit
  └─ M08 db.commit() / IntegrityError 重放路径
```

### 3.2 改造后

```text
M08 POST /api/v1/submissions → submit（唯一提交者）
  ├─ 校验 … / 外部 capture_snapshot
  ├─ M07 SnapshotBlob：store_snapshot_blob（不提交，不变）
  ├─ M06 Workspace：record_workspace_snapshot_usage(db, workspace_id, blob.size)
  │     └─ 行锁 + populate_existing → used_bytes = max(最新值, snapshot_size)；不提交
  ├─ M08 WorkspaceSnapshot(...)（Owner 纠正为 M08 的提交快照引用）
  ├─ M08 Submission
  ├─ M09 create_initial_grade_run（不提交，不变）
  ├─ M08 audit
  └─ M08 db.commit() / IntegrityError 重放路径（不变）
```

所有权关系：

- `Workspace` / `LabSession` / `SandboxInstance`：M06；用量更新通过 M06 命令。
- `SnapshotBlob`、快照捕获/文件内容：M07。
- `WorkspaceSnapshot`（提交快照引用）与 `Submission`：M08。
- `GradeRun`/初始 run 业务命令：M09；提交协调者仍是 M08。

## 4. 事务、锁与并发语义

- **唯一提交者**：M08 `submit` 继续唯一执行 `db.commit()`；M06 命令、M07 `store_snapshot_blob`、M09 `create_initial_grade_run` 均不提交。
- **锁顺序**：保持原顺序：M07 SnapshotBlob 写入 → Workspace 行锁 → M08 Snapshot/Submission → M09 GradeRun → audit/commit。新 M06 命令在同一位置获取同一 Workspace 行锁，未引入新锁或改变锁顺序。
- **最新值读取**：M06 命令使用 `with_for_update().populate_existing()`。真实 PG 测试在当前 Session 预先加载旧 `used_bytes`，另一个 Session 将用量提高到 200 后，再以同一旧 Session 调用命令并提交 100，最终值为 200，证明没有用 identity map 旧值覆盖并发累计。原实现 `db.get` 后锁查询未 `populate_existing()` 的风险已被新命令消除。
- **并发同 Workspace**：新增 PG 测试通过 CommitGate 让第一个请求在 commit 前停留并持有 Workspace 行锁，第二个请求（大小 100）被行锁阻塞；释放后最终 `used_bytes` 为最大 Blob 大小 200（不是 300、也不是回退为 100），两次提交 `attempt_no` 为 1、2，生成 2 个 `WorkspaceSnapshot`/`Submission`/`GradeRun` 且关联正确。
- **失败回滚**：新增真实 PG 失败注入测试（分别让 `create_initial_grade_run` 与 `audit` 抛错）均返回 500；`Workspace.used_bytes` 保持原值，`WorkspaceSnapshot`、`Submission`、`GradeRun`、`GradeEvent`、`SnapshotBlob` 及 `submission.create` 审计均无残留。M08 既有 `IntegrityError` 幂等重放路径未修改。
- **非 IntegrityError 异常语义**：与既有实现一致，非 `IntegrityError` 的 audit/GradeRun 异常不在 `submit` 内显式捕获，而由 `get_db` 依赖在 `Session.close()` 时回滚未提交事务；M06 命令不 commit、不吞异常，真实 HTTP 测试已验证回滚结果。
- **幂等重放**：相同 idempotency key 的第二次请求返回 duplicate，不调用 `capture_snapshot`，不重复创建 Snapshot/Submission/GradeRun、不重复更新用量；测试验证仅 1 套数据库记录与 1 次 capture。
- **外部快照物理文件**：M07 `capture_snapshot` 仍不参与数据库事务；若后续 DB 步骤失败，物理快照可能残留并沿用现有 GC 处理，本方案未改变该语义。

## 5. 行为兼容与所有权纠正

- HTTP 提交路由、请求 schema、响应字段、幂等 duplicate 返回语义未修改；提交成功仍返回 `submissionId`/`gradeRunId`/`status`。
- 数据库表结构、`WorkspaceSnapshot`/`Workspace` 字段、迁移均未修改；`WorkspaceSnapshot` 归属纠正是业务 Ownership/文档层面的纠正，不是表迁移。
- M07 `snapshot_service.py` 保持不变；M07 不再保留 `WorkspaceSnapshot` 的授权例外，但既有 `WorkspaceSnapshot` 读取（M08 幂等/详情、M09/M11 等）不受影响。
- 既有代码中 `used_bytes` 的原语义是 “max 高水位”，新命令保持不变；Workspace 缺失时保持原 no-op 行为。
- 未修改 R-01/R-03 冻结文件、入口或测试。

## 6. 测试结果

### 6.1 环境

- Windows；项目虚拟环境 Python `3.12.14`（`.venv\Scripts\python.exe`）。
- 隔离临时真实 PostgreSQL `16.2`（`127.0.0.1:55436`）。
- 专用测试库：`ospilot_r02_test`（UTF8；`pg_env` 夹具在库内重建测试 schema，每项测试前 truncate；不触碰开发库或其他数据库）。
- 环境变量：

```powershell
$env:TEST_DATABASE_URL='postgresql+psycopg2://postgres@127.0.0.1:55436/ospilot_r02_test'
$env:REQUIRE_POSTGRES_TESTS='1'
```

- 未执行 Alembic 迁移；`JWT_SECRET`/`AGENT_TOKEN` 为测试临时值。

### 6.2 实际命令与结果

| 序号 | 实际命令（项目根目录） | 结果 |
|---|---|---|
| 1 | `.venv\Scripts\python.exe -m pytest -q tests\test_p1_r02_submission_boundary.py` | `5 passed`（约 1.61s） |
| 2 | `.venv\Scripts\python.exe -m pytest -q tests\postgres\test_r02_submission_workspace_usage_postgres.py`（带上述环境变量） | `7 passed`（约 8.18s） |
| 3 | `.venv\Scripts\python.exe -m pytest -q -rs -m postgres`（带上述环境变量） | `64 passed, 142 deselected`（约 61.13s） |
| 4 | `.venv\Scripts\python.exe -m pytest -q -rs`（带上述环境变量，含 PostgreSQL） | `204 passed, 2 skipped`（约 55.56s） |

- 全量测试 2 个 skipped 均为既有 Windows 平台限制：`tests\test_bootstrap_credentials.py:37`（POSIX file modes）与 `tests\test_grader_isolation.py:58`（symlink creation on Windows），与 R-02 无关。
- 基线对照：R-01/R-03 冻结时全量 `192 passed, 2 skipped`、PostgreSQL `57 passed`；本次分别增至 `204 passed, 2 skipped`、`64 passed`，增量为 R-02 新增测试（5 单元 + 7 PG，其中 7 项 PG 计入 PostgreSQL 套件）。
- R-01/R-03 相关测试、M02/M03/M09 既有回归、`test_idempotency.py`、`test_snapshot_consistency.py`、`test_worker_current_guard.py`、`tests/postgres/test_m03_p0_fence_session.py` 均包含在全量测试中并通过。
- 未跳过任何 R-02 相关测试；未修改既有测试文件。

## 7. 范围核验与 R-01/R-03 影响

实现提交 `2806bec0bfa13e7866945bd77fecb6aca08b39c2` 仅包含：

- `services/api/app/modules/sessions/service.py`
- `services/api/app/modules/submissions/router.py`
- `tests/test_p1_r02_submission_boundary.py`（新增）
- `tests/postgres/test_r02_submission_workspace_usage_postgres.py`（新增）

`git diff --check` 通过。

未修改：

- R-01 实现/测试（`modules/auth/service.py`、`modules/courses/router.py`、`tests/test_p1_r01_*`）；
- R-03 实现/测试（`exports.py`、`modules/grading/service.py`、`tests/test_p1_r03_*`、`tests/postgres/test_r03_*`、`tests/test_gradebook_visibility.py`）；
- `models.py`、Alembic 迁移、配置、`submissions/schemas.py`、`services/snapshot_service.py`；
- 六份模块架构文档、第一轮审查报告、`P1_BOUNDARY_REMEDIATION_DESIGN.md`、R-01/R-03 验收/实施报告。

R-01/R-03 保持冻结状态；R-02 改动不破坏其实现和测试。

## 8. 剩余事项与风险说明

1. **模块文档同步延后**：按人工安排，六份模块架构文档尚未更新；后续统一更新时应记录：
   - `Workspace.used_bytes` 由 M06 `record_workspace_snapshot_usage` 维护；
   - `WorkspaceSnapshot` 业务 Owner 为 M08（提交快照引用），M07 只保留 `SnapshotBlob`/快照内容职责；
   - M08 `submit` 不再直接写 `Workspace`，而是调用 M06 命令。
2. **测试中的外部快照隔离**：新增 PostgreSQL 提交测试通过 monkeypatch 替换 `capture_snapshot` 的外部 Agent 依赖，以聚焦 R-02 事务/并发；M07 快照捕获本身的既有测试保持通过，未改动其实现。
3. **非 IntegrityError 的显式 rollback**：现有 `submit` 只显式捕获 `IntegrityError`；其他异常依赖 `get_db` 的 Session close 回滚，这是既有语义，本轮未改变；新增失败测试走真实 HTTP 生命周期验证了持久化回滚。
4. **物理快照文件与数据库回滚**：外部快照文件不参与 DB 事务，DB 回滚后可能留下无引用物理文件，继续依赖既有快照 GC；设计 3.7 已明确，本轮未改变。
5. **独立验收待进行**：本报告不代替独立验收；R-02 尚未冻结。

## 9. Git 提交记录

- 分支：`M2`
- 实施基线（R-01 实施报告提交）：`4233a5f67919d80205b6aad7db2e3f1f97c1586f`
- 实施提交：`2806bec0bfa13e7866945bd77fecb6aca08b39c2`
  - 提交信息：`refactor(submissions): route workspace snapshot usage through M06`
  - 提交内容：M06 用量命令、M08 提交事务调用改造、R-02 单元/架构测试、R-02 PostgreSQL 集成测试
- 报告提交：实现/测试完成后的独立文档提交（包含本文件，见后续 `git log`）。
- 本轮未开始 R-04/R-05；R-02 等待独立验收与人工冻结决定。
