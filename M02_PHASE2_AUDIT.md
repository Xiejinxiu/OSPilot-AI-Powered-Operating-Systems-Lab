# M02 Phase 2 只读审计报告（P0-B / P0-C / P0-D）

- 日期：2026-12-28
- 仓库状态：分支 `M2`，HEAD `dbf57d57463304f58811527b3b8591bd4383e00c`
- 工作区保护：Phase 1 的 4 个业务文件修改与新增 PostgreSQL 测试保留不动；M03/M04/旧审计等未跟踪文件保留不动
- 本轮限制：未修改业务代码、测试、Migration、配置、既有文档；未启动数据库/容器/服务；未运行测试或迁移
- 证据性质：源码/迁移/测试文件只读核对；Phase 1 已验收的测试证据引用其报告，不把其顺序 SQLite 测试当作 P0-B/C/D 并发证明

## 0. 术语与范围

仓库内没有 Phase 2 对 P0-B/C/D 的正式编号说明。本文按 Phase 1 文档的排除项（课程归档、实验会话、外部快照、名册导入）归组：

- **P0-B：课程归档生命周期闸门**。归档后不得再提交新的教学活动；归档与仍进行中的活动不能出现“归档已提交、活动仍落库”的不变量破坏。包含归档与实验、提交、教学内容、题库级联、评分/申诉、既有会话、bootstrap 的关系。
- **P0-C：在途认证与外部副作用一致性**。请求已通过入口后，用户停用/降权/会话撤销仍可能继续写；数据库事务与外部 Agent/Docker/快照/容器操作不能保证原子一致，缺少可靠补偿/重试。
- **P0-D：名册导入的并发与事务边界**。文件读取/解析之后到提交之前没有 final-transaction 重新授权和课程锁；并发导入/教师操作/归档/停用的线性化与事务一致性。

标签含义：

- **已证实**：源码路径、分支条件、迁移或既有测试已直接证明。
- **合理推断**：由代码结构和数据库隔离模型推导出竞态/后果，但未在本轮运行复现。
- **待验证**：缺少真实 PostgreSQL/环境证据或需要产品口径确认。

## 1. 结论总表

| 编号 | 分类 | 级别 | 结论标签 | 结论 |
|---|---|---|---|---|
| B-01 | P0-B | P0 | 已证实（源码）；并发后果待 PG 验证 | 归档与实验 create/resume 存在检查后写入竞态，且工作区/terminal 无归档闸门 |
| B-02 | P0-B | P0 | 已证实（源码）；并发后果待 PG 验证 | 归档/停用与提交在外部快照期间无 final 复核 |
| B-03 | P0-B | P1 | 已证实 | 归档与作业/题目/日程创建修改发布存在检查后写入竞态 |
| B-04 | P0-B | P1 | 已证实 | 题库发布级联修改已归档课程并创建自动重判 |
| B-05 | P0-B | P1 | 已证实；规则待产品确认 | 归档后重判/调分/申诉等写入口缺少统一状态闸门 |
| B-06 | P0-B | P1 | 已证实；行为待产品确认 | 归档后既有容器工作区/运行/terminal 仍可操作；resume 不检查作业题 active |
| B-07 | P0-B | P1 | 已证实；跨阶段决策 | archived 课程禁止移除课程教师，与 Phase 1 降级前置条件形成运营死锁 |
| B-08 | P0-B | P1 | 已证实 | bootstrap 可向 archived 课程补教师/学生 Enrollment，且不在请求期锁协议内 |
| C-01 | P0-C | P0 | 已证实（源码）；并发后果待 PG 验证 | 已通过鉴权的在途写请求在停用/降权/会话撤销后没有 final actor 复核 |
| C-02 | P0-C | P1 | 已证实 | 外部快照/沙盒创建/删除/容器停止发生在数据库关键提交之前或缺少失败补偿 |
| C-03 | P0-C | P1 | 已证实（部分有现有测试） | 容器停止失败被吞、成功停止的 `terminated` 容器不被 reaper 删除，无可靠重试闭环 |
| C-04 | P0-C | P1 | 已证实缺口；方案待决策 | 缺少持久化清理任务/Outbox；仅有空转 reaper，不满足进程崩溃后可靠重试 |
| D-01 | P0-D | P0 | 已证实（源码）；并发后果待 PG 验证 | await 文件读取后不重验执行者启用/角色/会话与课程未归档 |
| D-02 | P0-D | P0 | 已证实（源码）；需设计约束 | 导入不持有执行者 User/Course 锁，无法与 Phase 1 教师分配/降级或归档线性化 |
| D-03 | P0-D | 设计/风险 | 已证实当前行为；待产品确认 | 并发导入靠唯一约束整批回滚并返回 409，是否可接受/如何重试需明确 |
| D-04 | P0-D（伴随） | P2 | 已证实 | CSV 畸形表头 500、非法 UTF-8 静默替换、重复学号先非法阻止后续合法、async 同步阻塞等导入质量问题 |

## 2. P0-B：课程归档生命周期闸门

### B-01 实验 create/resume、既有工作区与归档的竞态

- 问题定义：不变量是“课程归档提交后，不再出现新的 ready/恢复实验会话；归档后是否允许既有会话继续操作必须由产品明确并统一执行”。当前代码不满足前者，且后者无规则。
- 当前实现/涉及文件：
  - 归档状态：`courses/router.py:109-147` `_transition_course` 对 Course `FOR UPDATE` 改 status 后提交。
  - 新建会话：`sessions/router.py:65-85` 仅在入口调用 `require_course_activity()`；`sessions/service.py:159-206,236-306` `launch_or_resume_session` 锁 User、复核 AuthSession、创建/恢复 generation，再调用 Agent `create_sandbox` 并提交。
  - 恢复会话：`sessions/router.py:283-311` 同样先检查再调用 service；service 不再读 Course。
  - 工作区/terminal：`sessions/router.py:102-112,139-259,334-393` 只检查 session 所属/状态/ticket/AuthSession/epoch，不检查 Course 状态、Enrollment 或 AssignmentQuestion active。
- 完整数据流：
  `POST /assignment-questions/{aq}/sessions` → 读 Assignment/Course 状态 → `require_course_activity` → 锁 User/复核 AuthSession → 创建或恢复 LabSession → 外部 create_sandbox → 提交 ready 会话；归档事务可以在任何读检查之后、提交之前提交 archived。
- 并发/时序：
  1. T1 新建/恢复读到 Course=active；
  2. T2 archive 锁 Course → archived → commit；
  3. T1 继续创建 ready/恢复会话并 commit；由于 T1 未对 Course 加锁、也不在最终事务复核，归档后的新会话仍落库。
  - 现有 SQLite 顺序测试 `tests/test_m02_users_courses.py:1013-1018` 只证明“归档已经提交后”的请求被拒；不能证明 in-flight 安全。
- 权限：入口 `get_current_user`/`require_roles("student")` 检查 active 与当前角色，但进入后不再复核；归档不是权限角色，而是资源状态。
- 历史数据：归档本身不删除历史；问题是归档后仍产生新会话/恢复会话，违背“冻结新增活动”的可选口径。
- 数据库影响：无需新表。需在服务事务内获取 Course 行锁/共享锁并复核状态；仅靠当前 `require_course_activity` 读无锁。
- 前端影响：若归档后既有会话只读，需要隐藏/禁用编译、运行、工作区写、terminal 入口；若允许继续，需在 UI/契约明确。当前前端没有对应状态展示。
- 测试：缺归档 vs create/resume 的真实 PostgreSQL 并发测试；缺 resume 后 aq archived 的测试；缺归档后 workbench/terminal 行为测试。
- 结论标签：源码路径**已证实**；“在 PostgreSQL 下可稳定复现”**待验证**（本轮不启动服务）。

### B-02 归档/停用与提交的外部快照竞态

- 问题定义：提交的最终数据库写入必须在课程 active、用户 active/AuthSession 有效的前提下原子发生；不能先做外部快照再无条件写入 Submission/GradeRun。
- 当前实现：
  - `submissions/router.py:46-136` `submit`：入口 `require_course_activity`（57）→ 外部 `capture_snapshot`（90）→ 仅二次检查 open/due（91-95）→ `store_snapshot_blob`、写 Snapshot/Submission/GradeRun（96-136）→ commit。
  - `services/snapshot_service.py:15-20` 是 Agent 外部调用；`store_snapshot_blob` 在同事务写 DB（23-48）。
  - 用户停用/角色变更的外部/事务流程见 `administration/router.py:156-171`。
- 数据流：入口读取 Course/Assignment → Agent snapshot（可能耗时）→ DB 最终写入。最终写之前没有 User lock、Course 锁、AuthSession/AssignmentQuestion 复核。
- 并发：T1 进入 snapshot，T2 archive 或停用/撤销 T1 并 commit；T1 完成后仍写 Submission/GradeRun。数据库 FK 插入可能等待 T2 的行的键锁，但等待解除后不会重新检查 Course/User 条件，仍可提交。
- 权限：停用/降权后旧 access token 的新请求会在入口 401/403；但已进入的请求绕过了这个“仅入口”的检查。
- 历史数据：T1 的快照文件和 DB 记录可能已写入而后续业务拒绝；若需拒绝，必须清理临时快照/Blob，不能留下孤儿文件。
- 数据库影响：不需要新列；需要 final transaction 的 User→Course 锁与条件复核。若仅添加 Course 共享锁而不清理失败快照，会留下外部临时文件。
- 前端影响：不改变成功响应；失败可能从“已接受”变为 409/403，前端需显示错误并支持只读历史（不回滚已存在历史）。
- 测试：当前测试只覆盖归档完成后提交返回 409（`test_m02_users_courses.py:1019-1028`）；无外部快照阻塞、停用/撤销并发、commit 失败清理测试。
- 结论标签：源码路径**已证实**；真实 PG 并发复现**待验证**。

### B-03 归档与教学内容创建/修改/发布竞态

- 问题定义：课程 archived 提交后，不能创建/修改/发布该课程的作业、题目、日程；归档与编辑并发必须线性化。
- 当前实现：
  - `assignments/router.py:298-333` `create_assignment`、`:394-432` schedule、`:446-...` question update、`:647-...` add question、`:750-...` archive question、`:787-...` `publish_assignment` 均在入口查 `require_course_content_editable`，随后直接修改并 commit。
  - `courses/router.py:109-147` archive 只锁 Course 并提交。
- 数据流：读 Course → 校验 status ∈ {draft,active} → 修改 Assignment/AQV → commit；没有 Course 锁、没有最终复核。
- 并发：T1 读到 active/draft，T2 archive 提交，T1 继续创建/发布作业并提交 → archived 课程出现新内容。Assignment 插入 FK 只取父行键锁，不会阻止非键 `status` 更新；T1 不会自动阻塞。
- 权限：全局 teacher/admin 仍可读所有课程并准备内容；本轮不收紧读取，但写入必须受 archived 状态限制。
- 历史/DB：无新表。课程归档后的历史作业/成绩需保留，新增内容需拒绝。锁顺序必须遵循 Phase 1 的 User→Course（当前这些路由无 User 锁，可仅 Course→AssignmentQuestion，但不能反向）。
- 前端：管理员/教师内容编辑页面在 archived 后应只读；后端为最终边界。
- 测试：无归档与作业创建/编辑并发测试；无发布时与归档交错的最终提交测试。
- 结论标签：**已证实**代码缺口；并发真实复现**待验证**。

### B-04 题库发布级联修改归档课程并创建自动重判

- 问题定义：发布共享题目新版本不能改变已归档课程的历史教学事实（当前 AQV/current_version/评分任务不应被自动重写）。
- 当前实现：
  - `questions/router.py:566-592` `publish_question_version` 调用 `apply_question_version_to_published_assignments`；
  - `questions/service.py:64-135` 查询 `Assignment.status=published`、`AssignmentQuestion.status=active`、旧 QuestionVersion，未 join Course/排除 archived；随后创建新 AQV、切换 current_version_id、`invalidate_question_sessions`、`enqueue_auto_regrade`。
- 数据流：题型新版本发布 → 对所有已发布作业（含 archived 课程） → 改当前 AQV → 失效会话 → 为历史提交新建 GradeRun/RegradeBatch。
- 并发：即使只读过滤 archived，还需考虑发布与归档并发；若发布先读 active、归档后提交，发布仍可能写入。需要 Course 行锁（按 course_id 排序）或等效 serialization，并在锁内重查状态。
- 权限：题库治理是全局 teacher/admin 权限；没有课程级写入限制；归档状态应作为资源状态边界，不是教师角色边界。
- 历史：错误地修改 archived 的 AQV/current 和 GradeRun 会污染历史；修复应排除 archived，不删除既有历史，明确是否允许手动升级。
- DB：无需结构变更。
- 前端：题目发布响应中的 appliedAssignments/regradeBatchIds 将不再包含 archived 课程；需要说明并测试，不应假报历史课程已升级。
- 测试：无；M02 归档测试未覆盖题库发布级联。
- 结论标签：**已证实**。

### B-05 归档后重判、调分、申诉处理缺少统一闸门

- 问题定义：若产品口径为 archived 仅保留历史读取，则不能新产生 GradeRun/GradeAdjustment/Appeal 或处理申诉；若允许人工纠错，必须列出白名单并保持审计约束。当前各入口行为不一致且无课程检查。
- 当前实现：
  - manual regrade: `grading/router.py:213-239`
  - assignment question regrade: `assignments/router.py:589-637`
  - retry batch: `grading/router.py:435-538`
  - grade adjustment: `grading/router.py:252-329`
  - appeal create: `appeals/router.py:25-59`
  - appeal resolve/regrade: `appeals/router.py:120-164`
  - 上述入口只检查全局角色/提交归属或申诉状态，没有调用 `require_course_content_editable` 或 `require_course_activity`；`resolve_appeal` 的 regrade 动作直接创建新 GradeRun。
- 数据流/并发：提交/申诉/成绩对象 → 创建新评分任务或改分/状态 → commit；归档可在任意读后提交，且这些入口根本不检查 Course status。
- 权限：教师/管理员按全局教学权限可看历史；是否允许归档后修改历史是产品决策，不是权限角色问题。
- 历史/DB：自动修改已有历史分数/记录风险；如需保留已有成绩，禁止归档后新 run 或只允许显式人工调整并审计。无新表。
- 前端：教师端重评/调分/申诉按钮需按产品规则在 archived 隐藏/禁用；目前没有统一状态提示。
- 测试：无；归档生命周期测试未覆盖这些入口。
- 结论标签：**已证实代码不一致；规则待产品确认**。

### B-06 归档后既有容器操作、terminal 与 resume 作业题 active

- 问题定义：产品需明确“归档后已有容器是否只读”。若只读，则 compile/run/workspace 写/terminal 必须阻断；若不只读，当前行为应明确写入契约。另：已移除作业题不应能恢复会话。
- 当前实现：
  - `_workbench_session`：`sessions/router.py:102-112` 只校验所有者 + ready/idle；
  - compile/workspace 写/reset/run：`:139-259` 不检查 Course、Enrollment、AQ；
  - terminal enter/auth：`:334-393` 只校验票/会话/用户/epoch/AuthSession；
  - resume：`:283-311` 检查 session、Assignment published，但不检查 `AssignmentQuestion.status=active`；
  - `launch_or_resume_session`：`sessions/service.py:159-206` 只锁 User/认证/AuthSession/assignment open，不检查 Course/AQ。
- 权限：停用用户的 terminal/auth 入口校验 active/epoch/AuthSession，入口检查文档在 `security.py` 与 `sessions/router.py`；但既有已建立 terminal 连接/代理的行为依赖 Nginx/Agent，不能仅由 DB 状态假设完全断开。
- 历史：归档课程保留历史提交/成绩；会话编译/运行是“活动”，若规范为冻结则不能继续。
- DB：无新表；需决定是否增加 Course active 检查，以及是否需要在 final transaction 对 Course 锁。
- 前端：既有工作台需根据状态禁用写入/执行/终端；目前未按 archived 统一处理。
- 测试：无归档后既有 session 工作区/terminal 测试；无 resume-after-AQ-archive 测试。
- 结论标签：**已证实行为事实；是否为缺陷取决于产品口径，需确认**。

### B-07 archived 课程教师移除与 Phase 1 降级要求形成运营死锁

- 问题定义：Phase 1 已实现“存在任意 teacher Enrollment 时拒绝系统 teacher 降级，要求先移除课程教师关系”，但现有 M02 archived 规则禁止修改课程教师（`courses/router.py:266-276` archived 409）。归档课程的教师关系因此无法清理，用户也无法降级。
- 当前数据流：管理员 PATCH 用户角色 → Phase 1 `admin_update_user` 查全部 teacher Enrollment → 409；若用户只有 archived 课程教师关系，必须先将课程恢复 active、移除教师、再降级；没有提供 archived→教师清理的正向接口。
- 权限/历史：不能为了消除 409 直接删除历史 Enrollment（Phase 1 明确禁止）；需要在 P0-B 决定“归档课程是否允许管理员显式移除教师关系（保留历史审计）”或“保持锁定，要求恢复课程”。不能由 teacher 自行处理。
- DB：无新表；可能新增管理动作/审计，但属于产品策略变更。
- 前端：当前 archived 课程隐藏/禁用教师移除；用户角色编辑页只显示 409 错误，未引导恢复/移除流程。
- 测试：Phase 1 测试 `test_teacher_demotion_serializes_with_last_teacher_removal` 只在 active 课程；archived 场景无测试。
- 结论标签：**已证实（代码事实）；处理策略待产品确认**。

### B-08 bootstrap 可向 archived 课程补 Enrollment

- 问题定义：归档课程不得再增加学生/教师选课关系；bootstrap 是部署期入口，也不应破坏已归档历史。
- 当前实现/数据流：`bootstrap.py:75-93` 找到/创建课程后无条件 `ensure_enrollment` 给 teacher、students 添加 role=student/teacher Enrollment，不检查 Course.status、不写审计；`ensure_enrollment` 仅去重，不检查 archived。
- 条件：对已有课程重新执行 bootstrap（例如重复部署/恢复），且 archived 或移除过某些成员，会补回 Enrollment；现有 bootstrap 测试只覆盖 active 重复执行/不重置密码（`test_bootstrap_credentials.py`）。
- 权限：bootstrap 无 API 用户上下文；不应绕过归档状态。若仅首次部署，需以课程不存在或平台级初始化标记约束。
- 历史：补 Enrollment 会改变归档成员关系，可能让旧学生重新可见/参与历史；不应删除已有历史，应该拒绝补写或只允许初始化新课程。
- DB：无新表；需要保护/审计/初始化状态判断。
- 测试：无 archived bootstrap 测试。
- 结论标签：**已证实**。

## 3. P0-C：在途认证与外部副作用一致性

### C-01 已通过入口的在途请求不重验账号/会话/系统角色

- 问题定义：请求的线性化点应在一个可授权的时间点；若用户在操作外部 I/O 期间被停用、降权或撤销 AuthSession，不能继续提交新的业务写入。
- 当前实现：
  - `security.py:157-200` `get_current_user` 在入口检查 `User.is_active`、AuthSession/exp；`security.py:239-246` `require_roles` 在入口重查系统角色。
  - 但 `submissions/router.py:57-136` 进入后无最终 User/AuthSession 复核；`courses/router.py:313-508` 导入无最终复核；`sessions/router.py:139-259,283-311` 工作区/恢复无最终复核；`administration/router.py:122-172` 管理员更新只在入口依赖权限，异步/长操作期间无 actor 复核。
  - M01 的 `refresh/logout/change-password` 已在若干路径使用 `lock_user`/AuthSession；本轮审计不修改 M01。
- 数据流/并发：入口通过 → 外部快照/上传/Agent/长事务 → 用户被停用/角色降级/Token 撤销/会话过期 → 原请求继续提交。典型的在途写是 submission 外部快照、roster 文件 await、session create/Agent、workbench Agent、管理员操作中的外部 stop。
- 权限：`get_current_user` 的入口校验对“新请求”正确；但入口绕过只在已进入请求，不可把入口测试当并发授权证明。
- 历史：若请求在停用后提交，可能留下新 Enrollment/Submission/Session、审计记录；不会直接恢复旧 token，但违反“停用后不得再写”的生命周期语义。
- DB：不需要新表；需要 final actor lock/recheck（User + AuthSession + current roles）。注意 M01 已规定 User 锁为认证状态序列化核心，不可改为不一致顺序。
- 前端：用户停用/撤销后旧页面可能在请求中拿到 401/409；需要前端重试/跳转逻辑，不应自行重试写请求。
- 测试：M01 PostgreSQL 测试覆盖认证 refresh/logout/launch 与停用/角色变更的 token 撤销；不覆盖 submission/roster/workbench/管理员的 in-flight 写入。
- 结论标签：**已证实代码缺口；真实 PG 并发后果待验证**。

### C-02 外部快照/沙盒/容器操作与数据库提交不可原子

- 问题定义：外部系统操作不能与数据库事务原子提交；必须在提交前保持不产生不可逆副作用，或在失败时明确补偿/持久重试。
- 当前实现：
  - `submissions/router.py:90` 在外部 `capture_snapshot` 后最终写库；快照本身为 Agent 读取/冻结工作区；若最终写库失败，需处理已产生的 snapshot blob/文件。
  - `sessions/service.py:241` 在 `launch_or_resume_session` 更新已有 generation 前调用 `delete_sandbox`；`:269-306` 创建 `create_sandbox` 后写 SandboxInstance/ready/audit/commit；`sessions/router.py:325-330` `end_session` 先 `delete_sandbox` 再 commit。
  - `sessions/service.py:92/103` `terminate_user_sessions` 先 `stop_sandbox`/`disconnect_sandbox`，调用者之后才 commit 用户停用/令牌撤销/审计；`sessions/service.py:312-330` `invalidate_question_sessions` 在 stop 失败后仍将 session 置 stopped。
  - `services/agent` 实际操作是外部节点，数据库回滚不能撤销。
- 并发/失败条件：
  1. 外部 stop/create/delete 成功，后续审计插入或 commit 失败 → DB 回滚但容器已变；
  2. 外部失败被 catch/pass，DB 照常提交 → DB 状态可能认为 stopped/ready 与真实不一致；
  3. 进程崩溃在外部成功与 DB commit 之间 → 没有持久证据可恢复。
- 权限/历史：外部副作用本身不是授权，但停用/降权后数据库撤销必须优先；不能通过“容器已停但 DB 回滚”保留权限。历史成绩/提交需用事务保证。
- DB：核心 B/D 可无新表；可靠跨系统清理需要 outbox/任务表（见 C-04），属于条件性 Migration。
- 前端：停用/改密/退出操作可能需要在容器清理异步时保持“已生效、后台清理中”的明确状态；不能把“清理完成”误报为同步成功。
- 测试：M01 已测试 stop 失败不谎报 stopped、部分成功路径；没有 commit/audit 失败、disconnect 失败、Agent 超时/重试、进程崩溃测试。
- 结论标签：**已证实**。

### C-03 `terminate_user_sessions` 失败处理、reaper 条件与容器残留

- 问题定义：停用/撤销后的活动容器必须最终停止并在适当时清理，失败必须可追踪、可重试；reaper 不应只等空闲超时。
- 当前实现：
  - `sessions/service.py:76-119`：stop 异常被 pass，只有 stop_ok 才把 session 状态改 terminated；disconnect 异常也 pass；不 commit，由调用者提交。
  - `worker.py:87-146`：只扫描 `status in ("ready","idle") AND updated_at < now-900s` 的活动会话；IDLE 停止成功后状态 `stopped`，另有只扫描 `status=="stopped"` 且超过 7200s 的 destroy 阶段。
  - `sessions/service.py:106-109` stop 成功后将 session 直接置 `terminated`；worker 只对 `stopped` 调 delete，因此 `terminated` 容器不会被 reaper 清理。
  - `worker.py:64` 的 audit_session 可能在相关操作中；外部失败仅 print/继续。
- 条件/数据流：管理员停用教师、角色变化、reset-password、logout-all、change-password 触发 terminate；若 Agent 不可用/超时/返回错误，DB 仍提交撤销、session 留 ready/idle；reaper 要等空闲 900s，且不识别“已停用用户”。
- 历史/DB：无需删除历史成绩；会话状态误标会阻塞后续恢复/资源回收，影响实验历史与配额。
- 前端：退出/停用页面可能立即显示成功，但实际容器仍在运行；需要明确异步清理状态/重试提示（若产品要求）。
- 测试：现有 `tests/test_auth_flows.py:892-957` 证明 stop 失败时 DB 不错误标 stopped、但用户状态/epoch 已提交；无真实 worker 清理、terminated 容器删除、进程崩溃/重试测试。
- 结论标签：**已证实**。

### C-04 缺少用于可靠外部清理的持久化任务

- 问题定义：如果验收要求“用户停用/撤销后，即使 API 进程崩溃或 Agent 暂时不可用，最终仍要可靠停止/删除容器并记录结果”，数据库事务 + 同步 best-effort 调用不足；需要持久化任务/Outbox 或等效状态机。
- 当前实现：全仓无 outbox/container_cleanup_jobs 表/持久事件；`worker.reap_sessions` 只做固定空闲/停止后的清理，不是按用户/撤销事件重试。`stop_sandbox` 失败只 print/catch。`sessions constants` 活动状态只有 creating/ready/idle/stopped。
- 数据流：用户状态事务与外部 Agent 调用不在同一持久单元；没有可恢复的任务记录可记录 attempts/last_error/next_retry。
- 条件：进程在 DB commit 后崩溃、Agent 长期故障、需要审计可追踪失败。
- 权限/历史：不影响授权决定（DB 是权威），但影响停用后的资源隔离/配额；不能把 outbox 误当权限机制。
- DB：**若采用可靠重试，必须新增 Migration/表**（outbox/cleanup queue，字段至少事件类型、user/session id、generation、status、attempts、next_attempt_at、locked_until、last_error、created/completed 时间）；若不要求进程崩溃后保证，则可选择 post-commit best-effort + 扩展 reaper，**无需 Migration**。
- 前端：若清理异步，停用/改密 UI 可显示“已撤销权限，容器清理中”；API 成功响应契约不应误导为容器已停止。
- 测试：需要 worker fixture、Agent 失败/重试、DB commit/审计失败、进程重启恢复、幂等消费。
- 结论标签：**已证实缺口；是否引入 Outbox 为设计决策，需产品确认可靠性级别**。

## 4. P0-D：名册导入的并发与事务边界

### D-01 文件读取 await 后的 final authorization / course-state 复核缺失

- 问题定义：导入权限和课程 active 状态必须在**写入事务的线性化点**验证，不能在 `await file.read()` 前验证一次后继续。
- 当前实现/数据流：
  - `courses/router.py:316-344` `async def import_roster`：
    1. `course = db.get(Course, course_id)`（321）
    2. `require_course_roster_import(db, user, course)`（326）
    3. `roles = current_role_set(...)`（327）
    4. 校验 mode（329-331）
    5. `raw = await file.read()`（332）
    6. 解析 CSV、查/写 User/UserRole/Enrollment、flush/audit（355-484）
    7. commit（484）
  - 没有在 332 后重新获取 User active/系统角色/AuthSession、Course 状态，也没有 User/Course 行锁。
- 条件：
  1. T1 上传前是管理员/本课程有效教师；T2 停用/降级 T1 或 archive 课程并 commit；
  2. T1 文件读数后仍继续处理并提交。
  - 或者 T1 读到 active，T2 archive 提交，T1 仍写新 Enrollment；或者 T1 读到 teacher Enrollment，T2 移除课程教师/降级并提交，T1 仍写入。
- 权限：入口 `require_roles("teacher","admin")` 对 T1 初始有效；`require_course_roster_import` 基于 Enrollment；Phase 1 有效 helper 也只看当前请求入口，不能阻止在途。
- 历史：导入写入的是当前课程成员关系，不应在课程归档/执行者无效后提交；历史已有 Enrollment/账号数据不应删除。
- DB：无需新表；必须在最终写事务获取 actor User 锁与 Course 锁，并重新校验，建议 Course `FOR UPDATE` 以串行化同一课程导入/教师管理/归档；锁顺序遵循 Phase 1 User→Course。
- 前端：当前上传期间切换课程/归档不会阻止导入按钮；应显示上传中状态、失败重试提示；后端仍为边界。
- 测试：无 PG 归档/停用与慢上传/慢解析并发测试；现有 `test_m02_users_courses.py:1029-1033` 只测归档后顺序导入。
- 结论标签：**已证实**。

### D-02 导入锁协议与 Phase 1 教师/课程锁的交互

- 问题定义：Phase 1 已规定教师分配/移除 `User(target) → Course → Enrollment`，管理员角色修改 `User → admin Role`，归档 `Course`。导入若要加锁必须使用兼容顺序，不能制造 `Course → User` 反向死锁。
- 当前数据流：`import_roster` 无任何 `FOR UPDATE`；更新 User、UserRole、Enrollment 并逐行 flush；Phase 1 的分配/移除会锁 User→Course。若简单在导入开始时“锁 Course 然后更新 User”，会与并发 `add_course_teacher`/教师降级/停用形成锁顺序反转；若锁 Course 并同时锁多目标 User，需按稳定顺序（例如 user_id 排序）。
- 设计约束：
  - actor 锁：`User(actor)` → `Course`（FOR UPDATE 或 SHARE，导入建议 FOR UPDATE 以序列化 roster 维护）；
  - 不锁目标学生 User，避免与 Phase 1 的 User→Course 反向；对目标账号并发变更通过最终读取/唯一约束/明确可接受的线性化处理；
  - 若未来确需锁目标用户，必须持有 actor→sort(target user ids)→Course 的全局一致顺序，并与 Phase 1 讨论调整，不可在单点补锁。
- 权限/历史：目标账号的停用/降级/角色变更在导入解析期间可能发生；当前不基于旧快照授权（只按再次读取），但无统一线性化说明。需在设计中定义“导入只以最终事务读到的 systems roles/active 为准；目标并发变更采用冲突/唯一约束或明确时间顺序”。
- DB：无新表；锁是已有行锁。索引不是必需；大量用户名查询使用 username unique 索引。
- 前端：无锁/并发 UI 提示；如需禁止切课/重复提交，前端可禁用。
- 测试：需验证导入与 Phase1 教师分配/降级/停用、归档、并发导入的真实 PostgreSQL 测试；当前无。
- 结论标签：**已证实当前未加锁；锁设计需验证（合理推断）**。

### D-03 重复导入/并发导入的确定性与 409 语义

- 问题定义：合法批次必须原子提交；预期业务冲突跳过；非预期异常整批回滚；并发冲突的结果和客户端可见语义需明确。
- 当前实现：
  - 逐行业务冲突写前识别（不依赖异常），合法行同事务；异常 catch rollback；唯一约束冲突整批 409；其他异常 rethrow（`courses/router.py:355-496`）。
  - 同课程全新同 `student_no` 并发：两边查无 → 争用户唯一约束；败者 409 整批回滚。
  - 同课程既有学生并发新选课：两边都见无 Enrollment → 争 `uq_enrollment_course_user`，败者 409。
  - 不同课程同一新用户名：username 冲突败者 409；重试后复用并建第二课程 Enrollment。
- 权限/历史：冲突 rollback 不删除任何既有 Enrollment/账号；失败方客户端若未收到完整响应，可能无法取一次性密码（既有 P2-08 设计取舍）。
- DB：`users.username` 唯一、`enrollments(course_id,user_id)` 唯一已存在；无新约束必需。建议导入明确 Course 锁后同课程失败竞态减少，但跨课程仍由 username 约束处理。
- 前端：409 需要可重试/刷新课程和名册；当前 UI 仅 display error，`importResult` 可能 stale（见 D-04/risk）。API response schema 不变；若新增 error code 则需同步。
- 测试：需 PG 并发导入同/不同课程、唯一冲突 409、整批 rollback/audit 计数、重试成功；现有只有 SQLite 顺序和错误分类单测。
- 结论标签：**当前行为已证实；产品是否接受整批 409 需确认**。

### D-04 P0-D 伴随的非 P0 导入质量问题（不作为 P0 访问控制结论）

这些是审计已知的 P2/导入健壮性问题，建议作为 Phase 2-D 的伴随小修或单独 Batch，不应借此升级为权限授权问题：

- `courses/router.py:336-344` 表头字段访问可能在 try 外触发惰性 `csv.Error` → 未被 484 捕获，畸形表头最终 500，而非文件级 400（**已证实**静态；未运行测试）。
- `:335` `decode("utf-8-sig", errors="replace")` 对非法字节静默替换 U+FFFD，可能污染姓名（**已证实**；无非法编码测试）。
- `:379-386` 先 `seen_student_numbers.add` 再校验缺姓名/超长，首行非法会阻止后续合法同号行（**已证实**；需产品语义/测试）。
- `:316-484` async 路由中文件读取后执行同步 SQLAlchemy/Argon2，可能阻塞事件循环（**合理推断**；无负载测试）。
- `:332` 2MB 限制在整文件读入内存后检查（**已证实**代码）。
- 成功响应/审计：审计含摘要，但冲突明细/改名前后的姓名/统一 request_id 不完整（**已证实**；不影响权限）。
- `ConsolePages.tsx:1006-1023,1174-1209,1501-1510` 异步加载/导入无请求序号，切课可能让旧结果覆盖新课程（**已证实代码；无前端测试**）。
- 前端 `canImportRoster` 与后端有效 helper 语义一致；直接 API 不能绕过权限（按 Phase 1 证据）。

## 5. 跨模块/历史/数据库/前端结论

### 5.1 必须保留的实现

- Phase 1 锁协议：管理员 `User→admin Role`、教师分配/移除 `User→Course→Enrollment`、`lock_admin_role`、有效教师判断与计数；本轮不得重设计或回退。
- M01 用户/认证锁：`lock_user`、AuthSession/jti 校验、refresh 轮换/重放处理、停用/角色变更撤销会话/停止容器的语义；M01 逻辑不修改。
- Course Service 的读取/操作区分、归档历史读取保留、`require_course_activity` / content editable 的语义（可在 Phase 2 扩展为带锁 helper，但不能把 draft 和 archived 混成“全部禁止读取”）。
- 名册导入的 `safe/update_profile`、纯学生/active/课程角色条件、逐行业务冲突、统计恒等式、一次性密码与审计事务。
- 所有审计与业务写入同 Session/commit；不得把密码/令牌/临时密码写入审计/日志。

### 5.2 数据库与 Migration

- P0-B/P0-D 和 P0-C 的 in-flight actor 复核、final Course/User 锁：**不需要 Migration/新表/索引**，使用已有 `courses`/`users`/`roles`/`enrollments` 行和行锁；现有 `uq_enrollment_course_user`、username unique 约束保留。
- 若产品确认需要“进程崩溃后仍可靠清理外部容器/失败重试”的 C-04，则需新增 outbox/cleanup queue 表及对应 Migration；不采用时只能提供 best-effort/进程存活重试，必须写入风险接受。
- role/status CHECK、审计字段/索引、历史数据清理属于 P1/P2，不在 P0-B/C/D 修复范围；如改必须独立 Migration/审批。
- 现有历史 Enrollment、提交、成绩、审计不应被删除/重写；任何新增清理/归档只允许更新状态或追加记录，不级联删除历史。

### 5.3 前端影响

- API 成功字段不需改变即可实现 P0-B/C/D 的后端修复；新增拒绝可能使用已有 401/403/409，前端需显示冲突/重试而不是自动重放写请求。
- 若产品选择“归档后既有会话只读”，教师/学生工作区需要禁用 compile/run/工作区写/terminal，并展示只读历史；需产品与 UI 设计。
- 名册导入仍保持 `created/createdCount/existing/enrolled/updated/skipped/conflicts` 响应结构；前端应加请求归属/取消/错误重试；有 D-04 race 的修复应同步。
- 管理员课程页最后教师二次确认、archived 课程教师移除入口需与 P0-B 决策同步；当前 Phase 1 有效教师语义下 UI 仍按历史教师数估算，需 Phase 2 设计补充。
- 停用/清理异步（若采用 outbox）前端可显示“权限已撤销/后台清理中”，但不能改变已生效的认证撤销语义。

### 5.4 测试现状与必须新增

- 本轮未运行测试/服务；基线引用 Phase 1 报告：真实 PostgreSQL 16.2 下 M02 Phase 1 13 passed、M01+M02 并发 32 passed、全量 143 passed/2 skipped、前端构建通过。
- P0-B/C/D 当前缺少真实 PostgreSQL 并发/故障/回滚/历史测试；具体场景见 `M02_PHASE2_TEST_PLAN.md`。
- 必须使用真实 PostgreSQL 16（锁/隔离/唯一约束），不能只用 SQLite `create_all` 或 mock DB。所有并发测试用 CommitGate/Barrier/锁探查，不用 sleep 猜序。

## 6. 最终报告：七个问题

1. **P0-B/C/D 分别是什么？**
   - P0-B：档案归档状态与下游写活动的生命周期/并发闸门（B-01～B-08）。
   - P0-C：在途认证/授权重验与外部 Agent/容器操作的数据库一致性（C-01～C-04）。
   - P0-D：名册导入的 final-transaction 授权、课程锁、并发导入与整批事务语义（D-01～D-04）。
2. **哪些必须优先处理？**
   - 先 B-01/B-02/B-03（归档 vs session/submission/content）和 D-01/D-02（import await/final lock）；这些直接违反“归档后不得新增活动”和“有效执行者不得在授权撤销后写”。
   - 再 C-01（in-flight 用户授权）、C-02（外部副作用）与 B-04/B-05/B-06 的明确规则；C-03/C-04 作为资源可靠性和 Outbox 决策。
3. **依赖关系？**
   - B、D 都依赖新增统一的 Course final lock/helper 与 Phase 1 的 User→Course 锁顺序；D 必须在 import 写事务取得 actor User→Course，且不能反向锁目标 User。
   - C-01 依赖 User/AuthSession 复核协议；B-02 的最终提交同时需要 C-01 与 Course 锁。
   - B-04/B-05/B-06 依赖产品明确 archived 后哪些写/读/重评/既有会话动作允许。
   - C-04（Outbox）依赖产品确认“进程崩溃后可靠清理”的验收级别；不能先引入再论证。
4. **是否需要 Migration？**
   - P0-B、P0-D、P0-C 的 in-flight 授权/final lock、补偿性外部操作：不需要 Migration。
   - 仅 C-04 若采纳持久化容器清理/重试，需要新增 outbox/cleanup 任务表及 Migration；否则只能接受 best-effort 风险。
5. **是否需要前端？**
   - 后端 P0-B/C/D 修复本身可保持成功响应契约；但归档后既有会话只读、最后教师确认口径、导入并发错误/结果归属和清理“后台处理中”提示需要前端适配，取决于产品决策；不能只靠前端保护。
6. **哪些现有实现必须保留？**
   - Phase 1 管理员/教师锁与有效教师判断；M01 认证/会话撤销；Course Service 的读取/操作分离与历史读取；名册 safe/update_profile、冲突前识别、统计与事务/审计；不得用删除历史 Enrollment/成绩/审计来消除 409。
7. **推荐拆分批次？**
   - **Phase 2A（P0-B 核心）**：Course lock helper + archive vs session/submission/content final check；随后 B-04/B-05 根据产品规则纳入。
   - **Phase 2B（P0-D）**：导入改同步解析 + actor User→Course FOR UPDATE 的 final write transaction；并发唯一冲突/重试/审计/统计回归。
   - **Phase 2C（P0-C 核心）**：in-flight actor/AuthSession 复核，外部 create/delete/snapshot 失败补偿；不依赖 Outbox。
   - **Phase 2D（C 的可靠清理）**：若确认需要崩溃恢复，再引入持久化 outbox/cleanup queue + worker 重试；否则记录风险接受。
   - **Phase 2E（前端/伴随 P2）**：归档只读 UI、导入请求归属/失败提示、CSV/编码/2MB/审计增强；与后端契约同步，不混入 P0 锁修复。
   - 顺序建议：2A → 2B → 2C →（决策）2D → 2E；每个批次先建立真实 PostgreSQL 失败测试，再最小修改、全量回归和锁顺序检查。

## 7. 本轮状态

**只读审计完成，未开始 Phase 2 实施。** 当前工作区中的 Phase 1 改动和新增测试保持原样，其他未跟踪文件未触碰。下一步需人工确认本报告的 P0-B/C/D 范围、产品决策（尤其 archived 既有会话/重评申诉、容器清理可靠性）和推荐批次后再进入编码。
