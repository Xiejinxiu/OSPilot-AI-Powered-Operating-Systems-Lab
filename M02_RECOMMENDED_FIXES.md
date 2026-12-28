# M02 修复建议与优先级

- 基线：`M1` / `dbf57d57463304f58811527b3b8591bd4383e00c`
- 本文件只给方案，不修改代码/数据库；详细问题见 `M02_AUDIT_REPORT.md`。
- 目标：先关闭 P0，再补 P1 生命周期与事务边界，最后处理 P2/P3；不扩展到 Outbox/RBAC 之外的重构。

## 1. 先确认的产品决策

以下问题不能只靠代码修复，先定规则再实现：

| 决策 | 建议 | 影响问题 |
|---|---|---|
| 系统 teacher 被降级/停用时，课程教师关系如何处理 | 默认禁止删除系统 teacher 角色/停用，并返回有待处理课程清单；管理员显式确认后在同一事务中移除/转换课程教师关系并维护至少一名可用教师 | P0-02、P0-04 |
| 停用账号能否被分配给课程教师 | 拒绝；如要预分配，必须记录业务规则并把它排除可用教师统计 | P0-03、P0-04 |
| 归档后是否允许人工重判/调分/申诉/重判批次 | 至少禁止自动题库级联产生新重判；人工纠错动作是否允许需明确，若允许需固定白名单和审计口径 | P1-01、P1-02 |
| 归档后既有容器是否允许 compile/run/workspace/terminal | 建议归档后只读历史并阻断新执行；若允许继续实验，必须在文档和测试中明确 | P1-04 |
| draft 是否允许直接归档 | 建议只允许 draft→active、active→archived、archived→active；或同步前端和文档 | P3-02 |
| 全局 teacher 是否继续可读全部课程名册/教师列表 | 按当前 M02 口径保持全局读取；若最小权限要求变化，另行设计课程范围读取 | 设计确认项 |
| 数据库是否强制 role/status 枚举 | 若近期不增加 TA/课程管理员，建议给 enrollment.role/course.status 加 CHECK；若计划扩展则先设计枚举迁移 | P1-08 |

## 2. Wave 1：关闭 P0（冻结前必须）

### P0-01 管理员集合与角色变更串行化

- 位置：`administration/router.py:129-171`、`administration/service.py:44-54`、`_replace_user_roles`。
- 方案：
  1. 定义统一事务锁（推荐 PostgreSQL advisory lock，固定 lock key，如 `m02:admin-role-set`；或在事务内锁定 admin Role 行）。
  2. 获得锁后再执行 `_active_admin_count()`、角色差异计算、启停改变和 commit。
  3. 校验“停用自己”之外，还要覆盖“两个管理员互停/互降级”的交错。
  4. 保留 audit 与业务同一事务。
- 验收：PostgreSQL 16 双连接并发互相停用、互相降级、一个停用一个降级；始终至少一个活跃 admin，或第二个请求明确失败；不得仅靠 SQLite 测试。

### P0-02/P0-03/P0-04 课程教师生命周期与统一锁顺序

- 位置：`administration/router.py:129-160`、`administration/service.py:57-72`、`courses/router.py:208-310`。
- 规则与实现：
  1. 管理员修改系统角色/启停时，在一个事务内检查该用户的 teacher Enrollment；默认阻止无声删除系统 teacher 角色/停用并返回冲突（包含受影响 courseId/code，先定 API 错误码）。
  2. 若管理员显式确认处理课程关系：取得所有受影响 Course 行锁（按 id 排序）和 User 行锁，按固定顺序先 User 后 Course；删除/转换教师关系前执行“至少一名可用教师”确认；写审计。
  3. `add_course_teacher` 取得 Course 锁后锁目标 User，校验 `is_active` 与当前系统 teacher；不要仅检查历史查询结果。
  4. `remove_course_teacher` 当前课程行锁保留；教师计数改为“Enrollment.teacher + User.active + UserRole(teacher)”的可用教师口径；最后可用教师确认应在统一口径下判定。
  5. `can_manage_roster/require_course_roster_import` 自身也验证系统 teacher 角色，避免未来调用路径绕过 route 门禁。
  6. 重新启用账号保留课程 Enrollment 还是恢复需要产品确认；若保留，必须明确“历史关系恢复”并把它从“可用教师”判断中区分。
- 验收：
  - 降级/停用后不再留下可误导最后教师保护的“幽灵教师”；
  - 课程教师分配对 inactive 目标返回 400/409 且无 Enrollment；
  - 课程教师增删与系统角色变更在 PostgreSQL 并发下无非法组合；
  - 现有非教师/student enrollment 冲突、最后教师 confirm 语义保持不变（按新口径更新文档/测试）。

### P0-05/P0-06/P0-07 课程活动与归档/停用一致性

- 位置：`sessions/router.py:64-85,282-311`、`sessions/service.py:159-206,236-306`、`submissions/router.py:45-136`、`courses/router.py:313-330,388-446`。
- 方案（最小、不引入全局 RBAC）：
  1. 课程状态切换保持 `Course.with_for_update()`。
  2. 新建/恢复会话、提交、名册导入在最终写入/签票据/创建外部资源后的数据库事务中，对 Course 获取共享行锁（`FOR SHARE`）并重验 active；或建立课程操作锁（advisory key=course_id），归档用排他锁，活动用共享锁。
  3. 对用户停用/撤销 AuthSession 的在途请求，在最终写入事务中锁 User（或按现有 `lock_user`）重验 `is_active`、AuthSession（jti）、必要角色；失败 rollback 并返回 401/403。
  4. 外部 `capture_snapshot/create_sandbox` 在长事务外完成时，最终 DB 事务重验；如果已归档/停用则回滚并清理本次外部产物（临时快照/容器），不能提交 ready/submission。
  5. 名册导入先读/解析文件，再在锁内做最终角色/课程状态验证和写入；如整批解析很长，拆为“解析验证”和“短写事务”，保持一个批次业务上的原子性或明确失败语义。
  6. 不把 `flush` 当提交；所有锁和校验必须在同一最终事务内。
- 验收（PostgreSQL 16 并发）：
  - 归档与 session create/resume 交错，归档后不产生新 ready/恢复会话；
  - 归档/停用与 submission 快照交错，不产生新 Submission/GradeRun，临时快照清理；
  - 归档/停用/降权与名册导入交错，不产生新用户/角色/Enrollment；
  - 正常 active 路径性能/锁等待可接受，提交路径不因全课程长锁产生不可接受的串行化。

## 3. Wave 2：P1 跨模块与事务一致性

### P1-01 题库发布级联排除归档课程

- 位置：`questions/service.py:64-135` `apply_question_version_to_published_assignments`。
- 方案：查询 join Course，过滤 `Course.status != archived`（或仅 draft/active）；归档课程不创建新的 AQV、不切换 current、不失效会话、不自动创建重判批次。若产品要求手动升级，另设显式管理员操作和审计。
- 测试：同一题在 active/archived 两课程发布新版本，archived 的 current_version、AQV、GradeRun/RegradeBatch 数不变。

### P1-02 归档后评分/申诉/调分规则统一

- 位置：`grading/router.py:212-329,434-538`；`appeals/router.py:24-59,119-163`；`assignments/router.py:589-637`。
- 先定产品规则；不论允许/禁止，所有产生 GradeRun/GradeAdjustment/Appeal 的入口统一调用 `courses/service.py` helper，并取得所需课程锁/重验。
- 建议：归档后禁止自动发布影响历史；人工重判/调分如允许仅白名单，需审计且不改自动发布；新申诉归档后拒绝；未结申诉只允许关闭动作（若产品要求）。
- 测试：归档课程逐入口 409/允许校验；恢复 active 后行为恢复；历史数据读取/导出不受影响。

### P1-03 教学内容变更归档串行化

- 位置：`assignments/router.py:297-333,393-432,445-459,646-661,750-809`。
- 将归档与所有课程内容写操作放在同一课程行锁/共享锁下最终重验；draft/active 允许，archived 409。避免只靠入口检查。

### P1-04 明确归档后已有容器策略并统一生命周期

- 位置：`sessions/router.py:102-112,139-259,334-393`；`sessions/service.py:236-306`。
- 若要求只读历史：归档/恢复时制定现有容器处理策略，阻断 compile/run/workspace 写/reset/terminal enter/terminal-auth；只保留 session/process/workspace 只读出口。
- 若允许继续：把当前行为写成契约并补测试，同时保证已移除作业题/取消权限的会话不能继续写入。
- 不要仅修复新建会话入口。

### P1-05 resume 统一校验作业题/作业/课程状态

- 位置：`sessions/router.py:282-311`。
- 在 resume 或 `launch_or_resume_session` 中统一要求 aq.status=active、assignment.status=published、课程 active、学生 Enrollment；避免 create/resume 两套条件漂移。
- 测试：归档 AQ/课程后 resume 返回拒绝；正常 active resume 保持可用。

### P1-06 外部容器停止移出关键事务/持久重试

- 位置：`sessions/service.py:76-119`、`administration/router.py:156-171`、`auth/router.py:412-425,458-466,507-525`、`worker.py:79-146`。
- 最小修复：
  1. 账号/认证/审计数据库状态先 commit；之后 best-effort stop/disconnect，失败写审计/清理任务并尽快重试；
  2. stop 成功后调用 delete 或把状态置 stopped 交给 reaper，避免 `terminated` 容器残留；
  3. reaper 扫描停用/认证已撤销用户的活动 session，不再只等 900 秒 idle；
  4. 记录停止结果，不把失败静默当成功。
- 推荐长期：outbox/任务表 + worker 重试；需要新表/迁移，但可让外部副作用与 DB 状态一致。
- 测试：stop 失败、disconnect 失败、audit/commit 失败、worker 重试/死信、容器删除、creating 卡死。

### P1-07 bootstrap/helper/密码重置边界

- bootstrap 对已存在 archived 课程不回填 Enrollment；若需恢复由管理员显式操作并审计。
- `can_manage_roster/require_course_roster_import` 增加系统 teacher 校验，使 helper 自包含（HTTP 仍需全局门禁）。
- 密码重置的课程范围统一走 `courses/service.py`，明确 archived/draft 是否允许；若按“课程教师关系有效”允许，应写测试和文档。
- 测试：archived bootstrap 不新增 Enrollment；降级/停用后 helper 拒绝；reset 对目标 inactive/archived 课程按规则返回。

### P1-08 数据库 CHECK/迁移验证

- 先确认未来是否允许 TA/课程管理员等课程角色扩展：
  - 短期可加 `enrollments.role IN ('student','teacher')`、`courses.status IN ('draft','active','archived')` 的 CHECK（需 Alembic Migration）。
  - `roles.code` 的系统枚举建议由 DB CHECK 或只读角色治理约束；若作为可扩展字典则不要硬编码 CHECK，改为专门的 role 管理权限。
- 在临时 PostgreSQL 16 执行 `alembic upgrade head` 后验证唯一约束、CHECK、外键；不能只依赖 `Base.metadata.create_all`。
- 这是本轮唯一可能需要数据库结构变更的项；在未确认枚举策略前不要贸然加约束。 

## 4. Wave 3：P2/P3 工程与契约修复

1. **CSV 解析**：将表头读取/校验和所有循环解析放入 try，统一 `csv.Error` → 400；严格 UTF-8 解码，`UnicodeDecodeError` → 400；补畸形表头/数据行/非法编码测试。
2. **重复学号语义**：字段校验通过后再加入 accepted/seen；补“先非法后合法”用例，明确产品口径。
3. **导入性能**：把 DB/密码工作移出 async 事件循环（或改同步线程池）；读取文件使用 limit+1/流式；补大文件、并发导入和 healthz 延迟测试。
4. **审计**：冲突行和 update_profile 前后值、课程、用户名进入审计；统一 request_id；禁止密码/临时口令进入审计。仍与导入同一 commit。
5. **前端异步**：loadRoster/importRoster 使用请求序号/AbortController，完成后核对 selectedId；结果标注课程；导入期间禁止切课或 per-course 隔离；补组件/E2E 测试。
6. **前端统计/能力**：名册人数/空态按 student 统计或改文案；教师候选与后端资格一致（active/student enrollment）；draft→archived 能力与 UI/文档统一。
7. **API 契约**：为 roster import 定义 Pydantic 请求/响应（Literal mode、统计、conflicts）和 response_model；前端共享类型/契约测试。
8. **凭据恢复**：明确初始化/导入一次性密码丢失响应后的运维流程；如需可恢复交付，设计短 TTL 凭据（可能需要 DB 变更），不要复用普通幂等缓存。

## 5. 建议实施与提交顺序

1. **审计冻结结论**：先确认产品决策表，特别是教师降级/停用、归档后重判/申诉/已有容器、draft 归档、枚举约束。
2. **Wave 1 P0**：先建立临时 PostgreSQL 并发测试门禁，再分小提交修管理员锁、教师关系/锁顺序、归档-活动最终事务校验；每步独立跑 PG 测试。
3. **Wave 2 P1**：题库发布过滤归档 → 评分/申诉统一门禁 → 内容/会话生命周期 → 外部停止 post-commit/outbox → bootstrap/helper → CHECK 迁移。
4. **Wave 3 P2/P3**：导入健壮性/审计/前端竞态/契约/文档。
5. 每个阶段运行全量 `pytest -q`（M02 PG 不跳过）和 `npm run build`，确认旧 M01/M02 回归。
6. 只有 P0 全关闭、P1 有明确处理/决策、关键 PG 并发测试通过、约束验证通过，才重新提议 M02 冻结。
