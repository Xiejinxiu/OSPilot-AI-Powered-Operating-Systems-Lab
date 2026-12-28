# M02 测试缺口报告

- 审计基线：`M1` / `dbf57d57463304f58811527b3b8591bd4383e00c`
- 审计日期：2026-12-28
- 本轮未修改或新增测试文件，仅运行现有测试并核对覆盖。

## 1. 已运行结果

```text
.venv\Scripts\python.exe -m pytest -q
111 passed, 21 skipped, 1 warning
```

跳过项：

- `tests/postgres/test_m01_auth_concurrency.py`：19 个测试因 `TEST_DATABASE_URL` 未设置跳过；它们是 M01 PostgreSQL 并发套件，不覆盖 M02 课程教师/归档/名册/提交竞态。
- `tests/test_bootstrap_credentials.py:37`：Windows 无 POSIX 文件模式。
- `tests/test_grader_isolation.py:58`：Windows symlink 权限。

不改变仓库的临时顺序探针（外部临时文件已删除）运行结果：`1 passed`，复现：

1. 课程教师被管理员降级为系统 student 后，`Enrollment.role` 仍为 teacher；
2. 停用账号可被 `POST /courses/{id}/teachers` 成功分配，并出现在课程教师列表。

## 2. 现有 M02 测试覆盖

`tests/test_m02_users_courses.py`：

| 测试 | 行号 | 覆盖内容 |
|---|---:|---|
| `test_admin_user_lifecycle_role_list_and_permissions` | 157 | 创建/重复用户、角色列表、teacher/student 权限拒绝、密码重置、最后管理员自保护、停用/重新启用、角色变更响应 |
| `test_course_create_validation_and_visibility` | 309 | 课程创建 draft、重复代码、教师/学生创建拒绝、课程教师/学生可见性、`systemRoles/courseRole/canImportRoster`、教师读取 |
| `test_roster_import_is_idempotent_and_links_existing_accounts` | 411 | 名册创建/复用、重复学号/重复导入、safe 不覆盖姓名、初始密码首登改密、归档/缺失课程 |
| `test_course_teacher_assignment_and_last_teacher_guard` | 536 | 课程教师分配、幂等、非教师/student enrollment 冲突、未分配教师导入 403、最后教师确认、系统角色不变 |
| `test_roster_import_conflicts_and_safe_update_modes` | 670 | 非学生/停用/非学生课程角色/重复行/缺字段冲突、统计、safe/update_profile、教师不可 update_profile |
| `test_roster_import_unexpected_error_rolls_back_and_classifies_db_errors` | 816 | 汇总审计失败时回滚、唯一冲突/外键/非空错误分类函数 |
| `test_course_lifecycle_draft_archive_restore_and_student_activity_boundaries` | 850 | draft/active/archived/restore、顺序拒绝学生会话/提交/导入/建作业、归档历史读取 |

其他相关测试：

- `tests/test_auth_flows.py`：强制改密、密码重置、管理员创建用户/名册导入不入幂等缓存、stop 失败时“不谎报”停止。
- `tests/test_password_reset.py`：管理员/教师重置权限单元测试，但目标无 `is_active` 属性、无 Course 状态。
- `tests/test_bootstrap_credentials.py`：bootstrap 幂等、凭证不入日志、active 课程保持 active；无 archived 再跑 bootstrap。
- `tests/test_progress_permission.py`、`test_gradebook_visibility.py`、`test_exports.py` 等：历史读取/可见性；不覆盖 M02 写并发。
- `tests/postgres/test_m01_auth_concurrency.py`：真实 PostgreSQL 认证并发（当前 skipped），无 M02 课程域用例。

## 3. 测试缺口矩阵

| 缺口 | 对应问题 | 当前证据 | 必须补的测试 |
|---|---|---|---|
| 停用/降级教师与课程 teacher Enrollment 的关系 | M02-P0-02、P0-04、P1-07 | 顺序探针证实残留；仓库无交叉测试 | API 先分配教师再降级/停用，断言 Enrollment、可用教师计数、最后教师保护、导入冲突；重新启用恢复行为（明确产品预期） |
| 停用账号作为课程教师目标 | M02-P0-03 | 顺序探针 200 | POST teachers 对 inactive 目标应为 400/409（按产品），无 Enrollment 写入 |
| 双管理员互相停用/降级 | M02-P0-01 | 只有单线程自保护测试 | PostgreSQL 16 双连接并发，双方请求均需鉴权并锁不同目标；断言至少一个活跃 admin 或明确拒绝语义；覆盖角色变化/停用两种 |
| 最后教师添加/移除与角色变更交错 | M02-P0-04 | 无 | PostgreSQL 16 并发 add/remove 与 teacher 降级；用事件/锁等待控制交错；断言无“无可用教师”状态绕过确认 |
| 最后教师纯 add/remove 并发 | M02-P0-04、V-02 | 无 PG 测试；SQLite 忽略 FOR UPDATE | 两个并发 remove、add 与 remove、confirmRemoveLast 语义；验证 row lock/最终计数 |
| 归档与 session create | M02-P0-05 | 只有归档后的顺序拒绝 | PostgreSQL：submit/session 请求在检查后挂起（monkeypatch Agent），归档提交，放行后断言无 ready session/提交或明确失败；覆盖 create 和 resume、ready/idle 票据分支 |
| 归档/停用与提交 | M02-P0-06 | 只有顺序拒绝 | PostgreSQL/可控快照阻塞：检查后归档/停用/撤销 AuthSession，放行 capture_snapshot，断言无 Submission/GradeRun、临时快照清理；覆盖幂等重试 |
| 归档/停用与名册导入 | M02-P0-07 | 顺序归档导入 409；异常回滚 | 在 `await file.read()` 或解析期间挂起，归档/停用执行者，放行后断言无用户/角色/Enrollment/审计提交（或明确 409） |
| 归档与作业创建/编辑/发布 | M02-P1-03 | 顺序拒绝创建作业 | 归档并发写作业/题目/日程/发布；断言不落库或明确失败 |
| 题库新版本发布级联归档课程 | M02-P1-01 | 无 | 构造 active + archived 两课程都引用题目，发布新版本，断言 archived 的 AQV/current/auto-regrade 不变 |
| 归档后的重判/调分/申诉/处理 | M02-P1-02 | 无 | 产品确认后建规则：若禁止，所有入口 409；若允许，明确允许动作并固定测试 |
| 归档后既有 session 的 compile/run/workspace/terminal | M02-P1-04 | 无 | 先建 ready session，再归档；按产品预期断言禁止/允许；同时验证旧 ticket/terminal-auth |
| resume 对已归档作业题 | M02-P1-05 | 无 | 建 session 后归档 AssignmentQuestion，调用 resume，断言 409/404；对应 aq active 修复 |
| PostgreSQL 实际迁移与约束 | V-01、P1-08 | SQLite `create_all`；19 PG 测试 skip | 在临时 PostgreSQL 上 `alembic upgrade head`，尝试重复 Enrollment 插入失败；验证现有库约束；若加 CHECK，验证非法 role/status 插入失败 |
| 名册畸形 CSV/编码/大小 | P2-01、P2-02、P2-07 | 只有缺列/空文件 | 未闭合引号表头、坏引号数据行、GBK/非法 UTF-8、2MB+1 文件，断言 400/413 与事务无落库 |
| 名册重复行先非法后合法 | P2-03 | 只有先合法后重复 | CSV S200 缺名首行 + 后续合法行，按产品定义断言是否导入；修复后固定语义 |
| 名册并发导入 | P2 导入边界、P0-07 | 无 PG 并发 | 同课程同学号、不同课程同学号、既有学生新选课、同课程第二次导入并发；覆盖唯一约束 409 整批回滚、重试 |
| 名册审计内容 | P2-05 | 只断言摘要条数和异常回滚 | 校验 update_profile 前后显示名、冲突行号/原因/计数、统一 request_id（若实现） |
| 前端导入/切课竞态 | P2-06 | 无前端单测/E2E | 模拟 A 导入响应晚于切换 B，断言不覆盖 B 名册/结果且密码标记对应课程；补前端单测或 E2E |
| 前端功能一致性 | P3-01~04 | 无前端测试；路由契约只查路径 | 组件测试/Playwright：教师按 canImportRoster 显隐、管理员状态按钮、最后教师确认、导入结果统计/冲突；API response schema 契约 |
| 外部容器停止失败/重试/清理 | P1-06 | `test_auth_flows.py:892-957` 只证 stop 失败不谎报；成功路径有调用断言 | commit/审计失败后容器状态、stop 失败重试（outbox）、worker/reaper 实际清理、disconnect 失败、creating 会话卡死 |
| 管理员/教师写接口的在途停用 | P0-06、P0-07、P2 | 仅入口新请求测试 | 并发停用与在途提交/导入/工作区操作；验证 AuthSession/active 重新检查或 rollback |
| 历史读取归档回归 | V-06 | M02 测试覆盖课程/作业/提交/导入顺序 | 保持 archived 读取/导出/成绩快照回归；确保不把 archived 读取误禁 |

## 4. 为什么现有测试不能证明安全

1. M02 测试全部使用 SQLite + 内存表；SQLite 会忽略 `SELECT ... FOR UPDATE`，因此 `with_for_update()` 只能证明代码意图，不能证明 PostgreSQL 行锁效果。
2. 所有测试是顺序单请求；P0-04 至 P0-07 的问题只在两个事务交错、事务内检查后另一事务提交时发生，单线程测试不会出现。
3. `tests/postgres` 唯一套件针对 M01 认证，不会覆盖 M02 的课程、Enrollment、教师分配、归档、名册导入、提交。
4. 数据库约束测试使用 `Base.metadata.create_all`，没有执行 Alembic `upgrade head`，因此不能确认部署库实际约束与代码迁移一致。
5. 没有前端单测/E2E；前端只能验证静态构建，不能验证切换课程、异步响应、权限展示、最后教师二次确认等行为。

## 5. 建议的测试新增顺序（实施前）

1. 先在临时 PostgreSQL 上补 M02 schema/迁移约束测试和 P0-01/P0-04/P0-05/P0-06/P0-07 并发回归，确认修复前失败、修复后通过。
2. 补 P0-02/P0-03 顺序 API 测试（当前临时探针只有外部脚本，需落成正式测试）。
3. 补归档下游写入口测试（P1-01~P1-05）和外部副作用测试（P1-06）。
4. 补名册边界/审计测试（P2-01~P2-05、P2-07、P2-08）与前端组件/E2E（P2-06、P3）。
5. 修复后重跑全量 `pytest -q`（不应跳 M02 PostgreSQL）和 `npm run build`。
