# M02 Phase 1 设计：身份、系统角色与课程教师一致性

- 日期：2026-12-28
- 分支/基线：从 `M2` 快进到 `main` 的 `dbf57d5` 后实施
- 范围：仅审计报告中的 P0-A 子集（最后活跃管理员、教师系统角色与课程教师 Enrollment、停用教师分配、统一锁）
- 不在范围：课程归档/会话/提交/快照/名册导入（P0-B/C/D）、Outbox、全局 RBAC、CAP/性能优化

## 1. 现有入口与事务审查

### 1.1 能够改变活跃管理员数量的入口

| 入口 | 位置 | 当前锁 | 是否影响活跃 admin 数量 |
|---|---|---|---|
| 创建用户并携带 admin 角色 | `administration/router.py:67-119` `admin_create_user` | 无显式共享锁，仅 username 唯一检查/flush | 是：新增活跃管理员 |
| 为用户增加 admin 角色 | `administration/router.py:122-172` `admin_update_user` + `service.py:57-72` | 先锁目标 User，无共享 admin 锁 | 是 |
| 移除 admin 角色 | 同上 | 同上 | 是 |
| 停用管理员 | 同上 | 同上 | 是 |
| 启用管理员 | 同上 | 同上 | 是 |
| 管理员角色降级（admin→teacher/student） | 同上 | 同上 | 是 |

`_active_admin_count`（`administration/service.py:44-54`）只统计 `User.is_active=true` 且拥有 admin 角色的用户。当前校验和修改只在目标 User 行锁内完成，两个管理员可以各自锁不同目标行后同时通过 `<=1` 检查。现有 M01 的 `lock_user`/认证路径不提供跨管理员集合互斥。

### 1.2 教师系统角色与课程教师 Enrollment

- 系统角色：`user_roles` → `roles.code`。
- 课程教师：`enrollments.role="teacher"`；没有单独课程教师表。
- `admin_update_user` 当前只改 `users` 和 `user_roles`，不清 `enrollments`。
- `is_course_teacher()`（`courses/service.py:50-51`）只检查课程 Enrollment，不检查 User 是否存在、active、系统 teacher。
- `can_manage_roster()` / `require_course_roster_import()`（`courses/service.py:58-74`）只检查 admin 系统角色或课程 teacher Enrollment；前者未统一检查 User.active。
- `add_course_teacher`（`courses/router.py:208-252`）只锁 Course、检查系统 teacher，不检查目标 `User.is_active`，也不锁目标 User。
- `remove_course_teacher`（`courses/router.py:255-310`）先锁 Course，再删除课程教师 Enrollment；最后教师计数只数 Enrollment，不判断账号是否有效。
- 当前顺序 API 的新请求入口 `get_current_user` 已检查 `is_active` 和 AuthSession，`require_roles` 每次查实时系统角色。因此停用教师的新请求不能进入课程教师接口；但残留 Enrollment 会导致降级后的用户保留课程关系、最后教师计数失真，并且 bootstrap/helper 等非 route 路径可能绕过。

## 2. 统一锁协议

### 2.1 锁对象与获取顺序

采用两级明确协议，不新增表/字段：

1. **修改某用户系统角色/启停时先锁目标 User 行**（保持 M01 已有的用户会话序列化语义）。
2. **会改变活跃 admin 数量的操作，再锁 `admin` Role 行**（`Role.code='admin'`，`SELECT ... FOR UPDATE`）。
3. **涉及课程教师的操作：先锁目标 User 行，再按 `course_id` 升序锁 Course 行（单课程开始；未来多课程必须排序），最后处理 Enrollment。**
4. 不持有反向顺序：不在已持有 Course/Enrollment 锁时再获取 User 锁；不在已持有 admin Role 锁时去获取后续 Course 锁。

具体入口顺序：

| 操作 | 锁顺序 |
|---|---|
| 创建管理员（`admin_create_user` 且 roles 含 admin） | admin Role → 插入新 User/UserRole（新用户无既有 User 行） |
| 修改用户（`admin_update_user`，可能改 admin 数量） | 目标 User → admin Role → 计数/校验/修改 User/UserRole |
| 修改教师系统角色（降级/恢复） | 目标 User → 查询该用户全部 teacher Enrollment（有则拒绝降级）→ 更新 UserRole |
| 分配课程教师 | 目标 User → Course → 校验 active/系统 teacher/Enrollment → 写入 |
| 移除课程教师 | 目标 User → Course → 校验/统计其他有效教师 → 删除 Enrollment |
| M01 refresh/logout/password/user 锁路径 | 只使用 User（refresh token 行另按现有协议），不获取 admin Role/Course；与上述顺序兼容 |

### 2.2 为什么不会与 M01 死锁

- M01 认证/refresh/login/lock_user 只先获取 User（以及 refresh token/session 行），不获取 admin Role 或 Course。
- 新协议不会在持有 admin Role/Course 锁之后再请求 User 锁；唯一“持有 User 再等 admin Role/Course”的路径，与 M01 只持有 User 的路径不会形成环。
- 两个管理员并发互相停用/降级时，各自先锁目标 User，再竞争同一 admin Role；拿到 Role 的事务完成提交后，后到事务重新计数，不能同时通过最后管理员检查。
- 课程教师分配/移除与教师降级：双方都必须先取得目标 User；因此降级检查到 Enrollment 与分配/移除互斥。一个事务持有 User 时，另一事务不会在未持有 User 的情况下写该校教师 Enrollment。

### 2.3 管理员集合保护

- 所有会改变活跃 admin 数量的入口都必须获取 `admin` Role 行锁；在锁内重新执行 `_active_admin_count` 并做最后管理员判断。
- 创建管理员在插入前获取 admin Role 锁。
- 更新用户时，如果 `before.roles` 或 `new_roles` 含 admin，则在计数和角色变更前获取 admin Role 锁。
- 保留现有 `cannot deactivate your own account` 规则；同时保留“至少一个活跃管理员”。
- 锁定 admin Role 缺失时：没有 admin 角色则不改变/不创建 admin；按当前 `_active_admin_count=0` 的语义拒绝删除/停用最后一个 admin（或返回现有错误）。

### 2.4 教师系统角色与 Enrollment 规则

1. **停用教师不删除 Enrollment**：`is_active=false` 只改变账号状态；历史课程关系保留，历史作业/提交/成绩/课程不删除。
2. **停用教师不能执行课程教师权限**：所有教师权限判断必须同时满足：
   - User 存在且 `is_active=true`；
   - 用户有系统 `teacher` 角色（或 admin 走管理员权限）；
   - 目标课程存在该用户的 `Enrollment.role=teacher`。
3. **降级系统 teacher 前检查全部 teacher Enrollment**：存在任意 `Enrollment.role="teacher"`（含 archived 历史课程）则返回明确 409（或兼容业务错误；不改变响应字段），要求先移除课程教师关系，不修改系统角色、不删历史。
4. **移除全部课程教师关系后允许降级**：即目标无 teacher Enrollment 时，系统角色修改按现有流程成功。
5. **重新启用**：系统 teacher 角色仍存在且 Enrollment 保留的停用教师，重新启用后课程教师权限按有效判断恢复；若系统 teacher 已被降级，则不会恢复教师权限。该行为作为明确测试/文档规则，不静默清理历史关系。
6. **有效教师定义**：`User.active=true` + 系统 teacher 角色 + 目标课程 `Enrollment.role=teacher`。最后教师保护统计“除目标外仍有效的课程教师”数量；无效教师/停用教师不计入有效教师权限。
7. **历史数据保护**：任何流程都不能因为停用/降级/移除课程教师而删除 Assignment、Submission、GradeRun、成绩或审计；只允许删除/更新课程教师 Enrollment（按既定操作）。

### 2.5 课程教师分配校验

`POST /api/v1/courses/{course_id}/teachers` 在取得目标 User → Course 锁后依次验证：

- 目标 User 存在；
- 目标 User `is_active=true`；
- 目标具有系统 teacher 角色；
- Course 存在且未 archived；
- 同课程不存在 student Enrollment（否则 409，不转换）；
- 已有 teacher Enrollment 则幂等返回。

不能依赖前端“只列 active teacher”；API 必须独立校验。

### 2.6 最后教师移除

- 保留当前 `confirmRemoveLast` 语义和响应字段。
- 在目标 User → Course 锁内统计“除目标外的有效教师”：
  - 其他有效教师数量为 0，且未确认 → 409；
  - 已确认 → 删除目标课程教师 Enrollment；
  - 其他有效教师 >0 → 不需要确认。
- 该统计将降级/停用的“幽灵教师”排除；移除只删除 Enrollment，不改系统角色、不删历史数据。
- 当前 archived 课程禁止移除教师（P0-B 范围，不在本轮改动）；因此“已归档课程的唯一课程教师”会阻止系统 teacher 降级且无法通过当前移除接口处理。这是本轮的已知跨阶段边界，需在 P0-B/产品决策中解决，不在 Phase 1 擅自改 archived 规则。

## 3. API/数据库兼容性

- 不新增/修改数据库表或字段；不新增 Migration。
- 不改现有成功响应字段；新增一个业务拒绝分支（teacher 降级且存在课程教师关系返回 409，具体 detail 明确可读）。
- 停用教师仍会撤销现有 refresh/access 会话、停止容器（既有 M01 行为），但保留 Enrollment。
- 管理员锁依赖 `roles` 表存在 `admin` 行；当前 bootstrap/迁移均保证。若缺失，不新增角色行，只按现有数据语义处理。

## 4. 失败测试设计（先测试后修复）

新增 `tests/postgres/test_m02_phase1_concurrency.py`，复用 `tests/postgres` 的真实 PostgreSQL 16 fixture 与确定性机制：

- 使用独立 Session、线程/CommitGate/锁等待查询，不用 sleep 猜竞态。
- 先用当前未修改代码运行，保存失败证据；再实施最小修复并重跑同一测试。
- 并发场景：
  1. 两个管理员同时互相停用：至少保留一个活跃 admin；
  2. 两个管理员同时互相降级：至少保留一个活跃 admin；
  3. 管理员创建新 admin 与最后 admin 自降级/并发角色变更：锁内重新计数；
  4. 教师降级与课程教师分配（两种交错）：不能留下“无系统 teacher 角色的 teacher Enrollment”；
  5. 教师停用与课程教师分配（分配后/停用后交错）：不能产生停用目标的新教师关系；停用保留既有历史关系；
  6. 两个管理员同时移除两名课程教师（其中一个为最后有效教师）：保持至少一个有效教师/要求确认；
  7. 教师降级与最后课程教师移除：锁内按统一顺序串行，不能出现不一致状态。
- 顺序场景：
  - 停用教师保留 Enrollment、不能访问名册/课程教师权限；
  - 降级有 teacher Enrollment 的教师被 409 拒绝；
  - 删除全部课程教师 Enrollment 后允许降级；
  - 停用/无效教师不参与有效权限与最后教师判断；
  - 历史 Assignment/Submission/GradeRun 不被删除。

## 5. 实施边界与验收

- Phase 1.2 必须先完成失败测试并在真实 PostgreSQL 16 上确认失败原因；
- Phase 1.3 只修改身份/角色/课程教师一致性的最小代码；
- Phase 1.4 运行全部 `pytest -q -m postgres`；
- Phase 1.5 运行完整 M01/M02 回归与前端构建；
- Phase 1.6 检查无 Migration、数据库约束、工作区；输出 Phase 1 报告并停止，不进入 P0-B/C/D。
