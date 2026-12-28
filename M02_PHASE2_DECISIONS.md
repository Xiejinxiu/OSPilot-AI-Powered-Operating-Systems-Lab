# M02 Phase 2 实施前决策确认单（2A–2E）

- 日期：2026-12-28
- 仓库基线：分支 `M2`，HEAD `dbf57d57463304f58811527b3b8591bd4383e00c`；叠加已验收但仍在工作区的 Phase 1 改动
- 状态：**待人工确认，尚未进入 2A 编码**
- 本文件性质：新增的实施前决策确认单；不修改任何既有 `M02_PHASE2_*.md`、代码、测试、Migration 或配置
- 本轮动作：只读源码核对 + SQLAlchemy 静态编译验证；**未启动 PostgreSQL、容器、服务，未运行测试或迁移**
- 与既有文档的关系：如本文件与既有 Phase 2 设计稿冲突，以人工确认后的本文件为准，确认后再回写设计稿
- 证据标签沿用：**已证实**（源码/迁移/静态编译直接证明）、**合理推断**（由代码结构推导、本轮未运行复现）、**待验证**（需要真实 PostgreSQL/Agent 环境或产品口径确认）

---

## 0. 结论摘要

你的审计反馈总体成立。本轮依赖核查进一步收紧了四个地方：

1. **Course 锁模式确认**：SQLAlchemy `with_for_update(read=True)` 在当前环境生成 `FOR SHARE`，`.with_for_update()` 生成 `FOR UPDATE`；普通课程写用 `FOR SHARE`，归档/恢复用 `FOR UPDATE`。不得用 `FOR KEY SHARE` 代替。
2. **锁顺序需要修正**：不能简单写成“先锁 actor、再锁 target”。管理员 A 操作 B、管理员 B 同时操作 A 时会产生 A→B 与 B→A 的行锁环。**所有涉及的用户行必须先按 User ID 排序、去重，再统一加锁**；之后才允许 admin Role → Course → 业务行。
3. **B-07 有一个必须同时处理的衍生问题**：允许“仅 archived 课程教师”的用户降级后，若之后恢复课程，可能出现“恢复后的 active 课程没有有效教师”。是否在恢复时要求有效教师，需要一并确认；不能只改降级检查。
4. **2B 与 2D 存在真实依赖**：阻断 HTTP 入口不能阻止已经建立的 terminal/IDE WebSocket。若 2B 宣称“归档后既有会话完全只读”，就必须提前包含断开/重试机制；否则 2B 只能验收“HTTP 入口与 DB 写闸门”，完整只读要等 2D。

需要你确认的决策共 8 项，列在 §2；其中 DEC-01、DEC-03、DEC-04、DEC-05、DEC-08 是产品口径，DEC-02、DEC-06、DEC-07 是规则/范围确认。

---

## 1. 已收敛的技术结论（建议随总确认一并批准）

### 1.1 Course 锁模式和 SQLAlchemy 写法

批准的协议：

- **普通课程写操作**：取得 `Course FOR SHARE`，检查课程未 archived，在同一事务内完成数据库写并提交。
- **归档/恢复**：取得 `Course FOR UPDATE`，修改课程状态并提交。
- **课程教师增删、名册导入**：继续使用 `Course FOR UPDATE`。这是 Phase 1 已有做法，并且最后教师/名册一致性不能只靠多个共享锁完成。
- **不能使用 `FOR KEY SHARE` 代替 `FOR SHARE`**。

静态编译验证（本机 `.venv` + PostgreSQL dialect，未连接数据库）：

```text
with_for_update(read=True)             -> SELECT ... FOR SHARE
with_for_update()                      -> SELECT ... FOR UPDATE
with_for_update(key_share=True)        -> SELECT ... FOR NO KEY UPDATE
with_for_update(read=True, key_share=True) -> SELECT ... FOR KEY SHARE
```

说明：

- 归档的 `UPDATE courses SET status=...` 属于非键列更新，普通 SQL UPDATE 获取的是 `FOR NO KEY UPDATE`。`FOR KEY SHARE` 与 `FOR NO KEY UPDATE` 不构成互斥，可能无法阻止并发归档；当前 `_transition_course` 显式使用 `FOR UPDATE`，但共享协议不能依赖归档写者“恰好”使用更强的锁。
- `FOR SHARE` 与 `FOR UPDATE`/`FOR NO KEY UPDATE` 冲突，能够保证归档与普通写互斥。
- SQLAlchemy 的 `key_share=True` 单独使用并不等于 `FOR KEY SHARE`（实测为 `FOR NO KEY UPDATE`），因此不能凭参数名猜测锁语义；实施时必须用编译测试锁定实际 SQL。

### 1.2 统一锁顺序

**所有新锁都必须遵守下面的顺序；不允许反向获取。**

| 层级 | 锁对象 | 模式 | 规则 |
|---|---|---|---|
| 1 | 所有涉及的 `User` | `FOR UPDATE`（复用 `lock_user`） | 先收集本次事务真正涉及的 actor + target user IDs，去重后按 `users.id` 升序逐个锁定；不能先锁 actor 再锁 target，也不能等锁到中途再回头锁更小的 ID |
| 2 | `admin` Role | `FOR UPDATE`（Phase 1 `lock_admin_role`） | 仅当事务可能改变活跃 admin 集合时获取；在 User 之后、Course 之前 |
| 3 | 所有涉及的 `Course` | 普通写 `FOR SHARE`；归档/恢复/教师增删/名册导入 `FOR UPDATE` | 多课程必须按 `courses.id` 升序；不能只按查询返回顺序 |
| 4 | 业务行 | `Enrollment` / `AssignmentQuestion` / `Workspace` / `GradeRun` / `RegradeBatch` 等 | 必须在 Course 之后；各域内部使用稳定顺序 |

补充约束：

- **final auth 读取 `AuthSession` 不需要加行锁**：在持有 actor `User FOR UPDATE` 后，读取 `get_active_auth_session` 即可；M01 的所有 AuthSession 撤销/轮换事务都先持 `User` 锁。若将来确需显式锁 AuthSession，必须排在 `User → RefreshToken → AuthSession` 的 M01 顺序中，不能插到 Course 之后。
- **final auth 不能信任 ORM 缓存**：锁定后要使用 fresh query（`populate_existing` / 重新查询）读取 `is_active`、当前系统角色、课程角色和 AuthSession。
- **默认 READ COMMITTED**：final auth 的“锁后读取”语义建立在 PostgreSQL 默认 READ COMMITTED 上；若未来改变隔离级别，必须重新论证并测试。不得把请求入口读到的 User/角色/JWT claims 当作最终事实。
- **worker 不获取 User/Course 锁**：当前 worker/reaper 使用 `SKIP LOCKED` 处理 GradeRun、使用 advisory lock 处理 reaper；当前工作区（含并行 M03 改动）worker 完成评测时还会对 `AssignmentQuestion` 持 `FOR SHARE`。无论如何，若 worker 在已持有 GradeRun/AQ 行锁后再申请 Course/User 锁，会与“API 先 Course、后 GradeRun”的交易形成反向顺序，产生死锁。2B 对“已排队/运行中的 GradeRun”的处理必须与此一致（见 DEC-04）。
- 实施前要用 SQLAlchemy 编译测试逐个断言实际 SQL 是 `FOR SHARE` 或 `FOR UPDATE`；不得只检查 ORM 参数名。

### 1.3 完整锁顺序表（覆盖你点名的六种事务）

| 场景 | 锁顺序 | 当前证据 / Phase 2 变化 |
|---|---|---|
| 登录 | `User FOR UPDATE` → 创建 RefreshToken/AuthSession | M01 `auth/router.py:61-105`；不修改 M01 |
| Refresh | `User` → `RefreshToken` → `AuthSession` | M01 注释明确写在 `auth/router.py:132-146`；`lock_user` 在 `security.py:203` |
| 登出 / 登出全部 | `User` → `RefreshToken` → `AuthSession`；外部 stop/disconnect 在调用方事务中 | `auth/router.py:261-365`、`369-425`；外部调用是 `sessions/service.py:76-119` |
| 修改密码 | `User` → 现有令牌/会话撤销路径 | `auth/router.py:439-466`，入口 `lock_user` 在 450 |
| 管理员创建 / 改用户、停用、系统角色变更 | **涉及的 Users（actor + target，排序）** → `admin Role`（仅 admin 集合变化；Phase 1 在 before/new 含 admin 时会加锁，保持不弱化）→ 相关 `Course`（teacher 降级/停用需要与归档、恢复协调时，按 ID 排序，FOR SHARE）→ 角色/启停写 | 当前 Phase 1 只锁 target（`administration/router.py:133,149`）；2A 需把 actor 一起按序锁。`lock_admin_role` 在 `administration/service.py:31-33`。相关 Course 锁是 B-07 的竞态要求，见 DEC-01 |
| 课程教师增删 | **Users（actor + target，排序）** → `Course FOR UPDATE` → `Enrollment FOR UPDATE` | 当前 Phase 1 只锁 target 教师（`courses/router.py:217,220,267,268`）；2A 需把 actor 一起按序锁。`remove_course_teacher` 的 archived 拒绝在 271-272 |
| 普通课程写（作业/题目/日程/发布等） | actor User →（读取 AuthSession/当前角色）→ `Course FOR SHARE` → 业务行 | Phase 2B 新增；各入口最终事务持有 |
| 归档 / 恢复 | actor User → `Course FOR UPDATE` | 当前 `_transition_course` 只锁 Course（`courses/router.py:109-129`）；2A 需加入 actor final auth |
| 名册导入 | actor + 已存在目标 Users（排序、去重）→ `Course FOR UPDATE` → Enrollment / 新 User 插入 | Phase 2C；新 User 无行可锁，见 §4 |
| 题库发布级联 | actor User → 受影响 Courses（排序，FOR SHARE）→ `AssignmentQuestion` / AQV / GradeRun | Phase 2B；不能只过滤 archived 而不锁课程 |
| 评分 / 申诉写 | actor User → `Course`（按允许矩阵决定 SHARE/状态检查）→ GradeRun/RegradeBatch/Appeal | Phase 2B；worker 不反向锁 Course，见 DEC-04 |
| worker/reaper | 无 User/Course 锁；GradeRun、AssignmentQuestion（当前 worker 完成路径）、Session 等业务行锁 + advisory lock | `worker.py:80-159`（reaper）；如未来需要改顺序，必须重新论证 |

**无死锁论证：**

- M01 链和 M02 链只共享 `User` 这个最前置前缀，且 M02 final auth 只读取 AuthSession、不持有 RefreshToken/AuthSession 行锁。
- 所有多用户事务都按 User ID 升序。管理员互相停用/降级、互相增删课程教师、名册导入涉及多个目标用户时，均以同一排序获取，不会出现 A→B/B→A。
- 课程相关事务都先持 User、后持 Course；Phase 1 的教师增删已经按 target User → Course → Enrollment 执行，Phase 2 只是把 actor 加入排序后的 User 集合，不反转已有顺序。
- 多课程操作按 Course ID 升序，避免题库级联与另一多课程操作互锁。
- worker 不申请 User/Course 锁，避免 `Course → GradeRun` 与 `GradeRun → Course` 的环。
- 仍需在实施批次中用真实 PostgreSQL 的并发用例验证上述论证；本轮没有运行数据库。

### 1.4 必须保留的既有实现

- Phase 1：admin Role 锁、最后活跃管理员保护、教师降级前 Enrollment 检查、有效教师判断、课程教师 `User（target）→ Course → Enrollment` 顺序；2A 只做“把 actor 加入同一 User 排序集合并做 final auth”的最小接入，不重写其语义。
- M01：令牌签发/轮换、RefreshToken 链、AuthSession 撤销、登出/登出全部、改密、用户 epoch；不修改其状态机。final auth 复用 `security.lock_user`、`security.get_active_auth_session`、`current_role_set`。
- 读取逻辑：archived 课程、作业、提交、成绩、导出等历史读取仍然允许；不得为了禁止新活动而关闭历史读取。
- 名册导入：`safe/update_profile` 模式、纯学生/启用账号/课程角色规则、一次性初始密码、统计恒等式、审计同事务、现有 `users.username` 唯一和 `uq_enrollment_course_user` 唯一约束。
- 历史数据：不得删除 archived Enrollment、提交、成绩、GradeRun、Review/Audit；不得用物理删除“解决”409。
- 不引入全局 RBAC 重构；不把 Outbox 扩展成通用事件总线。

---

## 2. 需要人工确认的决策

| 编号 | 决策 | 建议 | 是否需要 Migration |
|---|---|---|---|
| DEC-01 | 仅作为 archived 课程教师的用户，是否允许降级系统 teacher 角色 | **允许**；保留历史 Enrollment；只对未 archived 课程执行降级前检查和最后有效教师保护 | 不需要 |
| DEC-02 | 归档课程能否继续创建/修改教学内容、题库级联、bootstrap 补 Enrollment | **禁止**；B-04 题库发布不得改写 archived 课程；B-08 bootstrap 不得向 archived 补 Enrollment | 不需要 |
| DEC-03 | 归档后既有会话/工作区/terminal/IDE 的行为 | **只读冻结**：允许历史/文件读取与结束会话清理；禁止 compile/run、工作区写/重置、resume、新会话、新提交、terminal enter/auth；已建立 terminal/IDE 连接需断开（可靠性见 2D） | 不需要（断开可靠性可能触发 C-04） |
| DEC-04 | 归档后重评、调分、申诉、在途 GradeRun 的规则 | **不要统一禁止**：禁止新的自动级联/自动 GradeRun/批次重试/新申诉；允许教师人工单次重评和显式调分（审计）；允许处理已有申诉；允许归档前已创建/运行中的 GradeRun 完成 | 不需要（但如果要求中途取消 GradeRun，可能需要新状态，需重新设计） |
| DEC-05 | 容器清理是否要求进程崩溃/Agent 长期故障后可靠恢复 | **正式生产建议要求**：最小持久化清理任务 + 幂等 worker + 重试，新增 cleanup 表和 Migration；若不做，必须书面接受 best-effort 残余风险 | C-04 需要；C-02/C-03 视状态方案而定 |
| DEC-06 | 名册唯一/并发冲突语义 | **整批原子**：任一行唯一冲突或非预期异常，整批 rollback 并返回 409，可重试；不得捕获后继续提交部分结果 | 不需要 |
| DEC-07 | 2A 范围：是否允许对 Phase 1 入口做最小 final-auth 接入，并包含一个普通课程写垂直切片用于验收 | **建议允许**。不是重设计 Phase 1，只是把 actor 加入已排序 User 集合、复用现有锁/认证 helper；2A 至少用 assignment create 这类无外部副作用的写入口证明归档/停用/降权/会话撤销与写入的互斥 | 不需要 |
| DEC-08 | 课程恢复时是否检查有效教师 | **二选一，建议先看产品是否要保护 active 课程最后教师**：若要求保护，则恢复时无有效教师返回 409，并配套 teacher 降级/停用与 Course 锁的并发协调；若接受现有“active 课程可无教师”语义，则选 B，不新增恢复检查 | 不需要 |

> 关于 DEC-08：当前系统本来就可以出现无有效教师的 active 课程——管理员显式 `confirmRemoveLast=true` 移除最后教师、停用最后一名有效教师、或从 draft 激活一个没有教师的课程。因此“active 课程必须至少有一名教师”不是现有硬不变量，DEC-08 若要求恢复时必须有教师，是**加强规则**，不是单纯恢复旧规则。若允许 archived-only 教师降级后直接恢复课程，最后教师确认保护可能被“归档 → 降级 → 恢复”绕过。请明确选择“恢复时检查”或“接受 active 课程可无教师”。若选择检查，还必须按 DEC-08 说明处理与降级/停用的并发。

---

## 3. 决策详情

### DEC-01：archived 课程教师的系统角色降级（B-07）

**现状**

- Phase 1 的 `admin_update_user` 在移除 `teacher` 系统角色时检查该用户的全部 `Enrollment.role='teacher'`（`administration/router.py:150-167`）。
- archived 课程禁止移除课程教师（`courses/router.py:271-272`）。
- 因此仅有 archived 课程教师关系的用户在管理员界面会一直得到 409，无法降级，也无法通过现有接口清除该关系。

**建议规则**

1. archived 课程不再保留“有效教师操作权限”概念；只保留历史 Enrollment。
2. 仅检查**未 archived 课程**的 teacher Enrollment 是否阻止系统 teacher 角色移除。
3. 允许降级；不删除 archived Enrollment。
4. 降级后该用户不再通过 `require_roles("teacher", ...)`，因为当前系统角色已不是 teacher；`is_course_teacher` 也同时要求 active + 当前系统 teacher + 课程 teacher Enrollment。
5. 最后有效教师保护和 `count_effective_course_teachers` 只对未 archived 课程生效；archived 课程不做最后教师确认。
6. 课程教师移除接口对 archived 课程继续保持 409；不通过“删除历史关系”来绕过。
7. 降级检查必须用 Course 锁做最终判定：`admin_update_user` 在检查该用户的 teacher Enrollment 前，按 `course_id` 升序对这些 Enrollment 对应的 Courses 持有 `FOR SHARE` 到提交；否则“仅未归档课程”的判定可能与并发的归档/恢复交错。锁顺序仍为 Users → admin Role → Courses。这是 B-07 的判定一致性要求，不取决于 DEC-08 是否新增恢复硬闸门。

**安全性核查（已证实）**

- `is_course_teacher` 当前要求用户 active、当前系统角色含 teacher、课程 Enrollment 为 teacher（`courses/service.py:51-58`）；降级后不满足。
- `require_roles("teacher","admin")` 依赖当前系统角色（`security.py:239-244`）。
- 名册管理入口 `can_manage_roster` / `require_course_roster_import` 对 archived 直接拒绝（`courses/service.py:90-105`）。
- `can_read_course` 的教师/管理员读取能力来自当前系统角色（`courses/service.py:145-149`）；历史 Enrollment 本身不是读取通行证。

**需要一并确认的语义**

- 若管理员以后**重新授予**该用户系统 teacher 角色，已保留的 archived Enrollment 会再次被 `is_course_teacher` 判定为课程教师关系。此时 archived 课程仍会因归档闸门拒绝操作，但“历史 Enrollment 在重新授权后恢复关系”是否接受，请确认。本文建议接受，因为它不删除历史，且不产生 archived 操作权限。
- **恢复课程**：见 DEC-08。若没有配套恢复检查，可能出现 active 课程无有效教师。

**处理范围**

- 最小修改点：`admin_update_user` 的 teacher 降级检查改为只考虑未 archived 课程；必要时在查询中 join `Course` 判断状态。不得改变 M01 认证、系统角色枚举、课程教师移除接口的 archived 行为。
- 该规则属于 Phase 1 行为的显式调整，必须在确认后单独测试并记录，不能作为“顺手修改”混入其他重构。
- 建议与 DEC-08 同批实现，避免“归档 → 降级 → 恢复”造成无教师 active 课程的中间漏洞。

**测试要求（实施时）**

- 仅 archived 课程教师：降级 200，系统角色移除，Enrollment 保留。
- 同时有 active + archived 课程教师：降级 409；移除 active 教师关系后，若只剩 archived，降级 200。
- 并发：teacher 降级与 restore/归档并发；最终结果必须按锁内课程状态线性化，不能出现“恢复后仍按旧 archived 状态完成降级”的不一致。
- 降级后教师入口/helper/名册入口均拒绝；历史读取仍按既有规则。
- 恢复课程无有效教师时按 DEC-08 处理。
- 并发：降级与 archive、教师移除与教师的并发顺序，最终状态必须符合“未归档课程才保护最后有效教师”。

### DEC-02：归档课程的教学内容、题库级联与 bootstrap（B-03/B-04/B-08）

**建议**

- 归档后禁止任何新教学内容写入：作业创建/修改/发布、日程修改、题目增删改、题目加入作业、发布等。相关入口已有入口级校验的，保留原语义；Phase 2B 增加最终事务中的 `Course FOR SHARE` + 状态复查。
- B-04：发布新题库版本时，不得改写 archived 课程的 `AssignmentQuestionVersion/current_version`，不得为其创建自动重判批次。级联查询必须 join `Course`；同时必须锁受影响课程（按 `courses.id` 排序），不能只做查询过滤。
- B-08：`bootstrap` 不得向 archived 课程补 Enrollment。bootstrap 不是请求期路径，不纳入本次 User/Course 行锁协议；但如果它可以和 API 并发运行，需另行论证。
- 读取、历史查看、成绩/提交/导出仍允许；不做“全站 archived 只读”的读取禁令。

**为什么不是只做入口检查**

- 归档与内容写如果只检查入口状态，写事务可能在归档提交之后才提交（B-03）。必须让普通写持有 `Course FOR SHARE` 到提交，归档持有 `Course FOR UPDATE`，形成线性化点。

**测试要求（实施时）**

- archive 先提交时，内容写最终 409 且无 DB 写入；内容写先持共享锁时，archive 等待其提交。
- 题库发布在 archived 课程上不改 AQV、不创建 GradeRun；active 课程正常同步。
- bootstrap 重跑不向 archived 补 Enrollment。
- 归档前后读取/历史数据不变。

### DEC-03：归档后既有会话、工作区与 terminal/IDE（B-01/B-06）

**现状证据**

- 新建/恢复会话入口会检查课程 active（`sessions/router.py:79,298`，helper 在 `courses/service.py:131-137`），但工作区入口 `_workbench_session` 只检查会话状态（`sessions/router.py:106-112`），compile/run/workspace/terminal 没有课程状态检查。
- `launch_or_resume_session` 已持 User 锁并复核 AuthSession（`sessions/service.py:184-191`），但没有最终课程锁/归档复核。
- 会话内工作台有：compile、workspace 列表/文件读、文件写、reset、run、processes、resume、end session、terminal enter、internal terminal-auth（`sessions/router.py:139-460`）。
- `enter_terminal` 及 terminal cookie 的内部认证不等于对已建立 WebSocket 的持续控制；仅堵 HTTP 入口不能保证已连上的终端停止运行代码。

**建议的只读矩阵（需确认）**

| 操作 | 归档后建议 | 说明 |
|---|---|---|
| 查看会话详情、历史提交/成绩、导出历史 | 允许 | 历史读取 |
| GET workspace 列表、GET workspace 文件、GET processes | 允许 | 只读 |
| PUT workspace 文件、POST workspace reset | 禁止（409） | 修改工作区 |
| compile、run | 禁止（409） | 代码执行 |
| 新建会话、resume 会话 | 禁止（409） | resume 还必须最终检查 `AssignmentQuestion.status=active` |
| terminal enter、internal terminal-auth | 禁止/拒绝新连接 | 新 terminal/IDE 入口 |
| 新 submission（含重复请求） | 禁止；重复幂等请求按现有语义保留但不得产生新提交 | 写入/评测活动 |
| 主动结束会话（DELETE session） | **建议允许** | 仅清理用途；会删除外部沙箱，可能使用户不能继续读取工作区，需产品确认 |
| 已建立的 terminal/IDE WebSocket | 必须断开或使其无法继续执行代码 | 仅靠新入口 409 不够；见下面的批次依赖 |

**批次依赖（关键）**

- 2B 可以做完整的 HTTP/DB 闸门，但**已建立的 terminal/IDE WebSocket 的断开是外部副作用**，其可靠重试属于 2D 的 C-02/C-03/C-04 范围。
- 如果要求 2B 上线即“归档后完全只读”，则 2B 必须同时包含至少 best-effort 的 `disconnect_sandbox` 断开调用；若要求崩溃/Agent 故障后的可靠断开，则必须把 2D 的持久清理机制提前，或明确接受中间窗口。
- **2B 独立验收必须明确写清：是“HTTP/DB 写入闸门验收”，还是“包含已建立连接断开的完整只读验收”。** 本文件建议：2B 同时做 best-effort 断开，2D 完成可靠重试；在 2D 完成前不得对外宣称已保证“所有已建立连接均已停止代码执行”。

**其他建议**

- 归档后不自动停止所有容器：读工作区仍需要容器/Agent 可用；但应禁止写/执行，并断开交互式终端/IDE 连接。
- 恢复课程后，会话历史保留；新建/恢复受最终状态检查约束。
- 建议对所有人（包括教师/管理员）统一执行归档只读闸门；教师排障不能成为继续执行代码的例外，除非产品另行明确。

### DEC-04：归档后的重评、调分、申诉与在途 GradeRun（B-05）

**建议矩阵（需确认）**

| 操作 | 归档后建议 | 理由/边界 |
|---|---|---|
| 题库发布自动级联 | 禁止 | B-04；不能改写历史版本、不能自动建重判 |
| 自动 GradeRun、批量自动重评、批次重试 | 禁止新建 | 避免归档后自动产生新评测活动 |
| 教师人工单次重评 | **建议允许，但必须是显式、可审计的纠正** | 不计为自动教学流程；需要审计原因/操作者/目标提交；不得自动扩散到其他提交 |
| 成绩调分（grade adjustment） | **建议允许，显式审计纠正** | 保留历史成绩不等于禁止纠错；应保留前后值/原因 |
| 学生新申诉 | **禁止** | 归档后不再开启新申诉；现有接口的 `can_student_access_course` 当前允许 archived，需要新增闸门 |
| 处理已有申诉 | **允许关闭/处理** | 已有未结申诉需要收尾；若处理过程触发重评/调分，按上两条人工纠正规则执行 |
| 归档前已创建/运行中的 GradeRun | **建议允许完成** | 属于归档前的在途工作，线性化点在归档之前；不创建新的 GradeRun。若产品要求严格冻结，需要另行设计 worker 取消/暂停，并重新论证锁顺序 |
| 成绩/历史读取与导出 | 允许 | 历史读 |

**风险提示**

- 允许人工重评/调分意味着归档后的成绩仍可能变化；这是有意的审计纠正，不是学生活动。若产品要求“成绩绝对冻结”，应选择全部禁止并要求先恢复课程，这需要明确确认。
- 若不允许在途 GradeRun 完成，worker 就不能在持有 GradeRun 锁后再去申请 Course/User 锁（会与 API 的 `Course → GradeRun` 顺序相反）；需要与 2A/2D 一起重新设计取消协议。因此本文件推荐“允许已完成创建的 GradeRun 完成”。
- 现有 worker 重试/批处理路径不得因为增加归档检查而反向获取 Course 锁；应在创建新 GradeRun 的 API 入口做归档闸门，并保留已有任务的线性化语义。

### DEC-05：C-02 / C-03 / C-04 的拆分与容器清理可靠性

#### C-02：数据库状态与外部副作用的一致性

当前已证实的位置：

- 会话创建/恢复中 `create_sandbox` 发生在 DB commit 之前（`sessions/service.py:159-306`，创建在 269 附近）。
- submission 的 `capture_snapshot` 发生在最终 DB 写/commit 之前（`submissions/router.py:90`，最终 commit 在 136）。
- 登出/停用会调用 `terminate_user_sessions`，其中 stop/disconnect 在调用方事务提交前；`end_session` 先 delete sandbox 再 DB commit（`sessions/router.py:314-331`）。
- 因此当前存在失败/崩溃后的孤儿容器、孤儿快照、以及“外部已完成但 DB 回滚”的不一致窗口。

建议原则（不是简单把外部调用搬到 commit 后）：

- **先做授权/状态检查，再做外部副作用；任何需要外部资源才能继续的写操作，必须在最终事务中持锁并完成必要的复查。**
- **session 创建**：建议在外部 `create_sandbox` 前拿到 actor User + `Course FOR SHARE` 并复查未归档，持锁到业务行提交；否则先创建后复核失败会留下孤儿。若 Agent 调用很慢，需要接受短暂阻塞，不能用“先做再补偿”掩盖崩溃窗口。
- **submission snapshot**：可以在昂贵快照后进入最终事务，再锁 actor/Course 并复查 User、AuthSession、角色、课程、作业题状态、截止时间等；最终检查失败则不写提交/快照 DB 记录。未引用的外部快照需要清理/GC 策略；不能假定“回滚 DB 就会回滚快照”。
- **stop/disconnect/delete**：见 C-03；数据库授权撤销与外部清理不能用一个“已 terminated”状态混淆。
- **任何外部调用失败不得被静默吞掉并谎报成功**：至少保留失败审计/可观察状态，并让后续重试有依据。
- 需要为每个操作列出“外部调用先/后、锁持有多久、失败补偿、崩溃残留”的矩阵；不能统一宣称“移到 commit 后 = 可靠”。

#### C-03：stop/delete 幂等性、reaper 覆盖与状态语义

当前已证实的问题：

- `terminate_user_sessions` 对 stop 失败仅 `pass`，对 disconnect 失败也 `pass`；stop 成功则把 `LabSession.status` 设为 `terminated`（`sessions/service.py:76-119`）。
- worker 的 reaper 只挑选 `ready`/`idle` 且超过 idle 阈值的会话 stop（`worker.py:91` 附近的查询），只挑选 `stopped` 且超过 destroy 阈值的会话 delete（`worker.py:132-146`）。
- 因此登出/停用产生的 `terminated` 会话不会被 reaper 纳入后续 delete；成功 stop 不代表容器最终被删除。
- `end_session` 在 delete 成功后才提交 terminated；如果 DB commit 失败，也会留下“DB 认为会话还在、外部容器已删除”的不一致。

建议：

1. Agent 的 stop/delete 必须幂等；已停止、已删除、不存在等结果要按现有 Agent 契约验证并明确处理（**待验证**，实施前需提供 Agent 接口行为证据）。
2. 区分“访问撤销/逻辑终止”和“容器已删除”；不能用一个 `terminated` 同时表示两件事。
3. stop 失败时不得把会话错误标成已终止；保留可重试状态和失败记录。
4. reaper 必须覆盖登出/停用等所有来源的待删除容器，而不仅是 idle 会话；delete 失败要重试，成功后记录清理完成。
5. 若沿用现有 `LabSession.status` / `SandboxInstance.status`，需要在实施前证明状态机没有歧义；如果无法无歧义表达，宁可新增显式 cleanup 状态或任务表，而不是继续叠加含义。

#### C-04：是否要求进程崩溃/Agent 长期故障后的可靠清理

必须在以下两个选项中明确选择：

- **选项 A（正式生产建议）**：引入最小持久化清理任务（cleanup task）+ 幂等 worker + 重试。
  - 仅用于外部清理（stop/disconnect/delete 等），不做通用事件总线/Outbox 框架。
  - 任务与触发它的授权/会话状态变更在**同一 DB 事务**创建，worker 用 `FOR UPDATE SKIP LOCKED`/租约认领，重试退避，记录尝试次数和最后错误，Agent 确认成功后才能标记完成。
  - 需要新增表（以及必要索引）和 Alembic Migration。
  - 这能解决“提交后 worker 崩溃/进程重启后任务不会丢”的问题；但**仍不能自动解决**：
    - 外部创建先于 DB commit、commit 失败/进程崩溃造成的“从未被记录的容器孤儿”；
    - Agent 永久不可用、重试耗尽；
    - 快照对象等没有引用关系的产物。
    这些需要额外的补偿/对账（C-02）或运维容忍，产品必须知悉。
- **选项 B**：不做持久化任务；保留 best-effort 清理 + 扩展 reaper。
  - 可以修复“terminated 不被 reaper 处理”、stop 失败被吞、重试覆盖不足等问题。
  - 但必须书面接受：进程在外部调用与 DB 更新之间崩溃、Agent 长时间失败时，容器/快照可能长期残留；不能对外宣称“可靠最终清理”。
  - 可能仍需要 Migration 来增加清理状态/任务字段，取决于如何表达状态机；不能仅因为“有现成行锁”就断言无需迁移。

**本轮建议**：如果目标是正式生产平台，选 A；如果只是受控实验环境，可选 B，但必须在风险登记册中写明残余风险。未经确认前不创建 cleanup 表或 Migration。

### DEC-06：名册导入的整批原子性（P0-D）

建议保持现有语义并加强：

- 业务可预知冲突（非学生账号、停用账号、非学生课程关系、文件内重复学号等）在写库前识别并跳过，按现有统计返回。
- 唯一约束冲突（`users.username`、`uq_enrollment_course_user`）以及其他非预期 `IntegrityError`：**整批 rollback → 409 可重试**。不得捕获唯一冲突后继续提交已处理行。
- 现有 `courses/router.py:488-495` 已经采用整批 rollback + 409；Phase 2C 必须保留，不得为了“提高成功率”改成部分成功。
- 产品若需要部分成功，必须另外定义部分提交/审计/重试语义，不能由实现自行决定。

### DEC-07：2A 的范围与 Phase 1 最小接入

你的验收要求是“用真实 PostgreSQL 证明竞态消失”，而不是“helper 写出来了”。因此建议 2A 包含：

1. 新增 final-auth helper 和 Course/User 锁 helper；
2. 对 Phase 1 的 `admin_update_user`、`add_course_teacher`、`remove_course_teacher` 做**最小加入 actor final auth**：把 actor 与 target 用户一起按 User ID 排序锁定，不改变 Phase 1 语义和错误码（除非本决策另有规定）；
3. 选择至少一个**无外部副作用的普通课程写入口**（建议 assignment create）作为 2A 垂直切片，接入 `Course FOR SHARE` + final auth，并用真实 PostgreSQL 验证：
   - archive 与写互斥（两种顺序）；
   - 用户停用与写互斥；
   - 系统 teacher 角色降级与写互斥；
   - AuthSession 撤销（logout-all）与写互斥；
   - M01 和 Phase 1 已有测试不回归、无死锁；
4. 不修改 M01 认证/令牌轮换逻辑，不引入全局 RBAC，不做与上述无关的重构。

如果只做 helper + 普通写之外的入口而不做垂直切片，2A 无法满足你定义的验收；请确认是否允许上述“最小接入 + 一个切片”的范围。

### DEC-08：课程恢复与有效教师（B-07 衍生）

**现状（已证实）**

- `_transition_course` 的激活/恢复路径没有检查课程是否至少有一名有效教师（`courses/router.py:109-129`）。
- Phase 1 允许管理员显式确认后移除最后教师（`courses/router.py:291-295` 的 `confirmRemoveLast`）。
- 停用教师不检查课程教师数量；被停用教师保留 Enrollment 但不再计入有效教师（`courses/service.py:51-58,66-...`）。
- 因此当前已经可以存在无有效教师的 active 课程。

**两个选项**

- **选项 A（加强）**：恢复课程时在 `Course FOR UPDATE` 下检查有效教师；若无，返回 409，要求先分配教师（或提供显式确认参数，需定义 API）。这样“归档 → 降级 → 恢复”不会无提示产生无教师 active 课程。
- **选项 B（保持现有语义）**：不新增恢复检查；接受恢复后可能无有效教师。此时 B-07 只移除 archived 课程的降级阻塞，并应在文档/UI 中说明该结果。

**若选 A 的并发条件（重要）**

只在恢复时数一次教师并不够：teacher 系统角色降级或教师停用可能不与恢复共用 Course 锁，导致恢复事务数到一名仍在生效的教师，而该教师随后/并发被降级或停用，最终仍是 active 无教师。若要把 A 做成可靠规则，至少需要：

- teacher 降级/停用中会减少有效教师的事务，在最终检查时按 `course_id` 升序持有相关 Courses 的 `FOR SHARE`，并保持到提交；
- 恢复持有 `Course FOR UPDATE`；
- 锁顺序统一为 Users → admin Role（如涉及）→ Courses；
- 覆盖“降级/停用与恢复并发”的真实 PostgreSQL 测试。

如果不想为所有教师停用/降级增加课程锁范围，则应选 B 并明确接受该语义，而不是只在恢复入口加一个可被并发绕过的检查。本文倾向：**若产品要保护 active 课程的最后教师，选 A 并接受上述锁范围；否则选 B，不要做半套检查。** 本决策不改变 Phase 1 现有“停用最后教师不检查”的行为，除非产品明确同意扩大范围。

---

## 4. P0-D 导入锁算法与不存在 User 行（D-01/D-02）

### 4.1 最终事务边界

建议流程（Phase 2C 实现目标，不是本轮代码）：

1. **事务外/锁外**：读取文件、检查 2MB 上限、严格解码、CSV 解析、表头校验、逐行格式校验、登录名/姓名长度检查、生成初始密码、Argon2 哈希等耗时工作尽量完成。
2. **进入最终写事务前**：先按文件解析结果查出当前已存在的目标 User IDs；与 actor User 去重排序。
3. 按 User ID 升序逐个 `FOR UPDATE` 锁定 actor 和已存在目标 Users；使用 fresh query 读取它们。
4. 在拿到 Course 锁之前，重新按用户名查询目标账号集合：
   - 如果出现第 2 步尚未纳入锁集合的新现有账号，**不要**再在已持有部分 User 锁后回头锁一个可能更小的 ID；整批回滚并返回 409，让客户端重试（或重新按新集合排序后作为新事务重试）。
   - 这样可以避免“已持有 Course 后再回头锁更小 User”的锁顺序破坏。
5. 锁 `Course FOR UPDATE`，在锁内最终校验：
   - actor `User.is_active`；
   - actor 的 `AuthSession` 仍有效（jti、未撤销、未过期）；
   - actor 当前系统角色仍满足 `teacher` 或 `admin`（不能信任入口 JWT claims/旧对象）；
   - actor 对课程仍有当前 teacher 关系（若为 teacher 方式）；`is_course_teacher` 仍然要求 active + 当前系统 teacher + 课程 teacher Enrollment；
   - 课程未 archived；
   - `mode`/权限：`update_profile` 仍仅 admin。
6. 锁内处理已存在目标用户（已全部锁定）和新建用户（无行可锁）；写入 Enrollment/UserRole/显示名/审计；同一事务提交。
7. 任何唯一冲突/非预期异常整批 rollback；业务冲突行在写库前跳过，不能捕获后继续提交部分。

### 4.2 不存在的 User 行

- 数据库行锁无法锁定尚不存在的 User 行。
- 新建账号的并发创建由 `users.username` 唯一约束兜底；并发 Enrollment 由 `uq_enrollment_course_user` 唯一约束兜底。
- 如果并发插入导致唯一冲突：整批回滚 + 409 可重试；不得“捕获唯一冲突后改读并继续提交前一批”。
- 文件内同一学号的处理建议：先完成该行格式校验，再按“第一条格式合法行”处理重复；当前代码在字段校验前就 `seen.add`，会让一条非法首行占住学号并吞掉后续合法行，属于 2C 伴随修复（见下）。
- 新建账号的初始密码在事务失败时作废，重试重新生成；响应中的一次性密码只在成功事务后返回。

### 4.3 并发关系

- 与归档：导入持 `Course FOR UPDATE`，归档持 `Course FOR UPDATE`，互斥。
- 与课程教师增删/降级：双方最终都按 actor/target User 排序（Phase 1 教师接口加入 actor final auth 后），随后 Course；同一用户行或课程行串行化。
- 与并发导入：同课程由 Course 锁串行；不同课程但相同新学号由 username 唯一约束冲突，整批 409。
- 与用户停用/系统角色变更：双方按目标 User 排序锁；导入锁内重新读取 active/角色，不会用旧快照提交。
- 与 `admin Role`：导入只给新建学生加 student 系统角色，不改变 admin 集合；不需要 `admin Role` 锁，也不得借此扩大锁范围。

### 4.4 2C 伴随加固（建议默认纳入，不阻塞 2A）

以下为已发现且与 D 相关的问题，建议作为 2C 的明确项，而不是悄悄顺手修：

- `reader.fieldnames` 读取/规范化当前位于 try 外层（`courses/router.py:336-345`），畸形 CSV 表头可能抛 `csv.Error` 变成 500；应转为 400。
- `raw.decode("utf-8-sig", errors="replace")` 当前静默替换非法字节；建议严格 UTF-8，非法编码返回 400。若产品要保留替换策略需明确说明。
- 2MB 上限在 `await file.read()` 整文件读入后才检查（`courses/router.py:332-334`）；建议限制读取上限（如多读 1 字节）或使用框架上传限制，避免先消耗大内存。
- `async` 路由内的同步 Argon2/DB 操作会阻塞事件循环；建议把哈希/解析放到线程池，或调整路由执行模型；锁内只做最终一致性和 DB 写。
- 文件内重复学号 `seen` 在字段校验前添加（`courses/router.py:379-382`）；建议字段校验后再登记，保证“第一条合法行”语义不被非法首行占用。
- 冲突/改名审计信息不足；建议记录冲突原因、处理数量、前后显示名等可审计信息。
- 前端 `loadRoster`/`importRoster` 无请求归属保护（`ConsolePages.tsx:1006,1174`），旧请求响应可能覆盖新课程结果；Phase 2E 处理。

---

## 5. API 契约、前端影响与错误码

### 5.1 错误码建议

沿用 M01/现有语义：

- 用户停用、AuthSession 撤销/过期：`401`（与入口 `get_current_user`/`lock_user` 一致）。
- 当前系统角色/课程角色不再允许：`403`。
- 课程 archived / 会话不允许/状态不允许：`409`（沿用现有 `course is archived` / `course is not active` 类语义）。
- 名册唯一/并发冲突：`409` 整批重试。
- 归档课程恢复时无有效教师（若 DEC-08 通过）：`409`，提示先分配教师。

不要在服务层把 401/403/409 统一吞成 500；也不要把“外部清理失败”包装成请求成功后的“已终止”状态。

### 5.2 需要前端配合的行为变化（Phase 2E）

- 归档只读：禁用/隐藏 compile、run、工作区写/reset、resume、新会话、terminal/IDE 入口；已有 terminal/IDE 断线时给出“课程已归档”提示；只读读取保留。
- 管理员用户编辑：仅 archived 课程教师可以降级（DEC-01 通过后），提示保留历史课程关系；如恢复无教师课程（DEC-08）给出明确 409 文案。
- 归档后重评/调分/申诉：按 DEC-04 矩阵显示按钮和确认文案；禁止新申诉/自动重试；已有人工纠正需审计确认。
- 名册导入：409 表示整批未导入、可重试；失败后不得显示部分成功；处理请求归属，避免旧响应覆盖新课程。
- 外部清理异步（若 DEC-05 选 A）：不要用“容器已删除/已终止”误导用户；可以显示“权限已撤销，资源清理在后台进行”；若产品需要可见清理状态，需另行定义 API 字段/查询。
- 最后教师：当历史教师列表包含停用/降级无效教师时，前端不能只用 `teachers.length <= 1` 估算最后有效教师（`ConsolePages.tsx:1122`）；应使用后端 `lastTeacher` 结果或有效教师口径。

### 5.3 不需要改变的核心响应字段

- 2A/2B/2C 的核心写操作不要求改变成功响应字段；主要通过 401/403/409 表达最终状态。
- B-07 会让“仅 archived 课程教师”的系统角色降级从 409 变为 200；这是有意行为变化，需要前端/管理员文档同步。
- 若 DEC-05 选择持久化清理任务，任务表是内部实现；是否暴露清理状态是后续 API 决策，不在本轮默认新增字段。

---

## 6. Migration 判断（修正版）

不能简单以“已有行锁”推导所有问题都无需 Migration：

| 范围 | 是否需要 Migration | 说明 |
|---|---|---|
| 2A final-auth/锁 helper、Phase 1 入口最小接入 | **不需要** | 复用现有 User/Role/Course/Enrollment 行锁；不改认证表 |
| 2B 归档闸门、教师降级、恢复检查、题库级联 | **不需要** | 使用现有 Course/Enrollment/AQV/GradeRun 行和状态；不删除历史 |
| 2C 名册导入锁/原子性 | **不需要** | 复用 `users.username` 与 `uq_enrollment_course_user`；是否加索引按性能测试决定 |
| 2D C-02/C-03（最小 best-effort + reaper 扩展） | **可能不需要，但需先定状态表达** | 若复用 `LabSession.status`/`SandboxInstance.status` 能无歧义表达 stop/delete，则可不加表；否则应加清理状态/任务字段，届时需要 Migration |
| 2D C-04（可靠崩溃恢复） | **需要** | 最小 cleanup task 表 + 索引 + Alembic Migration；仅清理用途，不做通用 Outbox |
| 历史数据清理/回填 | **不需要默认** | 不删除 archived Enrollment/历史；若引入 cleanup 表，需要评估在途旧会话的入队/对账，不能删除历史业务记录 |

**结论**：如果选择 DEC-05 的选项 A（生产可靠清理），C-04 明确需要 Migration；C-03 是否迁移取决于清理状态如何表达；其余 2A/2B/2C 不要求 Migration。若选择选项 B，可能仍需要为清理状态加字段/表，不能仅凭“已有行锁”承诺零迁移。

---

## 7. 推荐批次与独立验收

### Phase 2A：并发与授权基础设施（含验收垂直切片）

范围：

- Course `FOR SHARE`/`FOR UPDATE` helper（严格编译验证实际 SQL）。
- 涉及用户排序锁 helper；禁止 actor 单独先锁、target 后锁。
- final-auth helper（User active + AuthSession + 当前系统角色 + 可选课程角色）。
- 对 Phase 1 的 admin/teacher 入口做最小 final-auth 接入；建议包含一个无外部副作用的普通课程写垂直切片（如 assignment create）。
- **不**做 2B 全部归档规则、**不**做 2C 导入、**不**做 2D 外部清理。

独立验收：

- 真实 PostgreSQL 并发证明 archive/停用/降权/logout-all 与垂直切片写入之间不出现检查后写入。
- M01 19 个 + Phase 1 13 个 PostgreSQL 用例全部通过；全量回归/前端构建保持。
- 互相管理员操作、教师操作无死锁。
- B-07/DEC-08 若确认，按 §3 测试；若放 2B，2A 不改其语义。

### Phase 2B：课程归档生命周期

范围：

- session create/resume、submission、作业/题目/日程/发布、题库级联、bootstrap、归档后重评/申诉（按 DEC-04）、B-07/DEC-08（建议本批）、归档只读 HTTP 闸门及 best-effort 连接断开。
- 最终事务锁顺序统一；读取历史保留。

独立验收：

- 每个写入入口在 archive-first/entry-first 两种顺序下线性化；归档后最终不落库。
- 题库发布不碰 archived 课程；不自动建重评。
- 归档后工作台 compile/run/写/terminal 的 HTTP 入口拒绝；读取仍工作。
- 既有 terminal/IDE 连接断开：2B 需至少 best-effort；完整可靠性依赖 2D，必须在验收声明中明确。
- 已存在/在途 GradeRun 按 DEC-04 规则；无新 GradeRun 新建。

### Phase 2C：名册导入

范围：解析/哈希移出锁；最终事务 User 排序 → Course FOR UPDATE；final auth；新用户唯一约束；整批 409；2C 伴随加固。

独立验收：

- 锁外阶段停用/降权/撤销会话：最终事务拒绝且无写入。
- archive-first vs import：导入不得在归档提交后写；import-first 时归档等待。
- 两并发导入/新建用户唯一冲突：一个成功，另一个整批 409，无部分 User/Enrollment/审计。
- 文件内非法/重复行、CSV/编码/大小边界按 4.4 处理。
- 既有 safe/update_profile、一次性密码、统计恒等式、历史读取回归通过。

### Phase 2D：外部副作用与容器生命周期

范围：

- C-02 create/snapshot/stop/disconnect/delete 的顺序与补偿；
- C-03 stop/delete 幂等、reaper 覆盖、状态语义；
- C-04 仅在 DEC-05 选择 A 时引入最小 cleanup task + Migration；
- 归档后已建立 terminal/IDE 连接的可靠断开。

独立验收：

- Agent 失败注入：stop/delete 幂等、失败可见、可重试；reaper 覆盖 terminated/待清理会话。
- create/snapshot/commit 失败场景：无不可接受的孤儿；残余风险明确记录。
- 若选 A：worker 崩溃/重启、任务租约、重复投递、重试耗尽、进程崩溃后恢复均通过真实 PostgreSQL 测试；upgrade/downgrade 可验证。
- 若选 B：明确记录 best-effort 残余风险，不得宣称可靠恢复。

### Phase 2E：前端适配与完整回归

- 归档只读 UI、最后有效教师、导入 409/请求归属、异步清理提示。
- 构建、关键流程 E2E、全部 PostgreSQL 并发回归；确认没有破坏 M01/Phase 1。

---

## 8. 你要求回答的七个问题（简版）

1. **P0-B/C/D 分别是什么？**
   - P0-B：归档生命周期与会话、提交、教学内容、题库级联、评分/申诉的写入竞态和规则缺失。
   - P0-C：在途 User/AuthSession/角色权限失效，以及快照/沙盒/容器外部副作用与 DB 事务不一致；C-02/C-03/C-04 需拆开。
   - P0-D：名册导入的最终事务授权、User/Course 锁、并发唯一冲突和整批原子性边界。
2. **哪些必须优先？**
   - 2A 的 Course 锁、User 排序锁、final-auth；2B 的归档写入闸门；2C 的 final actor/course 复核。没有这些，不应宣称 M02 已冻结。
3. **依赖关系？**
   - 2B/2C 依赖 2A；B-07 依赖 DEC-08；2B 归档只读的完整连接断开依赖 2D 的可靠性；DEC-04 的在途 GradeRun 选择决定 worker 是否需要新协议；C-04 依赖 DEC-05 和 Migration 批准。
4. **是否需要 Migration？**
   - 2A/2B/2C 不需要；C-04 可靠清理需要；C-03 视清理状态表达可能也需要。不能以“已有行锁”断言 2D 全部零迁移。
5. **是否修改前端？**
   - 需要，但集中在 2E；归档只读、无教师恢复、导入 409/归属、最后有效教师、异步清理提示。前端不承担最终授权，后端 final transaction 才是边界。
6. **哪些必须保留？**
   - M01 认证状态机、Phase 1 管理员/教师锁与有效教师语义、历史读取与历史 Enrollment、名册现有业务规则/唯一约束、审计、不过度引入 Outbox/全局 RBAC。
7. **推荐拆分/顺序？**
   - **2A（基础设施 + 一个普通课程写垂直切片）→ 2B（归档生命周期）→ 2C（名册导入）→ 2D（外部副作用/容器，按 DEC-05 决定是否 Migration）→ 2E（前端与完整回归）。** 每个批次独立用真实 PostgreSQL 验收；2A 通过不代表 2B/2C 自动完成接入。

---

## 9. 请人工确认的清单

可直接回复“全部按建议”或逐项修改：

- [ ] **DEC-01**：允许仅 archived 课程教师降级，保留历史 Enrollment；只保护未 archived 课程；重新授予 teacher 后历史关系恢复是否接受（建议接受）。
- [ ] **DEC-02**：归档后禁止新教学内容写入；B-04 题库级联跳过 archived；B-08 bootstrap 不向 archived 补 Enrollment。
- [ ] **DEC-03**：归档后既有会话只读；禁止 compile/run/工作区写/reset/resume/新会话/新提交/terminal 入口；允许读取和主动结束会话；已建立 terminal/IDE 连接必须断开。请同时确认 2B/2D 的验收边界。
- [ ] **DEC-04**：禁止新自动级联/自动 GradeRun/批次重试/新申诉；允许人工单次重评、显式调分、处理已有申诉；允许归档前已创建/运行中的 GradeRun 完成。
- [ ] **DEC-05**：是否要求进程崩溃/Agent 长期故障后的可靠清理。若选 A，批准 cleanup 表 + Migration；若选 B，接受 best-effort 残余风险。
- [ ] **DEC-06**：名册导入唯一/并发冲突整批 rollback + 409，不做部分成功。
- [ ] **DEC-07**：允许 2A 对 Phase 1 入口做最小 final-auth 接入，并包含一个无外部副作用的普通课程写垂直切片。
- [ ] **DEC-08**：A = 恢复时若没有有效教师返回 409，并接受为 teacher 降级/停用增加 Course 锁协调；B = 接受 active 课程可无有效教师，不新增恢复检查。请选择 A 或 B。
- [ ] 额外确认：是否接受“不得先把 actor 单独锁住再锁 target”，统一改为所有涉及 User 按 ID 排序后加锁。
- [ ] 额外确认：2C 是否默认采用严格 UTF-8（非法编码 400）、合法首行重复学号、2MB 读取上限、CSV 表头错误返回 400；若不需要纳入本轮请说明。

---

## 10. 本轮保护与未修改声明

- 本轮只新增本决策确认单；未修改业务代码、测试、Migration、配置、既有 `M02_PHASE2_*.md`、Phase 1 文档或任何其他文档。
- 未启动 PostgreSQL、容器、训练服务或其他服务；未运行 Alembic/迁移；仅用本地 `.venv` 对 SQLAlchemy 语句做 PostgreSQL dialect 静态编译。
- 当前工作区还包含其他并行改动（例如 `apps/web/src/ConsolePages.tsx`、`apps/web/src/TeacherWorkspace.tsx`、questions 相关文件、M03/M04 产物，以及本轮期间出现的 M03 `c4f5a6b7d8e9_m03_fence_generation.py` Migration）；这些都不属于本文件，未触碰、未纳入 Phase 2 实施范围。
- 在人工确认上述决策前，不进入 Phase 2A 编码；不因本文件存在而视为已经批准 Migration 或实施。
