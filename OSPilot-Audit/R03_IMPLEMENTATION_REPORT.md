# OSPilot R-03 实施报告：M10/M11 成绩规则统一

> 实施基线：分支 `M2`，HEAD `9a735f535daa0129a98bc11bfda146acf83940844`
>
> 范围：仅 R-03（M10/M11 成绩规则统一）；未实施 R-01、R-02、R-04、R-05，未开始其他模块审计/修复。
>
> 实施提交：`1dd2a5520aa8c3667e6e1c0c68b280cc97d42704`（`refactor(grading): unify export grade rules in M10`，5 files changed, 639 insertions(+), 161 deletions(-)）
>
> 报告提交：本报告在实现与测试完成后单独提交（提交信息见 `git log`；不把报告提交号写进自身内容）。

## 1. 实施结论

R-03 已完成：**M10 现在是 best、调分、成绩截断和成绩统计的唯一业务规则实现者；M11 仅消费 M10 的统一读模型，负责导出列组织、格式化、文件生成、过滤和展示。**

- 未修改 `models.py`、任何数据库迁移、API Router/Schema、公共 HTTP 契约、配置或前端代码。
- 未改变成绩计算口径：按改造前快照对比，统计、成绩单、四类导出数据、CSV 哈希和 XLSX 单元格值全部一致。
- 未执行迁移；真实 PostgreSQL 测试使用临时测试数据库，通过 ORM 创建测试 schema。
- 未修改原有六份模块文档、第一轮审查报告或 `P1_BOUNDARY_REMEDIATION_DESIGN.md`。

## 2. 修改文件与函数

### 2.1 `services/api/app/modules/grading/service.py`（M10）

| 函数/变更 | 说明 |
|---|---|
| 新增 `build_submission_grade_stats(db, submissions)` | 从 M11 的重复统计实现迁入 M10，作为唯一成绩统计实现；返回 `(student_id, assignment_question_id) -> dict`，保留 `attempts/best/best_at/first_pass_at/latest/last/last_submit_at` 语义 |
| 修改 `course_grade_questions(db, course_id, student_visible=False, assignment_id=None, assignment_question_id=None)` | 新增两个可选过滤参数（默认 None），作为成绩单/导出一致的有效题目配置接口；默认调用行为不变 |
| 修改 `build_course_gradebook(...)` | 内部改用 `build_submission_grade_stats` 计算每题 attempts/best；原有输出结构、学生/题目排序、best/调分/截断结果保持不变 |
| 保持 `clamp_final_total(...)` | 未改公式，仍为 M10 唯一的成绩截断实现 |
| 清理 `from datetime import datetime` | 该导入仅被删除的局部类型标注使用，当前无其他引用 |

### 2.2 `services/api/app/exports.py`（M11）

| 函数/变更 | 说明 |
|---|---|
| 新增导入 | 从 `app.modules.grading.service` 导入 `build_course_gradebook`、`build_submission_grade_stats`、`course_grade_questions` |
| 删除 `_active_questions` | M11 不再独立实现“有效课程题目”查询；题目导出改用 M10 `course_grade_questions`，成绩单导出同时使用 M10 读模型 |
| 删除 `_submission_stats` | M11 不再独立计算 best/first_pass/last/attempts；题目导出调用 M10 `build_submission_grade_stats` |
| 删除 `_clamp` | M11 不再独立截断总分；最终分直接取 M10 成绩单读模型 |
| 修改 `_adjustment_summary` | 接收 M10 成绩单读模型中的 adjustment dict（`createdAt/autoTotal/delta/finalTotal/reason`），仅负责展示字符串拼装；格式与旧实现一致 |
| 修改 `_build_gradebook` | 调用 M10 `build_course_gradebook` 获取学生、逐题 best/attempts、自动总分、调分累计、最终总分和课程满分；调用 M10 `course_grade_questions` 获取导出题目/作业元数据（截止状态展示）；仅保留最后提交时间查询、作业分组小计汇总（基于 M10 bestScore）、百分比/截止状态/调整摘要格式化和行/列组织 |
| 修改 `_build_question` | 使用 M10 `course_grade_questions(..., assignment_question_id=...)` 和 `build_submission_grade_stats`，保留原有导出列与值 |
| 保留 | `_current_run`、`_run_for_submission` 仅用于 submissions/cases 导出的运行/测试明细分查看；`_students`、`_due_status`、`_rate_text`、`_adjustment_summary` 为过滤/展示 helper；文件读写/CSV/XLSX/ZIP 逻辑未改 |

### 2.3 测试文件

| 文件 | 修改 |
|---|---|
| `tests/test_gradebook_visibility.py` | 移除对已删除 `exports._active_questions` 的直接测试；保留 M10 `course_grade_questions` 学生可见性测试；新增 M11 成绩单导出委托 M10 `build_course_gradebook`/`course_grade_questions` 的测试（含 studentVisible） |
| `tests/test_p1_r03_grade_projection.py`（新增） | 架构/单元回归：M11 无 `_active_questions/_submission_stats/_clamp` 重复规则；M11 引用的是 M10 helper；`course_grade_questions` 支持导出过滤；空提交列表返回空 stats |
| `tests/postgres/test_r03_grade_projection_postgres.py`（新增，PostgreSQL 标记） | 真实 PostgreSQL 上验证 best/tie/deadline/无效/空提交、M10/M11 共用投影、调分上下界、studentVisible/studentId/assignmentQuestionId 过滤、导出列和行值、其他导出类型可读、空课程导出 |

### 2.4 调用方检查

改造前全仓检索确认：

- `_active_questions`、`_submission_stats`、`_clamp` 仅存在于 `exports.py` 及 `tests/test_gradebook_visibility.py` 的直接引用；没有其他生产模块依赖这些内部函数。
- `build_course_gradebook` 的生产调用方为 `modules/grading/router.py`（成绩单/我的成绩/调分），保持签名和返回结构不变。
- `course_grade_questions` 原调用方仅 M10 自身及测试；新增可选参数有默认值，旧调用兼容。
- `exports.build_export_rows` 由 `exports.py::process_export_job` 调用；对外导出 API 的请求/响应和文件名/列保持不变。

## 3. 新旧调用链

### 3.1 改造前

```text
M10 成绩单 API：
  modules/grading/router.py
    → grading/service.py::build_course_gradebook
        ├─ course_grade_questions（M10 内独立查询）
        └─ 逐题 current run best/attempts + 调分累计 + clamp_final_total（M10 内计算）

M11 导出：
  worker.py → exports.process_export_job → exports.build_export_rows
    ├─ _build_gradebook
    │    ├─ _active_questions（M11 自建题目查询）
    │    ├─ _submission_stats（M11 自建 best/first_pass/last/attempts）
    │    ├─ 自行累加自动总分/调分并 _clamp（M11 第二套成绩规则）
    │    └─ 列/格式化/文件
    └─ _build_question
         ├─ _active_questions
         └─ _submission_stats（M11 第二套统计）
```

### 3.2 改造后

```text
M10 唯一规则/读模型层：
  modules/grading/service.py
    ├─ course_grade_questions(db, course_id, student_visible, assignment_id, assignment_question_id)
    ├─ build_submission_grade_stats(db, submissions)  # 唯一统计逻辑
    ├─ clamp_final_total(...)                         # 唯一截断逻辑
    └─ build_course_gradebook(...)                    # 复用 stats + clamp；成绩单/导出共用
         ├─ M10 API 直接调用
         └─ M11 导出成绩单调用

M11 展示/文件层：
  exports.build_export_rows
    ├─ _build_gradebook
    │    ├─ M10 build_course_gradebook（学生/题目/自动总分/调分/最终分/课程满分）
    │    ├─ M10 course_grade_questions（作业/题目/截止等展示元数据）
    │    ├─ 仅查询最后提交时间、按 M10 items 分组累加作业小计（展示列）
    │    └─ 列组织、百分比/截止状态/调整摘要格式化、CSV/XLSX/ZIP
    └─ _build_question
         ├─ M10 course_grade_questions(assignment_question_id=...)
         └─ M10 build_submission_grade_stats
              └─ 列组织/格式化/文件
```

M11 剩余的 `_current_run`/`_run_for_submission` 只服务 submissions/cases 明细展示（选择要展示的当前/最新 run），不参与 best、调分、截断计算；`assignment_scores` 仅按 M10 返回的逐题 bestScore 做作业分组展示，`autoTotal/finalTotal` 直接使用 M10 结果。

## 4. 行为基准记录

### 4.1 基准采集方法

在修改任何业务代码前，使用独立的临时真实 PostgreSQL 16.2 数据库 `ospilot_r03_baseline`，以同一测试夹具分别调用当前代码并保存 JSON 快照。夹具覆盖：

- 4 名学生（含 1 名无任何提交）；
- 3 道题 / 2 个作业（其中一个作业尚未开放）；
- 10 次提交（含多次有效提交、同分 tie、无效/error current run、截止后提交、空提交）；
- 作业截止前/后快照、课程满分含/不含未来作业（`studentVisible`）；
- 调分正负两类（+50、-50）及上下界 clamp（最终分 0/课程满分边界）；
- TestResult 一条（cases 导出）。

记录的文件：

- 基准快照（改造前）：`%TEMP%\ospilot_r03_baseline_before.json`
- 改造后快照：`%TEMP%\ospilot_r03_baseline_after.json`
- 基准 CSV：`%TEMP%\ospilot_r03_baseline_gradebook.csv`
- 基准 XLSX：`%TEMP%\ospilot_r03_baseline_gradebook.xlsx`
- 采集脚本：`%TEMP%\ospilot_r03_capture.py`（仓外临时验证工具，不纳入交付）

### 4.2 改造前后对比结果

| 对比项 | 结果 |
|---|---|
| `build_submission_grade_stats` / 旧 `_submission_stats` 归一化结果 | **完全一致**（6 个 `(student, question)` 统计键） |
| M10 成绩单（教师视角，4 学生） | **完全一致** |
| M10 成绩单（student_visible，课程满分 150） | **完全一致** |
| M11 成绩单导出（教师，12 行 × 21 列） | **完全一致** |
| M11 成绩单导出（studentVisible，8 行 × 21 列） | **完全一致** |
| M11 题目导出（Q1，4 行 × 13 列） | **完全一致** |
| M11 提交导出（10 行 × 20 列） | **完全一致** |
| M11 用例导出（1 行 × 17 列） | **完全一致** |
| CSV 文件 SHA-256 | **一致**：`11eefa8db514008b514d3cc96db57cf090df9cbf96e9aa4fc16bbf8e3e9875cb` |
| XLSX 解析后单元格值矩阵 | **完全一致** |

说明：基准夹具中的 `GradeAdjustment` 由数据库自动生成随机 UUID；改造前后快照中仅这些自动生成的 adjustment `id` 不同（同一行的扣分/总分/摘要均一致）。比较时对这两类自动生成 ID 做归一化后，整个基准 JSON 完全一致。

### 4.3 关键基准值（示例）

- `student1/Q1`：attempts=4，best=80（同分 80/80 取更早 `finished_at` 12-06），invalid current run 不计 best，last=80。
- `student1/Q2`：best=50，first_pass_at=12-09T09:02Z。
- `student2/Q1`：best=100，first_pass_at=12-10T09:02Z。
- `student3/Q1`：on-time best=30；截止后 100 不提升 best；attempts=2；last=100（最新提交的 current done run）。
- `student3/Q2`：attempts=1、best/last 为空（current run 为 error）。
- `student4`：无提交，四题导出均保留空成绩行。
- 教师成绩单：student2 auto=140、adjust=50、courseMax=250、final=190；student3 auto=30、adjust=-50、final=0；student4 final=0。
- `studentVisible` 成绩单：courseMax=150；student2 的 140+50 被截断为 150；student3 的 30-50 被截断为 0。
- 题目/Q1 导出：student3 best=30、last=100、attempts=2、first_pass_at 为空；student4 全空但行保留。
- 四类导出表头/行数：gradebook 21 列/12 行；question 13 列/4 行；submissions 20 列/10 行；cases 17 列/1 行。

## 5. 测试结果

### 5.1 测试环境

- 真实 PostgreSQL 16.2（Windows 临时二进制，`127.0.0.1:55436`，UTF8 测试库 `ospilot_test`；不是 SQLite 模拟）。
- `TEST_DATABASE_URL=postgresql+psycopg2://postgres@127.0.0.1:55436/ospilot_test`，`REQUIRE_POSTGRES_TESTS=1`；测试通过 `tests/postgres/conftest.py` 建表/清表，不执行 Alembic 迁移。
- Python：项目 `.venv`（3.12.14）；pytest 9.2.0。

### 5.2 改造前基线测试

| 命令 | 结果 |
|---|---|
| `pytest -q tests/test_exports.py tests/test_gradebook_visibility.py tests/test_grade_appeals.py tests/test_new_features.py tests/test_worker_current_guard.py` | `22 passed` |
| `pytest -q -m postgres` | `51 passed`（130 deselected） |

### 5.3 改造后测试

| 命令 | 结果 |
|---|---|
| `pytest -q tests/test_exports.py tests/test_gradebook_visibility.py tests/test_grade_appeals.py tests/test_p1_r03_grade_projection.py` | `13 passed` |
| `pytest -q tests/postgres/test_r03_grade_projection_postgres.py` | `3 passed` |
| `pytest -q -m postgres` | **`54 passed, 133 deselected, 1 warning`**（46.45s） |
| `pytest -q`（全量） | **`185 passed, 2 skipped, 1 warning`**（57.89s） |

全量中的 2 个 skip 是仓库既有 Windows 限制：`tests/test_grader_isolation.py`（symlink 创建）与 `tests/test_bootstrap_credentials.py`（POSIX 文件模式），与 R-03 无关；无新增跳过。

### 5.4 覆盖对照

| 验收要求 | 验证 |
|---|---|
| 相同输入下新旧成绩统计一致 | 基准 before/after 对比 + 新 PG 统计测试 |
| best 选择规则一致 | PG 测试覆盖 current-only、done/score 非空、截止后不计 best、同分取最早 |
| 调分规则一致 | PG 测试 + 基准对比（+50/-50 调整、教师/studentVisible 两种 courseMax） |
| 截断规则一致 | PG 测试覆盖上界（student2 150/150）与下界（student3 0），基准一致 |
| 空/无效/边界成绩 | student4 无提交空行；student3 Q2 error run；student3 Q1 截止后 100；student1 同分 80 tie；空课程导出测试 |
| CSV/XLSX 格式兼容 | 基准 CSV SHA-256 与 XLSX 单元格矩阵完全一致；`tests/test_exports.py` 通过 |
| API 契约不变 | 未改 API Router/Schema/返回字段；全量测试通过（含 `test_contract_routes.py`、gradebook/my-grade 相关） |
| M11 无独立成绩规则 | 架构测试确认已删除 `_active_questions/_submission_stats/_clamp`；PG 测试 spy 确认成绩单/题目导出调用 M10 helper |
| 真实 PostgreSQL | 新 PG 测试 + 全量 `-m postgres` 54 passed |

## 6. 兼容性验证结论

1. **HTTP API**：没有修改任何 Router/Schema；`build_course_gradebook` 的签名、返回字段、排序、`studentVisible`/`only_user_id` 行为保持；`clamp_final_total` 未改。
2. **导出 API/文件**：未修改导出请求/响应字段、列顺序、过滤参数、CSV/XLSX/ZIP 写入逻辑、文件名或过期规则；基准数据值和格式字节级/单元格级一致。
3. **其他导出**：submissions/cases 未改业务读取逻辑，仍输出相同列数/行数；原有运行明细 helper 保留。
4. **数据模型/迁移**：没有模型或迁移改动；无新表/新字段，无 Alembic 执行。
5. **调用兼容**：`course_grade_questions` 仅新增默认 None 的可选过滤参数；现有调用不传即保持原行为。M10 新增 `build_submission_grade_stats` 为内部读模型 API（非 HTTP API）。
6. **其他 P1**：未触碰 R-01、R-02、R-04、R-05 的代码/文档；原有六份模块文档、审查报告和专项设计文件保持原样并在工作区保持未跟踪。

## 7. 剩余风险与说明

1. M11 仍直接查询 `Submission` 元数据来计算“最后提交”等展示时间，并按 M10 返回的 `bestScore` 汇总作业小计；这些不是 best/调分/截断规则，但若未来 M10 成绩单 items 字段改名/结构变化，M11 必须同步适配（当前架构/集成测试覆盖）。
2. M11 成绩单导出现在每个导出会调用 M10 `build_course_gradebook` 并额外调用 `course_grade_questions`/查询 submissions 元数据；存在少量重复只读查询/组装开销，未做性能优化，不改变语义。基准导出行数与值一致。
3. `build_submission_grade_stats` 的 `latest` 值保留 ORM `Submission` 对象（沿用旧 M11 内部结构），供 M11 计算 `last_submit_at`/展示；调用方不得修改该对象。M10 成绩单不使用该字段。
4. 测试运行在临时 PostgreSQL 16.2 测试库，不是生产数据库；未执行生产迁移、负载/性能/长时间稳定性测试，也未运行前端构建（本项未改前端）。
5. 工作区中的八份既有无跟踪架构/审查/设计文档不属于本次 R-03 改动；本次只提交 R-03 代码、测试和本报告，未提交/修改这些既有文档。

## 8. Git 提交记录

- 分支：`M2`
- 实施提交：`1dd2a5520aa8c3667e6e1c0c68b280cc97d42704`
  - 提交信息：`refactor(grading): unify export grade rules in M10`
  - 提交内容：`services/api/app/exports.py`、`services/api/app/modules/grading/service.py`、`tests/test_gradebook_visibility.py`、`tests/test_p1_r03_grade_projection.py`、`tests/postgres/test_r03_grade_projection_postgres.py`
- 报告提交：实现/测试完成后的独立文档提交（包含本文件，见后续 `git log`）。
- 本轮未开始下一项 P1 修复，等待人工验收。
