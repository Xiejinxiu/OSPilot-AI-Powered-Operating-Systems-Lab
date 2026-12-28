# M02 Phase 2A 设计审计（只读）

- 审计日期：2026-12-28
- 代码基线：`M2` / `ea6fb8f4f41a5fd686692067c468265c1ce81ff4`
- 依据：[M02 Phase 2 产品决策记录](M02_PHASE2_DECISION_RECORD.md)（DEC-01～DEC-08 已确认）
- 审计性质：只读设计审计；未修改业务代码、测试、Migration，未启动 PostgreSQL，未提交。
- 审计结论：**设计可行，未发现违反已确认决策的阻断性技术缺陷；建议按本报告设计实施，但编码前须先确认 Q-01（是否把 `admin_create_user` 纳入 2A 最小 final-auth 范围）。**
- 当前状态仍为：**Phase 2A 未实施。** 本报告通过设计审计不等于已批准开始编码。

## 1. 审计范围

### 1.1 已确认的 2A 范围

- 新增 User 排序锁、Course 锁与 final-auth helpers。
- 对 Phase 1 的 `admin_update_user`、`add_course_teacher`、`remove_course_teacher` 做最小 actor final-auth 接入。
- 对 `assignment create`（`POST /api/v1/teacher/assignments`）做唯一垂直切片：actor User 锁 + final-auth + Course `FOR SHARE` + 最终课程状态检查。
- 真实 PostgreSQL 验收；保留 M01、M02 Phase 1 既有语义和测试。

### 1.2 明确不在 2A

- DEC-01/DEC-08 的教师降级/课程恢复规则（属于 2B；2A 不改变 Phase 1 现有“检查全部 teacher Enrollment”的降级行为）。
- DEC-02/DEC-04 的全部归档内容/评分/申诉闸门（属于 2B）。
- DEC-06 与 2C 导入加固（属于 2C）。
- DEC-05 的 cleanup task、worker、重试和 Migration（属于 2D；2A 不新增 Migration）。
- 全部其他业务入口的 final-auth、M01 状态机改动、全局 RBAC、前端改造。

## 2. 现状审计证据

### 2.1 认证与角色事实源

- `get_current_user()` 校验 token 类型、`User.is_active`、AuthSession 的 `jti/user_id/revoked_at/expires_at`，并把 `access_jti` 写入 `request.state.access_jti`（`services/api/app/security.py:157-200`）。
- `require_roles()` 在入口查询当前系统角色（`security.py:239-245`）；`current_role_set()` 每次查询数据库（`security.py:249-250`）。
- 但路由得到的 `actor` 是入口查询时加载的 ORM 对象；等待锁之后不能信任其缓存状态。Final-auth 必须执行 fresh query 并重新查询角色。
- `get_active_auth_session()` 读取未撤销且未过期的 AuthSession（`security.py:217-236`），可用于最终事务内复核。
- M01 会改变认证状态的关键路径（logout/logout-all、改密、管理员改用户/重置密码）先持有目标 `users` 行锁，再撤销 RefreshToken/AuthSession（例如 `auth/router.py:285-359,450-465`，`administration/router.py:133-184`）。
- 因此 final-auth 可以在持有 actor User 锁后读取 AuthSession，而不需要再锁 AuthSession；不会引入 M01 的 `User → RefreshToken → AuthSession` 反向锁序。

### 2.2 Phase 1 三个入口的现状

| 入口 | 当前锁/授权 | 2A 缺口 |
|---|---|---|
| `admin_update_user`（`administration/router.py:126-196`） | 先锁目标 User；admin 集合变化再锁 admin Role；Actor 仅有入口 `require_roles("admin")`。 | actor 未锁、未 final-auth；actor 被并发停用/降权/撤销会话后仍可能提交。 |
| `add_course_teacher`（`courses/router.py:209-255`） | 锁目标 User → Course → Enrollment；入口要求 admin。 | actor 未锁、未 final-auth。 |
| `remove_course_teacher`（`courses/router.py:258-310`） | 锁目标 User → Course → Enrollment；入口要求 admin。 | actor 未锁、未 final-auth。 |
| `admin_create_user`（`administration/router.py:67-123`） | 无 actor 锁；若创建 admin 则在插入前锁 admin Role。 | 未在 DEC-07 明确列出的三个入口中；同样缺少 actor final-auth，见 Q-01。 |

当前 Phase 1 的“目标 User 先于 Course”顺序与 DEC-07 的“所有涉及 User 按 ID 排序”在单目标场景兼容；加入 actor 后，必须把 actor 与 target 一并排序，不能先单独锁 actor 再锁 target。

### 2.3 垂直切片 `assignment create`

- 路由：`POST /api/v1/teacher/assignments`（`assignments/router.py:297-342`）。
- 当前权限：`require_roles("teacher","admin")`；课程可编辑 `require_course_content_editable(course)`；随后创建 draft Assignment、写审计、提交。
- 该路径没有外部 Agent/容器调用，属于已批准的“无外部副作用普通课程写入口”。
- 当前代码没有在写事务中锁 actor User 或 Course，存在“入口校验后课程被归档仍写入”的竞态。
- 当前及项目 v1.5 基线为**教师/管理员全局教学权限**：内容创建不要求本课程 `Enrollment.role=teacher`；课程教师关系用于负责课程/名册导入等边界，不是本切片的写入门槛。**2A 不得在 final-auth 中悄然增加“必须课程教师 Enrollment”的规则**；若产品要改变教学内容权限，必须另开决策。
- `assignment create` 只要求课程为 `draft` 或 `active`；归档返回 409。新建 Assignment 默认 `status="draft"`，审计与业务写入同一事务。

### 2.4 外部资源与 Migration

- `assignment create` 无外部副作用，可在同一数据库事务内完成全部工作。
- Phase 1/2A 不新增表、字段或索引；cleanup 表属于 DEC-05 / 2D，不得在 2A 创建。
- 本机 SQLAlchemy PostgreSQL 方言静态编译已验证：
  - `.with_for_update()` → `FOR UPDATE`
  - `.with_for_update(read=True)` → `FOR SHARE`
  - User/Course 的锁表达式可正常编译；实施时测试必须锁定实际 SQL 语义，不能只凭 ORM 参数名猜测。

## 3. 建议的 2A helper 设计

建议新增独立模块 `services/api/app/concurrency.py`（具体文件名可在实施前评审，但职责应独立，避免把 final-auth 混入课程业务判断）。该模块不访问外部服务、不做 HTTP 错误映射以外的业务写入。

### 3.1 User 排序锁 helper

建议签名：

```python
def lock_users_in_order(db: Session, user_ids: Iterable[UUID]) -> dict[UUID, User]:
    ...
```

约束：

- 对 user_ids 去重、按 UUID 升序排序，逐个执行 `SELECT ... FOR UPDATE`；不按传入顺序锁，不发一条非确定顺序的批量锁查询。
- 查询必须带 `populate_existing()`，返回已锁的 fresh User；不得返回入口依赖缓存的旧对象。
- 不存在的 ID 不创建虚拟行（新用户无行可锁）；调用方按返回/数据库查询判断 404。
- Actor 与 target（以及未来多目标用户）必须在同一 helper 调用中排序，**禁止先单独锁 actor 再调用一次锁 target**。
- 新用户插入不参与排序锁；其并发唯一性依赖 `users.username` 唯一约束。

### 3.2 Course 锁 helper

建议签名：

```python
def lock_courses_in_order(
    db: Session,
    course_ids: Iterable[UUID],
    *,
    exclusive: bool = False,
) -> dict[UUID, Course]:
    ...
```

约束：

- course_ids 去重、按 UUID 升序排序，逐个查询并锁；多课程路径也必须排序（为 2B 留出兼容性，不在 2A 实施多课程业务）。
- 普通课程写使用 `with_for_update(read=True)`（实际 SQL `FOR SHARE`）；归档/恢复、教师管理/后续名册导入使用 `with_for_update()`（`FOR UPDATE`）。
- 必须 `populate_existing()`；最终状态检查必须在取得锁后的 fresh Course 上执行。
- 不得用 `FOR KEY SHARE` 代替 `FOR SHARE`；不得将 `.with_for_update(key_share=True)` 误当作 `FOR SHARE`。

### 3.3 Final-auth helper

建议职责：

```python
def require_final_actor(
    db: Session,
    *,
    actor_id: UUID,
    access_jti: str,
    allowed_roles: set[str],
) -> User:
    ...
```

前置条件：调用方已通过 `lock_users_in_order()` 锁定 actor User（以及本次事务涉及的其他已存在 User），且未在之后获取反向 User 锁。

检查顺序：

1. 从已锁定的 User 读取 fresh `is_active`；不存在或未启用 → 401。
2. `access_jti` 缺失或 `get_active_auth_session(db, actor_id, access_jti)` 返回 None → 401。
3. 查询当前系统角色集合；与 `allowed_roles` 无交集 → 403。
4. 返回已验证的 fresh actor；后续业务和审计只能使用该对象，不使用入口依赖传入的旧对象。

不变量：

- 不重新 lock 一个 User；不得生成 `User → ... → User` 环。
- 仅在已有 actor User 锁后读取 AuthSession，**不额外锁 AuthSession/RefreshToken**。
- 支持可选课程角色检查只能作为后续显式调用 `is_course_teacher()` 的同事务补充，不能在 2A 垂直切片中隐式添加。
- 最终错误映射沿用入口语义：未启用/会话失效 401；角色不许可 403；不得把授权失败吞成 500。
- `must_change_password` 等入口策略不复制成第二套密码策略；如管理员重置密码，M01 已撤销目标 AuthSession，final-auth 会以 401 拒绝。

### 3.4 Admin Role 与业务行

- 现有 `lock_admin_role()` 保留：仅当事务会改变活跃 admin 集合时，在用户锁之后获取 `admin` Role 行锁。
- 课程教师 Enrollment 行锁在 Course 之后获取，保持 Phase 1 语义。
- Assignment/audit 写入在 Course 锁后、commit 前完成；锁释放后不得再决定授权。

## 4. 路由锁顺序与事务边界

| 路由 | 锁顺序（2A） | 最终检查与写入 |
|---|---|---|
| `admin_update_user` | 所有涉及 User（actor + target，去重升序）`FOR UPDATE` → 仅 admin 集合变化时 `admin` Role `FOR UPDATE` →（2A 不获取 Course）→ 既有 UserRole/User 写 | 在用户锁后 final-auth（角色必须含 admin）；检查最后管理员/teacher Enrollment 等既有规则；角色、停用、会话撤销、审计同事务提交。DEC-01 的 Course 锁与“只检查未归档课程”留到 2B。 |
| `add_course_teacher` | actor + target User 排序 `FOR UPDATE` → Course `FOR UPDATE` → Enrollment `FOR UPDATE` | final-auth（admin）通过后，再验证目标 active/系统 teacher、课程未归档、student Enrollment 冲突等；审计与写入同事务。 |
| `remove_course_teacher` | actor + target User 排序 `FOR UPDATE` → Course `FOR UPDATE` → Enrollment `FOR UPDATE` | 同上；最后有效教师计数保持 Phase 1 口径。 |
| `assignment create` | actor User `FOR UPDATE` → Course `FOR SHARE`（`read=True`） | 取得 Course 后在 fresh 对象上检查存在、`draft/active`（archived 409）；创建 Assignment、audit、commit 全程持锁。 |

补充：

- 所有路由入口的快速校验可保留，但不能作为最终安全边界。
- 只读校验：`assignment create` 在获取 Course 锁后调用现有 `require_course_content_editable` 或等价最终状态判断；不得在未持锁的入口 Course 对象上作最终结论。
- `admin_update_user` 的 target 不存在时返回 404；失败路径必须不留下任何写入/审计，session 关闭时回滚。
- 锁只覆盖最终短事务。新路由不将文件读取、密码哈希等长操作放进锁内；2A 切片本身只有轻量标题/时间校验，可在锁内完成。
- 2A 不修改 Course archive/restore 端点本身（其现有 Course `FOR UPDATE` 已与切片的 Course `FOR SHARE` 互斥）；2B 再为 archive 入口补充 actor final-auth 与完整生命周期闸门。

## 5. Q-01：`admin_create_user` 范围缺口

已确认的 DEC-07 只明确列出 `admin_update_user`、`add_course_teacher`、`remove_course_teacher`。但 `admin_create_user` 同样能增加活跃管理员，且当前在创建 admin 时只获取 admin Role 锁、没有 actor User 锁/final-auth。若只按字面三个入口实施，2A 会留下一个管理员集合入口的在途授权缺口。

**建议（技术范围，不改变任何产品规则）**：把 `admin_create_user` 一并纳入 2A 最小 final-auth：

- 流程：actor User `FOR UPDATE` → final-auth（admin）→ 若新用户角色含 admin，再 `lock_admin_role()` → 插入新 User/UserRole/审计 → commit。
- 新用户尚无既有行，不参与 User 排序锁；actor 锁防止其被并发停用/降权/撤销会话。
- 该扩展需要新增/调整管理员创建请求的 PG 验收；若不加，必须在 2A 报告中明确列为未覆盖边界，不能宣称 Phase 1 管理员集合入口全部完成 final-auth。

**此问题需在编码前由项目负责人确认是否纳入范围；本审计不擅自扩大 DEC-07。**

## 6. 真实 PostgreSQL 验收矩阵（设计目标）

以下为 2A 实现阶段必须覆盖的最小验收主题；具体测试函数名可在实施计划中确定，但每种竞态必须用真实 PostgreSQL 16 和确定性锁/CommitGate，不得以 SQLite 替代或 sleep 猜顺序。

### 6.1 静态与单元约束

- 断言 User/Course 锁 SQL 实际为 `FOR UPDATE`/`FOR SHARE`（PostgreSQL 方言编译）。
- 验证 User 排序 helper 对乱序/重复 ID 的锁请求顺序确定；禁止直接使用入口 actor 旧对象的路径。
- 确认 2A 无新的 Migration/模型字段；测试只针对现有表。

### 6.2 `assignment create` 垂直切片

| 场景 | 预期 |
|---|---|
| 活跃 teacher/admin 在 draft 或 active 课程创建 | 200，Assignment 与审计同一事务存在 |
| 课程已 archived | 409，无 Assignment、无审计 |
| archive-first 与 create 并发 | 归档先提交时 create 在 Course `FOR SHARE` 处等待后最终 409，无写入 |
| create-first 与 archive 并发 | create 先持 Course `FOR SHARE` 完成提交，archive 等待后完成；最终记录存在且线性化顺序明确 |
| actor 在请求等待期间被停用 | final-auth 401，无 Assignment/审计 |
| actor 系统 teacher 角色被移除（仍非 admin） | final-auth 403，无 Assignment/审计 |
| actor 的当前 AuthSession 被 logout-all/撤销 | final-auth 401，无 Assignment/审计 |
| 未负责该课程的全局 teacher 创建内容 | 按现有全局教学权限口径允许；不得在 2A 隐式加入课程教师 Enrollment 要求（如产品要改，另开决策） |
| student 创建 | 入口 403；不产生写入 |

### 6.3 Phase 1 入口的 actor final-auth

| 场景 | 预期 |
|---|---|
| admin_update_user 的 actor 被并发停用 | 401，目标用户/角色/会话不被该请求修改 |
| admin_update_user 的 actor 被并发移除 admin 角色 | 403，目标用户/角色不被修改 |
| add_course_teacher 的 actor 被并发停用 | 401，不新增 Enrollment |
| remove_course_teacher 的 actor 被并发移除 admin 角色 | 403，不删除 Enrollment |
| Phase 1 入口 actor 的 AuthSession 被撤销 | 401，无写入（至少覆盖每个入口族一次） |
| 原 Phase 1 顺序与并发语义 | 13 个既有 PostgreSQL 用例全部通过；错误码/响应字段除最终授权拒绝外不变 |

### 6.4 锁顺序/死锁

- 两名管理员并发互相停用/降级（Users 排序锁 + admin Role）：始终至少一名活跃管理员，无死锁、无锁超时。
- 两名管理员并发互相增删课程教师（Users 排序锁 → Course → Enrollment）：无死锁，最后有效教师约束保持。
- actor 与 target 相同的 dedup 场景（例如有 teacher 角色的管理员操作自身课程教师关系）不重复加锁。
- 现有 M01 19 个真实 PostgreSQL 认证并发用例全部通过，确认 final-auth 不改变 M01 锁链/令牌语义。
- 全量后端 pytest、Migration 检查（确认 2A 无 Migration）和前端构建在实施批次独立验证；2A 不改前端。

### 6.5 测试方法约束

- 使用真实 PostgreSQL 16 + 独立 Session/CommitGate；用 `pg_locks` / `pg_stat_activity` 确认阻塞，不用 sleep 猜顺序。
- 对“入口通过后 actor 被停用/降权/撤销”的竞态：竞争事务先持有 actor User 锁并停在 commit gate；目标请求仍能通过入口（读取旧已提交状态），随后在 final-auth 的 User 锁处等待；竞争事务提交后，目标请求必须重新读取并拒绝。
- 断言业务表与审计表都无新增行；不能只断言 HTTP 状态。
- 所有用例结束释放 gate、join 线程，避免连接/锁残留。

## 7. 实施前待确认事项

1. **Q-01**：是否批准把 `admin_create_user` 纳入 2A 最小 final-auth（建议纳入）；若否，记录为未覆盖边界。
2. 本报告确认一个不改产品口径的基线：2A 的 `assignment create` 仍按全局 teacher/admin 教学权限执行，不新增课程教师 Enrollment 限制；若需改变，另行产品决策。
3. 2A 的代码提交仍必须从包含并行 M03/M04 改动的混合工作区中隔离，只暂存 2A 白名单；不得带入 Phase 2B/2C/2D、cleanup 表、Migration 或其他模块文件。
4. 2A 不改变 DEC-01/DEC-08 的 Phase 1 语义；这些决策在 2B 实施，不得提前混入 2A。

## 8. 结论

- 设计层面可落地：锁 helper 的 SQL 语义、认证事实源、Phase 1 入口结构和 assignment 垂直切片均支持已确认的 2A 范围。
- 未发现需要重开产品决策的问题；唯一需要先明确的是 Q-01 的 `admin_create_user` 是否纳入 2A（建议纳入）。
- 在本报告与 Q-01 确认前，不开始 2A 编码；不创建 cleanup 表、不执行任何 Phase 2 Migration。
