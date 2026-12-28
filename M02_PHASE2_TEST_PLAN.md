# M02 Phase 2 测试计划（P0-B / P0-C / P0-D）

- 日期：2026-12-28
- 状态：设计，不执行；本轮未启动 PostgreSQL/容器/服务，未新增测试
- 环境要求：真实 **PostgreSQL 16+**；独立测试数据库名含 `test`；Agent/容器调用使用现有 PG fixture stub；并发由 CommitGate/Barrier/PostgreSQL 锁观察控制，不用 sleep 猜序
- 基线：Phase 1 的 M01 19 + M02 Phase 1 13 个真实 PostgreSQL 用例必须持续通过；全量回归/前端构建保持

## 1. 测试分层

| 层 | 目的 | 工具 |
|---|---|---|
| 顺序 API 正常/异常 | 权限、状态码、响应契约、历史读取 | 真实路由 + PG session；扩展 `test_m02_users_courses` 或新 PG 文件 |
| 事务/回滚 | 预期冲突跳过、非预期异常 rollback、审计原子性 | PG；monkeypatch audit/commit/agent 注入异常 |
| 真实并发 | archive vs 活动、停用/降权 vs 在途、锁顺序/死锁、导入并发 | 独立 Session/Thread/TestClient，CommitGate 停在真实 COMMIT 前，PG `pg_stat_activity`/`pg_locks` 确认等待 |
| 外部副作用/故障 | stop/create/delete/snapshot 失败、commit 失败、重试/幂等/进程恢复 | Agent fixture 可注入失败；worker 可单步运行；Outbox 若实施则 PG 任务/锁测试 |
| 前端 | 归档只读、错误/冲突、导入请求归属、异步竞态 | 组件测试或 Playwright/E2E；至少构建 + 关键流程 E2E |

## 2. P0-B 测试矩阵

### B-01 归档 vs 实验会话

| 用例 | 类型 | 步骤/同步 | 预期 |
|---|---|---|---|
| `test_archive_vs_session_create[archive-first]` | 并发 | T1 归档被 CommitGate 停在 commit 前（持 Course FOR UPDATE）；T2 创建会话自然等 Course 锁；释放 T1；T2 必须最终 409 | 无新 LabSession/ready；T1 200；T2 409 |
| `test_archive_vs_session_create[session-first]` | 并发 | T1 创建会话在最终 commit 前 gate（持 Course 共享锁）；T2 归档等待；释放 T1 | T1 在归档前完成，T2 随后 200；会话已存在，归档后不额外新建 |
| `test_archive_vs_session_resume_ready` | 并发 | 已有 ready 会话，T1 gate 在 resume 签票 commit 前，T2 archive | 归档先则 resume 拒绝；resume 先则归档等待，行为线性化 |
| `test_resume_rejects_archived_assignment_question` | 顺序/正常 | 创建 session 后归档 AQ，再 POST resume | 409/404；不能新建 generation/容器 |
| `test_archive_existing_session_reads` | 历史 | 归档后 GET session/processes/workspace/file（只读） | 按产品只读口径仍可读历史；不因归档误禁历史读取 |
| `test_archive_existing_session_compile_run_workspace_terminal` | 产品口径 | 参数化 compile/run/workspace save/reset/terminal enter/auth | 若 B6-ReadOnly：拒绝且无 Agent 写/无 SessionProcess；若 Continue：明确允许并固定 |
| `test_session_create_agent_failure_no_ready` | 异常 | stub `create_sandbox` 抛 HTTPException/异常，commit 失败 | session 不留在 ready；无虚假 ticket/audit；补偿 delete 若已创建 |

### B-02 归档/停用 vs 提交

| 用例 | 类型 | 步骤/同步 | 预期 |
|---|---|---|---|
| `test_archive_vs_submission_during_snapshot` | 并发 | T1 在 `capture_snapshot` 内被 Event 阻塞（已通过入口/active 检查）；T2 archive+commit；释放 T1 快照；T1 最终事务锁 Course 复核 | T1 409/403；无 Submission/GradeRun/SnapshotBlob 新提交记录；无临时文件/清理记录 |
| `test_deactivate_actor_vs_submission_during_snapshot` | 并发 | T1 快照阻塞；T2 admin 停用/撤销 AuthSession+commit；释放 T1 | T1 401/403；无 Submission/GradeRun；历史提交不变 |
| `test_submission_final_lock_first_then_archive` | 并发 | T1 最终事务先拿 User/Course 锁并 gate；T2 archive 等待；释放 T1 | Submission 成功在线性化点归档前；T2 随后归档；无丢失历史 |
| `test_submission_recheck_open_due` | 顺序 | 快照期间作业截止/变更时间 | final 事务仍按原语义拒绝，不写 Submission |
| `test_submission_rollback_cleans_snapshot` | 故障 | 注入 commit/audit/DB 异常在快照/存储后 | 全事务 rollback；检查 DB 无部分记录；Agent 临时文件按补偿协议清理或无 orphan |

### B-03 归档 vs 教学内容

| 用例 | 类型 | 预期 |
|---|---|---|
| `test_archive_vs_assignment_create` | 并发 | Course 共享锁/归档排他锁串行；归档后创建 409/无 Assignment |
| `test_archive_vs_assignment_schedule_due_update` | 并发 | 归档后不可改；先改后归档按线性化 |
| `test_archive_vs_add_update_archive_question` | 并发 | 无 archived 后新增/修改；AQ 锁顺序 Course→AQ 无死锁 |
| `test_archive_vs_publish_assignment` | 并发 | 归档后不发布；先发布后归档可保留已发布历史 |
| `test_archived_draft_active_content_allowed_matrix` | 正常 | draft/active 允许准备；archived 拒绝；读历史仍可 |

### B-04 题库发布级联

| 用例 | 类型 | 预期 |
|---|---|---|
| `test_publish_question_excludes_archived_courses` | 顺序 | active + archived 两课程引用同题；发布新版本；archived 的 current_version/AQV/GradeRun/RegradeBatch 不变；active 正常应用 |
| `test_publish_question_vs_archive` | 并发 | T1 发布被 gate/锁；T2 archive；线性化后 archived 课程不被改写；无死锁 |
| `test_publish_question_multiple_courses_sorted_lock` | 并发 | 多课程按 id 排序加锁，无交叉死锁；失败回滚不部分应用 |

### B-05 归档后评分/申诉

按产品确认的允许矩阵参数化：

| 用例 | 类型 | 预期 |
|---|---|---|
| `test_archived_manual_regrade_policy` | 顺序/参数 | 禁止则 409 且无新 GradeRun；允许则按白名单、审计、旧 run 保留 |
| `test_archived_question_regrade_batch_retry_policy` | 顺序 | 禁止新自动重判/批次重试；无 GradeRun/RegradeBatch 修改 |
| `test_archived_grade_adjustment_policy` | 顺序 | 若允许人工调分，原 run/best 不变、delta 白名单审计；若禁止，无 GradeAdjustment |
| `test_archived_appeal_create_resolve_policy` | 顺序 | 新申诉是否拒绝；未结申诉只允许按决策的关闭动作；regrade 动作不得绕归档 |
| `test_archive_vs_regrade_concurrent` | 并发 | 归档提交后不产生新 run；先重判则线性化在归档前并保留历史 |

### B-06 既有会话/terminal/恢复

覆盖产品 B6-ReadOnly / B6-Continue 两选择，至少：
- 归档后既有 session compile/run/workspace save/reset/terminal enter/terminal-auth 行为矩阵；
- 已归档 AQ 不可 resume；已有历史提交/成绩仍读；
- 如果归档只读，前端不展示/禁用动作，旧 ticket 按口径拒绝；
- 长连接/已建 WebSocket 的既有连接行为作为显式产品决策/运维验收，不用 DB 单一证据假称已断开。

### B-07/B-08 归档教师与 bootstrap

| 用例 | 类型 | 预期 |
|---|---|---|
| `test_archived_teacher_removal_policy` | 顺序 | 按产品：允许管理员显式移除 archived 课程教师（只删 Enrollment、不改 system role、保留历史、confirm 语义）/或保持禁止并验证降级 409+恢复指导 |
| `test_demote_user_with_only_archived_teacher_enrollment` | 顺序 | 必须符合确认策略：要么移除后降级成功；要么 409 并前端/文档明确恢复流程；不能静默删除历史 |
| `test_bootstrap_does_not_add_enrollments_to_archived_course` | 顺序 | archived 课程重复 bootstrap 不新增 Enrollment、不改状态、不重置密码；audit/拒绝可观测 |
| `test_bootstrap_active_initialization_unchanged` | 回归 | 新课程初始化/凭证/幂等原行为不变 |

## 3. P0-C 测试矩阵

### C-01 在途 actor 授权

| 用例 | 类型 | 步骤/同步 | 预期 |
|---|---|---|---|
| `test_deactivate_actor_vs_submission_inflight` | 并发 | 同 B-02；最终事务 User 锁重验 active/AuthSession | 401/403，无新提交/评分任务 |
| `test_demote_actor_vs_roster_import` | 并发 | T1 导入解析/写事务；T2 移除系统角色/停用并 commit；最终 actor 重验 | 无新账号/Enrollment/审计；不因旧角色写 |
| `test_logout_all_vs_workbench_write_or_run` | 并发 | T1 已认证工作区写/run；T2 logout-all/撤销 AuthSession；最终重验 | 按最终锁顺序拒绝或线性化在 logout-all 前；不产生撤销后新写 |
| `test_admin_actor_inflight_authorization` | 条件/待决策 | 若纳入管理员写域，停止/降权 actor 后最终重验；不得修改 Phase 1 锁协议 | 明确 deferred 或单独批准范围 |
| `test_session_token_expiry_inflight` | 边界 | 请求进入后 AuthSession 过期/撤销 | 最终事务 401；无写 |

### C-02/C-03 外部副作用与失败

| 用例 | 类型 | 预期 |
|---|---|---|
| `test_stop_failure_keeps_truthful_state_and_retries` | 故障/worker | 现有 `test_auth_flows` 风格：stop 失败后 DB 撤销成功但 session 状态不谎报；记录失败任务/告警；worker 可重试 |
| `test_stop_success_then_commit_failure` | 故障 | 不能数据库回滚成仍 active 而容器已停；采用 DB-first/outbox 后 DB 权限必须已撤销，清理可重试；无“已停止”虚假状态 |
| `test_delete_failure_end_session` | 故障 | DB 不误标 terminated；重试/清理可追踪 |
| `test_create_sandbox_then_commit_failure_compensates` | 故障 | rollback 后调用 delete/记录 cleanup job；无 DB session ready + 容器孤儿 |
| `test_snapshot_failure_or_final_reject_cleanup` | 故障 | 无 blob/submission/grade run 半写；外部临时快照按协议清理 |
| `test_cleanup_idempotent_generation` | worker | 重复 stop/delete 同 session+generation 不误删新 generation；重试安全 |
| `test_worker_recovers_after_process_restart` | 若 C-04 | outbox pending/running 租约过期可恢复；attempts/next_retry；死信告警；审计不重复/不撒谎 |

### C-04 Outbox（若批准实施）

- 新表 Migration upgrade/downgrade 在临时 PostgreSQL 验证；
- 事务提交时任务与用户/会话/审计同事务；rollback 时任务不落；
- worker `FOR UPDATE SKIP LOCKED` 多实例不重复消费；
- Agent 失败退避/死信/幂等；
- 与 M01 停用/角色变更/密码重置/退出所有设备、M02 会话/归档交互回归。

## 4. P0-D 测试矩阵

### 4.1 final transaction 授权

| 用例 | 类型 | 同步 | 预期 |
|---|---|---|---|
| `test_archive_vs_roster_import_after_read` | 并发 | T1 文件上传/解析暂停在 await/解析 Event，T2 archive commit，放行 T1 最终写 | T1 409；无 User/UserRole/Enrollment/审计写入 |
| `test_deactivate_actor_vs_roster_import_after_read` | 并发 | T1 解析暂停，T2 停用 actor commit，放行 | T1 401/403；无部分导入 |
| `test_demote_teacher_actor_vs_roster_import` | 并发 | T2 降级/移除课程教师 commit；最终 actor 有效判断 | T1 403；无写入 |
| `test_roster_import_final_actor_session_revoked` | 并发 | logout/refresh revocation mid-import | 最终 AuthSession 失效则拒绝 |
| `test_import_locks_actor_and_course_before_writes` | 设计/锁探查 | CommitGate 停在最终 commit 前 | 另一归档/停用/导入请求被对应 User/Course 锁阻塞；锁等待来自 PG |

### 4.2 并发导入与唯一约束

| 用例 | 类型 | 预期 |
|---|---|---|
| `test_concurrent_imports_same_course_disjoint_students` | PG 并发 | Course FOR UPDATE 串行；两者最终合并导入，无死锁/无部分回滚 |
| `test_concurrent_imports_same_course_same_student` | PG 并发 | 一个创建/一个复用或后到 409；最终账号/角色/Enrollment 唯一且统计正确 |
| `test_concurrent_imports_different_courses_same_new_username` | PG 并发 | username 唯一约束败者整批 409；重试后复用且建立第二课程 Enrollment |
| `test_concurrent_imports_different_courses_same_existing_student` | PG 并发 | 按 User 排序锁/唯一约束，不产生重复 Enrollment；两课程关系可成功 |
| `test_import_existing_student_new_enrollment_unique_conflict` | PG 并发/故障 | 唯一冲突回滚整批并 409 可重试，不把 IntegrityError 一律当 409 |
| `test_import_duplicate_invalid_then_valid_student_no` | 顺序/产品 | 按确认后的“第一次合法行”口径；不能静默误跳过唯一合法行 |
| `test_import_expected_conflicts_no_writes` | 顺序 | 非学生/停用/课程角色冲突行：不改账号/角色/密码/状态/Enrollment；合法行继续 |
| `test_import_whole_batch_rollback_on_db_error` | 故障 | 新账号、UserRole、Enrollment、逐行/摘要 audit 全部回滚；无 orphan |
| `test_import_stats_invariants` | 正常 | total=非空行；total=processed+skipped；processed=createdCount+existing；enrolled=实际新增；blank 不计；重复行语义按确认 |
| `test_import_audit_atomic_and_fields` | 顺序 | 审计与导入同 commit；冲突/改名前后/课程可追溯；无密码/临时口令 |
| `test_import_safe_update_profile_permissions` | 权限 | teacher 仅 safe，admin update_profile；停用/降权后均拒绝；直接 API 不能借前端字段绕过 |

### 4.3 CSV/错误/前端伴随

| 用例 | 类型 | 预期 |
|---|---|---|
| `test_import_malformed_header_returns_400` | 异常 | 表头未闭合引号/超字段上限 → 400 invalid CSV，不是 500 |
| `test_import_bad_data_row_returns_400_and_rolls_back` | 异常 | 数据行 csv.Error 整批 rollback/400 |
| `test_import_invalid_utf8_returns_400` | 异常 | 严格 UTF-8/BOM；非法字节不写 U+FFFD |
| `test_import_file_size_over_2mb` | 异常 | 不整文件读入；400/413；无 DB 写入 |
| `test_import_async_route_does_not_block_event_loop` | 性能/负载 | 大 CSV/Argon2 时 healthz/其他请求延迟有界，或路由在线程池执行 |
| `test_frontend_import_result_scoped_to_course` | 前端 | A 导入/名册响应晚到切到 B，不覆盖 B 内容/密码；请求取消/序号校验 |
| `test_frontend_archive_readonly_and_conflict_retry` | 前端 | archived 只读动作隐藏/禁用；409 明确提示，不自动重放写；刷新状态 |
| `test_frontend_last_teacher_effective_count` | 前端 | 存在停用历史教师时，最后有效教师移除弹确认并发送 confirmRemoveLast；不因列表长度误判 |

## 5. 历史与回归测试

- 归档后历史课程/作业/提交/成绩/导出/审计仍可读；无级联删除。
- 题库发布对 archived 课程的历史 AQV/current/GradeRun 不变。
- 停用/降权/移除课程教师不清除 Teaching history、Submission、GradeRun、Audit；只删除/调整允许的 Enrollment。
- Phase 1 原有 13 个 PG 测试、M01 19 个 PG 测试全部继续通过；无锁顺序回归/死锁。
- 全量 `pytest -q`（真实 PG 启用）和 `npm run build`；临时全新 PostgreSQL 数据库 Alembic upgrade head 验证（若 C-04 有 Migration，则新增验证）。

## 6. 测试实施纪律

1. 每个 Phase 2 批次先写**当前代码应失败**的真实 PostgreSQL 测试，记录失败原因；
2. 再最小修改，同一测试变绿；不得修改断言来掩盖问题；
3. 并发测试必须使用事件/CommitGate/行锁探查，不使用固定 sleep 推断获胜方；
4. 测试必须覆盖正常、异常、回滚、并发、历史五种路径；
5. 不通过 SQLite `with_for_update` 证明锁；不把只读源码结论写成运行已验证；
6. 每批单独 commit/测试，保持 Phase 1/M01 可回滚。
