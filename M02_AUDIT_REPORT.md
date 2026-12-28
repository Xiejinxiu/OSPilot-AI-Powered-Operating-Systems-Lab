# M02 深度代码审计报告

- 审计日期：2026-12-28
- 审计基线：分支 `M1`，提交 `dbf57d57463304f58811527b3b8591bd4383e00c`（与 `origin/main` 一致）
- 审计范围：M02 用户、系统角色、课程、课程教师、名册导入、课程生命周期，以及 M01/实验/作业/提交/成绩/申诉/导出的关联路径
- 审计方式：Router、Service、Model、Alembic Migration、现有测试逐层只读核对；运行全量 pytest；使用不入库的临时接口探针复现顺序问题
- 本轮限制：未修改业务代码、未改数据库结构、未启动服务；`TEST_DATABASE_URL` 未设置，未执行真实 PostgreSQL 并发测试
- 总体结论：**不建议冻结 M02。** 现有测试全绿，但存在 7 个 P0 级权限/一致性/竞态问题和多个 P1 级跨模块缺口；其中 2 个顺序问题已用临时接口探针复现，其余竞态为源码级交错证明，仍需 PostgreSQL 实机验证。

## 1. 结果总览

| 级别 | 数量 | 结论 |
|---|---:|---|
| P0 | 7 | 均已证实为代码缺陷或生命周期缺口；其中并发项尚无真实 PostgreSQL 测试 |
| P1 | 8 | 已证实的跨模块边界、事务外部副作用和数据约束缺口 |
| P2 | 8 | 导入健壮性、审计可追溯性、事件循环阻塞和前端异步竞态 |
| P3 | 4 | 前端统计/能力展示、OpenAPI 契约和文档一致性问题 |

全量测试结果：

```text
.venv\Scripts\python.exe -m pytest -q
111 passed, 21 skipped
```

21 个跳过项中，19 个是 `tests/postgres/test_m01_auth_concurrency.py`（`TEST_DATABASE_URL` 未设置），2 个是 Windows 平台限制。M02 测试全部是 SQLite 顺序调用；SQLite 会忽略 `FOR UPDATE`，不能证明行锁并发安全。

临时探针结果（文件位于系统临时目录并已删除，未写入仓库）：

```text
1 passed
- admin PATCH 将课程教师系统角色降级为 student 后：Enrollment.role 仍为 teacher
- admin POST /courses/{id}/teachers 将停用账号分配为课程教师：返回 200
- GET /courses/{id}/teachers 同时列出降级教师和停用教师
```

## 2. 分层核实结果

### 2.1 Router / 权限入口

- M02 管理接口依赖 `require_roles`；`get_current_user` 每次从数据库检查 `User.is_active` 与认证会话，`require_roles` 每次重新查询系统角色，因此新请求无法用旧 JWT 在停用/降级后通过入口。
- 名册导入、教师增删、课程状态流转、创建课程均在后端独立鉴权，不依赖前端 `canImportRoster`。
- 课程教师增删只依赖系统角色门禁，不检查目标账号 `is_active`；系统角色变更与课程教师关系之间没有统一锁或联动。

### 2.2 Service / 状态判断

- `courses/service.py` 已集中定义课程可见性、活动、内容可编辑、课程教师与名册权限判断。
- 下游部分接口调用集中 helper，但题目发布级联、重判、申诉、人工调分、工作区执行、会话恢复等没有完整复用，归档生命周期不能覆盖所有写路径。
- 所有课程状态判断都是读取时的普通 SELECT，除课程状态流转和教师增删外，大多数写路径不锁课程行、不在提交前重检。

### 2.3 Model / Migration

- `Enrollment` 的 `(course_id, user_id)` 唯一约束在模型与初始迁移中均存在，后续 Migration 未删除或替换它。
- `UserRole(user_id, role_id)` 是复合主键。
- `courses.status`、`enrollments.role` 没有数据库 CHECK 约束；`roles.code` 只要求唯一，未在数据库层限制为 `student/teacher/admin`。
- 现有 M02 测试使用 `Base.metadata.create_all`，不是在临时 PostgreSQL 上执行 Alembic 升级后验证约束；部署库是否与代码迁移一致仍未验证。

## 3. 已核实的正确项

| 编号 | 结论 | 证据 |
|---|---|---|
| V-01 | `enrollments` 存在 `(course_id,user_id)` 唯一约束 | `models.py:67-74`；`alembic/versions/4d03cdbc8955_init.py:101-111` |
| V-02 | 同一用户在同一课程不能同时存在 student 和 teacher 两条 enrollment；API 也不会静默转换已有 student enrollment | `courses/router.py:226-238`；测试 `test_m02_users_courses.py:632-667` |
| V-03 | 新请求下，停用用户和已被移除角色的用户不能通过认证/授权入口 | `security.py:157-200,239-244` |
| V-04 | HTTP 名册写入严格基于本课程 `Enrollment.role=teacher` 或管理员；全局 teacher 角色本身不赋予写权限 | `courses/router.py:313-324`；`courses/service.py:69-74`；测试 `test_m02_users_courses.py:587-606` |
| V-05 | 教师全局读取未被收紧：课程、名册、教师列表、提交、申诉、成绩簿和导出只要求全局 teacher/admin | `courses/service.py:19-36,114-118`；`courses/router.py:150-205`；`submissions/router.py:161-185`；`appeals/router.py:63-116`；`grading/router.py:60-87,242-248`；`exports/service.py:20-24` |
| V-06 | 归档历史读取正常：学生可看 archived 的课程、已发布作业、进度、成绩和本人导出；draft 被拒 | `courses/service.py:77-82`；`assignments/rules.py:20-29`；`grading/router.py:332-353`；`exports/router.py:41-48`；测试 `test_m02_users_courses.py:904-1012` |
| V-07 | 名册导入业务统计满足 `total=processed+skipped`、`processed=createdCount+existing`；空白行不计入、重复学号在文件内只处理一次（但见 P2-03 的先后顺序缺陷） | `courses/router.py:355-446,497-507`；测试 `test_m02_users_courses.py:452-460,503-508,715-731,789-794` |
| V-08 | 名册导入预期业务冲突在写库前识别；整批一个事务；异常回滚；审计与导入在同一次 commit；唯一冲突分类为 409，其他完整性异常重新抛出 | `courses/router.py:365-496`；`shared/db_errors.py:14-23`；测试 `test_m02_users_courses.py:816-847` |
| V-09 | M02 数据库审计与业务写入通常同一 Session、同一 commit；审计插入或 commit 失败会使事务回滚 | `shared/audit.py:11-34`；`courses/router.py:89-98,242-251,296-309,463-482`；`test_m02_users_courses.py:816-840` |
| V-10 | 顺序执行下，归档后新建会话、提交、名册导入、新建作业均被拒绝；草稿可提前准备名册和教学内容 | `test_m02_users_courses.py:904-1044` |
| V-11 | 前端和后端 `canImportRoster` 语义一致；直接调用 API 不能绕过前端权限或导入模式 | `courses/service.py:58-74,121-142`；`ConsolePages.tsx:1350-1375`；测试 `test_m02_users_courses.py:587-606,800-811,1029-1040` |
| V-12 | 最后一名课程教师的顺序移除需要确认；同一课程行锁覆盖添加/移除彼此 | `courses/router.py:208-310`；测试 `test_m02_users_courses.py:607-619`（并发限制见 P0-04） |

## 4. P0 问题明细

### M02-P0-01 最后一名活跃管理员保护可被双管理员并发击穿

- 所属模块：系统角色/用户管理
- 严重程度：P0
- 结论分类：已证实存在问题（源码级并发交错，待 PostgreSQL 实机复现）
- 位置/函数：`administration/router.py:129-171` `admin_update_user`；`administration/service.py:44-54` `_active_admin_count`
- 当前数据流：锁定目标 `User` 行 → `_active_admin_count()` → 更新目标角色/启停 → 提交。没有被所有管理员变更共同获取的互斥锁。
- 形成条件：管理员 A、B 互相并发停用/降级。双方各自锁自己的目标行，都统计到 2 个活跃管理员并通过 `<=1` 检查，最终可同时提交为无活跃管理员。
- 测试证据：现有测试 `test_m02_users_courses.py:290-306` 仅覆盖单人自停用/自降级；M01 PostgreSQL 并发套件不覆盖管理员集合竞争。
- 修复建议：对管理员集合变更使用事务级 advisory lock 或锁定管理员 Role 行/全部活跃管理员并按固定顺序处理；锁内重新计数、校验、修改。
- 是否改数据库结构：否。

### M02-P0-02 系统 teacher 降级/停用后课程教师 Enrollment 残留，污染教师计数和最后教师保护

- 所属模块：用户角色、课程教师归属
- 严重程度：P0
- 结论分类：已证实存在问题（顺序接口探针已复现）
- 位置/函数：`administration/router.py:141-160`；`administration/service.py:57-72` `_replace_user_roles`；`models.py:67-74`；`courses/service.py:50-66`；`courses/router.py:280-288`
- 当前数据流：系统角色修改只改 `user_roles`，停用只改 `users.is_active`，都不处理 `enrollments.role=teacher`；`is_course_teacher()` 只看 Enrollment；最后教师计数只数 Enrollment。
- 形成条件：管理员顺序删除用户系统 teacher 角色或停用课程教师即可；无需并发。临时探针确认降级后 Enrollment 仍为 teacher。
- 影响：降级/停用教师不会被教师路由放行（`require_roles` 实时查系统角色），但会继续被算作课程负责教师。存在一个有效教师 + 一个幽灵教师时，可未经最后教师确认移除有效教师；课程最终无可用教师。降级为纯 student 后，残留 teacher Enrollment 还会让名册导入把此人判为 `existing_non_student_enrollment`。
- 测试证据：`test_m02_users_courses.py:157-306`、`536-667` 没有把角色修改/停用与课程 Enrollment 交叉验证；临时探针已证实。
- 修复建议：删除系统 teacher 角色时在同一事务中显式禁止并提示先处理课程教师关系，或按确认规则删除/转换课程教师关系并维护至少一名可用教师；停用是否保留关系需产品确认，但所有“可用教师/最后教师”统计必须同时要求 active 且系统含 teacher。`can_manage_roster()` 也应检查系统 teacher，避免 helper 非自包含。
- 是否改数据库结构：否。

### M02-P0-03 停用账号仍可被 API 分配为课程教师

- 所属模块：课程教师、用户停用
- 严重程度：P0
- 结论分类：已证实存在问题（临时接口探针已复现）
- 位置/函数：`courses/router.py:221-241` `add_course_teacher`
- 当前数据流：锁课程 → 查目标用户 → 只检查目标具有系统 teacher 角色 → 若没有 Enrollment 则插入 teacher Enrollment。未检查 `account.is_active`。
- 形成条件：目标账号已停用但保留 teacher 系统角色；管理员直接调用 API 或前端旧数据提交。探针确认返回 200，随后教师列表包含停用账号。
- 测试证据：已有测试只覆盖非教师系统和 student enrollment 冲突，没有 inactive 目标；临时探针已复现。
- 修复建议：锁目标用户后校验 active；前端候选过滤仅作展示辅助。若产品允许“预分配停用教师”，需明确写接口语义和最后教师计数口径。
- 是否改数据库结构：否。

### M02-P0-04 系统角色变更与课程教师分配/移除没有共同锁，可产生无系统教师身份的教师关系或绕过最后教师保护

- 所属模块：用户角色、课程教师并发
- 严重程度：P0
- 结论分类：已证实存在问题（源码级竞态，待 PostgreSQL 实机验证）
- 位置/函数：`courses/router.py:208-310`；`administration/router.py:129-160`；`administration/service.py:57-72`
- 当前数据流：课程教师添加/移除仅锁 Course，再到 UserRole 读取/插入 Enrollment；管理员角色修改仅锁 User，不锁 Course。
- 形成条件：
  1. T1 分配教师已读到系统 teacher；T2 删除其 teacher 角色并提交；T1 继续插入 Enrollment → 遗留无系统 teacher 的课程教师。
  2. 课程有 A、B 两教师；T1 移除 A 时统计 2 人无需确认；T2 同时把 B 降级；最终无可用教师，而 `lastTeacher` 为 false。
- 测试证据：`test_m02_users_courses.py:607-619` 只覆盖顺序最后教师移除；无 M02 PostgreSQL 并发测试。
- 修复建议：定义统一锁顺序（例如先 User 后 Course），教师增删在锁内重验角色/状态；角色变更需锁受影响 Course 并维护课程教师集合与最后可用教师。若允许降级搬空课程，应纳入显式确认。
- 是否改数据库结构：否。

### M02-P0-05 归档与实验会话 create/resume 存在检查后写入竞态

- 所属模块：课程生命周期、实验会话
- 严重程度：P0
- 结论分类：已证实存在问题（源码级竞态，待 PostgreSQL 实机验证）
- 位置/函数：`sessions/router.py:64-85,282-311`；`sessions/service.py:184-206,236-306`；`courses/router.py:108-129`
- 当前数据流：Router 调 `require_course_activity()` 读 Course 状态；create 随后只锁 User，重建 generation 后调用外部 `create_sandbox()`，最终提交；resume 的 ready/idle 分支直接签发终端票据。都不再检查 Course。
- 形成条件：T1 检查到 active；T2 archive 锁课程、改 archived、提交；T1 继续创建/恢复并提交。会话状态写入不要求课程行锁，归档只改 status，不停止旧会话。
- 测试证据：`test_m02_users_courses.py:1013-1018` 只验证归档完成后的顺序拒绝，没有并发或 resume 测试；M01 PostgreSQL 的 launch 测试只覆盖认证撤销。
- 修复建议：在最终创建/签票事务中对 Course 取得共享锁并复核 active，与归档的 `FOR UPDATE` 串行；若外部 create 在锁内执行，需评估长事务或失败时回收 sandbox 且不写 ready 会话。
- 是否改数据库结构：否。

### M02-P0-06 归档/停用与提交存在检查后外部快照竞态

- 所属模块：课程生命周期、提交
- 严重程度：P0
- 结论分类：已证实存在问题（源码级竞态，待 PostgreSQL 实机验证）
- 位置/函数：`submissions/router.py:45-95,96-136`；`services/snapshot_service.py:15-20`；`courses/router.py:141-147`
- 当前数据流：提交先检查 `require_course_activity()`，再调用外部 `capture_snapshot()`；外部返回后仅二次检查作业开放/截止时间，不重查课程、用户活跃或认证会话；之后锁 Workspace 插入 Submission/GradeRun 并提交。
- 形成条件：T1 与归档并发：T1 检查 active 后进入外部快照，T2 归档提交，T1 继续写提交。或管理员在 T1 快照期间停用 T1；T1 已通过入口且无后续 User 锁/认证复核，仍提交。
- 测试证据：`test_m02_users_courses.py:1019-1028` 只覆盖归档后的顺序提交，没有在途快照/停用竞态。
- 修复建议：外部快照完成后，在最终事务中获取 User 锁重验 active/AuthSession，并对 Course 加共享锁复核 active；失败则回滚并清理本次临时快照文件。不要只锁 Workspace。
- 是否改数据库结构：否。

### M02-P0-07 名册导入在 await 文件读取后不重验，可跨归档或执行者停用/降权提交

- 所属模块：名册导入、课程教师
- 严重程度：P0
- 结论分类：已证实存在问题（源码级竞态，待 PostgreSQL 实机验证）
- 位置/函数：`courses/router.py:313-330,388-447,463-492`
- 当前数据流：`await file.read()` 之前读取 Course、检查教师归属和角色，之后同步解析并写入 User/UserRole/Enrollment；无 Course/执行者 User 锁，无 await 后重验。
- 形成条件：T1 上传/读取被阻塞期间，T2 archive 课程或停用/降级执行者并撤销其认证会话；T1 文件读完后仍创建账号、授予 student 角色、写选课关系并提交。
- 测试证据：`test_m02_users_courses.py:1029-1033` 只覆盖归档后的顺序导入；`816-840` 只测异常回滚。
- 修复建议：先读取/解析文件；写事务开始锁执行者 User 与 Course，重验 active、系统角色、认证会话与课程状态后提交，或分批短事务重验；补归档/停用与慢上传的 PG 并发测试。
- 是否改数据库结构：否。

## 5. P1 问题明细

### M02-P1-01 题库新版本发布会自动修改已归档课程的作业题版本并创建新重判

- 所属模块：共享题库、课程生命周期、重判
- 严重程度：P1
- 结论分类：已证实存在问题
- 位置/函数：`questions/router.py:566-592` `publish_question_version`；`questions/service.py:64-135` `apply_question_version_to_published_assignments`
- 当前数据流：发布新题版本 → 查询所有 `Assignment.status=published` 且 `AssignmentQuestion.status=active` 且使用旧版本的作业题，不 join Course → 创建新 AssignmentQuestionVersion、切换 current_version_id、失效会话、调用 `enqueue_auto_regrade` 为历史提交创建新的 GradeRun。
- 形成条件：归档课程中的作业仍为 published 且作业题 active；教师/管理员发布共享题新版本。归档课程历史被改写并产生新评分任务。
- 测试证据：无；M02 生命周期测试只覆盖新建会话/提交/导入/作业创建被拒。
- 修复建议：级联查询 join Course，排除 archived；如产品要求自动升级归档课程，必须显式冻结成绩/区分历史版本，不作为自动行为。
- 是否改数据库结构：否。

### M02-P1-02 归档课程仍可产生新的重判、调分、申诉活动，状态闸门不一致

- 所属模块：成绩、申诉、课程生命周期
- 严重程度：P1
- 结论分类：已证实代码缺口；是否允许归档后人工处理属于设计决策，需要产品确认
- 位置/函数：
  - 人工重判 `grading/router.py:212-239`
  - 按题重判 `assignments/router.py:589-637`
  - 重判批次重试 `grading/router.py:434-538`
  - 申诉重判/处理 `appeals/router.py:119-163`
  - 人工调分 `grading/router.py:251-329`
  - 新建申诉 `appeals/router.py:24-59`
- 当前数据流：上述入口只校验全局 teacher/admin 或提交所有权，然后直接创建 GradeRun/GradeAdjustment/Appeal 或改变申诉状态；没有调用课程状态 helper，没有 Course 锁。
- 形成条件：对任意 archived 课程的成功提交/申诉直接调用相应 API。新提交会进入 worker 判分队列，改变归档历史数据流。
- 测试证据：无；归档测试未覆盖这些入口。
- 修复建议：统一在 `courses/service.py` 增加教学写规则并按产品口径在入口和 Service 调用；至少禁止题库自动发布影响 archived；若允许归档后人工纠错，明确允许的动作清单（例如只允许重判/调分，不允许新申诉），并通过同一 helper 实现和测试。
- 是否改数据库结构：否。

### M02-P1-03 归档与教学内容编辑/发布存在检查后写入竞态

- 所属模块：课程生命周期、作业管理
- 严重程度：P1
- 结论分类：已证实存在问题（源码级竞态，待 PG 验证）
- 位置/函数：`assignments/router.py:297-333,393-432,445-459,646-661,750-809`；课程归档 `courses/router.py:108-129`
- 当前数据流：创建作业、改日程、改题、加题、归档题目、发布作业均只在入口读 Course 调 `require_course_content_editable`；之后编辑并提交，不锁 Course、不在提交前重检。
- 形成条件：T1 读到 draft/active 后，T2 归档提交，T1 继续写入/发布。FK 插入不会与归档更新非键 status 的行锁冲突。
- 测试证据：无并发；M02 只测顺序归档后创建作业 409。
- 修复建议：与 P0-05/06/07 同样在最终事务对 Course 加共享锁并复核；建立统一 `require_course_writable` 事务检查。
- 是否改数据库结构：否。

### M02-P1-04 归档后既有容器的 compile/run/workspace/terminal 仍可继续，且没有统一状态语义

- 所属模块：实验会话、课程生命周期
- 严重程度：P1
- 结论分类：设计决策，需要产品确认；当前代码事实已证实
- 位置/函数：`sessions/router.py:102-112,139-259,334-393`；`sessions/service.py:159-206`
- 当前数据流：`_workbench_session()` 仅检查 session 所有者与 ready/idle；compile/workspace 写/reset/run 直接调用 agent；terminal enter/terminal-auth 只校验 ticket/session/user/session_epoch/AuthSession，不检查 Course.status 或选课关系。
- 形成条件：归档前已有 ready/idle 容器或未过期 ticket，归档后继续工作。当前归档不主动停止旧容器，所以这些入口继续可用。
- 测试证据：无；M02 测试只覆盖新建 session。
- 修复建议：产品先明确“归档后已有容器是否允许继续实验”。若只读历史，应禁止 compile/run/workspace 写/terminal；若允许继续，应在文档和测试中固定，并至少在题被移除/课程角色失效时阻断。不要只修改新建接口。
- 是否改数据库结构：否。

### M02-P1-05 会话恢复未校验作业题仍为 active

- 所属模块：实验会话、作业管理
- 严重程度：P1
- 结论分类：已证实存在问题
- 位置/函数：`sessions/router.py:282-311` `resume_session`；`sessions/service.py:159-206`
- 当前数据流：resume 校验 session 属于本人、状态、Assignment published，但没有检查 `AssignmentQuestion.status=="active"`；随后调用 `current_aqv()`（不检查 aq.status）并 `launch_or_resume_session()`，后者只锁用户/检查认证与作业开放时间。
- 形成条件：教师归档作业题后，学生持有该题历史 session 并调用 resume；仍可重建 generation/容器，并可继续运行。
- 测试证据：无；现有 `test_m02_users_courses.py` 不覆盖 resume；已有作业题归档测试不覆盖 session resume。
- 修复建议：在 resume 或统一的 `launch_or_resume_session()` 中检查 aq.status、assignment.status、course active、student enrollment；避免创建/resume 两条入口规则不一致。
- 是否改数据库结构：否。

### M02-P1-06 外部容器停止与数据库事务边界不一致，缺少可靠重试/清理闭环

- 所属模块：用户停用/角色变更、认证、会话
- 严重程度：P1
- 结论分类：已证实存在问题（现有测试证明部分行为）
- 位置/函数：`sessions/service.py:76-119` `terminate_user_sessions`；`administration/router.py:156-171`；`auth/router.py:412-425,458-466,507-525`；`worker.py:79-146`；`worker` 无 Outbox
- 当前数据流：
  - 停用/角色变化/重置/改密/logout-all 在数据库 commit 前调用 `stop_sandbox`/`disconnect_sandbox`；
  - stop 失败被吞掉，数据库仍撤销认证并提交；停止成功则 session 状态直接置 `terminated`；
  - worker reaper 只处理 ready/idle 且 900 秒空闲的会话，不按停用/撤销用户事件立即重试，也不会删除 `terminated` 会话的容器（停止成功为 terminated）。
- 形成条件：Agent stop 失败、后续审计/commit 失败、或成功停止后需要清理容器。可能造成容器已停而数据库回滚、容器未停但数据库已撤销认证、终止后的容器永久残留；没有持久化任务/Outbox。
- 测试证据：`tests/test_auth_flows.py:460-573` 成功路径；`:892-957` stop 失败后 session 仍 ready/instance running、epoch 已递增；无 commit 失败/真实 reaper 清理测试。
- 修复建议：优先 post-commit 执行外部清理或引入持久化 outbox；stop 成功后将状态置为 stopped 交 reaper 删除，或调用 delete；失败写审计/任务并重试；补齐 commit/audit 失败和容器清理测试。
- 是否改数据库结构：最小修复不改表；可靠重试建议新增 outbox/任务表。

### M02-P1-07 bootstrap 可向归档课程补 enrollment，名册 helper 与密码重置边界不统一

- 所属模块：bootstrap、课程生命周期、密码重置
- 严重程度：P1
- 结论分类：已证实存在问题（bootstrap）；部分为设计决策
- 位置/函数：`bootstrap.py:75-93` `ensure_enrollment`；`courses/service.py:58-74`；`auth/router.py:470-525`
- 当前数据流：
  - bootstrap 对已存在课程无条件 `ensure_enrollment` 教师和学生，不检查 Course.status，不写审计；重复部署可向 archived 课程补选课；
  - `can_manage_roster/require_course_roster_import` 只检查 Enrollment/admin，未检查系统 teacher（route 目前先 require_roles 兜底）；
  - 教师重置密码直接查询 `Enrollment.role=teacher`，不过滤 archived/draft 课程，不检查目标 active，不走课程 service。
- 形成条件：bootstrap 再执行到 archived 课程；或直接调用 helper 的其他未来入口；teacher 重置 archived/draft 课程学生。
- 测试证据：`test_bootstrap_credentials.py` 只测 active/draft；`test_password_reset.py` 不覆盖课程状态；M02 测试未覆盖 helper 被外部调用。
- 修复建议：bootstrap 对已存在 archived 课程只读/禁止补 enrollment（并补审计）；课程权限 helper 自包含系统角色检查；密码重置统一课程权限 helper 并明确归档/草稿策略。
- 是否改数据库结构：否。

### M02-P1-08 数据库缺少 role/status 的 CHECK 约束，且实际部署库未验证

- 所属模块：数据库约束、模型
- 严重程度：P1
- 结论分类：已证实为约束缺口；实际生产库是否一致待验证
- 位置/函数：`models.py:57-74`；`alembic/versions/4d03cdbc8955_init.py:36-44,101-111,135-142`；所有 migration 无 CheckConstraint
- 当前数据流：`Enrollment.role` 是任意 `String(16)`，`Course.status` 是任意 `String(32)`，`roles.code` 可插入额外角色；API 只写已知值，但数据库本身不能阻止错误角色/状态写入。`roles.code` 只 unique，不检查枚举。
- 形成条件：直接 SQL、未来代码路径、旧数据/迁移异常写入非法 role/status。当前 API 顺序路径不产生非法值；枚举扩展（TA 等）需要明确是否允许。
- 测试证据：M02 用 `Base.metadata.create_all`，没有 Alembic upgrade + PostgreSQL 约束插入测试；全量 PostgreSQL 并发测试跳过。
- 修复建议：对 `enrollments.role`（当前 student/teacher）、`courses.status`（draft/active/archived）增加 CHECK，除非确认未来课程角色可扩展；系统角色枚举应采用同一策略。增加临时 PostgreSQL 迁移+约束测试。是否修改数据库结构取决于产品是否确认枚举固定。
- 是否改数据库结构：是（需 Alembic 迁移；若扩展角色/状态则按产品口径调整）。

## 6. P2 / P3 问题明细

分类说明：P2-01 至 P2-07 为**已证实存在问题**；P2-08 为**设计决策/已记录的取舍**；P3-01、P3-03、P3-04 为**已证实一致性问题**；P3-02 为**设计决策，需要产品确认**。

| 编号 | 级别 | 模块/位置 | 当前数据流与形成条件 | 测试证据 | 修复建议 | DB 变更 |
|---|---|---|---|---|---|---|
| M02-P2-01 | P2 | 名册导入 `courses/router.py:334-343,365-485` `import_roster` | `reader.fieldnames` 在 try 外触发惰性解析；畸形表头/超字段上限的 `csv.Error` 未捕获，异常被 main.py:71-74 转 500，而不是文件级 400 invalid CSV。 | 现有测试只缺列/空文件 `test_m02_users_courses.py:529-533`，无畸形表头。 | 把表头读取/校验移入 try，捕获 csv.Error → 400；补数据行 csv.Error 回滚测试。 | 否 |
| M02-P2-02 | P2 | 名册导入 `courses/router.py:333` `import_roster` | `decode("utf-8-sig", errors="replace")` 将非法字节替换为 U+FFFD，可能静默写入/覆盖错误显示名，违反 UTF-8 契约。 | 只测 utf-8/utf-8-sig，无非法编码测试。 | 严格 decode，捕获 UnicodeDecodeError 返回 400；补 GBK/损坏字节测试。 | 否 |
| M02-P2-03 | P2 | 名册导入 `courses/router.py:377-386` `import_roster` | `seen_student_numbers.add()` 在缺姓名/超长校验前执行；同一学号首次为非法行时，后续合法行被记为重复而跳过。与“只处理第一次有效行”的预期不一致。 | 现有测试只覆盖先合法后重复。 | 先完成行级字段校验，再加入 seen/accepted；补先非法后合法用例。 | 否 |
| M02-P2-04 | P2 | 名册导入 `courses/router.py:313-330,365-482` `import_roster` | 路由是 `async def`，await 文件后同步 SQLAlchemy 查询/flush、Argon2 hash 大量账号，可能阻塞单 worker 事件循环，导致其他请求/healthz 延迟。 | 无负载测试。 | 改为同步路由由线程池执行，或把同步密码/DB 工作移出事件循环；补并发导入/健康检查压测。 | 否 |
| M02-P2-05 | P2 | 审计 `courses/router.py:405-481` `import_roster`；`shared/audit.py:11-34` `audit` | 导入审计每个成功行和汇总与业务同事务；但冲突行不入审计（仅响应/计数）、update_profile 不记录旧/新姓名、新建审计不含 displayName、每行 request_id 各自随机，不能完整追溯或按请求聚合。 | 既有测试只断言 roster.import 条数；异常回滚测试证明原子性；无字段/冲突审计断言。 | 审计记录前后 displayName、课程、用户；冲突原因/行号入汇总或逐行审计（不含密码）；统一 request_id。 | 否 |
| M02-P2-06 | P2 | 前端课程页 `ConsolePages.tsx:1006-1023,1174-1209,1494-1510` `CoursesPage.loadRoster/importRoster` | `loadRoster`/`importRoster` 无 requestId/AbortController，await 后不校验 selectedId；切课后旧响应可覆盖新课程名册/导入结果，一次性密码可能被误认为新课程。 | 无前端单测/E2E。 | 请求序号或 AbortController + 完成时校验选中课程；结果标注课程或导入期间禁止切课；补前端测试。 | 否 |
| M02-P2-07 | P2 | 名册导入 `courses/router.py:330-332` `import_roster` | 2 MB 上限在 `await file.read()` 整文件读入内存后检查；大文件先占内存，可能配合事件循环阻塞。 | 无超限上传测试。 | 读取 `limit+1`、检查 UploadFile.size 或流式处理，超限返回 400/413；补超限测试。 | 否 |
| M02-P2-08 | P2 | 名册导入/幂等 `http_idempotency.py:28-35,126-133`；`courses/router.py:402,482-507` `import_roster`；`api.ts:134-140` | 导入响应在 commit 后才返回；网络超时用户重试得到 `created=[]`，一次性初始密码无法恢复，只能管理员重置。这是已记录的凭据交付取舍。 | `test_auth_flows.py:750-807` 验证临时密码不缓存，重试不返回；无丢失响应恢复测试。 | 明确运维恢复流程；如需恢复需设计短 TTL 一次性凭据（可能涉及 DB 结构），否则接受现状并记录。 | 取决于方案 |

| 编号 | 级别 | 模块/位置/涉及函数 | 当前数据流与形成条件 | 测试证据 | 修复建议 | DB 变更 |
|---|---|---|---|---|---|---|
| M02-P3-01 | P3 | 前端课程页 `ConsolePages.tsx:1279-1281,1388-1409` `CoursesPage`；后端 `courses/router.py:158-174` `roster` | 课程页“已选课学生/名册人数”使用 `roster.length`，但 roster 返回全部 Enrollment 含 teacher；已分配教师的课程显示人数偏大、空态文案不一致。 | 无前端单测/E2E；后端测试 `test_m02_users_courses.py:396-400` 反而明确 teacher1 在 roster 中。 | 前端按 role=student 统计或改标签/后端单独返回学生名册并同步契约。 | 否 |
| M02-P3-02 | P3 | 课程状态 `courses/router.py:108-147` `_transition_course`；前端 `ConsolePages.tsx:1242-1253`；文档 | API 允许 draft 直接 archive（`_transition_course` 无来源状态限制），但前端只给 draft 启用、文档描述 draft→active→archived；同为合法能力但展示/规则不一致。 | 无该过渡专项测试；M02 测试只覆盖 active→archived。 | 产品确认是否允许 draft→archived；限制过渡或同步 UI/文档/测试。 | 否 |
| M02-P3-03 | P3 | 导入 API `courses/router.py:313-320` `import_roster`；`courses/schemas.py`；`ConsolePages.tsx:923-938` `RosterImportResult` | 导入无 response_model/请求 Typed Literal，OpenAPI 返回泛化 dict；前端手写响应类型，统计字段易漂移。 | `test_contract_routes.py` 只检查路径存在，不检查请求/响应 schema。 | 新增 Pydantic 请求/响应模型、Literal 模式、response_model，补契约测试/生成类型。 | 否 |
| M02-P3-04 | P3 | 文档 `docs/implementation/M02用户角色与课程修复记录-20261227.md` 统计样例 | 示例写 processed=90、createdCount=80、existing=5，违背 processed=createdCount+existing（应为85或existing=10）；代码实现本身满足恒等式。 | 无文档样例测试；代码统计测试 `test_m02_users_courses.py:452-460,503-508,715-731` 满足恒等式。 | 修正文档样例并加文档检查。 | 否 |

## 7. 测试覆盖与验收证据

- 全量 pytest：111 passed，21 skipped；M02 集成测试文件 `tests/test_m02_users_courses.py` 使用 SQLite 内存库与自建表，`with_for_update` 在 SQLite 被忽略。
- 真实 PostgreSQL 并发套件 `tests/postgres/test_m01_auth_concurrency.py` 未运行（TEST_DATABASE_URL 未设置），且只覆盖 M01 认证令牌/管理员停用与改角色对认证的影响，不覆盖 M02 Enrollment、课程教师、归档、名册、提交。
- 未覆盖的关键路径：停用/降级教师的课程 Enrollment、停用教师被分配、系统角色与课程教师锁交错、最后教师并发、归档与 session/submit/roster/content 并发、题目发布级联归档课程、归档后重判/申诉/调分、resume 的 aq.status、CSV 畸形表头/非法编码/超2MB、导入 PG 唯一冲突、审计字段。
- 本轮所有“待测试验证”项均为源码级交错或缺失，不得凭现有 SQLite 测试判定并发安全。

## 8. 冻结判断

**当前不建议进入 M02 冻结。** 关键阻塞为 P0-01 至 P0-07；即使忽略并发，P0-02/P0-03 已由临时探针证明课程教师关系/统计存在顺序一致性缺陷。P1-01（题库发布修改归档课程历史）和 P1-02/P1-03/P1-04 也说明归档生命周期没有覆盖下游写路径。详细验收清单见 `M02_FINAL_STATUS.md`，修复优先顺序见 `M02_RECOMMENDED_FIXES.md`，测试缺口见 `M02_TEST_GAPS.md`。
