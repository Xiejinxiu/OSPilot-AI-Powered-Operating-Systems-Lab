# OSPilot R-04 实施报告：统一 M04/M05 的 AQV 级联实现

> 实施基线：分支 `M2`，HEAD `f5243ff00e76cff12e53356aa300219d66df0677`（R-04 PostgreSQL 测试基线提交）
>
> 范围：仅 R-04（M05 统一拥有 Published AQV 级联；M04/M05 改调用统一实现）；未实施其他 P1，未修改 R-01/R-02/R-03/R-05 冻结内容。
>
> 实施提交：`55e718a8d4b3a96ae759740ef96b93251c502e94`（`refactor(assignments): unify AQV cascade in M05 service`，5 files changed, 282 insertions(+), 107 deletions(-)）
>
> 报告提交：本报告在实现与测试完成后单独提交（提交信息见 `git log`；不把报告提交号写进自身内容）。
>
> 状态说明：本文件仅为实施记录。R-04 的独立验收与正式冻结由后续人工/独立任务决定；本报告不给出验收通过或冻结结论。

## 1. 实施概述

按 `OSPilot-Audit/P1_BOUNDARY_REMEDIATION_DESIGN.md` 第 5 节及已批准的 R-04 方案完成限定范围重构：

- 新建 M05 `services/api/app/modules/assignments/service.py`，提供 `create_assignment_question_version`（唯一 Published AQV 级联 helper）与迁移后的 `apply_question_version_to_published_assignments`。
- M04 `services/api/app/modules/questions/service.py` 删除原 `apply_question_version_to_published_assignments` 实现及因此不再使用的导入，仅保留题目域 helper。
- M04 `questions/router.py` 改为从 M05 `assignments.service` 导入 apply 命令；保留发布校验、QV 状态更新、审计、响应与唯一 commit。
- M05 `assignments/router.py` 的 `update_assignment_question` published 分支改为调用统一 helper；draft 原位分支保持原样；保留 audit 与唯一 commit。
- 新增结构性测试 `tests/test_p1_r04_assignment_question_version.py`，验证唯一实现位置、调用关系、draft 不调用 published helper、提交/回滚边界和 M06/M09 冻结接口引用。
- 原有 R-04 PostgreSQL 行为测试基线 `tests/postgres/test_r04_assignment_question_version_postgres.py` 未修改并全部通过。

未修改 API 路径/schema、模型、迁移、配置、前端、M06/M09 实现、R-01/R-02/R-03/R-05 冻结内容或六份模块文档。

## 2. A. 实施内容

### 2.1 新增 `services/api/app/modules/assignments/service.py`（M05）

| 函数 | 说明 |
|---|---|
| `create_assignment_question_version(db, *, user, aq, current, new_qv, max_score, now, trigger) -> tuple[AssignmentQuestionVersion, int, RegradeBatch]`（L23–L65） | 计算该 AQ 的 next AQV 版本号；创建并 `add/flush` 新 AQV（`question_version_id=new_qv.id`、`max_score` 由调用方传入、`rubric_version=new_qv.rubric_version`、`status="published"`、`created_by=user.id`、`published_at=now`）；切换 `aq.current_version_id`；调用 M06 `invalidate_question_sessions(db, aq.id, now)`；调用 M09 `enqueue_auto_regrade(db, user, aq, current, new_aqv, new_qv, trigger, now)`；返回 `(new_aqv, invalidated, batch)`。不 commit/rollback |
| `apply_question_version_to_published_assignments(db, user, question, new_qv, now) -> list[dict]`（L67–L126） | 迁移原 M04 级联查询：查找已发布 assignment、active AQ、当前 AQV 引用同一题目且版本较旧的受影响记录；对每条调用 `create_assignment_question_version(..., max_score=current.max_score, trigger="question_change")`；保留原 `applied` 字典字段 `assignmentId/assignmentQuestionId/assignmentQuestionVersionId/fromQuestionVersionId/questionVersionId/invalidatedSessions/regradeBatchId/regradeStatus/totalSubmissions` |

模块依赖：仅调用既有 M06 `invalidate_question_sessions` 与 M09 `enqueue_auto_regrade`；不定义/覆盖冻结模块函数，不 commit/rollback，不开启独立事务。

### 2.2 `services/api/app/modules/questions/service.py`（M04）

- 删除 `apply_question_version_to_published_assignments` 及其级联实现。
- 删除不再使用的 `datetime`、`func`、`Assignment`、`AssignmentQuestion`、`AssignmentQuestionVersion`、`User`、`enqueue_auto_regrade`、`invalidate_question_sessions` 导入。
- 保留 `refresh_question_status`、`_require_question_version`、`_remove_temp_file`，M04 题目域职责不变。

### 2.3 `services/api/app/modules/questions/router.py`（M04）

- 级联导入改为：`from ..assignments.service import apply_question_version_to_published_assignments`。
- `publish_question_version` 仍执行原有题目发布校验、QV 状态/发布时间设置、`refresh_question_status`、调用 apply、发布审计与最终 `db.commit()`；未将 commit 迁入 M05 service。

### 2.4 `services/api/app/modules/assignments/router.py`（M05）

- 新增导入 `from .service import create_assignment_question_version`。
- `update_assignment_question` 保留原有参数校验、AQ 行锁（`with_for_update()`）、draft 原位分支、响应结构与 commit。
- published 分支（原 L531–L552 重复代码）删除 max AQV 版本计算、AQV 构造、add/flush、current 切换、M06/M09 直接调用；改为先计算 `trigger`，再调用 `create_assignment_question_version(...)`，随后保留原 audit 与 `db.commit()`。
- draft 分支不调用 `create_assignment_question_version`，继续原位修改 current AQV、M06 invalidate、无重判。

### 2.5 测试文件

| 文件 | 变更 |
|---|---|
| `tests/test_p1_r04_assignment_question_version.py`（新增） | 6 项结构性测试（详见第 6 节） |
| `tests/postgres/test_r04_assignment_question_version_postgres.py`（基线已有，未修改） | 6 项 R-04 行为基线测试全部通过；文件相对实施基线 `f5243ff` 无 diff |

## 3. M04/M05 两条调用路径与 draft 路径

### 3.1 M04 发布路径

```text
POST /api/v1/questions/{question_id}/versions/{version}/publish
  → M04 questions/router.py::publish_question_version
      ├─ validate_version / golden gate / 发布状态 / refresh_question_status
      ├─ M05 assignments.service.apply_question_version_to_published_assignments
      │     ├─ 查询受影响 published assignments / active AQs
      │     └─ 对每个 AQ：M05 create_assignment_question_version
      │           ├─ 创建新 AQV + flush
      │           ├─ aq.current_version_id = new_aqv.id
      │           ├─ M06 invalidate_question_sessions（不提交）
      │           └─ M09 enqueue_auto_regrade（不提交）
      ├─ 发布 audit
      └─ M04 db.commit()
```

### 3.2 M05 已发布作业题更新路径

```text
PUT /api/v1/teacher/assignments/{assignment_id}/questions/{aq_id}
  → M05 assignments/router.py::update_assignment_question
      ├─ AQ with_for_update 行锁 / current 校验 / 响应前提校验
      ├─ published：
      │    ├─ trigger = question_change | max_score_change
      │    └─ M05 create_assignment_question_version
      │          ├─ 新 AQV + flush / current 切换
      │          ├─ M06 invalidate_question_sessions
      │          └─ M09 enqueue_auto_regrade
      ├─ audit
      └─ M05 db.commit()
```

### 3.3 M05 draft 路径

```text
update_assignment_question（assignment.status == "draft"）
  ├─ 原位修改 current AQV（question_version_id / max_score / rubric_version）
  ├─ current.status="draft"、published_at=None
  ├─ M06 invalidate_question_sessions
  ├─ audit
  └─ M05 db.commit()
```

draft 分支不调用 `create_assignment_question_version`，不创建新 AQV、不切换 current、不创建 RegradeBatch 或 `auto_regrade` GradeRun；M06 invalidate 是原 draft 分支的既有行为，保持不变。

## 4. B. 业务兼容性

### 4.1 M04 发布路径

- `apply_question_version_to_published_assignments` 返回的每个 item 继续包含：`assignmentId`、`assignmentQuestionId`、`assignmentQuestionVersionId`、`fromQuestionVersionId`、`questionVersionId`、`invalidatedSessions`、`regradeBatchId`、`regradeStatus`、`totalSubmissions`。
- 保留 `trigger="question_change"`。
- 新 AQV 继承 `current.max_score`；测试用第二 AQ（max_score=80）验证继承。
- 发布路由响应字段与 audit `question.publish` 的 appliedAssignments 映射保持原结构。
- 旧 AQV 与历史 GradeRun 保留；新版本号仍为 max+1；旧会话失效、自动重判 batch/run 行为不变。

### 4.2 M05 published 更新路径

- 响应字段保持：`assignmentQuestionId`、`assignmentQuestionVersionId`、`version`、`questionVersionId`、`maxScore`、`regradeBatchId`、`regradeStatus`、`totalSubmissions`、`invalidatedSessions`；未额外加入 M04 专有的 `assignmentId`/`fromQuestionVersionId`。
- trigger 保持：切换 QuestionVersion 时 `question_change`；仅修改满分时 `max_score_change`。
- 新 AQV 版本、max_score、rubric_version、current 指针、会话失效、重判 batch/run、audit 字段保持原行为。
- 历史 AQV/GradeRun 保留。

### 4.3 M05 draft 路径

- current AQV 原地更新：`question_version_id`、`max_score`、`rubric_version`、`status="draft"`、`published_at=None`。
- 不新增 AQV、不切换 current、不创建 RegradeBatch 或 auto_regrade GradeRun；保留 draft 状态。
- 原 draft 的 M06 invalidate 调用保留。

## 5. C. 事务与锁审计

- **M05 service**：`assignments/service.py` 无任何 `.commit(` 或 `.rollback(`；只 `add/flush` 和调用既有 M06/M09 命令。没有独立事务、没有异常吞掉。
- **M04 提交权**：`questions/router.py::publish_question_version` 仍在 L646 执行 `db.commit()`；审计在提交前；M05 apply 不提交。
- **M05 提交权**：`assignments/router.py::update_assignment_question` 仍在 L565 执行 `db.commit()`；M05 helper 不提交。
- **AQ 行锁**：M05 更新路径在调用 helper 前保留 `AssignmentQuestion ... with_for_update()`（router L465–L470）；未移动、未扩大、未缩小。
- **锁顺序**：M04 apply 不新增锁；M05 原有 AQ 行锁仍在 helper 前；M06 invalidate/M09 enqueue 既有锁语义不变。未新增锁顺序。
- **异常传播**：M05 helper/M04 service 不捕获数据库异常；任何异常由 M04/M05 router 所在请求 Session 生命周期回滚；未捕获或提前 commit。结构测试验证 service 无 commit/rollback，PG 行为测试验证审计失败整体回滚。
- **M06/M09 调用**：`assignments/service.py` 导入并调用既有 `invalidate_question_sessions` 与 `enqueue_auto_regrade`；结构测试断言其函数对象来自冻结模块，不在 M05 重新定义。

## 6. D. 冻结边界

相对 R-05 冻结提交 `153962af5171c1a84b1582d3863eade97b52361d`，R-04 实施后以下均无差异：

- R-01：`modules/auth/service.py`、`modules/courses/router.py` 及 R-01 测试；
- R-02：`modules/sessions/service.py`（含 `record_workspace_snapshot_usage`）、`modules/submissions/router.py` 及 R-02 测试；
- R-03：`exports.py`、`modules/grading/service.py` 及 R-03 测试；
- R-05：`modules/sessions/fence_service.py`、`services/node_scheduler.py`、`services/regrade_service.py`、R-05 测试；
- 模型、迁移、配置、API schema、前端、Agent/Grader。

R-04 仅调用已冻结 M06 `invalidate_question_sessions` 与 M09 `enqueue_auto_regrade`，未修改其实现或事务/锁语义；未发现任何越界改动。原有 R-04 PG 行为测试文件未被修改。

## 7. E. 测试结果

### 7.1 环境

- Windows；项目虚拟环境 Python `3.12.14`（`.venv\Scripts\python.exe`）。
- 隔离临时真实 PostgreSQL `16.2`（`127.0.0.1:55436`）。
- 测试库：`ospilot_r04_impl_test`（UTF8；`pg_env` 每项测试重建/truncate 测试 schema；不触碰开发库）。
- 环境变量：

```powershell
$env:TEST_DATABASE_URL='postgresql+psycopg2://postgres@127.0.0.1:55436/ospilot_r04_impl_test'
$env:REQUIRE_POSTGRES_TESTS='1'
```

- 未执行 Alembic 迁移；临时 PostgreSQL 已停止。

### 7.2 实际命令与结果

| 序号 | 实际命令（项目根目录） | 结果 |
|---|---|---|
| 1 | `.venv\Scripts\python.exe -m pytest -q -rs tests\test_p1_r04_assignment_question_version.py` | `6 passed`（最终运行约 3.35s） |
| 2 | `.venv\Scripts\python.exe -m pytest -q -rs tests\postgres\test_r04_assignment_question_version_postgres.py`（携带环境变量） | `6 passed`（约 11.63s） |
| 3 | `.venv\Scripts\python.exe -m pytest -q -rs tests\test_new_features.py tests\test_grade_appeals.py tests\test_worker_current_guard.py` | `15 passed`（约 3.61s） |
| 4 | `.venv\Scripts\python.exe -m pytest -q -rs`（携带环境变量，含 PostgreSQL） | `224 passed, 2 skipped`（约 143.34s） |
| 5 | `.venv\Scripts\python.exe -m pytest -q -rs -m postgres`（携带环境变量） | `72 passed, 148 deselected`（约 116.56s） |
| 6 | 定向冻结回归：R-01/R-02/R-03/R-05 的单元与 PostgreSQL 测试文件合集（携带环境变量） | `58 passed`（约 51.96s） |

- 全套 PostgreSQL 套件 72 项包含 R-04 行为测试 6 项；全量 224 项包含 R-04 行为 6 项 + 结构测试 6 项。
- 全量测试 2 个 skipped 为既有 Windows 平台限制：`tests\test_bootstrap_credentials.py:37`（POSIX file modes）、`tests\test_grader_isolation.py:58`（symlink creation on Windows）。
- 原有 R-04 六项核心行为测试全部通过且测试文件未修改：
  1. M04 发布 QV 对多个 published assignments 级联；
  2. M04 发布审计失败完整回滚；
  3. M05 published 更新并切换 QV；
  4. M05 published 仅调整满分；
  5. M05 draft 原 AQV 原位更新；
  6. M05 审计失败完整回滚。
- 结构性测试（`tests/test_p1_r04_assignment_question_version.py`）6 项覆盖：
  - 两个级联函数只在 `modules/assignments/service.py` 定义；
  - `questions/service.py` 不再定义旧级联且不再构造 AQV/调用 M06/M09；
  - M04 publish 路由委派 M05 apply、保留 `db.commit()` 且不直接构造 AQV；
  - M05 published 分支调用 helper、无重复 AQV 构造/重判调用、保留 `db.commit()`；
  - M05 service 无 commit/rollback，M06/M09 函数对象来自既有冻结模块且未被本地重定义；
  - M05 draft 分支不调用 published helper（AST 检查），保留原有 invalidate 调用。
- 未删除、跳过、弱化或修改既有 R-04 行为测试断言；`tests/postgres/test_r04_assignment_question_version_postgres.py` 相对基线无 diff。

## 8. F. Git 记录

- 当前分支：`M2`
- R-04 测试基线提交：`f5243ff00e76cff12e53356aa300219d66df0677`
- 实施提交：`55e718a8d4b3a96ae759740ef96b93251c502e94`
  - 提交信息：`refactor(assignments): unify AQV cascade in M05 service`
  - 父提交：`f5243ff00e76cff12e53356aa300219d66df0677`
  - 提交内容：`assignments/service.py`（新增）、`assignments/router.py`、`questions/router.py`、`questions/service.py`、`tests/test_p1_r04_assignment_question_version.py`（新增结构性测试）
- 报告提交：实现/测试完成后的独立文档提交（包含本文件，见后续 `git log`）。
- 提交统计：5 files changed, 282 insertions(+), 107 deletions(-)。
- 工作区：无已跟踪文件改动；仅既有未跟踪架构/设计文档与验收报告。未修改或清理其他 Agent 的改动；未改写 Git 历史。
- R-04 实施完成并已提交，尚未独立验收、尚未冻结；等待后续独立验收任务。

## 9. 剩余事项

1. 六份模块架构文档的 R-04 归属/调用关系同步仍按既定安排延后（不修改冻结内容）。
2. R-04 需进入独立验收；本报告不代替验收结论，不创建冻结记录。
3. R-04 仅完成限定范围重构；未处理其他 P1、未改动 R-01/R-02/R-03/R-05 冻结实现。
