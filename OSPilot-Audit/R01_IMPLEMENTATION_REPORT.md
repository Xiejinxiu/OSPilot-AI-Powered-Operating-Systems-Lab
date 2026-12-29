# OSPilot R-01 实施报告：M02 名册导入通过 M01 账号供应命令

> 实施基线：分支 `M2`，HEAD `c2f789f7f5ca05030fa52564e8d347d780c7e3a7`（R-03 实施报告提交，R-03 已冻结）
>
> 范围：仅 R-01（M01 账号供应能力与 M02 名册导入边界）；未实施 R-02/R-04/R-05，未修改 M10/M11 或 R-03 冻结行为。
>
> 实施提交：`c01da0d73e476924606d1b9c66d46d3819411193`（`refactor(identity): route roster account provisioning through M01`，4 files changed, 388 insertions(+), 22 deletions(-)）
>
> 报告提交：本报告在实现与测试完成后单独提交（提交信息见 `git log`；不把报告提交号写进自身内容）。
>
> 状态说明：本文件仅为实施记录。R-01 的独立验收与正式冻结由后续人工/独立任务决定；本报告不给出验收通过或冻结结论。

## 1. 实施内容概述

按 `OSPilot-Audit/P1_BOUNDARY_REMEDIATION_DESIGN.md` 第 2 节完成 R-01 限定实施：

- **M01**（`services/api/app/modules/auth/service.py`）新增 `provision_roster_student_account` 与 `update_account_display_name` 两个账号供应/资料更新命令。M01 成为 `User` 创建、初始密码生成与散列、student 系统角色授予、`display_name` 修改规则的唯一实现者。
- **M02**（`services/api/app/modules/courses/router.py::import_roster`）不再直接构造 `User`/`UserRole`、不再调用 `hash_password`/`secrets`、不再直接赋值 `account.display_name`，改为调用 M01 命令。M02 继续拥有 CSV 校验、冲突分类、Enrollment 写入、审计与事务提交/回滚。
- 两个 M01 命令只执行 `add`/`flush` 或内存赋值，**不 commit、不 rollback、不写审计**；事务协调者仍是 M02。

未修改 API 路由签名/请求响应字段、数据库模型、迁移、配置、前端、M10/M11 及相关测试。

## 2. 修改文件与函数

### 2.1 `services/api/app/modules/auth/service.py`（M01）

| 函数/变更 | 说明 |
|---|---|
| 模块 docstring | 由“Token issuing and revocation for authentication.”改为“Authentication tokens, revocation and account provisioning.” |
| 导入调整 | 从 `...models` 增加 `Role`、`UserRole`；从 `...security` 增加 `hash_password`；复用已有 `secrets` |
| 新增 `provision_roster_student_account(db, *, username, display_name) -> tuple[User, str]` | 查询 student 角色；缺失时抛 `HTTPException(500, "student role missing")`；用 `secrets.token_urlsafe(8)` 生成一次性初始密码并 `hash_password`；创建 `User(must_change_password=True)`；`add` + `flush` 获取 `User.id`；创建 student `UserRole` 并再次 `flush`；返回 `(account, initial_password)`。不 commit/rollback/audit |
| 新增 `update_account_display_name(db, user, *, display_name) -> bool` | 同值返回 `False`；异值设置 `user.display_name` 并返回 `True`。不 flush/commit/rollback/audit |

### 2.2 `services/api/app/modules/courses/router.py`（M02）

| 函数/变更 | 说明 |
|---|---|
| 删除导入 | 移除不再使用的 `secrets`、`Role`、`UserRole`、`hash_password` |
| 新增导入 | 从 `..auth.service` 导入 `provision_roster_student_account`、`update_account_display_name` |
| 删除 M02 前置角色检查 | 原 `db.query(Role).filter(Role.code == "student")` 检查移入 M01 命令（按设计 2.6） |
| 修改新账号分支 | 调用 `provision_roster_student_account(db, username=student_no, display_name=name)`；随后 M02 写 `Enrollment`、`flush`、记录 `created`（含初始密码）。 |
| 修改已存在账号 `update_profile` 分支 | 改为调用 `update_account_display_name(db, account, display_name=name)`；仅在返回 `True` 时 `updated += 1` 并记录 `profileUpdated`。 |
| 保留 | 全部 CSV 校验、字段/长度/重复/冲突分类、账号启停与系统角色只读判断、Enrollment 写入、逐条及汇总审计、`db.commit()` 与所有 `db.rollback()` 路径。 |

### 2.3 新增测试文件

| 文件 | 覆盖 |
|---|---|
| `tests/test_p1_r01_roster_identity.py`（新增，单元/架构） | M01 命令创建 `User(must_change_password=True)` 与 student `UserRole`，初始密码可校验，仅 `flush` 不 commit；student 角色缺失时 500 且不添加实体；`update_account_display_name` 同值 False / 异值 True 且无 commit；M02 router 引用 M01 命令且不再暴露 `Role/UserRole/hash_password/secrets` |
| `tests/postgres/test_r01_roster_identity_postgres.py`（新增，PostgreSQL 标记） | 真实 PostgreSQL + HTTP `import_roster` 经 M01 命令创建两个账号，验证 spy 调用、`createdCount`/`enrolled`/`existing`、初始密码登录与 `must_change_password`、`UserRole`、`Enrollment`；`update_profile` 经 M01 改名并验证计数与数据库；注入 `audit` 失败后返回 500 且 `User/UserRole/Enrollment` 全部回滚 |

## 3. 新旧调用链

### 3.1 改造前

```text
POST /api/v1/courses/{course_id}/roster/import
  → M02 courses/router.py::import_roster
      ├─ 校验课程/权限/CSV（M02）
      ├─ 读 Role(student)、User(username)（M02 直接查 M01 表）
      ├─ [账号不存在]
      │    ├─ secrets.token_urlsafe(8)
      │    ├─ hash_password(initial)
      │    ├─ INSERT users        ← M02 写 M01 实体
      │    ├─ INSERT user_roles   ← M02 写 M01 实体
      │    └─ INSERT enrollments  ← M02 自己
      ├─ [账号存在]
      │    ├─ 冲突判断（只读 M01 表）
      │    ├─ INSERT enrollments（M02）
      │    └─ mode=update_profile: account.display_name = name ← M02 写 M01 实体
      ├─ 逐条 + 汇总 audit（M02）
      └─ COMMIT / ROLLBACK（M02）
```

### 3.2 改造后

```text
POST /api/v1/courses/{course_id}/roster/import
  → M02 courses/router.py::import_roster（事务协调者）
      ├─ 校验课程/权限/CSV（M02）
      ├─ 读 User/系统角色/Enrollment 做冲突判断（跨模块只读）
      ├─ [账号不存在]
      │    ├─ M01 provision_roster_student_account(db, username, display_name)
      │    │     → 查 student 角色（缺失 500）
      │    │     → 生成初始密码 + hash_password
      │    │     → INSERT users + flush
      │    │     → INSERT user_roles(student) + flush
      │    │     → 返回 (User, initial_password)，不 commit/rollback/audit
      │    ├─ M02 INSERT enrollments + flush
      │    └─ M02 记录 created + 审计
      ├─ [账号存在，mode=update_profile]
      │    └─ M01 update_account_display_name(db, account, display_name) → bool
      ├─ 逐条 + 汇总 audit（M02）
      └─ COMMIT / ROLLBACK（M02）
```

唯一规则实现者：账号凭证、初始密码、student 系统角色授予、`display_name` 更新 → M01；CSV/名册冲突、Enrollment、批量事务与审计 → M02。

## 4. 事务、回滚与并发语义

- M01 两个命令均不提交、不回滚、不写审计，也不吞掉 `IntegrityError`。
- 新建账号时 M01 的 `User`/`UserRole` 与 M02 的 `Enrollment`/审计处于同一 M02 Session 事务；任一步异常由 M02 既有 `except` 路径 `rollback()`，账号、角色、选课与审计一起回滚。
- 新增 PostgreSQL 测试通过强制 `audit` 抛错验证：HTTP 返回 500，`S3001` 的 `User` 不存在，`UserRole` 与 `Enrollment` 均为空，确认 M01 已 flush 的写入不会残留。
- 并发同名 `student_no` 仍依赖既有 `users.username` 唯一约束：竞争失败由 M02 既有 `IntegrityError` 分支回滚并返回 409（`is_unique_violation` 时），不产生半账号；本轮未增加跨模块锁，未改变 M02 批量事务并发语义。
- `must_change_password=True` 与原有行为一致；初始密码仍只在创建成功响应中返回，未增加日志或通用缓存写入。

## 5. 兼容性验证

- HTTP 请求/响应字段、`createdCount`/`enrolled`/`existing`/`updated`/`skipped`/`conflicts` 统计保持不变；初始密码仍为 `secrets.token_urlsafe(8)` 语义。
- 既有名册导入回归（`tests/test_m02_users_courses.py` 等）通过：幂等导入、已有账号加课、`safe` 不改名、`update_profile` 改名、重复学号、非 student 账号、停用账号、非法 CSV、异常回滚与错误分类均保持。
- `tests/postgres/test_m02_phase1_concurrency.py` 通过，教师权限与名册并发语义未被更改。
- 未修改 `exports.py`、`modules/grading/service.py` 及相关 M10/M11 测试；R-03 冻结相关测试独立重跑通过。
- 全仓检索确认 `import_roster` 路径不再出现 `User(`、`UserRole(`、`hash_password`、`secrets` 或 `account.display_name =`；M02 仅保留对 `User`/`Enrollment` 等实体的读取与自有实体写入。

## 6. 测试结果

测试环境：Windows，Python 3.12.14（项目 `.venv`），真实 PostgreSQL 16.2 临时实例（`127.0.0.1:55436`，测试库 `ospilot_test`，通过 ORM 创建测试 schema，未执行 Alembic 迁移）。

| 测试 | 命令范围 | 结果 |
|---|---|---|
| R-01 单元/架构测试 | `tests/test_p1_r01_roster_identity.py` | `4 passed` |
| R-01 真实 PostgreSQL 集成测试 | `tests/postgres/test_r01_roster_identity_postgres.py` | `3 passed` |
| M01/M02 既有定向回归 | `tests/test_m02_users_courses.py tests/test_password_reset.py tests/test_me_courses.py tests/test_auth_flows.py` | `28 passed` |
| 完整 PostgreSQL 套件 | `pytest -q -m postgres`（`REQUIRE_POSTGRES_TESTS=1`） | `57 passed, 137 deselected` |
| 全量测试 | `pytest -q`（含 PostgreSQL） | `192 passed, 2 skipped` |
| R-03 冻结相关 + M02 并发定向重跑 | `tests/test_exports.py tests/test_gradebook_visibility.py tests/test_p1_r03_grade_projection.py tests/postgres/test_r03_grade_projection_postgres.py tests/postgres/test_m02_phase1_concurrency.py` | `26 passed` |

- 全量测试的 2 个 skipped 为既有 Windows 平台限制项（`tests/test_grader_isolation.py` 符号链接、`tests/test_bootstrap_credentials.py` POSIX 文件权限），与 R-01 无关。
- 基线回归数量对照：R-03 冻结时全量 `185 passed, 2 skipped`、PostgreSQL `54 passed`；本次分别增加到 `192 passed, 2 skipped` 与 `57 passed`，增量正好为 R-01 新增测试（4 单元 + 3 PG，其中 3 项 PG 计入 PostgreSQL 套件）。
- 未发现既有测试失败或新增失败；未跳过任何 R-01 相关测试。

## 7. 范围核验

`git diff --check` 通过。实现提交仅包含：

- `services/api/app/modules/auth/service.py`
- `services/api/app/modules/courses/router.py`
- `tests/test_p1_r01_roster_identity.py`
- `tests/postgres/test_r01_roster_identity_postgres.py`

未修改：

- R-03 冻结的实现（`services/api/app/exports.py`、`services/api/app/modules/grading/service.py`）及其测试；
- `models.py`、数据库迁移、配置、前端、`security.py`、其他模块路由/Schema；
- 原有六份模块架构文档、审查报告、`P1_BOUNDARY_REMEDIATION_DESIGN.md`、`R03_IMPLEMENTATION_REPORT.md`、`R03_ACCEPTANCE_REPORT.md`。

未执行数据库迁移，未开始 R-02/R-04/R-05，未新建其他修复提交。

## 8. 剩余事项与风险说明

1. **student 角色种子缺失时的触发时机变化（设计已明确）**：原 M02 在进入行循环前统一检查 student 角色，现在由 M01 在“需要新建账号”时检查并抛 500。对存在新账号的名册导入，错误语义保持 500 且不产生部分数据；若整份名册仅包含既有账号且 student 角色种子缺失，则不会再触发该 500，而是按既有账号冲突判断处理。这是设计 2.6“将当前 500 判断移入 M01 命令”的直接结果，建议独立验收时确认是否接受。
2. **M02 仍只读访问 M01 表**：为冲突分类，`import_roster` 继续查询 `User`、`Role`、`UserRole`（只读）。本轮仅消除跨模块写入，未引入读取门面，符合 R-01 设计范围。
3. **并发**：未新增锁；同名并发的正确处理仍依赖既有唯一约束与 M02 的 `IntegrityError` 回滚/409 路径。
4. **接口签名细节**：`update_account_display_name` 按设计接收 `db` 参数但当前不使用；不影响行为或调用兼容性。
5. **文档同步延后**：模块架构文档与新分工的同步按用户安排，在 R-01/R-02/R-04/R-05 收口后统一处理；本轮未修改既有文档。
6. **独立验收待进行**：初始密码不缓存/不写日志、事务与并发语义、既有行为一致性仍需独立验收确认，本报告不代替验收结论。

## 9. Git 提交记录

- 分支：`M2`
- 实施基线（R-03 报告提交）：`c2f789f7f5ca05030fa52564e8d347d780c7e3a7`
- 实施提交：`c01da0d73e476924606d1b9c66d46d3819411193`
  - 提交信息：`refactor(identity): route roster account provisioning through M01`
  - 提交内容：`services/api/app/modules/auth/service.py`、`services/api/app/modules/courses/router.py`、`tests/test_p1_r01_roster_identity.py`、`tests/postgres/test_r01_roster_identity_postgres.py`
- 报告提交：实现/测试完成后的独立文档提交（包含本文件，见后续 `git log`）。
- 本轮未开始下一项 P1 修复；R-01 等待独立验收，未自行冻结。
