# M02 P0 问题清单

- 审计基线：`M1` / `dbf57d57463304f58811527b3b8591bd4383e00c`
- 日期：2026-12-28
- 说明：本文件只列 P0；详细全局证据见 `M02_AUDIT_REPORT.md`。
- 结论：**7 个 P0 均未关闭，M02 不能冻结。**
- 现有运行证据：全量 `pytest -q` 为 `111 passed, 21 skipped`；M02 测试基于 SQLite 顺序调用；19 个 PostgreSQL 并发测试因 `TEST_DATABASE_URL` 未设置而跳过。另执行不入库的临时接口探针 1 项通过，复现了 P0-02、P0-03 的顺序行为。

## P0 总表

| 编号 | 结论 | 主题 | 是否已运行复现 | 修复是否需改表 |
|---|---|---|---|---|
| M02-P0-01 | 已证实存在问题（并发，待 PG 验证） | 最后活跃管理员可被双管理员并发移除 | 否 | 否 |
| M02-P0-02 | 已证实存在问题 | 系统 teacher 降级/停用后课程教师关系残留 | 是（临时探针） | 否 |
| M02-P0-03 | 已证实存在问题 | 停用账号可被分配为课程教师 | 是（临时探针） | 否 |
| M02-P0-04 | 已证实存在问题（并发，待 PG 验证） | 系统角色变更与课程教师增删无共同锁 | 否 | 否 |
| M02-P0-05 | 已证实存在问题（并发，待 PG 验证） | 归档与实验 create/resume 竞态 | 否 | 否 |
| M02-P0-06 | 已证实存在问题（并发，待 PG 验证） | 归档/停用与提交快照竞态 | 否 | 否 |
| M02-P0-07 | 已证实存在问题（并发，待 PG 验证） | 归档/停用与名册导入竞态 | 否 | 否 |

---

## M02-P0-01 最后一名活跃管理员保护可被并发击穿

- 所属模块：系统角色 / 用户管理
- 严重程度：P0
- 涉及文件和函数：`services/api/app/modules/administration/router.py:129-171` `admin_update_user`；`services/api/app/modules/administration/service.py:44-54` `_active_admin_count`；`services/api/app/security.py:239-244` `require_roles`
- 当前实际数据流：请求入口实时查询系统角色 → 锁目标 `User` 行 → `_active_admin_count()`（只数 active 且 admin 角色）→ 修改目标角色/启停 → 审计 → commit。没有跨管理员的共同互斥对象。
- 问题形成条件：存在两个活跃管理员 A、B。A 请求停用/降级 B，同时 B 请求停用/降级 A；双方各自锁不同的 User 行并都统计到 2 个活跃管理员，均通过 `<=1` 检查，随后均提交，最终可能 0 个活跃管理员。禁止“停用自己”不阻止双方互相操作。
- 真实测试证据：没有。`tests/test_m02_users_courses.py:290-306` 只覆盖单请求下最后管理员自降级/自停用；`tests/postgres/test_m01_auth_concurrency.py` 只覆盖认证刷新/会话撤销，不覆盖管理员数量。
- 修复建议：管理员集合变更使用事务内全局锁（固定 key 的 PostgreSQL advisory lock，或先锁管理员 Role 行/全部活跃管理员并按固定顺序），锁后再统计、验证、更新。补双方互相停用/降级的 PG 并发测试。
- 是否需修改数据库结构：否。

## M02-P0-02 系统 teacher 降级或停用后课程教师 Enrollment 残留

- 所属模块：用户角色 / 课程教师
- 严重程度：P0
- 涉及文件和函数：`administration/router.py:141-160` `admin_update_user`；`administration/service.py:57-72` `_replace_user_roles`；`models.py:67-74` `Enrollment`；`courses/service.py:50-74` `is_course_teacher/can_manage_roster/require_course_roster_import`；`courses/router.py:280-288` `remove_course_teacher`
- 当前实际数据流：管理员修改角色只增删 `user_roles`；停用只改 `users.is_active`；两者都不修改 `enrollments.role=teacher`。`is_course_teacher()` 只按 Enrollment 判断；最后教师统计只 `count(Enrollment.role=teacher)`。
- 问题形成条件：管理员顺序删除 teacher 系统角色或停用课程教师。临时接口探针确认：课程教师被 PATCH 成 student 后，其 `Enrollment.role` 仍为 teacher，`GET /courses/{id}/teachers` 仍返回该账号且 `systemRoles=["student"]`。
- 影响：降级教师不能通过 `require_roles("teacher","admin")`，但残留 Enrollment 仍被计入课程教师数。有一个有效教师 + 一个降级/停用教师时，移除有效教师时计数为 2，不需要最后教师确认，最终没有可用课程教师。残留 teacher Enrollment 还会阻止该学号通过名册导入成为课程学生（被判定 `existing_non_student_enrollment`）。仅停用后重新启用时，旧课程关系会恢复；是否预期需产品确认。
- 真实测试证据：临时探针已复现；仓库测试无交叉覆盖（`test_m02_users_courses.py:157-306` 角色修改目标没有课程 Enrollment，`:536-667` 课程教师测试没有降级/停用）。
- 修复建议：在删除系统 teacher 角色/停用的同一事务内，显式禁止并提示先处理课程关系，或按确认规则删除/转换课程教师 Enrollment 并执行“至少一名可用教师”保护；最后教师统计改为 Enrollment.teacher + User.active + 系统 teacher 三者同时满足；helper 自包含系统角色检查。
- 是否需修改数据库结构：否。

## M02-P0-03 停用账号仍可被分配为课程教师

- 所属模块：课程教师 / 用户启停
- 严重程度：P0
- 涉及文件和函数：`courses/router.py:221-241` `add_course_teacher`
- 当前实际数据流：管理员锁 Course → 读取目标 User → 检查存在且系统角色含 teacher → 查询/插入 Enrollment。不检查 `account.is_active`。
- 问题形成条件：目标已停用但保留系统 teacher 角色，管理员通过 API 分配。临时探针确认返回 200，之后课程教师列表含停用账号；该账号重新启用后会直接获得课程教师权限。
- 真实测试证据：临时探针已复现；仓库测试无 inactive 教师分配用例；`test_m02_users_courses.py` 只测系统非教师和 student Enrollment 冲突。
- 修复建议：锁目标 User 后校验 active；前端筛选停用教师仅作为展示辅助；如果产品允许预分配停用教师，必须明确最后教师计数与重新启用策略，并加测试。
- 是否需修改数据库结构：否。

## M02-P0-04 系统角色变更与课程教师增删无共同锁，可绕过最后教师保护

- 所属模块：用户角色 / 课程教师并发
- 严重程度：P0
- 涉及文件和函数：`courses/router.py:208-310` `add_course_teacher/remove_course_teacher`；`administration/router.py:129-160` `admin_update_user`；`administration/service.py:57-72` `_replace_user_roles`
- 当前实际数据流：课程教师增删只锁 Course 行；系统角色修改只锁 User 行；无共同锁、无事务内联动。
- 问题形成条件：
  1. T1 添加教师读到目标仍是系统 teacher，T2 删除其 teacher 角色并提交，T1 继续插入 Enrollment → 留下没有系统 teacher 的课程教师。
  2. 课程有 A、B 两名教师；T1 移除 A 统计到 2 人、无需确认后删除；T2 同时把 B 降级；最终无可用教师，而 T1 的 `lastTeacher=false`。
- 真实测试证据：无真实并发测试；单线程最后教师测试 `test_m02_users_courses.py:607-619` 不能证明交错安全；M01 PG 套件不覆盖课程教师。
- 修复建议：定义固定锁顺序（例如 User → 受影响 Course，多课程按 id 排序），教师增删在取得课程锁后再锁目标 User 并重新验证；角色变更获取受影响 Course 锁并维护可用教师集合/确认。
- 是否需修改数据库结构：否。

## M02-P0-05 归档与实验 create/resume 存在检查后写入竞态

- 所属模块：课程生命周期 / 实验会话
- 严重程度：P0
- 涉及文件和函数：`sessions/router.py:64-85,282-311` `create_session/resume_session`；`sessions/service.py:159-206,236-306` `launch_or_resume_session`；`courses/router.py:108-129` `_transition_course`
- 当前实际数据流：路由调用 `require_course_activity()` 读 Course 状态，随后 create 只锁 User、检查 AuthSession，再创建 generation/调用外部 `create_sandbox()` 并提交；resume 的 ready/idle 分支直接签发票据；内部不再检查 Course。
- 问题形成条件：T1 在状态检查时读到 active；T2 archive 锁 Course、改 archived、提交；T1 继续外部创建/恢复并提交会话，归档后仍出现新/恢复会话。归档只改状态，不终止旧会话。
- 真实测试证据：无并发；`test_m02_users_courses.py:1013-1018` 仅测归档完成后的顺序拒绝；M01 PostgreSQL launch 并发只覆盖认证撤销。
- 修复建议：在最终会话写入/签票据事务中对 Course 获取共享行锁并复核 active，与归档 `FOR UPDATE` 串行；如果外部 create 在锁内执行，需评估长事务，或在外部完成后复核、失败时回收 sandbox 不提交 ready。
- 是否需修改数据库结构：否。

## M02-P0-06 归档/停用与作业提交存在检查后外部快照竞态

- 所属模块：课程生命周期 / 提交
- 严重程度：P0
- 涉及文件和函数：`submissions/router.py:45-95,96-136` `submit`；`services/snapshot_service.py:15-20`；`courses/router.py:141-147` `archive_course`
- 当前实际数据流：提交调用 `require_course_activity()` → 外部 `capture_snapshot()` → 只重查作业开放/截止时间 → 锁 Workspace → 写 Snap/Submission/GradeRun → commit。不重查 Course、User.active 或 AuthSession。
- 问题形成条件：T1 检查 active 后进入慢快照，T2 归档提交（或停用/撤销 T1 会话并提交），T1 继续写 Submission/GradeRun 并提交。Workspace 锁不阻止归档或停用。
- 真实测试证据：无并发；`test_m02_users_courses.py:1019-1028` 只测归档后的顺序提交；M01 不覆盖提交。
- 修复建议：外部快照完成后，在最终数据库事务中锁 User 复核 active/AuthSession，并对 Course 加共享锁复核 active；失败回滚并清理本次临时快照文件；不要只依赖 Workspace 锁。
- 是否需修改数据库结构：否。

## M02-P0-07 名册导入在 await 文件读取后不重验，可跨归档/停用/降权提交

- 所属模块：名册导入 / 课程教师
- 严重程度：P0
- 涉及文件和函数：`courses/router.py:313-330,388-447,463-492` `import_roster`
- 当前实际数据流：`await file.read()` 前完成课程读取、`require_course_roster_import()`、角色查询；之后同步解析 CSV、创建 User/UserRole/Enrollment、写审计并提交。无 Course/执行者 User 锁，无 await 后重验。
- 问题形成条件：T1 上传/读取阻塞期间，T2 归档课程，或停用/降级执行者并撤销其认证会话；T1 读完后仍可创建学生账号、发初始密码、写 student 角色/Enrollment 并 commit。
- 真实测试证据：无并发；`test_m02_users_courses.py:1029-1033` 只测归档后顺序导入；`:816-840` 只测异常回滚。
- 修复建议：先读取/解析文件；写事务开始锁执行者 User 与 Course，重验 active、系统角色、认证会话、课程未归档后提交；或拆成短事务逐批重新鉴权。补慢上传与归档/停用并发 PG 测试。
- 是否需修改数据库结构：否。

---

## 已核实的 P0 正确边界

1. **数据库唯一约束**：`Enrollment(course_id,user_id)` 唯一约束同时存在于模型与初始迁移，未发现后续迁移删除；同一课程不能同时存在 student 和 teacher 两条 Enrollment。证据：`models.py:67-74`、`alembic/versions/4d03cdbc8955_init.py:101-111`。但实际部署库/SQLite 测试建表未验证 Alembic 落地一致性，见测试缺口。
2. **新请求认证后的停用/降权**：`get_current_user` 每次查数据库的 `is_active` 和 AuthSession，`require_roles` 每次重查实时系统角色，所以完全停用/降权后的新请求会被 401/403。证据：`security.py:157-200,239-244`。这不覆盖已通过入口、阻塞在 await/外部调用中的在途请求（P0-04 至 P0-07）。
3. **HTTP 名册写入课程归属**：管理员或本课程 `teacher` Enrollment 才可导入；全局 teacher 非负责课程返回 403；学生返回 403。证据：`courses/router.py:313-324`、`courses/service.py:69-74`；测试 `test_m02_users_courses.py:587-606`。
4. **同一课程 final-teacher add/remove 互相锁**：二者都先 `Course.with_for_update()`，且锁顺序一致（Course → Enrollment）；只考虑这两条路径时能串行。限制：系统角色变更不拿该锁，且“可用教师”统计有 P0-02 缺陷。证据：`courses/router.py:216,263`。没有 PG 实机测试。

## P0 关闭标准

- 上述 7 项全部有代码修复或产品书面决策；
- P0-01/04/05/06/07 在临时 PostgreSQL 16 上运行并发测试通过（不能只在 SQLite）；
- 停用/降级/重新启用、停用目标分配教师、最后教师并发、归档与 session/submission/roster 交错均有回归测试；
- 关闭后重新跑全量 pytest、前端构建，并确认无新增回归。
