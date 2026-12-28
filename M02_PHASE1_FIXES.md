# M02 Phase 1 修复实施记录

- 基线分支：`M2`（已快进到 `main` / `dbf57d57463304f58811527b3b8591bd4383e00c`）
- 本轮范围：仅身份、系统角色、课程教师关系一致性（P0-A）
- 结论：实现完成；新增真实 PostgreSQL 16.2 测试全部通过，全量回归通过；无数据库结构变更。

## 1. 修改前失败证据

在未修改业务代码前，新增 `tests/postgres/test_m02_phase1_concurrency.py`，使用真实 PostgreSQL 16.2 + CommitGate/行锁等待：

```text
TEST_DATABASE_URL=postgresql+psycopg2://postgres@127.0.0.1:55432/ospilot_test
REQUIRE_POSTGRES_TESTS=1
pytest -q tests/postgres/test_m02_phase1_concurrency.py

10 failed, 3 passed
```

关键失败：

- 两名管理员并发互相停用/降级：第二个请求在旧代码中仍返回 200，最终活跃 admin 数为 0。
- 管理员创建/授予 admin 角色与最后管理员自降级并发：旧代码因看不到未提交新 admin 而错误返回 400（缺少共同 admin 锁）。
- 教师降级与课程教师分配两种交错：两个请求均成功，最终出现“系统角色不是 teacher 但课程 Enrollment=teacher”的非法状态。
- 教师停用先提交后，分配教师请求仍成功写入停用教师的课程教师 Enrollment。
- 停用教师的 `can_manage_roster()` 仍返回 True。
- 有课程教师关系的教师被降级仍返回 200，未拒绝。
- 课程存在“一个启用教师 + 一个停用教师”时，移除启用教师未要求最后教师确认，`lastTeacher=false`。

3 个已通过的基线测试：分配先提交后停用保留历史 Enrollment、两管理员并发移除两名教师（旧 Course 锁已能保护移除之间）、移除最后教师与降级最终状态。

## 2. 修改文件与原因

### 2.1 `services/api/app/modules/administration/service.py`

新增：

```python
def lock_admin_role(db: Session) -> Role | None:
    return db.query(Role).filter(Role.code == "admin").with_for_update().first()
```

原因：

- 所有能改变活跃管理员集合的事务必须竞争同一数据库互斥物。
- 选择既有 `roles.code='admin'` 行，而不是新表/新字段；不改变数据库结构。
- 在取得 Role 行锁后，事务内的 `_active_admin_count()` 和角色/启停写操作才能看到前序事务提交结果。

### 2.2 `services/api/app/modules/administration/router.py`

#### 创建用户 `admin_create_user`

- 当 `roles` 包含 `admin` 时，在 `db.add(user)` 之前调用 `lock_admin_role(db)`。
- 先完成密码哈希等计算再取锁，缩短 admin Role 锁持有时间；锁内插入新用户、UserRole、审计并提交。
- 无 admin 角色的普通用户创建不需要 admin 集合锁。

#### 修改用户 `admin_update_user`

- 保留原有目标 `User` 行 `FOR UPDATE`（M01 认证状态序列化依赖）。
- 当 `before.roles` 或 `new_roles` 包含 `admin` 时，在最后管理员计数和角色变更前获取 `lock_admin_role(db)`。
- 覆盖创建管理员、增加 admin 角色、移除 admin 角色、停用管理员、启用管理员、admin 降级。
- 保留禁止管理员停用自己的规则。
- 在最后活跃管理员判断前完成锁内重新统计。

#### 教师系统角色降级保护

- 仅当系统角色修改会移除 `teacher`（`teacher` 在旧角色集合且不在新集合）时执行检查。
- 查询该用户全部 `Enrollment.role="teacher"`（不按课程状态过滤），存在则返回 `409`：
  `cannot remove the teacher role while the user is assigned as a course teacher; remove all course teacher assignments first`
- 不修改该用户角色、不删除任何 Enrollment/课程历史数据。
- 停用教师不等同于降级：`isActive=false` 且 teacher 角色保留时允许；Enrollment 不被删除。
- 降级被拒绝发生在任何修改/flush 之前。

### 2.3 `services/api/app/modules/courses/service.py`

#### 有效教师判断

- `is_course_teacher()` 从“仅看 Enrollment”改为同时要求：
  1. User 存在；
  2. `is_active=true`；
  3. 拥有系统 `teacher` 角色；
  4. 存在目标课程 `Enrollment.role=teacher`。
- `is_admin()` 同样要求 User 存在且启用。
- `can_manage_roster()`/`require_course_roster_import()` 使用上述有效判断；archived 继续拒绝新增名册。
- 这样停用教师、被降级教师、只有历史残留 Enrollment 的用户都不能通过 helper 获得课程教师权限；不依赖调用方 route 的兜底。

#### 有效教师计数

新增 `count_effective_course_teachers(db, course_id, exclude_user_id=None)`：

- join Enrollment + UserRole + Role；
- 过滤 `Enrollment.role=teacher`、`User.is_active=true`、`Role.code=teacher`；
- 支持排除本次移除目标，返回 distinct User 数。

### 2.4 `services/api/app/modules/courses/router.py`

#### 分配课程教师 `add_course_teacher`

- 统一锁顺序：**目标 User `FOR UPDATE` → Course `FOR UPDATE` → Enrollment**。
- 在锁内校验：目标存在、Course 存在且未 archived、目标 `is_active=true`、目标有系统 teacher、Enrollment student 冲突 409、已有 teacher Enrollment 幂等返回。
- 新增拒绝：停用目标 `400 target user is inactive`；不依赖前端候选过滤。

#### 移除课程教师 `remove_course_teacher`

- 先锁目标 User，再锁 Course（与分配一致，避免“分配/降级”反转锁顺序）。
- 保留 course archived 拒绝、student 不自动转换、只删除 Enrollment、不改系统角色/历史数据。
- 最后教师判定从“所有 Enrollment.role=teacher 数量”改为：
  `count_effective_course_teachers(db, course.id, exclude_user_id=teacher_id) == 0`
- 即只有“除目标外的有效教师”为 0 才要求 `confirmRemoveLast=true`；停用/降级/无系统 teacher 的无效关系不再被计入可用教师保护。
- 响应字段不变，`lastTeacher` 语义变为“本次移除后无其他有效教师”。

### 2.5 测试文件

新增 `tests/postgres/test_m02_phase1_concurrency.py`（13 个测试）：
- 全部使用真实 PostgreSQL 16 fixture（`tests/postgres/conftest.py`），不使用 SQLite；
- 竞争请求各用独立 SQLAlchemy Session/TestClient；
- 第一个事务由 CommitGate 停在真实 COMMIT 前，保持行锁；
- 第二个请求由 PostgreSQL 自然阻塞或完成，辅助函数轮询 `pg_stat_activity`/`pg_locks` 确认阻塞/完成，不用 sleep 猜测谁先执行；
- 测试覆盖管理员互停、互降级、创建/授予 admin 与最后 admin 自降级、教师降级/停用与分配、两管理员移除教师、教师降级与最后教师移除、停用权限/历史关系/降级拒绝/有效教师计数。

## 3. 锁顺序与 M01 兼容性

| 路径 | 锁顺序 |
|---|---|
| 创建管理员 | admin Role → 插入新 User/UserRole |
| 修改 admin 相关用户 | 目标 User → admin Role → 计数/修改 |
| 教师降级检查 | 目标 User → 查询全部 teacher Enrollment → 拒绝或改 UserRole |
| 分配课程教师 | 目标 User → Course → Enrollment |
| 移除课程教师 | 目标 User → Course → Enrollment |
| M01 认证 refresh/logout/login/password | User（及现有 refresh/session 行） |

- 新路径不会先持有 admin Role 或 Course 再去等待 User（创建管理员只插入新 User，不等待既有 User）。
- M01 不获取 admin Role/Course，因此不会形成 `User → Role/Course → User` 的锁环。
- 验证：全部 PostgreSQL 并发测试 32 个通过（M01 19 + M02 Phase 1 13），未出现死锁/超时。

## 4. API 与数据库兼容性

- 无新增/修改表、字段、Migration。
- 响应 schema 不变。
- 新增业务拒绝行为：
  - 有课程教师 Enrollment 的用户被移除系统 teacher 角色 → 409；
  - 停用账号被分配课程教师 → 400（旧代码错误地允许）。
- 停用教师保留 Enrollment 历史；不删除课程、作业、提交、成绩、审计。
- 管理员自停用规则保持不变。

## 5. 本轮未处理 / 已知边界

- 未处理 P0-B（归档与 session/submission/roster/教学内容的检查后写入竞态）。
- 未处理 P0-C/P0-D、P1-01 题库发布级联归档课程、P1-02 归档后重评/申诉、P1-06 容器事务/Outbox、P1-08 DB CHECK 等。
- 已归档课程的唯一课程教师：[现有业务规则] archived 课程禁止移除课程教师，而 Phase 1 要求降级前移除全部 teacher Enrollment。因此管理员对“仅剩 archived 课程教师关系”的用户降级时会先被 409 拒绝，必须恢复课程/按未来 P0-B 决策处理。本轮不改 archived 生命周期规则。
- `bootstrap` 的初始化写入路径未纳入请求期行锁协议；其职责/并发不属于本轮 API Phase 1（仍属于审计 P1-07）。正常 bootstrap 只在部署初始化运行，不改变 API 的序列化结论。
- 除教师/管理员权限 helper 外，全局 teacher 读取语义不变（按设计仍可读全部课程/名册）。
