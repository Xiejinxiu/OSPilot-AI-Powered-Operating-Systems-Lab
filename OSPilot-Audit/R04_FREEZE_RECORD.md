# OSPilot R-04 正式冻结记录：M04/M05 AQV 级联实现统一

> 正式冻结审批结论：**批准冻结**
>
> 项目分支：`M2`
>
> 冻结日期：2027-01-02
>
> 冻结审批时 HEAD：`330eba209cf613e2ec4a01d23bb7cb029be45dc1`
>
> 测试基线提交：`f5243ff00e76cff12e53356aa300219d66df0677`
>
> R-04 实施提交：`55e718a8d4b3a96ae759740ef96b93251c502e94`
>
> R-04 实施报告提交：`8b5af43fce7d027279a70e2850a1bc64e7c44e21`
>
> P1-01 修复提交：`570cc44ceb5eaab17b206b03d81c7798f6334963`
>
> P1-01 修复报告提交：`330eba209cf613e2ec4a01d23bb7cb029be45dc1`
>
> 第二次独立验收报告：`OSPilot-Audit/R04_SECOND_ACCEPTANCE_REPORT.md`（**PASS**）
>
> 历史第一次验收报告：`OSPilot-Audit/R04_ACCEPTANCE_REPORT.md`（FAIL，保留原样）
>
> 冻结记录提交：本文件作为独立归档提交，提交 SHA 见 `git log`（不在本文件内伪写自身提交号）

## 1. 冻结审批结论

依据 R-04 第二次独立验收报告 `R04_SECOND_ACCEPTANCE_REPORT.md` 的 **PASS** 结论，现正式批准：

**R-04（M04/M05 AQV 级联实现统一）完成并正式冻结。**

- 第一次验收的阻断问题 **P1-01** 已修复，测试基线冲突 **P2-01** 已一并纠正；第二次独立验收确认无未解决的 P0/P1/P2 问题。
- R-04 的最终实现、测试基线、P1 修复及验收状态均已形成可追溯的 Git/报告记录。
- R-01、R-02、R-03、R-05 的既有正式冻结内容保持不变；R-04 的冻结不扩大或改变其边界。
- 本次归档仅新增冻结记录，不修改生产代码、测试、配置、模型、迁移、API、前端或既有报告。

## 2. 冻结依据与提交基线

| 项目 | 值 |
|---|---|
| 项目分支 | `M2` |
| R-04 PostgreSQL 测试基线 | `f5243ff00e76cff12e53356aa300219d66df0677` |
| R-04 原实施提交 | `55e718a8d4b3a96ae759740ef96b93251c502e94` |
| R-04 原实施报告提交 | `8b5af43fce7d027279a70e2850a1bc64e7c44e21` |
| P1-01 修复提交 | `570cc44ceb5eaab17b206b03d81c7798f6334963` |
| P1-01 修复报告提交 | `330eba209cf613e2ec4a01d23bb7cb029be45dc1` |
| 冻结审批时 HEAD | `330eba209cf613e2ec4a01d23bb7cb029be45dc1` |
| 第二次独立验收报告 | `OSPilot-Audit/R04_SECOND_ACCEPTANCE_REPORT.md` |
| 独立验收结论 | **PASS**（具备提交正式冻结审批的条件） |
| 历史第一次独立验收报告 | `OSPilot-Audit/R04_ACCEPTANCE_REPORT.md`（FAIL；作为历史记录保留） |
| 冻结日期 | 2027-01-02 |

提交关系核对：

- `f5243ff...` 的父提交为 `153962af...`（R-05 正式冻结记录）；
- `55e718a...` 的父提交为 `f5243ff...`；
- `8b5af43...` 的父提交为 `55e718a...`；
- `570cc44...` 的父提交为 `8b5af43...`；
- `330eba2...` 的父提交为 `570cc44...`。

## 3. 冻结范围

### 3.1 R-04 生产实现

以下实现及行为自本记录提交后正式冻结：

1. `services/api/app/modules/assignments/service.py`
   - `create_assignment_question_version`：M05 唯一 Published AQV 级联 helper；
   - `apply_question_version_to_published_assignments`：M05 迁移后的 apply 命令。
2. `services/api/app/modules/assignments/router.py`
   - `update_assignment_question` published 分支调用 M05 统一 helper；
   - draft 分支原地更新原 AQV，不调用 `invalidate_question_sessions`，不调用 `enqueue_auto_regrade`，不创建 RegradeBatch/`auto_regrade` GradeRun；
   - draft 响应和审计的 `invalidatedSessions` 为实际值 `0`；
   - 保留 AQ 行锁、审计、响应结构与 M05 router 的 `db.commit()`。
3. `services/api/app/modules/questions/router.py`
   - M04 `publish_question_version` 从 M05 `assignments.service` 调用 apply；
   - 保留 M04 发布编排、发布审计、响应与 `db.commit()`。
4. `services/api/app/modules/questions/service.py`
   - 不再保存原 AQV 级联实现；仅保留题目域 helper。

### 3.2 冻结行为约束

- **M04 发布路径**：`trigger="question_change"`；新 AQV 保留当前 `max_score`；`appliedAssignments` 保留 `assignmentId`、`fromQuestionVersionId`；发布审计/响应/历史 AQV、GradeRun 保留。
- **M05 published 更新路径**：QV 变化使用 `question_change`，仅满分变化使用 `max_score_change`；保留响应字段、AQV 版本与 current 指针规则、会话失效、自动重判、审计与事务责任。
- **M05 draft 更新路径**：原 AQV 原位修改，不创建新 AQV、不切 current、不创建 RegradeBatch 或 `auto_regrade` GradeRun、不触发会话失效、不清 ticket、保留 draft 状态；`invalidatedSessions` 为 0。
- **事务与锁**：M05 service/helper 不 commit/rollback、不开启独立事务；M04/M05 router 分别保留提交责任；不新增或改变锁顺序；AQ 行锁保留。
- **唯一归属**：Published AQV 级联实现仅存在于 M05 `assignments/service.py`；M04 `questions/service.py` 和 M05 router published 分支不保留第二套实现。

### 3.3 R-04 测试范围

- `tests/postgres/test_r04_assignment_question_version_postgres.py`（包括已纠正的 draft 行为测试）
- `tests/test_p1_r04_assignment_question_version.py`（结构性测试，包括 draft 不调用 invalidate、published 路径调用统一 helper 的检查）
- R-04 相关回归测试与冻结边界回归测试作为验收依据；不修改其它模块测试预期。

### 3.4 归档文档

- `OSPilot-Audit/R04_IMPLEMENTATION_REPORT.md`：原实施报告（历史文档，保留原样）
- `OSPilot-Audit/R04_P1_FIX_REPORT.md`：P1-01 定向修复报告
- `OSPilot-Audit/R04_ACCEPTANCE_REPORT.md`：第一次独立验收 FAIL 报告（历史记录，保留原样）
- `OSPilot-Audit/R04_SECOND_ACCEPTANCE_REPORT.md`：第二次独立验收 PASS 报告
- `OSPilot-Audit/R04_FREEZE_RECORD.md`：本冻结记录

### 3.5 不在冻结范围

- R-01/R-02/R-03/R-05 冻结实现和测试保持各自原始冻结状态，不因 R-04 冻结而改变；
- 模型、迁移、配置、API schema、前端；
- 六份模块架构文档同步（按后续统一文档维护任务处理）；
- 其他 P1/后续任务。

## 4. 独立验收与测试结果

第二次独立验收报告：`OSPilot-Audit/R04_SECOND_ACCEPTANCE_REPORT.md`，结论 **PASS**。

独立验收实际运行环境：分支 `M2`、Windows、Python `3.12.14`、隔离真实 PostgreSQL `16.2`（测试库 `ospilot_r04_second_accept_test`）。

| 测试范围 | 第二次独立验收实际结果 |
|---|---:|
| M05 Draft 定向测试 | `1 passed` |
| R-04 PostgreSQL 行为测试 | `6 passed` |
| R-04 结构性测试 | `6 passed` |
| R-04 相关非 PostgreSQL 回归 | `15 passed` |
| R-01/R-02/R-03/R-05 冻结回归 | `58 passed` |
| 完整 PostgreSQL 套件 | `72 passed, 154 deselected` |
| 全量测试 | `224 passed, 2 skipped` |

- 2 个 skipped 均为既有 Windows 平台限制：`tests\test_bootstrap_credentials.py:37`（POSIX file modes）、`tests\test_grader_isolation.py:58`（symlink creation on Windows）。
- R-04 及本次修复相关测试无跳过、无失败。
- 独立验收实际确认 draft 更新后 session 状态、`updated_at` 和 ticket 三个字段均保持不变，响应与审计 `invalidatedSessions == 0`。

## 5. P3 遗留事项

以下事项为 P3，非阻断，不妨碍本次冻结：

1. **六份模块架构文档尚未同步 R-04 最新归属**
   - 后续统一文档维护需同步 M05 `modules/assignments/service.py` 的唯一 AQV 级联归属、M04 router 委派关系、M05 draft 不触发会话失效、published 行为与测试基线。
   - 本次冻结不修改六份文档。

2. **历史验收/实施报告保留原样**
   - 第一次 `R04_ACCEPTANCE_REPORT.md` 的 FAIL 记录、`R04_IMPLEMENTATION_REPORT.md` 的修复前状态按任务要求保留，不篡改历史；P1 修复报告与第二次验收报告构成后续状态记录。
   - 这属于可追溯性保留，不是未解决功能问题。

- 当前不存在未解决的 P0/P1/P2 问题。

## 6. 后续修改审批规则

自本冻结记录提交起：

1. 未经独立变更审批，不得修改本记录第 3 节冻结的 R-04 实现、测试基线、行为约束、事务边界、锁顺序或响应/审计语义。
2. 不得借后续文档同步、测试补充、其他模块重构或后续 P1/后续任务绕过 R-04 冻结边界。
3. 任何对 M05 `assignments/service.py`、M05/M04 AQV 级联调用路径、draft/published 语义的修改，必须先形成独立变更申请，说明行为、事务、锁和兼容性影响，并重新进行独立验收。
4. 如需调整 draft 行为（包括重新引入会话失效）、published 规则、AQV 版本规则、GradeRun/RegradeBatch 语义或冻结测试基线，必须获得明确人工审批。
5. 六份模块文档同步作为后续统一维护任务处理，不属于本次冻结代码变更。

## 7. 归档提交与工作区状态

- 冻结审批时 HEAD 为 `330eba209cf613e2ec4a01d23bb7cb029be45dc1`；R-04 的测试基线、实施、修复、验收及修复报告提交均被保留，历史未被改写。
- 本冻结记录 `OSPilot-Audit/R04_FREEZE_RECORD.md` 作为独立归档文档提交。
- 本次归档不修改生产代码、测试代码、模型、迁移、配置、API、前端、R-01/R-02/R-03/R-05 冻结内容，也不修改 R-04 实施报告、修复报告、第一次 FAIL 验收报告或第二次 PASS 验收报告。
- 冻结记录提交前工作区无已跟踪文件改动；存在既有未跟踪架构/设计文档及历史验收报告，本次仅新增本冻结记录，不清理或覆盖既有未跟踪文件。
- R-04 自本冻结记录提交后标记为 **已完成、已冻结**。
