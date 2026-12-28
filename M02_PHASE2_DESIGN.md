# M02 Phase 2 实施设计（P0-B / P0-C / P0-D）

- 日期：2026-12-28
- 基线：`M2` / `dbf57d5` + 已验收但未提交的 Phase 1 工作区改动
- 状态：**设计稿，未开始编码**
- 约束：不得重设计 Phase 1；不引入全局 RBAC；不擅自修改 M01；先证明目标不变量和锁顺序

## 1. 目标不变量

### P0-B（归档生命周期）

- **B-INV-1**：课程 archive 提交后，不再提交需要 active 的新实验会话、恢复会话、新提交、新作业/题目/日程发布修改、新名册 Enrollment、新评分任务/申诉活动（按最终产品口径列白名单）。
- **B-INV-2**：归档与活动并发必须有线性化点：
  - 活动先取得共享锁并提交 → 活动在归档之前完成；
  - 归档先取得排他锁并提交 → 活动最终事务复核失败，不产生业务写入。
- **B-INV-3**：归档继续保留课程/作业/提交/成绩/审计历史读取和已有历史数据；不得为了阻止新活动而把 archived 读取全部禁止。
- **B-INV-4**：共享题库发布不得自动改写 archived 课程的历史版本；归档不删除任何历史记录。
- **B-INV-5**：归档后既有容器行为需产品明确：要么统一只读（禁止 compile/run/工作区写/terminal），要么明确允许并固定契约；不能每个入口各自不同。

### P0-C（在途认证与外部副作用）

- **C-INV-1**：请求入口的 active/角色/AuthSession 校验之外，所有会产生或修改课程活动数据的最终事务必须重新验证执行者仍 active、AuthSession jti 仍有效、当前系统/课程角色仍允许。
- **C-INV-2**：外部 Agent/Docker 副作用不能先于可持久化的授权/业务状态而不可逆发生；若外部调用必须先发生，必须有失败补偿和可重试记录。
- **C-INV-3**：容器停止/删除失败不得被静默当作成功；数据库不得错误标记 stopped/terminated；重试必须幂等。
- **C-INV-4**：授权决定以数据库状态为权威；外部清理可靠性不改变“停用/撤销后新请求被拒绝”的 M01 语义。

### P0-D（名册导入）

- **D-INV-1**：CSV 文件读取与解析不持有长写事务；最终写事务必须锁执行者 User/Course，并在锁内重新校验执行者 active、AuthSession、系统角色、课程 teacher Enrollment，以及课程未 archived。
- **D-INV-2**：预期业务冲突在写库前识别并跳过；合法行在同一事务提交；非预期异常整批 rollback；并发唯一冲突返回 409 整批 rollback，不能留下部分账号/Enrollment/审计。
- **D-INV-3**：导入不得让已停用/被降权执行者在锁外快照基础上提交；并发导入、课程归档、Phase 1 教师分配/移除必须通过一致的 User→Course 锁顺序线性化，无死锁。
- **D-INV-4**：保留 safe/update_profile、纯学生/active/课程角色规则、一次性密码首登改密、统计恒等式、审计同事务、历史数据不删除。

## 2. 范围

### 本轮设计会覆盖

- P0-B：`sessions`、`submissions`、`assignments`、`questions` 发布级联、`grading`、`appeals`、`courses` archive/教师移除的已归档策略、`bootstrap` 的归档写入。
- P0-C：在途 actor/AuthSession 重验、快照/沙盒/容器外部操作与数据库一致性、可靠清理（条件性 Outbox）。
- P0-D：`courses/import_roster` 的最终事务、锁、并发导入、错误/回滚/审计/统计；必要的伴随 CSV 加固。

### 不在本轮

- Phase 1 管理员/教师锁协议重设计（必须保持兼容）。
- M01 认证状态机重写（只复用其 `lock_user`/AuthSession 辅助）。
- 全局 RBAC/Permission 表、数据库 role/status CHECK（P1-08）、审计查询/前端重构。
- 删除/重写历史数据；用物理删除消除 409。
- P2/P3 全部问题（CSV 表头/编码等只在 D 批次低风险伴随修复，不升级为 P0 授权问题）。

## 3. 统一锁协议与 Helper 设计

### 3.1 锁层级（在 Phase 1 基础上扩展）

```text
User(actor/target)                         FOR UPDATE
  → admin Role（仅管理员集合变更，Phase 1）  FOR UPDATE
  → Course                                 FOR SHARE（普通活动/内容写）
                                           FOR UPDATE（archive/roster/教师管理）
  → AssignmentQuestion / Enrollment        FOR UPDATE（如原逻辑需要）
  → Workspace / Grade/Submission 行        按现有逻辑
```

- **所有新活动/写路径必须先锁 User（若需要 actor/target），再锁 Course**；不得先锁 Course/Enrollment/Workspace/AQ 再回头锁 User。
- 多个课程（例如题库发布级联）必须按 `course.id` 升序逐把锁，避免 A↔B 交叉死锁。
- 课程教师分配/移除保持 Phase 1 的 `User(target) → Course → Enrollment`；本设计不得在他们之前引入 Course→User 路径。
- M01 的 refresh token 行锁→User 只用于认证事务；Phase 2 新活动不获取 refresh token/Admin Role，不会与 `User → Course` 形成环。需以全部 PG 并发测试验证。

### 3.2 Helper（设计）

不新增数据库结构：

- `lock_course_for_activity(db, course_id, *, exclusive=False) -> Course`
  - 普通活动/内容写：`SELECT ... FOR SHARE`（SQLAlchemy `with_for_update(read=True)` 或等价 PostgreSQL `FOR SHARE`）
  - draft 检查/允许 preparing：仅在草稿上仍需按 B 规则判断；archived 拒绝
  - archive/roster/teacher manage：`FOR UPDATE`
- `require_course_activity` 保留为语义 helper；新增带锁版本（最终事务使用）。
- 新增 actor 重验 helper（M02 活动域，不改变 M01 函数语义）：
  - 复用 `security.lock_user`（`SELECT users FOR UPDATE`）
  - 检查 `User.is_active`
  - 使用请求 `access_jti` + `security.get_active_auth_session` 检查 AuthSession 未撤销未过期
  - 当前 `current_role_set` 校验允许角色；课程教师操作再叠加 Phase 1 有效 helper
  - 失败 401/403，不做任何业务写入
- `lock_actor_and_course` 不修改 M01 的 refresh/logout/password 流程；仅由 M02 活动 Router 在 final transaction 调用。

## 4. P0-B：归档生命周期处理设计

### 4.1 统一活动与归档线性化

- archive `_transition_course` 保留 `Course FOR UPDATE` + status 更新 + audit commit。
- 所有需要 active 的最终写入在**同一事务**中：
  1. 取得 actor User（若有）；
  2. 取得 Course FOR SHARE（或 roster 的 FOR UPDATE）；
  3. 重新检查 `Course.status == active`（draft 只允许明确准备操作、不允许学生活动）；
  4. 再执行原有业务写入与审计，同一 commit。
- 入口处的 `require_course_activity` 可保留用于快速失败，但不作为最终安全边界。

### 4.2 实验会话（B-01/B-06）

- `create_session` / `resume_session`：
  - 入口校验仍保留；
  - 进入 `launch_or_resume_session` 后，在现有 `lock_user` 之后获取 Course FOR SHARE，重新验证 active 和学生 Enrollment；
  - create 外部 `create_sandbox` 在该事务/锁内（当前已有 User 锁跨外部调用，新增 Course 锁不改变“长事务”本质但会阻塞归档直到完成，确保线性化）；
  - 若最终 DB commit 失败，rollback 后 best-effort `delete_sandbox`，并记录失败/交给清理机制，不能留下“DB 无会话但容器运行”。
  - 已 ready/idle 的 resume 分支取得 Course 共享锁并复核 active 后再签票/commit。
- `resume_session` 额外检查 `AssignmentQuestion.status == active`，或把 AQ/Assignment/Course 校验集中到 service，消除 create/resume 规则分裂。
- 归档后已有会话的 compile/run/workspace 写/terminal：需产品选择：
  - **选项 B6-ReadOnly**（建议）：archived 后这些入口拒绝；session 详情/已生成 process/历史 workspace 读取保留；切换发布前必须补前端和测试。
  - **选项 B6-Continue**：明确 archived 只禁止新建/提交/新内容，不禁止既有容器；写入接口契约和测试固定现状，并至少禁止 archived AQ 的继续操作。
- `terminal_auth` 的已有已建立 WebSocket 连接若需要立即断开，依赖 C 的外部清理；数据库状态只能阻止新 ticket/handshake。

### 4.3 提交（B-02）

- 保留初始快速校验。
- **不在外部 capture 之前持有写事务锁**；外部 `capture_snapshot` 可在锁外/事务外进行。
- 外部 capture 返回后，开启/使用最终 DB 事务：
  1. `lock_user` actor，检查 active + AuthSession jti；
  2. `Course FOR SHARE` + active + student Enrollment；
  3. AssignmentQuestion active / Assignment published / open-due 最终复核；
  4. 现有 Workspace 行锁（顺序 User→Course→Workspace）；
  5. `store_snapshot_blob`、Snapshot、Submission、GradeRun、audit、commit。
- 最终拒绝/rollback 时：不写 Submission/GradeRun；若 Agent 已产生临时快照文件，调用可用的清理/删除接口或登记清理任务，避免孤儿；不能只 rollback DB 而留下文件。
- 最终提交成功前若 archive 拿到 Course FOR UPDATE，则提交事务会等待/最终看到 archived 并失败；若提交先拿共享锁，归档等待，线性化顺序为提交先于归档。

### 4.4 教学内容、题库、评分、申诉、bootstrap（B-03～B-08）

- 所有 assignment/question/schedule publish 写入口：最终事务先锁 Course FOR SHARE（按规则为 draft/active 可编辑）再锁 AssignmentQuestion/写；archived 409。保持内容准备功能对 draft/active 可用。
- 题库发布级联：
  - 候选查询 join Course，排除 archived；
  - 由于归档可能与发布并发，不能只读过滤：获取涉及的非 archived Course 行 FOR SHARE（按 course_id 排序），锁内重新查询候选/状态，只更新仍非 archived 的课程；archived 跳过。
  - 返回的 appliedAssignments 只包含实际应用的课程；历史 archived 的 AQV/current/GradeRun 不变。
- 评分/重判/调分/申诉：
  - 产品先定允许矩阵。建议默认：
    - 归档后禁止新申诉、新自动/手动重判、新 GradedRun；
    - 教师仍可读取/导出历史；人工调分是否允许需确认；若允许，必须作为白名单独立审计，不改已有 run/best。
  - 禁止的动作必须由统一课程 helper 在入口和 Service 最终事务执行，不能在多个 Router 重复 if。
- `bootstrap`：
  - 已存在 archived 课程不补 Enrollment、不改状态；只在新建初始化课程（或明确初始化标记）写入；
  - 不删除已有关系；补写需审计（若未来允许显式恢复初始化）。
- archived 唯一课程教师：
  - 建议产品二选一：
    1. **保持禁止**：明确“先管理员恢复课程→移除教师→降级系统角色”，补充前端提示和运维文档；
    2. **允许管理员显式移除 archived 课程教师**：不删除课程/历史教学数据，只删除该教师 Enrollment，写独立审计，`confirmRemoveLast` 语义仍适用，并确保归档后不新增 Enrollment。
  - 不得为了解除降级 409 自动删除 Enrollment。

## 5. P0-C：在途认证与外部副作用设计

### 5.1 C-01 在途权限重验

- 适用于会写课程/实验/成绩的教学活动入口：
  - session create/resume；compile/run/workspace save/reset（若属写活动）；
  - submission；
  - roster import；
  - assignment/question/schedule/publish；
  - grading regrade/adjust、appeal create/resolve（按 B-05 规则）；
  - 可选：管理员/教师用户管理本身已由 Phase 1 锁目标 User，但 actor 角色重验需单独评估，不重设计 Phase 1；如产品要求，作为 Phase 2C-actor 独立批次。
- 最终事务加锁顺序：**actor User → Course → 业务行**。用户被停用/降权/会话撤销时，admin/M01 事务锁同一 User，最终复验失败。
- 不需要给每个只读 GET 加 User 排他锁；只对写活动/外部副作用入口加；读路径保持现有权限和性能。

### 5.2 C-02/C-03 外部副作用顺序与补偿

- 把外部调用分为：
  - **可逆/只读**：`capture_snapshot`、Agent health/inspect、workspace 读；可以发生在锁外，但结果使用前必须 final 重验。
  - **不可逆/资源创建**：`create_sandbox`、`create/delete sandbox`、`stop container`；必须明确 DB 事务与外部结果的顺序。
- 创建沙盒/会话：
  - 现有 User 锁已跨 `create_sandbox`；Phase 2 加 Course 锁并 final 复核，使归档/停用不能与之交错；
  - 若 DB commit 失败：rollback 后尝试 `delete_sandbox`，记录清理结果；若清理失败，交给统一 cleanup 任务/告警；
  - 不在数据库事务失败后把 ready 会话留在库内。
- `end_session` / generation 重建：
  - 外部 delete 不应在 DB 状态变化之前不可逆执行且无补偿；改为 DB 状态先确定/写清理意图，外部调用成功后更新/失败重试；或 post-commit delete + durable cleanup。
- 用户停用/角色变更/密码重置/logout-all 的容器停止：
  - DB 事务先提交用户/令牌/epoch/审计（M01 已有），**再**执行 stop/disconnect；不能先 stop 再依赖后续 DB commit。
  - 停止失败不能被吞掉后仍表示完成；记录失败/重试状态。
- Reaper：
  - 任何已成功 stop 的容器必须交给现有 destroy 阶段清理（状态置 `stopped` 或调用 `delete_sandbox`），不能置 `terminated` 后遗漏；
  - 对于 DB 已撤销但 Agent 尚未停止的会话，扩展 reaper 按可持久化清理任务/用户撤销状态扫描，不以 900 秒 idle 作为唯一条件。
  - stop/disconnect/delete 必须幂等，以 session id + generation 为幂等键，不能重复删除新 generation。

### 5.3 C-04 是否引入 Outbox/新表

- **先论证**：
  - 数据库认证/授权撤销不依赖容器停止，DB 是权限权威；因此“授权正确性”不需要 Outbox。
  - “外部容器一定最终停止/删除，包括 API 进程在 commit 后崩溃、Agent 长时间失败”无法仅靠 post-commit best-effort 和现有 idle reaper 保证；需要持久化“待清理/重试次数/最后错误/下次时间”。
- **建议**：
  - 将 C-04 作为 Phase 2D 条件性批次：产品确认“可靠的最终容器清理”验收级别后实施。
  - 一旦确认要求，新增最小 `container_cleanup_jobs`/outbox 表是合理的，不应为所有外部调用建通用大框架；只覆盖 container stop/delete/disconnect 任务。
  - 表的候选字段：`id`、`event_type`、`user_id`、`session_id`、`generation`、`node_id`、`status`(pending/running/done/dead)、`attempts`、`next_attempt_at`、`locked_until`、`last_error`、`created_at`、`completed_at`；唯一键 `(event_type, session_id, generation)` 防重复；worker `FOR UPDATE SKIP LOCKED` 消费、指数退避、幂等重试、死信告警。
  - 事务流程：DB 更新账号/会话撤销/epoch + 写 cleanup job + audit 同事务 commit → 响应返回；worker 在提交后消费 stop/disconnect/delete；成功后更新 job/会话状态并审计；失败更新 attempts/last_error/next。数据库回滚时 cleanup job 也回滚，不产生无业务依据的外部动作。
  - 若不引入 Outbox：必须明确接受进程崩溃/Agent 长时故障下容器可能继续运行的风险，仅做 post-commit 补偿+reaper 改进，不得宣称“可靠重试/强一致”。
- DB Impact：C-04 需要 Migration/新表/索引/worker；C-01/C-02/C-03 的最小修复不需要表结构。

## 6. P0-D：名册导入最终事务设计

### 6.1 解析与写入分离

- 将导入拆为两阶段：
  1. **读取/解析阶段（无写事务）**：限制读取 ≤2MB+1、严格 UTF-8/BOM 解码、CSV strict 解析、表头规范化、行字段/重复学号预校验，生成规范化行计划；不修改 DB。建议路由改同步 `def` 由线程池执行或 `run_in_threadpool`，避免 Argon2/SQLAlchemy 阻塞事件循环。
  2. **最终写事务**：取得所有必要行锁，重新验证，按当前 DB 状态重新判断冲突/合法行，执行写入和审计，一次 commit。
- 预计算可提前做：对候选新账号生成初始密码/Argon2 hash 可在锁外完成，减少锁持有时间；最终若账号已存在则不用该 hash。不能把解析结果当授权依据。

### 6.2 最终事务锁顺序

建议严格顺序：

```text
1. 锁 actor User（主键/排序最小集合中的 actor）
2. 按 user.id 升序锁所有“已存在目标学生 User”行
3. 锁 Course FOR UPDATE
4. 读取/复核 UserRole、Enrollment、账号 active、课程 active；执行写入
```

- 目标学生集合来自锁前按 username 预查；若锁内发现锁前不存在的目标账号被并发创建，必须作为冲突/整批 409 重新加载，不能拿到 Course 锁后再回头锁一个更小 User id（避免锁顺序反转）。
- 不锁新插入的账号（由唯一约束处理竞争）；不锁非目标账号。
- Ties with Phase 1：教师分配/移除 `User(target)→Course→Enrollment`；import 的 actor+target Users 全部在 Course 前，保持同一方向；不会出现 Course→User。
- `Course FOR UPDATE` 串行化同一课程 roster 导入和教师分配/移除/归档；不同课程各自锁，避免全库串行。
- 锁持有期间只做 expected-conflict 判定、DB 写、audit、commit；不在锁内 await 网络/大 Argon2（hash 预计算）。

### 6.3 权限/状态最终复核与行为

- 锁内从 DB 重新读取 actor `is_active`、当前系统角色、AuthSession jti、`Course.status != archived`，并重新执行 `can_manage_roster`/有效教师判断；不信任 await 前对象/角色。
- actor 被停用/降权/会话撤销：401/403，整批无写入（若解析阶段无写）。
- 课程 archived：409，整批无写入。
- 锁内按当前 DB 重新判定每行系统角色/active/课程 Enrollment，重复学号规则保持：同一 CSV 中第一次**合法**处理；具体 D-04 先非法后合法语义由产品确认后统一。
- 并发唯一冲突：整批 rollback + 409 可重试；不把其他 IntegrityError 转为 409；commit 错误也 rollback 并按类型处理。
- 响应/统计/审计 Contract 保持不变；新增的并发失败也是既有 409/Problem 风格。

### 6.4 导入目标账号并发

- 采用上述排序锁后，`update_profile` 与管理员停用、系统角色变更、课程教师分配会按 User 行锁线性化；不再出现锁外读取后任意覆盖的未定义时序。
- 同一课程并发导入由 Course FOR UPDATE 串行，后到者锁内重新判定，避免同课程大量唯一冲突/不确定 409。
- 不同课程同一新账号：若未预锁到新账号，username 唯一约束兜底，败者整批 409；重试复用。

### 6.5 伴随 P2 加固（建议纳入 Phase 2D，不是 P0 授权依据）

- 捕获表头读取阶段的 `csv.Error` → 400；
- 严格 UTF-8 `decode`，非法字节 400；
- 文件读取 `limit+1`/流式，超限 400/413，不先整文件进内存；
- 修正重复学号 seen 与字段校验顺序（按产品“第一次合法行”口径）；
- 审计保存冲突摘要/必要改名前后的显示名、统一 request_id（仍同事务，不记录密码）；
- 前端导入/名册请求序号/AbortController，结果绑定 courseId，切课取消或忽略旧响应；导入期间禁用切换/显示中。

## 7. API 契约与前端影响

- P0-B/C/D 的成功响应 schema 原则上不变；失败沿用 Problem 风格：
  - actor 无效/会话撤销：401/403；
  - 课程非 active/冲突：409（已有态）；
  - 唯一/并发导入冲突：409 + 现有 detail/可重试语义（不新增敏感信息）。
- 不返回密码/令牌/内部锁/SQL 错误。
- 前端必须配合的后端驱动：
  - archived 课程只读（若选 B6-ReadOnly）：禁用/隐藏 compile/run/workspace 写/terminal/重评/申诉等；
  - 课程状态并发冲突：显示 409 并允许刷新/重试读取，不自动重放写；
  - 名册导入 409/异步请求：标注 courseId，防旧响应覆盖新课；
  - 若容器清理异步（C-04）：明确“权限已撤销，清理后台进行”，不将“已请求清理”显示为“容器已停止”。
- 前端不作为权限边界；所有最终校验仍在后端锁内。

## 8. 数据库/Migration/回滚策略

- B/D/C-01/C-02/C-03 最小修复：无新表/字段，不需要 Migration；保留现有 `uq_enrollment_course_user`、username unique。
- C-04 Outbox：仅在批准可靠清理时新增 `container_cleanup_jobs`（或等价表）+ 索引/唯一键 Migration；建议先 expand（建表）→ 新代码双写/消费 → 观察 → 移除旧同步假设 → 后续 drop 旧字段（若有）。回滚代码可保留表不影响旧功能；若回滚 Migration，先停 worker 消费、确保 pending 任务完成/转移，再 drop（生产需 backup/审批）。
- 不得清理/回滚历史 Enrollment、课程、提交、成绩、审计；不得用删除处理 409。
- API 保持兼容：新增拒绝为现有错误语义，成功字段不变；前端可以按能力/状态逐步适配，不要求同一发布强耦合。
- 每批可独立 revert；Outbox 单独 commit/部署，避免与 B/D 锁改动混在一个不可回滚单元。

## 9. 验收标准（Phase 2 最终）

1. **真实 PostgreSQL 16 并发测试**：
   - archive vs session create/resume、submission、roster import、assignment/question publish、question cascade、grading/appeal（按产品口径）全部证明线性化；
   - actor 停用/降权/会话撤销 vs submission/roster/workbench/content 写入最终事务拒绝；
   - 所有锁组合无死锁，包含 M01 + Phase 1 并发套件全部通过。
2. **历史正确性**：archived 课程历史读取/导出/成绩仍可用；archived 历史版本/成绩不被题库发布自动改写；没有被拒请求留下的新 Submission/GradeRun/Enrollment/Session/审计部分写。
3. **事务/外部一致性**：外部 snapshot/sandbox/stop/delete 失败、审计/commit 失败、进程重启场景有明确状态、补偿/重试与审计；若采用 Outbox，worker 重试/幂等/死信测试通过。
4. **名册导入**：safe/update_profile 规则、逐行冲突、统计恒等式、整批 rollback、并发 409 重试、审计原子性、actor/course 最终复核全部通过；无历史数据误删。
5. **数据库**：无未经批准 Migration；若 C-04 批准，Alembic upgrade/downgrade 在临时 PG 验证，约束/索引生效；未采用 Outbox 时书面接受残余风险。
6. **前端**：按产品口径完成对应状态/错误展示，构建通过；API 直接调用无法绕过后端。
7. **回归**：Phase 1 测试保持通过、M01 测试保持通过、全量 pytest、前端 build；提交/部署边界清晰。

## 10. 设计待确认项（实施前）

1. archived 后既有容器 compile/run/workspace/terminal：**只读冻结**还是允许继续？（建议只读冻结）
2. archived 后重评/调分/申诉：允许哪些人工动作，是否只允许保留历史/关闭未结申诉、禁止新 GradeRun？（建议禁止新自动重判/新申诉；人工调分单独决策）
3. archived 课程唯一课程教师：允许管理员显式移除 archived 教师关系（只删 Enrollment，保留历史）还是要求恢复课程再移除？（建议允许显式移除并审计，或至少文档化恢复流程）
4. 容器清理可靠性：是否要求 API 进程崩溃/Agent 长期故障后仍最终停止/删除容器？若要求，批准 C-04 Outbox 新表 Migration；否则接受 post-commit best-effort + reaper 风险。
5. D-04 重复学号“第一次合法行”与文件级错误语义、非法 UTF-8 拒绝策略。
6. 是否在 Phase 2 同批处理前端 archived 只读和导入异步竞态，还是拆分 Phase 2E。
