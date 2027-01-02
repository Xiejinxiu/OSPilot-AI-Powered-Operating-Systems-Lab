# OSPilot R-04 P1-01 定向修复报告：消除 Draft 编辑的会话失效副作用

> 实施基线：分支 `M2`，HEAD `8b5af43fce7d027279a70e2850a1bc64e7c44e21`（R-04 实施报告提交）
>
> 修复提交：`570cc44ceb5eaab17b206b03d81c7798f6334963`
>
> 独立验收报告：`OSPilot-Audit/R04_ACCEPTANCE_REPORT.md`（FAIL，阻断项 P1-01/P2-01）
>
> 报告提交：本报告在修复与测试完成后单独提交（提交信息见 `git log`；不把报告提交号写进自身内容）。
>
> 状态说明：本文件仅记录 P1-01 定向修复。R-04 尚未通过独立验收，尚未冻结；等待第二次独立验收。

## 1. P1-01 根因

R-04 独立验收时发现：

- `services/api/app/modules/assignments/router.py::update_assignment_question` 的 draft 分支在完成 AQV 原位更新后，仍调用冻结 M06 命令 `invalidate_question_sessions(db, aq.id, now)`；
- 该调用会把匹配的活动 `LabSession` 标记为 `stopped` 并清理 terminal ticket，同时响应/审计中的 `invalidatedSessions` 会返回非零值；
- 这违反了“M05 draft 编辑不得触发会话失效或自动重判”的要求；
- 同时，R-04 原有 PostgreSQL 行为测试和结构测试把该行为写成了预期（`invalidatedSessions == 1`、session `stopped`/ticket 清空、结构测试要求调用 `invalidate_question_sessions`），导致测试通过也不能证明满足验收要求（验收报告 P2-01）。

根因是：R-04 重构 focused on published 分支的 AQV 级联，draft 分支沿用旧实现时没有按本次“draft 不触发会话失效”的要求移除原有的 `invalidate_question_sessions` 调用；历史测试基线沿用了旧行为。

## 2. 修改文件清单

| 文件 | 变更 |
|---|---|
| `services/api/app/modules/assignments/router.py` | **唯一生产文件修改**：仅 draft 分支删除 `invalidate_question_sessions` 调用及无用 `invalidated` 变量；审计/响应中 `invalidatedSessions` 改为实际值 `0` |
| `tests/postgres/test_r04_assignment_question_version_postgres.py` | 纠正 draft 测试基线：记录并断言 session/ticket 不变、响应与审计 `invalidatedSessions == 0`，保留其他断言 |
| `tests/test_p1_r04_assignment_question_version.py` | 纠正结构测试：draft 分支不再调用 `invalidate_question_sessions`；补充 AST 校验 published 路径仍调用统一 helper |
| `OSPilot-Audit/R04_P1_FIX_REPORT.md` | 本修复报告（新增） |

未修改：`assignments/service.py`、`questions/service.py`、M04 `questions/router.py`、模型、迁移、配置、API、前端、M06/M09 冻结实现、R-01/R-02/R-03/R-05 冻结内容、原有 R-04 实施报告/独立验收报告/六份模块文档。

## 3. Draft 分支修复前后行为

### 3.1 修复前

```text
update_assignment_question（draft）
  ├─ 原位修改 current AQV（question_version_id / max_score / rubric_version）
  ├─ status="draft"、published_at=None
  ├─ invalidate_question_sessions(db, aq.id, now)   ← 错误：终止活动会话/清 ticket
  ├─ audit(... invalidatedSessions=非零)
  ├─ db.commit()
  └─ response invalidatedSessions=非零
```

原测试/验收证据：

- `tests/postgres/test_r04_assignment_question_version_postgres.py`（原 L490、L518–L519）断言 `invalidatedSessions == 1`、session `stopped`、ticket 被清；
- `tests/test_p1_r04_assignment_question_version.py`（原 L144）断言 draft 分支调用 `invalidate_question_sessions`；
- 独立验收报告 P1-01/P2-01 记录了该阻断问题。

### 3.2 修复后

```text
update_assignment_question（draft）
  ├─ 原位修改 current AQV（question_version_id / max_score / rubric_version）
  ├─ status="draft"、published_at=None
  ├─ 不调用 invalidate_question_sessions；不改 LabSession 状态、不清 ticket
  ├─ audit(... invalidatedSessions=0)
  ├─ db.commit()
  └─ response invalidatedSessions=0
```

修复后保持：

- 原 AQV 对象相同（不新增 AQV、不切 current）；
- `AssignmentQuestionVersion.status == "draft"`、`published_at is None`；
- `Assignment.status == "draft"`；
- 不创建 `RegradeBatch`，不创建 `auto_regrade` GradeRun，不触发自动重判；
- 不改变 LabSession 状态、`updated_at` 与 ticket 三个字段；
- `invalidatedSessions` 是实际失效数量 `0`，不是固定写死的业务常量（draft 分支确实没有执行任何失效动作）；
- 原有 AQ 行锁、审计事件/字段结构、响应结构、`db.commit()` 位置不变。

## 4. Published 分支未改变的证据

修复提交的完整生产 diff 仅包含 `assignments/router.py` draft 分支的 3 处变更：

1. 删除 draft 分支的 `invalidated = invalidate_question_sessions(db, aq.id, now)`；
2. draft 审计 after 的 `invalidatedSessions` 从变量改为 `0`；
3. draft 响应的 `invalidatedSessions` 从变量改为 `0`。

以下均未改动：

- published 分支仍调用 `create_assignment_question_version`（`assignments/router.py`）；
- `question_change` / `max_score_change` trigger 选择逻辑；
- M05 service 的 AQV 创建、current 切换、M06 invalidate、M09 enqueue；
- published 响应字段与 audit；
- published 路径的 AQ 行锁、审计与 `db.commit()`；
- M04 publish 路由、M04 service、M05 service。

Published 相关 R-04 行为测试（M04 publish、M05 question_change、M05 max_score_change、M04/M05 审计失败回滚）全部通过。

## 5. 测试基线修改说明

### 5.1 PostgreSQL 行为测试

修改 `tests/postgres/test_r04_assignment_question_version_postgres.py` 的
`test_update_draft_assignment_question_keeps_in_place_aqv_without_regrade_real_postgres`：

- 新增执行前数据库快照：记录活动 `LabSession` 的 `status`、`updated_at`、`terminal_ticket_hash`、`terminal_ticket_expires_at`、`terminal_ticket_consumed_at`；前置断言 `status == "ready"` 且 ticket hash 非空，并记录 `Assignment.status == "draft"`；
- 响应断言由 `invalidatedSessions == 1` 改为 `== 0`；
- 执行后数据库断言由 `session.status == "stopped"`、ticket 为 None 改为全部与修改前快照相等；
- 审计 after 断言由 `invalidatedSessions == 1` 改为 `== 0`；
- 保留原有断言：AQV 同 id、version=1、status=draft、published_at=None、question_version_id 更新、max_score=100、AQV 行数=1、RegradeBatch 数量=0、auto_regrade GradeRun 数量=0、assignment status=draft。

### 5.2 结构性测试

修改 `tests/test_p1_r04_assignment_question_version.py` 的
`test_m05_draft_branch_never_calls_published_cascade_helper`：

- draft 分支调用集合中：`create_assignment_question_version`、`AssignmentQuestionVersion`、`enqueue_auto_regrade` 均不存在；
- 断言由原来的 `invalidate_question_sessions` 必须被调用，纠正为 **不得被调用**；
- 新增 AST 校验：定位函数内 `create_assignment_question_version` 的调用节点，断言其出现位置在 draft `If` 节点结束行之后，确保 published 路径仍调用统一 helper；
- 保留 M05 service 无 commit/rollback、M06/M09 冻结接口函数对象校验等其余结构断言。

本次没有删除、跳过或削弱其他业务断言；两测试文件均为任务明确授权的基线纠正。

## 6. Draft session/ticket 不变的数据库验证

修复后的 PostgreSQL 行为测试执行真实 HTTP + 真实 PostgreSQL：

- 通过 `_prepare_base` 构造 `Assignment.status="draft"`、带 active `LabSession(status="ready")` 及有效 terminal ticket 的夹具；
- 在调用 Draft 更新前记录该 session 的 status、updated_at 和 ticket 三个字段（并断言 ticket hash 非空）；
- 执行 Draft 更新后，从数据库重新读取同一 session，断言：
  - `session.status == before_status`（不再为 stopped）；
  - `session.updated_at == before_updated_at`；
  - `terminal_ticket_hash`、`terminal_ticket_expires_at`、`terminal_ticket_consumed_at` 均与修改前相同；
- 同时验证响应与 audit 的 `invalidatedSessions == 0`；
- 并验证无新 AQV、无 RegradeBatch、无 auto_regrade GradeRun，原 AQV 原位更新，assignment/AQV 保持 draft。

该测试通过，证明修复不仅是改了响应值，而是实际没有执行会话失效数据库写入。

## 7. 事务边界与 AQ 行锁验证

- 生产 diff 仅修改 draft 分支的 `invalidate_question_sessions` 调用及两个 `invalidatedSessions` 值；未移动/新增 `db.commit()`：
  - draft 分支 `db.commit()` 仍在 `assignments/router.py` L519；
  - published 分支 `db.commit()` 仍在 L564；
- M05 `assignments/service.py` 仍无 commit/rollback，结构测试通过；
- AQ 行锁仍在 `update_assignment_question` 前置查询中（`AssignmentQuestion.id == aq_id` + `with_for_update()`，L468–L469），未移动、未扩大、未缩小；
- M06/M09 既有调用与事务边界未变；published 分支行为测试通过；
- 修复未新增锁，未改变锁顺序。

## 8. 冻结边界 Git diff 检查

相对 R-05 正式冻结提交 `153962af5171c1a84b1582d3863eade97b52361d`，以下范围均无 diff：

- R-01：`modules/auth/service.py`、`modules/courses/router.py`；
- R-02：`modules/sessions/service.py`、`modules/submissions/router.py`；
- R-03：`exports.py`、`modules/grading/service.py`；
- R-05：`modules/sessions/fence_service.py`、`services/node_scheduler.py`、`services/regrade_service.py`、`R05_FREEZE_RECORD.md`、`R05_IMPLEMENTATION_REPORT.md`；
- R-01/R-02/R-03/R-05 对应冻结测试；
- 模型、迁移、配置、API schema、前端、M04/R-04 统一 service、M06/M09 实现。

相对 R-04 实施报告提交 `8b5af43f...`，生产代码变更仅 `services/api/app/modules/assignments/router.py`。未修改原有 R-04 实施报告、独立验收报告或六份模块文档。

## 9. 全部测试命令及结果

### 9.1 环境

- Windows；项目虚拟环境 Python `3.12.14`（`.venv\Scripts\python.exe`）；
- 临时真实 PostgreSQL `16.2`（`127.0.0.1:55436`）；
- 隔离测试库：`ospilot_r04_p1_test`（UTF8；`pg_env` 每项测试前重建/truncate 测试 schema；不触碰开发库）；
- 环境变量：

```powershell
$env:TEST_DATABASE_URL='postgresql+psycopg2://postgres@127.0.0.1:55436/ospilot_r04_p1_test'
$env:REQUIRE_POSTGRES_TESTS='1'
```

- 未执行 Alembic 迁移；测试结束后临时 PostgreSQL 已停止。

### 9.2 实际结果

| 序号 | 实际命令（项目根目录执行） | 实际结果 |
|---|---|---|
| 1 | `.venv\Scripts\python.exe -m pytest -q -rs tests\postgres\test_r04_assignment_question_version_postgres.py::test_update_draft_assignment_question_keeps_in_place_aqv_without_regrade_real_postgres`（携带上述环境变量） | `1 passed`（约 5.09s） |
| 2 | `.venv\Scripts\python.exe -m pytest -q -rs tests\postgres\test_r04_assignment_question_version_postgres.py`（携带上述环境变量） | `6 passed`（约 11.16s） |
| 3 | `.venv\Scripts\python.exe -m pytest -q -rs tests\test_p1_r04_assignment_question_version.py` | `6 passed`（约 4.08s） |
| 4 | `.venv\Scripts\python.exe -m pytest -q -rs tests\test_new_features.py tests\test_grade_appeals.py tests\test_worker_current_guard.py` | `15 passed`（约 3.44s） |
| 5 | 定向冻结回归：R-01/R-02/R-03/R-05 单元与 PostgreSQL 测试合集（携带环境变量） | `58 passed`（约 48.97s） |
| 6 | `.venv\Scripts\python.exe -m pytest -q -rs -m postgres`（携带环境变量） | `72 passed, 154 deselected`（约 118.11s） |
| 7 | `.venv\Scripts\python.exe -m pytest -q -rs`（携带环境变量） | `224 passed, 2 skipped`（约 151.28s） |

- 2 个 skipped 均为既有 Windows 平台限制：`tests\test_bootstrap_credentials.py:37`（POSIX file modes）、`tests\test_grader_isolation.py:58`（symlink creation on Windows）；与本次修复无关。
- R-04 六项行为测试、六项结构性测试全部通过；M04/M05 published 行为测试未削弱或修改预期。
- 修复后测试总计无失败；未删除、跳过或降低其它断言。

## 10. Git 提交 SHA

- 分支：`M2`
- 修复前 HEAD（父提交）：`8b5af43fce7d027279a70e2850a1bc64e7c44e21`
- 修复提交：`570cc44ceb5eaab17b206b03d81c7798f6334963`
  - 提交信息：`fix(assignments): skip session invalidation on draft AQV edits`
  - 变更：3 files changed, 37 insertions(+), 8 deletions(-)
  - 文件：`services/api/app/modules/assignments/router.py`、`tests/postgres/test_r04_assignment_question_version_postgres.py`、`tests/test_p1_r04_assignment_question_version.py`
- 修复报告提交：实现/测试完成后的独立文档提交（包含本文件，见后续 `git log`）。

## 11. 当前分支和工作区状态

- 当前分支：`M2`。
- 修复报告提交前 HEAD：`570cc44ceb5eaab17b206b03d81c7798f6334963`。
- 修复提交前工作区无已跟踪改动；本次只修改上述 3 个已授权文件。
- 报告提交后最终工作区应无已跟踪改动；既有未跟踪架构/设计文档及 R01/R02/R03/R04/R05 验收报告保持不变（`R04_ACCEPTANCE_REPORT.md` 为验收报告，未修改、未提交）。
- 未创建 R-04 冻结记录，未改写 Git 历史，未开始其他 P1。

## 12. 是否还有未解决问题

- **P1-01：已修复**。Draft 分支不再调用 `invalidate_question_sessions`，响应/审计 `invalidatedSessions` 为 0，数据库 session/ticket 保持不变。
- **P2-01：测试基线已按任务授权纠正**。PostgreSQL Draft 测试和结构性测试不再固化旧行为；其他测试断言未削弱。
- **P3-01：六份模块文档尚未同步 R-04 新归属**，按既定文档维护安排延后，不属于本次 P1 修复范围。
- R-04 仍需第二次独立验收；本次不宣布 R-04 验收通过，不宣布冻结。

**最终交付状态：R-04 P1-01 已修复，测试基线已纠正，修复已提交，等待第二次独立验收；R-04 尚未验收通过，尚未冻结。**
