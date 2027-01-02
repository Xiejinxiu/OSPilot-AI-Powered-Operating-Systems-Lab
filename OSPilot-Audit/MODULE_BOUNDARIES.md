# OSPilot 模块边界

> 原边界基线：`M2` / `9a735f535daa0129a98bc11bfda146acf83940844`（2026-12-28）。
>
> 本次同步基线：`M2` / `0618e0902fc42c46ef17ed381b2244613e9141b3`（`docs(assignments): record R-04 formal freeze`）；同步日期：2027-01-02。
>
> 本文定义“谁拥有什么业务、谁可以写哪些数据、谁协调事务、对外提供什么逻辑契约、哪里不能越界”。**只定义边界，不修改现有实现。** R-01～R-05 已全部完成、独立验收通过并冻结；R-04/R-05 正式冻结记录见 [R04_FREEZE_RECORD.md](R04_FREEZE_RECORD.md)、[R05_FREEZE_RECORD.md](R05_FREEZE_RECORD.md)。原先列出的这五项 P1 越界写入已由领域命令/读模型收口，不再是“现状例外”。当前仍存在的 P2/P3 例外会在对应位置单独标注，见 [MODULE_WORK_PLAN.md](MODULE_WORK_PLAN.md)；18 模块独立审计尚未开始。

## 1. 边界判定规则

1. **业务所有权唯一**：一个业务规则、状态转换或数据实体的写入权只能有一个主责模块；其他模块通过公开命令或查询使用。
2. **数据所有权不等于文件所有权**：`models.py`、`worker.py`、`agent/app.py`、`ExperimentWorkspace.tsx` 等文件按函数或类拆分归属。
3. **事务协调者不等于所有参与者**：跨模块事务由业务发起方或明确的协调者提交；参与模块只在自己的事务内写自己的数据，例外必须在下文列出。
4. **部署进程不是业务模块**：API、Worker、Agent、Grader、Nginx 只是运行载体；不能因为它们在同一个进程或目录，就把业务规则归给部署单元。
5. **读模型可以跨表只读**：M03 管理概览、M10 成绩单、M11 导出可以有跨领域只读投影，但不能改变被读取模块的状态规则。
6. **共享文件必须有范围**：文件主责/保管模块负责整合和版本控制；业务函数仍由各自模块负责，不能以“共享文件”为名修改其他模块的函数。

## 2. 各模块边界卡

### M00 平台基础设施与应用装配

| 维度 | 边界 |
|---|---|
| 负责 | 应用装配、配置读取、DB Session 工厂、`Base`、通用异常转换为 `problem+json`、健康探针、审计记录基础设施、通用 HTTP 写幂等中间件、通用审计/时间/错误函数、Alembic 工具链、初始数据库基线与启动/Worker 循环入口 |
| 明确不负责 | 用户认证规则、课程/题库/作业/会话/判分/成绩状态机、业务路由权限；`config.py` 虽有大量业务参数，但只是部署参数契约，参数语义由对应模块解释 |
| 数据所有权 | `AuditLog`、`IdempotencyRecord` 表结构；审计事件由各业务模块产生；`models.py` 只负责注册和汇总，所有实体类归各自领域 |
| 事务责任 | 维护 `get_db`/`SessionLocal` 的生命周期；通用幂等中间件按请求独立持久化；`bootstrap.main` 协调一次性引导事务（写 M01/M02 数据）；业务事务由业务模块提交 |
| 对外契约 | `get_db`、`Base`、`Settings`/`get_settings`、`audit()`、时间工具、`_problem_response`、`IdempotencyMiddleware`、`main:app`、Alembic 配置/基线 |
| 禁止跨越 | 不向 `shared/*` 写业务判断；不把任何业务实体字段归为 M00；不直接接管任一业务状态机的提交；`shared.audit` 不负责权限校验或决定是否审计 |
| 现状例外/注意 | `http_idempotency.py` 的敏感路径清单引用了认证/用户/名册路径；`bootstrap.py` 的 `ensure_role/ensure_user` 写 M01 数据、`ensure_enrollment` 写 M02 数据；这些是 M00 协调的引导调用，需 M01/M02 同意 |

**目标边界**：`config/db/shared/http_idempotency` 保持技术内核且不导入业务模块；`main.py` 保留为唯一控制面组合根；`models.py` 继续作为注册表但每个类/字段由数据所有者批准。`worker.main` 是进程编排入口，不把回收/导出/判分业务塞进 M00。

### M01 身份认证与账号安全

| 维度 | 边界 |
|---|---|
| 负责 | `User/Role/UserRole/RefreshToken/AuthSession` 的认证/账号字段；密码校验与 Argon2；access JWT、refresh 轮换/宽限/复用吊销；login/logout/logout-all/change-password/reset-password；账号启停/角色维护/用户管理 API；系统角色判定；终端 Cookie 的签发语义；R-01 后的名册学生账号供应命令 `provision_roster_student_account` 和账号显示名更新命令 `update_account_display_name` |
| 明确不负责 | 课程成员关系和课程内角色（M02）；`LabSession`/`SandboxInstance` 生命周期（M06）；题目/作业/判分/成绩业务；终端/IDE 代理和容器创建 |
| 数据所有权 | `Role`、`User`、`UserRole`、`RefreshToken`、`AuthSession`（含 `session_epoch`、锁定/失败次数等账号安全字段）；用户资料展示字段由 M01 维护，其他模块只读 |
| 事务责任 | 登录/刷新/登出/改密/重置/用户更新由 M01 协调并提交；需要让用户已登录会话失效时调用 M06 的会话终止/断开能力；必须在修改认证状态与终止会话的先后顺序上遵循现有串行规则。R-01 的账号供应/显示名更新命令只 add/flush 或内存赋值，不 commit/rollback/audit，由调用方事务提交；这不改变 M01 对身份规则和密码/角色语义的所有权 |
| 对外契约 | `hash_password/verify_password`、`create_access_token/create_terminal_cookie/decode_jwt`、`get_current_user/require_roles/current_role_set/user_roles`、`lock_user/get_active_auth_session`、auth router、账号管理 API；R-01 后还包括 `modules/auth/service.py::provision_roster_student_account`、`update_account_display_name` |
| 禁止跨越 | 不修改课程/Enrollment 角色来替代课程权限；不自行更新 `LabSession` 业务状态（应调用 M06）；不签发未绑定 `AuthSession/jti` 的会话凭证；不在其他模块复制密码/refresh 逻辑；M02 名册导入不得绕过 M01 命令直接创建 `User/UserRole` 或改 `User.display_name` |
| 现状例外/注意 | `modules/auth/router.py` 直接读 `Enrollment` 判断教师可重置的学生范围，并调用 M06 `terminate_user_sessions`；`me` 通过 M02 返回课程；`administration` 包中用户/角色函数虽与 M03/M12 同文件，业务归 M01。R-01 后 `courses/router.py::import_roster` 已改为调用 M01 命令，不再是账号实体直接写入者 |

### M02 课程、选课与教学管理

| 维度 | 边界 |
|---|---|
| 负责 | `Course/Enrollment`；课程 draft/active/archived 生命周期；系统教师与课程教师的区分；选课/名册导入/教师分配和最后一名有效教师保护；学生课程可见性、课程活动/提交/内容编辑/发布许可；课程视图字段。R-01 名册导入继续由 M02 负责 CSV 校验、冲突分类、Enrollment、审计和事务提交；账号供应/显示名更新通过 M01 命令 |
| 明确不负责 | 系统用户密码、系统角色定义（M01）；题目/作业内容；会话设备；成绩/导出规则；全局管理概览（M03 只读） |
| 数据所有权 | `Course`、`Enrollment`；课程状态、课程内角色、选课记录只能由 M02 写；`User/Role/UserRole` 只读引用，不得直接写入 |
| 事务责任 | 课程创建/状态转换、教师增删、名册导入由 M02 协调并提交；R-01 后名册导入在同一批量事务中调用 M01 `provision_roster_student_account` / `update_account_display_name`，M01 命令不自行提交；最后一名教师/管理员并发保护需与 M01 的账号变更串行 |
| 对外契约 | `courses_for_user`、`course_roles/course_role`、`is_course_teacher/is_admin`、`can_*`/`require_*`、`course_view`、课程/名册/教师 API；`can_publish_course_content` 等规则供 M04/M05 调用；名册导入仅消费 M01 账号命令 |
| 禁止跨越 | 不在课程模块中修改密码/refresh/AuthSession；不直接创建/修改 `User/UserRole` 或改写 `User.display_name`；不把系统 teacher/admin 角色等同于课程教师；不绕过课程状态直接启动会话、发布作业或提交；不在 M02 之外自定义课程活动许可 |
| 现状例外/注意 | `courses/router.py::import_roster` 通过 M01 命令完成账号供应/显示名更新，自己保留 CSV 校验、冲突分类、Enrollment、审计和事务；`courses/service.py` 直接查询 `Role/UserRole/User` 计算有效教师/is_admin；`auth.router` 和 `administration` 的账号功能会读取/触发课程教师关系保护；这些是 M01/M02 的访问与账号并发边界 |

### M03 平台配置、环境档案与管理读模型

| 维度 | 边界 |
|---|---|
| 负责 | `EnvironmentProfile` 的版本化、active/archived、镜像引用校验和快照读取；`PlatformSetting` 读写；管理概览 `/admin/overview` 只读统计；环境档案/平台设置管理 API；管理页面需要的只读聚合 |
| 明确不负责 | 节点健康、容量、fence（M12）；用户角色维护（M01）；课程/题目/实验/提交/判分的业务写；镜像实际构建（O01）和容器创建（M06/M09） |
| 数据所有权 | `EnvironmentProfile`、`PlatformSetting`；`env_profiles.py` 的 profile snapshot/resolve/selected_image 是 M03 契约；管理概览不拥有任何被统计实体 |
| 事务责任 | 环境档案新建版本/归档、平台设置更新由 M03 提交并写审计；管理概览只读；节点健康查询由 M12 提供，不自行改节点状态 |
| 对外契约 | `env_profiles.py` 全部公共函数、`/env-profiles` 与管理配置 API、`/admin/overview` 返回结构、profile snapshot 字段 |
| 禁止跨越 | 不做课程权限判定、不修改题目版本/会话/判分结果；不把概览统计写成业务事实来源；不因管理员能看所有数据就获得写所有业务表的权限 |
| 现状例外/注意 | `modules/administration/router.py` 同文件还含 M01 的用户/角色和 M12 的节点/fence；`admin_overview` 直接查询 M02–M09 多张表，但必须保持只读；`_admin_user_view` 等身份辅助不属于 M03 |

### M04 题库与题目版本

| 维度 | 边界 |
|---|---|
| 负责 | 分类树/标签、`Question`/`QuestionVersion`/`QuestionCase`；题目包 manifest schema、资产路径/哈希、样例/validation 点数和 validator 白名单；版本创建/草稿编辑/归档/删除；golden-run 门槛记录和发布状态；题目包导出；题目发布动作 |
| 明确不负责 | 作业题的稳定身份、题目选用、`max_score` 覆盖、schedule/发布（M05）；实际 Grader 执行和评分算法（M09）；作业题自动重判批次（M09）；会话/快照/提交 |
| 数据所有权 | `QuestionCategory/QuestionTag/QuestionTagLink/Question/QuestionVersion/QuestionCase`；`question_import.py`/`question_versions.py` 写题目包和版本/用例；`golden_result/content_hash/env_profile_snapshot` 归 M04 |
| 事务责任 | 题目包导入、版本/用例修改、validate、golden 结果保存、发布由 M04 提交；发布应用是跨模块事务：M04 发起并提交，调用 M05 `modules/assignments/service.py::apply_question_version_to_published_assignments`，该 M05 命令在同一事务内调用 M06 会话失效和 M09 自动重判入队；不能把该事务拆成半提交 |
| 对外契约 | 题库/版本/用例/校验/发布 API；`question_versions.validate_version/create_version/update_version/delete_version`；`question_import.import_question_batch`；`refresh_question_status`；`deploy_rules.publish_gate_satisfied`/`golden_matches_content`；题目包 zip 格式；发布时消费 M05 `apply_question_version_to_published_assignments` 命令 |
| 禁止跨越 | 不直接修改 `AssignmentQuestion.current_version_id`/`AssignmentQuestionVersion`；发布应用必须调用 M05 `assignments/service.py` 的命令，不能在 M04 包内复制/恢复 AQV 级联；不自行创建判分容器/测试结果；不把 validation 内容暴露给学生；不因发布版本就删除旧 QuestionVersion 或被引用的版本 |
| 现状例外/注意 | R-04 后 `modules/questions/service.py` 仅保留 M04 的 `refresh_question_status`、`_require_question_version`、`_remove_temp_file`；`questions/router.py::publish_question_version` 已从 M05 `assignments.service` 导入统一 apply 命令。`questions/router.py::golden_run_question_version` 调 M12 agent client，实际 grader 执行契约由 M09 解释；删除/归档被引用版本的引用检查属于 M04 |

### M05 作业与发布

| 维度 | 边界 |
|---|---|
| 负责 | `Assignment/AssignmentQuestion/AssignmentQuestionVersion`；作业创建/详情/教师管理、题目选用/排序/归档、题目的 `question_version_id` 和 `max_score` 当前版本选择；开放/截止/日程；作业发布；发布时将新题目版本应用到已发布作业并生成新 AQV；提供 `current_aqv`、开放判定、有效版本判定、rubric 冻结契约；R-04 后由 `modules/assignments/service.py` 独占 Published AQV 级联实现 |
| 明确不负责 | Question/QuestionVersion 内容及发布门槛（M04）；快照/会话/提交（M06–M08）；GradeRun/TestResult/RegradeBatch 状态机（M09）；成绩调分/申诉（M10）；导出（M11） |
| 数据所有权 | `Assignment`、`AssignmentQuestion`、`AssignmentQuestionVersion`；`current_version_id`、`status`、`max_score`、`ordinal`、`opens_at`/`due_at` 等；`AssignmentQuestionVersion` 一旦发布为当前版本，不得被 M04 在无新版本的情况下原地改写 |
| 事务责任 | 作业创建/编辑/发布/日程更新由 M05 提交；修改已发布作业题（published 分支）的题目版本/分值必须在同一事务创建新 AQV、切换 current、调用 M06 失效旧会话，并调用 M09 入队自动重判；draft 分支原位更新 AQV，不创建新 AQV/RegradeBatch/auto_regrade GradeRun，不调用 `invalidate_question_sessions`，响应/审计的 `invalidatedSessions=0`。发布题目后的应用事务由 M04 发起并提交，但 AQV 业务命令归 M05 |
| 对外契约 | `modules/assignments/rules.py`：`current_aqv`、`assignment_visible_to_student`、`check_assignment_open`、`build_rubric_snapshot`；作业/作业题 API；`modules/assignments/service.py`：`create_assignment_question_version`、`apply_question_version_to_published_assignments`（M05 独占，后者供 M04 发布流程调用）；`update_assignment_question` 的 published 分支调用 `create_assignment_question_version` |
| 禁止跨越 | 不修改题目正文/题库版本或直接改 QuestionVersion；不直接写 GradeRun/TestResult（应调用 M09 入队）；不删除历史 AQV/Submission；不在普通 schedule 更新或 draft 编辑时触发会话失效/重判（现有业务规则）；不越权取消其他学生的重判批次；不得在 M04 文件或 M05 router 中复制 AQV 级联 |
| 现状例外/注意 | `assignments/router.py::regrade_assignment_question` 是 M09-owned 重判触发函数，位于 M05 路由文件；`assignment_progress` 是 M05 读模型但直接读 Submission/最新 GradeRun；`assignments/service.py` 为 M05 文件，内部调用 M06 `invalidate_question_sessions` 与 M09 `enqueue_auto_regrade`，属于 M05 命令的跨模块事务委托，不改变 M06/M09 状态机所有权 |

### M06 实验会话与交互运行时

| 维度 | 边界 |
|---|---|
| 负责 | `Workspace` 运行身份/节点绑定/配额、`LabSession`、`SandboxInstance`；用户+作业题活动会话唯一；创建/复用/恢复/停止/销毁/断开；`generation`、`mode`、`gdb`；终端 ticket 和 Cookie 换取；终端/IDE HTTP/WS 代理和 Origin 校验；Agent 交互容器生命周期；IDE 名额、会话活动时间、Worker 会话空闲回收；R-02 后 `Workspace.used_bytes` 由 `record_workspace_snapshot_usage` 命令维护；R-05 后 `fence_service.py` 提供节点终止命令 |
| 明确不负责 | 文件树/内容/编译/预览/快照（M07）；NodeFence、节点容量选择和 agent HTTP 协议实现（M12，只调用）；判题容器与判分（M09）；题目/作业/课程业务内容（M04/M05/M02） |
| 数据所有权 | `Workspace`、`LabSession`、`SandboxInstance`；`generation/status/mode/gdb_enabled/terminal_ticket_*`、节点绑定和配额字段，其中 `Workspace.used_bytes` 也归 M06 并经 M06 命令维护；`SessionProcess` 归 M07，M06 只是会话侧上下文不是过程数据所有者；`WorkspaceSnapshot` 归 M08；`SnapshotBlob` 归 M07 |
| 事务责任 | 会话创建/复用/恢复/终止/回收由 M06 协调；节点选择/预约通过 M12；创建容器前先写会话/工作区并发起 agent 请求，agent 失败时记录失败；Socket 断开和外部 stop 是尽力而为，不是数据库事务的一部分。`record_workspace_snapshot_usage` 只锁定/更新 M06 的 Workspace 并用 `max` 维护高水位，不 commit/rollback；`terminate_sessions_for_node_fence` 只执行会话/实例终止，不 commit/rollback，由 M12 fence 事务调用 |
| 对外契约 | `issue_terminal_ticket`、`terminal_url`、`session_view`、`launch_or_resume_session`、`terminate_user_sessions`、`disconnect_auth_session_websockets`、`invalidate_question_sessions`、`record_workspace_snapshot_usage`、`terminate_sessions_for_node_fence`；会话/终端 API；agent 交互容器与代理端点 |
| 禁止跨越 | 不直接写 `SnapshotBlob`（M07）或 `WorkspaceSnapshot`（M08）；不修改 GradeRun/NodeFence；不绕过 `validate_uuid`/ticket/generation 检查；不把 Docker 权限交给 API 或浏览器；不以“会话结束”为理由删除提交/成绩历史 |
| 现状例外/注意 | `agent/app.py` 属于 M06 的容器生命周期/代理代码与 M07/M09/M12 同文件；`sessions/router.py` 中 M07-owned 的工作区/编译函数依赖 M06 的访问守卫；R-05 后 M12 `set_node_fence` 不再直接改 `LabSession/SandboxInstance`，而是调用 M06 `fence_service.py::terminate_sessions_for_node_fence` |

### M07 工作区文件、过程数据与快照

| 维度 | 边界 |
|---|---|
| 负责 | 文件/目录清单与读写/重置；工作区准备；编译 `build.cmd` 固定动词；公开 sample 预览；`SessionProcess` 过程数据；规范化快照、隔离暂停/恢复、manifest、tar.zst、sha256、fsync、可靠副本；`SnapshotBlob` 内容寻址去重与快照内容捕获；R-02 后不拥有 `WorkspaceSnapshot` |
| 明确不负责 | `LabSession`/容器生命周期（M06）；`WorkspaceSnapshot` 及正式 Submission 的接收/幂等/截止判断（M08）；判分容器/结果（M09）；快照 GC 的部署脚本（O01，按规则操作数据） |
| 数据所有权 | `SessionProcess`、`SnapshotBlob`；快照的物理文件在 Node 数据目录，DB blob 行由 M07 `store_snapshot_blob` 维护；`Workspace` 行归 M06，`WorkspaceSnapshot` 提交引用行归 M08 |
| 事务责任 | 文件/编译/预览/快照请求由 M07 协调并在 agent 返回后记录过程数据；快照物理生成不参与 DB 事务；`store_snapshot_blob` 的 DB 插入由调用者事务提交（M08 受理调用）；M07 不自行决定提交是否接受，也不创建/修改 `WorkspaceSnapshot` |
| 对外契约 | `capture_snapshot`、`store_snapshot_blob`、`capture_snapshot_window`、`workspace_manifest`；工作区文件/编译/运行/过程 API；agent `/files`、`/file`、`/compile`、`/run`、`/snapshot` 端点 |
| 禁止跨越 | 不创建/终止交互容器、不修改 LabSession 状态（只可与 M06 协作读取）；不创建/修改 Submission/GradeRun/WorkspaceSnapshot；不把 private/validation 资产放进学生工作区；不把文件权限位当作不可变证据 |
| 现状例外/注意 | R-02 后 `submissions/router.py::submit`（M08）在自身事务中调用 M07 `store_snapshot_blob`，并创建属于 M08 的 `WorkspaceSnapshot` 行；不再存在“M08 越权写 M07 的 WorkspaceSnapshot”的例外。`agent/app.py` 的 `mark_activity` 归 M06，但文件操作会调用它；`SessionProcess` 由 M07 写，Worker/判分不修改 |

### M08 提交与幂等受理

| 维度 | 边界 |
|---|---|
| 负责 | `Submission`、`WorkspaceSnapshot`（R-02 业务 Owner 纠正）；提交请求指纹、领域幂等键、同键同请求重放/冲突、归属/会话/开放/截止检查；冻结 `due_at_snapshot` 和当前作业题版本；创建 `WorkspaceSnapshot` 引用行、调用 M07 `store_snapshot_blob`、调用 M06 用量命令、调用 M09 初始 GradeRun 入队并在同一事务受理；提交详情/教师源码/提交列表读模型 |
| 明确不负责 | 快照格式和物理生成（M07）；GradeRun 状态机/Worker/结果（M09）；题目/作业内容（M04/M05）；成绩单/申诉/导出（M10/M11）；通用 HTTP 幂等（M00） |
| 数据所有权 | `Submission`（含 `attempt_no`、`idempotency_key`、`request_fingerprint`、`current_grade_run_id` 字段定义、`due_at_snapshot`、快照/版本引用）；`WorkspaceSnapshot`（M08 业务 Owner，R-02 起唯一创建入口为 `submissions/router.py::submit`）；M08 是 `current_grade_run_id` 业务所有者，但 M09 被判分完成流程授权更新该指针（R-06 仍为后续 P2 例外） |
| 事务责任 | `POST /submissions` 由 M08 协调并提交最终事务：检查截止→调用 M07 生成快照（外部）→再次检查→调用 M07 `store_snapshot_blob`→调用 M06 `record_workspace_snapshot_usage`→创建属于 M08 的 `WorkspaceSnapshot` 和 `Submission`→调用 M09 创建初始 GradeRun；三者要么提交要么回滚；不得先提交 Submission 再排队。M06/M07/M09 命令均不自行提交 |
| 对外契约 | `idempotency.py` 指纹函数；提交/详情/源码/教师提交 API；`submission_view`（代码位于 grading/service.py，Owner M08）；`Submission`、`WorkspaceSnapshot` 只读/写入契约供 M09/M10/M11；消费 M06 `record_workspace_snapshot_usage`、M07 `store_snapshot_blob` |
| 禁止跨越 | 不直接领取/执行/完成 GradeRun；不直接写 `Workspace.used_bytes`（调用 M06 命令）；不改变题目/作业版本或重写快照字节；不把 validation 明文返回学生；不跳过 M07 自建另一套快照 blob；不在同键不同请求时返回旧结果 |
| 现状例外/注意 | R-02 后 `submit` 自己创建 `WorkspaceSnapshot`、调用 M06 用量命令并调用 M07 `store_snapshot_blob`，不再直接写 Workspace 用量或越权写 M07 快照实体；`submission_view` 和 `get_latest_run`/`build_run_view` 位于同一文件但分属 M08/M09；M09 Worker 完成 run 时写 `Submission.current_grade_run_id`，是 M08 字段的 M09 写入例外（R-06） |

### M09 判分执行、队列与重判

| 维度 | 边界 |
|---|---|
| 负责 | `RegradeBatch/GradeRun/TestResult/GradeEvent`；任务入队、领取、租约、重试、generation 校验、终态和事件；结果契约解析/验证；SSE 投影与重放；初始/人工/自动重判的 run 创建；批次状态/重试；一次性判题容器、Grader、validator、构建/隔离/资源限制、golden-run 执行；R-05 后提供 fence 取消命令 `cancel_unfinished_runs_for_node_fence` |
| 明确不负责 | Submission 受理/幂等/截止（M08）；NodeFence 定义/节点选择（M12）；题目版本发布门槛决定（M04）；课程成绩单、调分、申诉（M10）；导出文件（M11）；交互容器（M06）和工作区文件内容（M07） |
| 数据所有权 | `RegradeBatch`、`GradeRun`、`TestResult`、`GradeEvent`；`Submission.current_grade_run_id` 的写入通过 M08 授权；`node_generation` 字段由 M09 拥有但值取 M12 NodeFence；判分证据只追加，不覆盖历史结果 |
| 事务责任 | `claim_run` 锁定 NodeFence→GradeRun（固定锁序）并提交租约；运行阶段/最终结果由 M09 状态机提交；终态事务写 TestResult/GradeEvent/run，并可在当前版本匹配时更新 M08 Submission 指针；R-05 后 fence 取消由 M12 调用 M09 `cancel_unfinished_runs_for_node_fence` 命令完成，命令只锁定并按 id 升序处理 queued/preparing/running 的 GradeRun，不 commit、不改 NodeFence |
| 对外契约 | `create_initial_grade_run`、`get_latest_run`、`build_run_view`、`latest_runs_by_submission`、`claim_run/process_run/add_event`、`enqueue_auto_regrade`/`enqueue_manual_regrade`、`cancel_unfinished_runs_for_node_fence`；判分/SSE/重判 API；Agent grade/golden 端点与 Grader 结果 schema |
| 禁止跨越 | 不修改题目版本/作业题版本/成绩调分/申诉状态；不绕过 M12 的 NodeFence 锁和 generation；不直接改 `Submission.current_grade_run_id` 之外 M08 字段；不在同一 run 覆盖旧 TestResult；不把平台错误当 done；不修改 Grader 原题包/private 内容 |
| 现状例外/注意 | `worker.py` 的 `claim_run/process_run` 直接锁 M12 的 NodeFence 并写 M08 current 指针（R-06）；`grading/router.py` 和 `service.py` 混有 M08/M10 函数；R-05 后 `regrade_service.py::cancel_unfinished_runs_for_node_fence` 为 M09 fence 命令，M12 不再直接写 GradeRun；`questions/router.py` 的 golden-run 通过 M12 agent client 触发 M09 执行；`grader/grade.py` 全部归 M09（包含 OS 特定 validator，不是 M04 评分规则） |

### M10 成绩、申诉与教学治理

| 维度 | 边界 |
|---|---|
| 负责 | `GradeAdjustment`/`Appeal`；自动总分、调整累计、最终分截断、best 投影、课程成绩单和 `my-grade`；申诉创建/列表/详情/处理及调分；教师/学生成绩可见性范围；申诉触发重判时调用 M09；R-03 后 `modules/grading/service.py` 为成绩规则唯一实现，`course_grade_questions` 支持可选 `assignment_id`/`assignment_question_id` 过滤，`build_submission_grade_stats` 提供统一统计，`build_course_gradebook` 复用统一 stats 与 `clamp_final_total` |
| 明确不负责 | GradeRun 调度/执行/结果/SSE（M09）；题目/作业版本（M04/M05）；导出文件（M11）；学生/课程/认证基础数据写入（M01/M02） |
| 数据所有权 | `GradeAdjustment`、`Appeal`；成绩读模型不拥有 `Submission/GradeRun/TestResult`，仅只读投影；调分参考的课程满分/题目 best 不能回写原 run |
| 事务责任 | 申诉创建/处理、调分创建由 M10 提交并写审计；`resolve_appeal(action=regrade)` 在同一事务调用 M09 入队，再写申诉状态；若入队/状态写入失败应整体回滚；成绩单只读查询不修改 M09 数据 |
| 对外契约 | `appeal_view`、`course_grade_questions`、`build_submission_grade_stats`、`build_course_gradebook`、`clamp_final_total`、`grade_adjustment_view`；成绩单/调分/`my-grade`/申诉 API；向 M11 导出提供唯一成绩读模型，M11 只消费不重算 |
| 禁止跨越 | 不更新 GradeRun/TestResult/Submission；不修改题目/作业版本；不绕过 M09 自行重判；不把 validation 明细扩成学生可见；不因教师权限而省略审计 |
| 现状例外/注意 | `grading/router.py` 同文件混有 M09 的 run/SSE/batch 函数；`grading/service.py::submission_view` 归 M08；R-03 后 `exports.py::_build_gradebook` 只调用 M10 `build_course_gradebook`/`course_grade_questions` 并组织导出列，不再复制 best/调分/截断计算；改变成绩规则仍应只改 M10 并回归 M11 导出测试 |

### M11 异步导出

| 维度 | 边界 |
|---|---|
| 负责 | `ExportJob`；四类导出请求校验、过滤范围、权限、异步排队/查询/下载/重试、数据 cutoff、导出编排投影、XLSX/CSV/ZIP 生成、原子写入、过期、导出处理函数和导出审计。R-03 后成绩单/单题统计只消费 M10 的 `build_course_gradebook`、`build_submission_grade_stats`、`course_grade_questions` 读模型；M11 仅负责导出过滤、列组织、格式化和文件生成 |
| 明确不负责 | 成绩规则/调分的原创定义（M10）；GradeRun/Submission 写入（M08/M09）；快照/文件生成（M07）；通用 HTTP 幂等（M00）；浏览器下载 UI（F02/F03） |
| 数据所有权 | `ExportJob` 及生成文件路径/文件名/过期状态；不拥有任何源业务表 |
| 事务责任 | 创建/重试导出作业由 M11 提交；导出处理读取已提交的源事实并生成文件，完成状态更新由 M11 提交；导出不参与源表写事务；导出不得在自身代码中重算 best/调分/截断，只能消费 M10 读模型 |
| 对外契约 | `modules/exports` API、`export_view/build_export_rows/process_export_job`、导出文件命名/格式与过期规则、Worker `claim_export_job`；成绩规则依赖 M10 的 `build_course_gradebook`/`build_submission_grade_stats`/`course_grade_questions` 只读契约 |
| 禁止跨越 | 不修改源业务表、不重新判分/调分、不在导出中导出源码/快照实际文件；不把导出投影当成绩事实；不重新实现 `_active_questions`/`_submission_stats`/`_clamp` 等成绩规则；不在处理失败时留下半成品文件 |
| 现状例外/注意 | R-03 后 `exports.py::_build_gradebook` 已改为消费 M10 统一读模型并组织导出列，旧的成绩规则复制已删除；`exports.py` 仍是 M11 Owner。`worker.py::claim_export_job` 与 `process_export_job` 分处部署/业务文件；生成环境默认由 Worker A 承担（O01 配置） |

### M12 节点调度与执行面管理

| 维度 | 边界 |
|---|---|
| 负责 | `NodeFence`；A/B 健康、workspace 节点选择、容量/IDE 配额内存预约；NodeFence 行锁、单调 generation、fence/unfence 协调、节点上线/失效操作；Agent HTTP 客户端和 token/资源 ID 边界；Agent capacity；节点列表/健康视图数据来源；R-05 后 `set_node_fence` 只负责锁 NodeFence/generation、调用 M06/M09 同事务命令、审计和提交 |
| 明确不负责 | 会话状态机（M06）、GradeRun 状态机（M09）的归属；容器内文件和判分逻辑（M07/M09）；题目/作业/成绩规则；Compose/Nginx/防火墙（O01） |
| 数据所有权 | `NodeFence` 及其 `fenced/generation/reason/updated_by`；Agent 的外部状态只经 M12 查询；M12 不拥有 `LabSession`/`SandboxInstance`（M06）或 `GradeRun`（M09），也不直接写这些状态字段；R-05 后仅通过 M06/M09 的同事务领域命令影响它们 |
| 事务责任 | 节点选择由 M12 在 M06 会话事务内提供；fence/unfence 由 M12 协调并作为唯一提交者：锁 NodeFence/generation → fenced=true 时调用 M06 `terminate_sessions_for_node_fence` → 调用 M09 `cancel_unfinished_runs_for_node_fence` → 审计/提交；unfence 不调用状态命令；M06/M09 命令不 commit/rollback，外部 agent stop 是尽力而为，不能回滚已提交 fence 的数据库事实 |
| 对外契约 | `node_healthy/lock_node_fence/choose_workspace_node/reserve_workspace_node/release_workspace_node/set_node_fence`、Agent client 全部函数、Agent `/v1/nodes/capacity`/`/healthz`、节点 API；generation 语义 |
| 禁止跨越 | 不自行创建/修改会话业务状态或 GradeRun 状态（R-05 后只能调用 M06/M09 命令）；不决定判分结果/当前指针；不把 agent token/任意镜像/宿主路径开放给浏览器；不在没有 NodeFence 锁的情况下领取或提交 run；不修改 O01 的 Nginx/Compose 配置 |
| 现状例外/注意 | `worker.py` 的 claim/result 通过 `lock_node_fence`/`GradeRun.node_generation` 和 M12 共享节点状态机；R-05 后 `set_node_fence` 不再直接写 `LabSession`/`SandboxInstance`/`GradeRun`，而是调用 M06/M09 命令；`administration` 中节点/fence 路由和 `_node_health_view` 归 M12；`services/agent/capacity.py` 归 M12 但运行在 Agent 进程 |

### M13 AI 助教（预留）

| 维度 | 边界 |
|---|---|
| 负责 | 当前前端演示区域的所有权：`assistantReply`、消息状态/演示回复/聊天 UI、结果消息拼装；未来受控教学助教的产品边界、服务端上下文、模型适配、提示分级/审查、引用、配额与 AI 数据 |
| 明确不负责 | 现有判分、成绩、提交、会话、文件、沙箱执行和权限的最终判定；不接管 F02 工作台非聊天区域；当前不得把模型输出直接写入任何正式业务状态 |
| 数据所有权 | 当前无数据库实体、无模型服务。未来若引入，AI 会话/请求记录等新表属于 M13；读取的题面、文件摘要、结果只是受控快照/投影，不改变 M04–M09 的数据所有权 |
| 事务责任 | 当前无事务。未来 AI 调用不得包在评分/提交/会话事务内；AI 失败不能回滚或改变已有正式成绩；上下文采集与模型调用必须是独立可失败流程 |
| 对外契约 | 当前：`assistantReply` 纯前端函数与聊天消息类型。未来：独立 AI 模块 API/事件，先由架构与安全批准；模型不可直接访问文件系统/DB/判分接口 |
| 禁止跨越 | 模型/前端模拟不得调用写文件、执行 shell、触发提交/判分、修改成绩；不得读取 private/validation/参考解；未经用户选择和权限裁剪不得发送其他学生数据；不得用模型输出替代平台事实 |
| 现状/决策 | `ai-ta-direction.txt` 是分期方向参考而非已批准实现；M13 是**预留模块**，当前无后端实现；是否、何时和如何接入模型需人工架构决策 |

### F01 Web 基础设施、认证与应用壳

| 维度 | 边界 |
|---|---|
| 负责 | `main.tsx` 挂载；`api.ts` 的 token/refresh 协调、BroadcastChannel、`authFetch`、`apiJson`、自动写幂等键；`App` 的登录/改密/启动恢复/角色分流/退出壳；全局样式与登录样式 |
| 明确不负责 | 学生实验业务渲染（F02）；后台页面（F03）；后端权限/幂等/判分/会话业务；AI 助教逻辑（M13） |
| 数据所有权 | 仅浏览器本地 token/刷新协调状态，不拥有服务端实体；`sessionStorage` token 与 `localStorage` 刷新锁为客户端状态 |
| 事务责任 | 单个前端请求刷新/重试协调；401 后只重试已刷新，不重放非幂等业务；不替代后端事务 |
| 对外契约 | `apiJson/authFetch/refreshAccessToken/newIdempotencyKey`、登录态广播事件、`App` 角色分流、统一错误文本约定 |
| 禁止跨越 | 不在 `api.ts` 写业务默认值/权限判断；不在 App shell 直接调用业务私有端点绕过 F02/F03 页面；不把 token 放到 localStorage 或日志；不修改后端生成的幂等键协议 |
| 现状/注意 | `App.tsx` 同时包含 F01 认证/壳与 F02 学生展示，是文件级混合；`styles.css` 同时承载全局/登录与 `.stu-*`；`api.ts` 是全前端共享依赖但由 F01 独占维护 |

### F02 学生实验工作台

| 维度 | 边界 |
|---|---|
| 负责 | 学生主页数据加载/实验列表/成绩概览/最近提交/学生申诉与导出入口；`ExperimentWorkspace` 非AI区域的题目/文件/终端/编译运行/提交/结果/进度/布局；SSE 客户端；学生端样式 |
| 明确不负责 | 认证壳与 HTTP 刷新（F01）；教师/管理员页面（F03）；服务端会话/文件/判分/成绩/导出实现；AI 模型/提示/审查（M13） |
| 数据所有权 | 浏览器 UI 状态（布局、当前文件、当前题目、消息占位等），不拥有服务端实体；提交/成绩/文件均通过 API 读取 |
| 事务责任 | 无服务端事务；只在提交前保存文件/停止并发操作/保持幂等键并正确消费 SSE；最终状态以服务端返回为准 |
| 对外契约 | 学生 `/api/v1` 调用路径、工作台行为、SSE 事件消费、`StudentAppealPanel`/`StudentExports` 组件接口、学生样式 |
| 禁止跨越 | 不在前端计算/展示 validation 明细；不自行伪造提交成功/判分结论；不修改 `api.ts` 认证协议；不把 AI 演示回复写成真实平台事实；不直接访问 Agent 端口绕过 API |
| 现状/注意 | `ExperimentWorkspace.tsx` 的 AI 区域由 M13 共维护（Owner F02）；`App.tsx` 内有一个旧版重复 `streamSubmissionEvents`，与 `submissionEvents.ts` 同为学生学习域；`StudentAppeals`/`StudentExports` 是 F02 UI，业务后端在 M10/M11 |

### F03 教师与管理员后台

| 维度 | 边界 |
|---|---|
| 负责 | `/admin/*` 路由和菜单；教师/管理员所有页面、组件、表格、表单和状态展示；管理员页面中的用户/角色、课程、环境档案、配置、节点、题库、实验、提交、申诉、成绩、导出；按后端契约做前端调用和错误展示 |
| 明确不负责 | 学生工作台（F02）；Web 认证/HTTP 基础（F01）；后端业务规则/权限/状态机；实际导出生成/判分；AI 模型（M13） |
| 数据所有权 | 浏览器页面状态，不拥有服务端实体；`ConsoleUI` 是后台内部复用组件，不是后端契约 |
| 事务责任 | 无服务端事务；管理员/教师的每个操作通过 API 完成；页面负责避免明显重复提交、展示后端冲突，但不替代后端幂等 |
| 对外契约 | `ConsoleApp` 路由/菜单、`ConsolePages` 各页面 API 调用、`TeacherWorkspace`/`TeacherGovernance` 面板接口、后台 CSS/组件接口 |
| 禁止跨越 | 不在页面复制后端口令/权限/成绩算法；不直接写数据库/Agent；不在教师和管理员之间另造审批流程；不修改后端模型/状态字段；不把前端“管理员可见”当授权 |
| 现状/注意 | `ConsolePages.tsx` 很大且每个页面跨多个后端模块，但都归 F03 的展示所有权；页面与后端对应见总览 3.2。`TeacherWorkspace` 默认入口和 `AdminWorkspace.tsx` 当前未被入口引用；`ConsolePages` 只引用 `TeacherWorkspace` 的若干面板，遗留入口不应被当作现行页面。 |

### O01 交付、镜像与运行运维

| 维度 | 边界 |
|---|---|
| 负责 | Dockerfile/requirements 的部署集成、Compose、Nginx、备份/PITR/加密/快照 GC、监控、防火墙、systemd、SBOM/配额、稳定性与 root grader 验证脚本、CI 工作流及其部署文档 |
| 明确不负责 | 业务状态机、API 权限、判分算法、题包内容、前端页面逻辑；不替模块做恢复/重试的数据库状态转换（只负责基础设施和运行） |
| 数据所有权 | 不拥有业务表；备份/GC/授权 SQL 会直接操作 M00/M07/M08/M09 等数据，必须遵循各数据 owner 的保留/删除规则；镜像/配置文件属于 O01 |
| 事务责任 | 部署/升级/重启/备份是运维操作，不是业务事务；快照 GC 只删除满足引用/保留条件的孤儿；DB 授权必须由 DBA/O01 按表 owner 的权限契约执行 |
| 对外契约 | Compose 服务/环境变量、Nginx 路由/头、镜像 tag/digest、脚本入口与 CI job、进程启动命令、B/U 节点权限；消费所有模块的部署契约 |
| 禁止跨越 | 不修改业务代码/模型/迁移来“让部署通过”；不越过 O01+Nginx 契约在浏览器暴露 Agent 端口；不在 GC/授权脚本中扩大删除/写入权限；不把密钥写进仓库；不把 `ops` 的运维工具变成业务逻辑新落点 |
| 现状/注意 | `ops/nginx/conf.d/default.conf` 与 `/api`/`/terminal`/`/ide` 契约跨 M00/M06；`ops/backup/gc_snapshots.sh` 直接删 M07/M08/M00 数据；`ops/b-node/worker-b-grants.sql` 直接约束 M04/M05/M07/M08/M09/M12 读取/写入权限；`ops/images/toolchain.Dockerfile` 包含 M09 Grader 运行环境契约 |

## 3. 数据所有权总表

以下 35 个 ORM 类均在 [models.py](../services/api/app/models.py)。`数据 Owner` 决定表/字段的定义、状态转换和删除规则；“授权写者”是当前代码存在的跨模块写入例外，不改变 Owner 语义。

| 数据实体 | Owner | 允许的主要写入 | 关键只读消费者 |
|---|---|---|---|
| `Role` | M01 | M01；`bootstrap` 经 M01 语义创建 | M02、M03、M12/F03 |
| `User` | M01 | M01；M02 名册导入经 M01 `provision_roster_student_account`/`update_account_display_name` 命令写入；`bootstrap` 创建账号（R-13 仍为 P3 文档/引导例外） | M02（只读判断）、M03、M04–M11 的教师/学生引用、F03 |
| `UserRole` | M01 | M01；`bootstrap` 经 M01 语义创建 | M02、M03 |
| `RefreshToken` | M01 | M01 | 无业务写入消费者；认证服务 |
| `AuthSession` | M01 | M01 | M06 终端鉴权、M00 幂等中间件只读 |
| `Course` | M02 | M02 | M03、M04、M05、M06、M08–M11、F02/F03 |
| `Enrollment` | M02 | M02；M01 只读用于账号重置范围 | M03、M05、M09–M11、F03 |
| `NodeFence` | M12 | M12（`set_node_fence`）；M09 在领取/提交时通过 M12 函数读取并锁定 | M03、M06、M04/M09 结果校验 |
| `QuestionCategory` | M04 | M04 | F03、题目筛选 |
| `QuestionTag` / `QuestionTagLink` | M04 | M04 | F03、题目筛选/导入 |
| `Question` | M04 | M04 | M05、M06、M09、M11、F02/F03 |
| `QuestionVersion` | M04 | M04；M05/M08/M09 只读/复制快照，不改原文 | M05 作业题版本、M06/M09、M11 |
| `QuestionCase` | M04 | M04 | M05（sample）、M09（validation 输入/配置）、F03 |
| `Assignment` | M05 | M05 | M03、M06、M08、M10/M11、F02/F03 |
| `AssignmentQuestion` | M05 | M05；M04 发布事务通过 M05 `assignments/service.py` 命令切换 `current_version_id` | M04 发布应用（仅调用 M05 命令）、M06、M08、M09、M11 |
| `AssignmentQuestionVersion` | M05 | M05；M04 发布事务通过 M05 `assignments/service.py` 命令创建/切 current；M05 published 分支同样调用该命令，draft 分支原位更新已有 AQV | M06/M08/M09/M11 版本读取 |
| `RegradeBatch` | M09 | M09；M05/M10 通过 M09 命令触发创建 | M05/M10/F03 |
| `Workspace` | M06 | M06（创建/节点绑定/配额）；`used_bytes` 由 M06 `record_workspace_snapshot_usage` 在提交事务内以行锁和 `max` 维护；M08 不再直接写 | M07/M08（文件/快照上下文）、M06 会话 |
| `LabSession` | M06 | M06；R-05 后 M12 仅调用 M06 `terminate_sessions_for_node_fence` 命令终止并清 ticket，命令不 commit | M08（提交上下文）、M12/M03、F02/F03 |
| `SandboxInstance` | M06 | M06；R-05 后 M12 仅调用 M06 `fence_service` 命令标记 stopped，不直接写字段 | M07/M09 通过会话/agent 需要，M03 节点视图 |
| `SessionProcess` | M07 | M07 编译/运行过程写入 | F02/F03 过程查询 |
| `SnapshotBlob` | M07 | M07 `store_snapshot_blob` | M08 受理、M09 判分、M11 导出、M03 统计 |
| `WorkspaceSnapshot` | M08 | M08 `submit` 事务创建引用行（R-02 后为 M08 自有实体；M07 不提供/不拥有创建命令） | M09 判分、M11 导出、M08 提交查询 |
| `Submission` | M08 | M08 受理/attempt/幂等/截止；M09 终态事务更新 `current_grade_run_id`（R-06 授权例外，P2 仍待后续处理） | M05 进度、M09、M10/M11、M03、F02/F03 |
| `GradeRun` | M09 | M09 Worker/API；R-05 后 M12 仅调用 M09 `cancel_unfinished_runs_for_node_fence` 命令取消非终态 run，不直接写字段；M08 调用 M09 创建初始 run | `Submission.current_grade_run_id` 引用、M10/M11、F02/F03 |
| `TestResult` | M09 | M09 | M10 只读投影、M11 导出、教师视图 |
| `GradeEvent` | M09 | M09 | SSE 消费者（F02/F03）、M09 重放/清理 |
| `GradeAdjustment` | M10 | M10 | M11 导出、F03 成绩、F02 成绩 |
| `Appeal` | M10 | M10 | F02/F03、M09 通过重判引用 |
| `ExportJob` | M11 | M11 | F02/F03 导出页面、O01 清理/备份 |
| `AuditLog` | M00 | M00 `audit()`；M04/M06/M11 有直接 `AuditLog(...)` 写入（当前例外） | 合规/审计查询（当前无独立查询接口）、O01 备份 |
| `EnvironmentProfile` | M03 | M03 | M04 版本快照、M06 镜像、M09 工具链、M12/agent 环境 |
| `PlatformSetting` | M03 | M03 | M03/管理页面、未来 M13（若批准） |
| `IdempotencyRecord` | M00 | M00 通用幂等中间件 | 无其他业务写者 |

> `models.py` 中的 35 个持久化实体全部在上表；`NodeFence` 与 `GradeRun.node_generation` 共同构成“节点隔离纪元”，但不是同一实体，归属分别为 M12 与 M09。
>
> R-01～R-05 归属已按上表同步：`User/UserRole` 仅 M01（含其命令）；`Workspace` 用量只经 M06 命令；`WorkspaceSnapshot` 归 M08；`WorkspaceSnapshot`/`SnapshotBlob` 分工；成绩规则唯一归 M10；AQV 级联唯一归 M05；fence 状态命令归 M06/M09。仍保留的跨域读写例外（如 M09 Worker 写 `Submission.current_grade_run_id`、bootstrap、O01 运维脚本、`AuditLog` 直接写入）不属于 R-01～R-05，继续按 P2/P3 管理。

## 4. 跨模块事务与协调责任

| 编号 | 事务/流程 | 协调者（提交方） | 参与模块及写入 | 边界结论 |
|---|---|---|---|---|
| TX-01 | 提交受理 | M08 | M07 生成快照（外部）并提供 `store_snapshot_blob`；M06 `record_workspace_snapshot_usage` 写 Workspace 用量；M08 写 `WorkspaceSnapshot`/`Submission`；M09 `create_initial_grade_run`（同事务） | 受理事务必须原子；M08 只调用 M06/M07/M09 契约，不直接写 M06 用量、不越权写 M07 快照实体、不直接执行判分；M08 是 `WorkspaceSnapshot` 业务 Owner |
| TX-02 | 初始 GradeRun 入队 | M08（协调并提交；M09 提供不提交命令） | M09 写 `GradeRun`/首条 `GradeEvent`；M08 写 `Submission` | M09 是命令/状态机 Owner，M08 是事务提交者；命令不单独 `commit`；M08 拥有提交身份 |
| TX-03 | 判分完成/终态落库 | M09 | M12 NodeFence 锁与 generation 读取；M09 `GradeRun/TestResult/GradeEvent`；M08 `Submission.current_grade_run_id` 授权更新 | 单事务 + 固定 NodeFence→GradeRun 锁序；旧版本/旧 generation 不得写当前指针 |
| TX-04 | 节点 fence/unfence | M12 | M12 `NodeFence` 加锁/generation/审计并提交；M06 `terminate_sessions_for_node_fence` 终止会话/实例并清 ticket；M09 `cancel_unfinished_runs_for_node_fence` 取消 queued/preparing/running run | 一个数据库事务；M06/M09 命令不 commit、不修改 NodeFence；M12 只协调/提交，不再直接写 M06/M09 状态字段；外部 stop 是尽力而为且不能回滚已提交 fence |
| TX-05 | 题目发布应用到已发布作业 | M04 发起并提交事务；M05 命令写 AQV | M04 QuestionVersion 发布状态/审计；M05 `assignments/service.py::apply_question_version_to_published_assignments` 调用 `create_assignment_question_version` 并新建 AQV/切换 current；M05 命令内部调用 M06 `invalidate_question_sessions` 失效旧会话、M09 `enqueue_auto_regrade` 入队自动重判批次 | R-04 后唯一实现在 M05 `assignments/service.py`；M04 只调用该命令；必须同事务，不能部分应用 |
| TX-06 | 修改已发布作业题/分值 | M05 | published 分支：M05 `create_assignment_question_version` 新建 AQV/current、调用 M06 失效会话、调用 M09 入队重判；draft 分支：原位更新 AQV，不创建 AQV/RegradeBatch/auto_regrade GradeRun，不调用 M06 invalidate | M05 是事务协调者；普通 schedule 变更不触发重判；draft 编辑的 `invalidatedSessions=0`、session/ticket 不变（R-04 P1-01 修复后冻结） |
| TX-07 | 申诉处理并重判 | M10 | M10 `Appeal` 状态/解决信息；M09 创建 manual regrade；M00 审计 | 同事务写入；重判失败不能伪装成申诉已成功（由事务/错误边界保证） |
| TX-08 | 自动/人工重判批次入队、重试 | M09 | M09 `RegradeBatch/GradeRun/GradeEvent`；只读 M04/M05/M08 | M05/M10 只能通过 M09 命令触发，不直接写批次/run |
| TX-09 | 登出/全设备登出/改密/重置账号 | M01 | M01 账号/refresh/AuthSession/session_epoch；M06 会话终止/断开（外部 stop best effort） | M01 是安全事务协调者；资格授权归 M01，容器终止归 M06 |
| TX-10 | 会话创建/恢复/结束 | M06 | M06 Workspace/LabSession/SandboxInstance；M12 容量预约/节点选择；M07 工作区准备（Agent 外部）；M04/M05 版本/作业规则只读 | 预约在 finally 释放；agent 操作失败要标记会话失败；不能把外部容器状态当作数据库事务 |
| TX-11 | 部署引导 | M00 `bootstrap` | M00 流程；M01 写角色/用户/UserRole；M02 写 Enrollment/Course | 仅部署一次性引导；角色/课程规则仍归 M01/M02，不应在 M00 复制业务判断 |
| TX-12 | 导出与快照 GC | M11（导出）；O01（GC） | M11 只读源表并写 ExportJob；O01 GC 直接删过期孤儿 SnapshotBlob/WorkspaceSnapshot/IdempotencyRecord | 导出不写源业务；GC 属运维工具，必须按 M00/M07/M08 的引用/保留规则执行，不能扩大为业务删除入口 |
| TX-13 | 名册导入与账号供应 | M02 | M01 `provision_roster_student_account`/`update_account_display_name` 写 User/UserRole/display_name；M02 写 Enrollment、执行 CSV 校验/冲突分类/审计并提交 | 单一批量事务；M01 命令只 add/flush 或内存赋值，不 commit/rollback/audit；M02 保留名册/Enrollment 业务和事务协调，M01 拥有账号/密码/系统角色规则 |

### 4.1 共享状态机与唯一写入权

| 状态对象 | 主状态机 Owner | 允许的特殊写入/协调 | 不允许 |
|---|---|---|---|
| 账号/refresh/AuthSession | M01 | M01 在登出/重置时协调 M06 终止会话；M02 名册导入在自身批量事务内调用 M01 账号供应/显示名更新命令，命令不提交 | 其他模块直接改密码/refresh/认证状态；M02 不得直接构造 User/UserRole 或改 display_name |
| Course/Enrollment | M02 | M01 的教师重置流程只读 Enrollment 做范围检查 | M01 直接改课程/选课 |
| QuestionVersion | M04 | M05/M08/M09 只读/复制快照 | 已发布版本被 M05 或 M09 原地改写 |
| Assignment/AQV | M05 | M04 发布事务调用 M05 `assignments/service.py` 统一命令创建/切换 AQV；M05 published 分支调用同一命令；draft 分支原位更新且不触发失效/重判 | M04/M09/M12 直接改 AQV 字段；M04 或 M05 router 复制级联实现 |
| Workspace/LabSession/SandboxInstance | M06 | M12 fence 事务调用 M06 `terminate_sessions_for_node_fence`（同一事务、不提交）；M07 通过 M06 的访问/活动接口；M08 只读会话上下文并通过 `record_workspace_snapshot_usage` 维护用量 | M07/M08/M12 直接改变会话正常状态机或 Workspace 用量字段 |
| SnapshotBlob / WorkspaceSnapshot | 分别为 M07 / M08 | M08 受理事务调用 M07 `store_snapshot_blob` 并创建自己的 `WorkspaceSnapshot` 引用行 | M08 生成/修改 SnapshotBlob 字节；M07 创建/修改 WorkspaceSnapshot；复用旧 Submission 身份 |
| Submission/current pointer | M08 | M09 只可按终态规则替换 `current_grade_run_id` | M09 改 attempt/幂等键/截止字段；M08 直接跑判题 |
| GradeRun/TestResult/GradeEvent | M09 | M12 fence 事务调用 M09 `cancel_unfinished_runs_for_node_fence` 取消非终态 run（不提交/不改 NodeFence）；M08 调用 M09 创建初始 run | M12 或其他模块直接写 GradeRun/TestResult/GradeEvent；旧 generation 写当前指针 |
| RegradeBatch | M09 | M05/M10 通过 M09 命令发起 | M05/M10 直接改批次状态 |
| GradeAdjustment/Appeal | M10 | 重判动作由 M09 执行，M10 维护申诉结果 | M09 直接改申诉/调分 |
| ExportJob | M11 | M11 Worker/API | 其他模块改导出任务状态 |
| NodeFence/generation | M12 | M09 只通过 M12 锁/读取参与判分事务 | M06/M07/M09 自行递增或回退 generation |

## 5. 现行重叠与边界风险（只记录结构，不评价缺陷严重性）

| 编号 | 混合位置 | 涉及模块 | 当前结构事实 | 目标边界/避免冲突办法（本轮不实施） |
|---|---|---|---|---|
| B-01 | `modules/administration/{router,service,schemas}.py` | M01、M03、M12 | 同一文件包含账号/角色、环境档案/设置/概览、节点/fence | 按函数表归属；未来如拆分，账号→M01、配置/概览→M03、节点→M12；修改共享文件必须三方协调 |
| B-02 | `modules/grading/{router,service,schemas}.py` | M08、M09、M10 | 同一文件包含 run/SSE/regrade、成绩单/调分/申诉(`appeals`另包)、`submission_view` | 依函数表归属；R-03 后成绩规则唯一由 M10 提供（含 `build_submission_grade_stats`），M11 只消费 M10 读模型；M09 不修改申诉/调分 |
| B-03 | `modules/sessions/router.py`/`schemas.py` | M06、M07 | 同一 Router 既注册会话又注册文件/编译/预览接口 | 会话函数→M06，工作区函数→M07；共用 `_workbench_session` 作为 M06 授权契约 |
| B-04 | `modules/assignments/router.py` | M05、M09 | `regrade_assignment_question` 是 M09-owned 重判触发，其余主要是 M05；R-04 后 `update_assignment_question` 的 published 分支调用 M05 `assignments/service.py`，draft 分支原位更新且不触发失效/重判；`assignment_progress` 直接读 M08/M09 | 重判入口由 M09 处理批次/入队，M05 仅提供作业题定位/授权上下文；AQV helper 归 M05；进度读模型只读 |
| B-05（已关闭，R-04） | `modules/questions/service.py`、`modules/assignments/service.py` | M04、M05、M06、M09 | R-04 后 `questions/service.py` 仅保留 M04 的 `refresh_question_status`、`_require_question_version`、`_remove_temp_file`；M05 `apply_question_version_to_published_assignments`/`create_assignment_question_version` 统一位于 `assignments/service.py`，由 M04 发布路由和 M05 published 分支调用 | 已收口，不再作为混合文件；后续只能在 M05 文件维护 AQV 级联，M04 只调用命令 |
| B-06 | `models.py` | 全部持久化模块 | 所有 ORM 类和关系集中在一个文件，跨模块修改同一文件 | M00 文件保管，类/字段 Owner 按数据表；改动必须由数据 Owner 批准并伴随迁移协调 |
| B-07 | `worker.py` | M00、M06、M09、M11、M12 | 运行循环、会话回收、判分队列、导出任务、fence 锁共用 | 按函数归属表；M09 是运行逻辑主责，M00 只编排循环，M06/M11 只暴露各自作业函数；M12 锁/校验契约 |
| B-08 | `services/agent/app.py` | M06、M07、M09、M12 | FastAPI 进程同时托管交互容器、文件/快照、判题容器、节点认证/容量 | 按函数表；M06 文件保管/应用装配，M07/M09/M12 共维护其领域范围；共享 helper 改动需涉及的模块共同确认 |
| B-09 | `state_rules.py` | M06、M09 | `effective_gdb_requested` 与判分规则/`run_belongs_to_current_version`/`is_build_case` 同文件 | M06 只拥有 `effective_gdb_requested`，M09 拥有判分规则；任何修改按函数协调 |
| B-10 | `deploy_rules.py` | M00、M04 | bootstrap/demo/seed 规则与题目发布 gate 同文件 | `publish_gate_satisfied/golden_matches_content` 归 M04；其余引导规则归 M00 |
| B-11 | `bootstrap.py` | M00、M01、M02 | 引导流程直接创建 identity/course/enrollment 行 | M00 只做一次性部署编排；身份/课程实体 Owner 分别为 M01/M02；后续如需改变规则由 Owner 提供函数 |
| B-12 | `App.tsx` | F01、F02 | 同一文件含登录/改密/壳与旧学生列表/SSE | 认证/壳归 F01，学生展示归 F02；后续前端拆分由 F01/F02 联合验收 |
| B-13 | `ExperimentWorkspace.tsx` | F02、M13 | 工作台主体与 AI 演示聊天/消息逻辑共存 | F02 文件主责；M13 只改 `assistantReply`/消息/聊天区域；接入真实 AI 前不得把演示函数后端化 |
| B-14 | `ConsolePages.tsx`/`TeacherWorkspace.tsx`/`TeacherGovernance.tsx` | F03 与后端业务模块 | 单个 UI 文件对应多个后端领域；`TeacherWorkspace` 默认入口和 `AdminWorkspace` 未被入口引用 | F03 是前端 Owner；后端仅通过 API 契约影响页面；遗留入口按 Frozen/待确认治理，不与现行页面混改 |
| B-15（已关闭，R-03） | `exports.py::_build_gradebook` 与 M10 成绩单 | M10、M11 | R-03 后导出调用 M10 `build_course_gradebook`/`course_grade_questions` 并复用 M10 `build_submission_grade_stats` 的统计结果；旧的 `_active_questions`/`_submission_stats`/`_clamp` 已删除 | 成绩规则 Owner M10；M11 只负责导出范围、列布局与文件格式；改变 best/调分/满分规则只改 M10 并回归 M11，不能在导出中重算 |
| B-16 | `ops/nginx/conf.d/default.conf`、`ops/backup/gc_snapshots.sh`、`ops/b-node/worker-b-grants.sql`、工具链镜像 | O01、M00、M06、M07、M08、M09、M12 | 运维文件直接编码 API/终端路由、数据删除、数据库授权和判分运行环境 | O01 文件 Owner；涉及 M00/M06/M07/M08/M09/M12 的契约部分为 Shared；修改前必须按文件列出的 Owner 清单协调，默认不得扩大权限/删除范围 |
| B-17 | 直接 `AuditLog(...)` 写入 | M00、M04、M06、M11 | 多数模块走 `audit()`，`question_import.py`、`exports.py`、`worker.py` 有直接 ORM 插入 | 审计表 Owner M00；直接写入仅保留为现状例外，后续统一走 M00 审计契约需变更申请，不能任意增加第二套审计语义 |

## 6. 禁止跨越的边界清单

后续任意模块审计/修复均必须遵守：

1. **禁止**未经数据 Owner 同意修改他模块实体的字段/状态机；特别是 `Role/User/UserRole/RefreshToken/AuthSession`、`GradeRun/TestResult/GradeEvent`、`QuestionVersion`、`AssignmentQuestionVersion`、`LabSession`、`NodeFence`。
2. **禁止**绕过公开命令直接写事务：M08 不直接写 GradeRun；M04/M05 不直接写 GradeRun；M10 不直接改 TestResult；M06/M07 不自行创建/删除 Submission；M12 不直接写 LabSession/SandboxInstance/GradeRun。
3. **禁止**在 `shared/*`、`api.ts` 或 `config.py` 中添加未经模块 Owner 同意的业务规则；公共工具不得成为新业务落点。
4. **禁止**通过前端隐藏/模拟数据替代后端授权、状态和事实；学生端不得接收 validation 明细；AI 不得读取 private/参考解。
5. **禁止**修改已发布版本/历史判分证据；如确需变化必须由对应 Owner 批准新的版本/run/迁移，而不是覆盖旧行。
6. **禁止**绕过 O01 的部署/运行规范或 M12 的 Agent token/资源 ID 边界直接暴露 Docker、Agent 端口、宿主路径或任意命令。
7. **禁止**Ops 脚本扩大数据库权限、GC 删除范围或备份保留策略而不经数据 Owner 同意。
8. **禁止**在未获人工批准时把 M13 预留协议变成真实模型调用；AI 上线需要单独决策、威胁评估与验收。
9. **禁止**未经独立变更审批重新打开 R-01～R-05 冻结实现：账号供应必须走 M01 命令，Workspace 用量必须走 M06 命令，成绩规则只能由 M10 提供，Published AQV 级联只能由 M05 `assignments/service.py` 提供，fence 状态必须由 M06/M09 命令执行；不得恢复旧的直接写入或第二套规则。

## 7. 边界结论

- R-01～R-05 五项 P1 已全部完成、独立验收通过并冻结：M01 账号命令、M06 Workspace 用量命令与 fence 命令、M09 fence 取消命令、M08 `WorkspaceSnapshot` 归属、M10 唯一成绩规则、M05 唯一 AQV 级联均已落位。当前没有剩余待实施 P1。
- 业务实体、状态机和事务协调均已有明确归属；P1 直接跨域写入已消除，当前仍存在的跨域读写例外（如 M09 Worker 写 `Submission.current_grade_run_id`、bootstrap、O01 运维数据处置、`AuditLog` 直接写入）属于 P2/P3，已在上表和 [MODULE_WORK_PLAN.md](MODULE_WORK_PLAN.md) 登记，不能扩散为新的默认做法。
- 模块重叠仍主要集中在少数共享文件与跨域读模型上，已能用函数级 Owner 和变更协调规则隔离；本轮只同步文档，不移动文件或制造新抽象层。
- 后续主要协调风险是 M04/M05 发布与 AQV 变更、M06/M07 会话/文件边界、M08/M09 提交/判分边界、M06/M09/M12 fence 命令链、M10/M11 成绩读模型/导出，以及 O01 直接触及数据的运维脚本。这些风险按 P2/P3 和后续 18 模块审计处理，不影响 P1 已冻结的事实。
- 不能明确归属真实 AI 后端：当前没有实现；M13 仅保留未来职责与前端演示区域。
