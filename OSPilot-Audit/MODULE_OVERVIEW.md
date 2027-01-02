# OSPilot 模块总览

> 文档类型：全局架构模块划分（只描述当前代码与目标边界，不包含代码审计、修复或重构）
>
> 原划分基线：分支 `M2`，HEAD `9a735f535daa0129a98bc11bfda146acf83940844`（2026-12-28）。
>
> 本次同步基线：分支 `M2`，HEAD `0618e0902fc42c46ef17ed381b2244613e9141b3`（`docs(assignments): record R-04 formal freeze`）；同步日期：2027-01-02。
>
> 本次同步范围：将 R-01～R-05 的最终代码归属、验收结论和冻结状态写回六份模块文档。R-01～R-05 均已独立验收通过并冻结；R-04、R-05 分别有正式冻结记录 [R04_FREEZE_RECORD.md](R04_FREEZE_RECORD.md)、[R05_FREEZE_RECORD.md](R05_FREEZE_RECORD.md)。本次同步不代表 18 模块独立审计已开始或 P2/P3 已全部关闭。
>
> 配套文档：[模块边界](MODULE_BOUNDARIES.md) ｜ [文件所有权](MODULE_FILE_OWNERSHIP.md) ｜ [模块依赖](MODULE_DEPENDENCIES.md) ｜ [实施计划](MODULE_WORK_PLAN.md) ｜ [变更协议](CHANGE_COORDINATION.md)

## 1. 划分结论

项目划分为 **18 个模块**：

- **M00–M12：13 个已实现的后端/平台业务模块**，覆盖基础设施、认证、课程、题目、作业、实验运行时、文件快照、提交、判分、教学治理、导出和节点执行面管理。
- **M13：1 个预留的 AI 助教模块**。当前只有前端规则模拟区域，没有后端实现。
- **F01–F03：3 个前端模块**，分别是 Web 基础设施/认证壳、学生学习工作台、教师与管理员后台。
- **O01：1 个交付与运行运维模块**，负责镜像、Compose、Nginx、备份、监控、部署脚本和 CI。

模块不是目录的同义词，也不是部署进程的同义词。例如 `services/agent/app.py` 同时承载 M06、M07、M09、M12 的代码；`services/api/app/worker.py` 同时承载 M00、M06、M09、M11 的代码。它们按函数和职责归属，不能把整个文件简单划给 Agent 或 Worker 部署单元。

### 1.1 模块目录

| 编号 | 模块名称 | 类型 | 核心职责 |
|---|---|---|---|
| M00 | 平台基础设施与应用装配 | 后端/平台 | 配置、DB 会话、通用响应、时间、审计、通用写幂等、应用和 Worker 装配、数据库基线 |
| M01 | 身份认证与账号安全 | 后端/平台 | 用户、角色、登录/刷新/登出、密码、AuthSession、access/terminal 凭证、账号管理 |
| M02 | 课程、选课与教学管理 | 后端/平台 | 课程生命周期、选课/名册、课程教师、课程内权限判定、课程可见性 |
| M03 | 平台配置、环境档案与管理读模型 | 后端/平台 | 环境档案版本、平台设置、管理后台概览与系统配置读模型 |
| M04 | 题库与题目版本 | 后端/平台 | 分类/标签、Question/QuestionVersion/Case、题目包导入导出、校验、golden-run 门槛、发布 |
| M05 | 作业与发布 | 后端/平台 | Assignment、AssignmentQuestion、AssignmentQuestionVersion、选题、日程、发布、将题目版本应用到作业 |
| M06 | 实验会话与交互运行时 | 后端/平台 | Workspace 身份与配额、LabSession、SandboxInstance、会话创建/复用/终止、ticket、终端/IDE 入口与代理 |
| M07 | 工作区文件、过程数据与快照 | 后端/平台 | 文件树/读写/重置、编译与公开预览、过程数据、一致快照、SnapshotBlob |
| M08 | 提交与幂等受理 | 后端/平台 | Submission、提交请求指纹、受理幂等、截止快照、快照与初始判分任务的登记、提交查询 |
| M09 | 判分执行、队列与重判 | 后端/平台 | GradeRun 队列/租约、判分 Worker 编排、Grader 执行、TestResult/GradeEvent、SSE、重判批次 |
| M10 | 成绩、申诉与教学治理 | 后端/平台 | best/课程成绩单投影、人工调分、学生申诉、教师处理、重判发起 |
| M11 | 异步导出 | 后端/平台 | ExportJob、四类导出的读取投影、XLSX/CSV/ZIP 生成、导出 Worker |
| M12 | 节点调度与执行面管理 | 后端/平台 | A/B 节点选择与容量预留、NodeFence、fence generation、agent HTTP/令牌/容量契约、节点管理 |
| M13 | AI 助教（预留） | 后端/平台（待实现） | 教学助教边界：未来受控上下文、提示分级、模型适配与审查；当前仅有前端规则模拟 |
| F01 | Web 基础设施、认证与应用壳 | 前端 | 入口渲染、API 客户端、token 刷新、幂等键、登录/改密、角色分流、全局与登录样式 |
| F02 | 学生实验工作台 | 前端 | 学生实验主页、工作台编辑/终端/运行/提交/成绩/申诉/导出、SSE 消费 |
| F03 | 教师与管理员后台 | 前端 | `/admin/*` 路由、仪表盘、用户/课程/配置/节点、题库、实验、提交、申诉、成绩、导出页面 |
| O01 | 交付、镜像与运行运维 | 运维/交付 | Docker 镜像、Compose、Nginx、部署/防火墙、备份/PITR、监控、导出配额、CI 与验证脚本 |

### 1.2 P1 边界问题最终归属与冻结状态

| 问题 | 最终代码归属 | 状态与证据 |
|---|---|---|
| R-01 M02 名册导入直接写 M01 账号 | M01 `modules/auth/service.py` 提供 `provision_roster_student_account`、`update_account_display_name`；M02 `courses/router.py::import_roster` 调用命令，保留 CSV 校验、冲突分类、Enrollment、审计和 M02 提交 | 已完成、独立验收通过、已冻结（项目负责人确认；见 [R01_ACCEPTANCE_REPORT.md](R01_ACCEPTANCE_REPORT.md)） |
| R-02 M08 直接写 M06/M07 数据 | M06 `modules/sessions/service.py::record_workspace_snapshot_usage` 维护 `Workspace.used_bytes`；M07 仍负责 `SnapshotBlob` 和快照捕获；`WorkspaceSnapshot` 业务 Owner 归 M08，由 M08 提交事务创建 | 已完成、独立验收通过、已冻结（项目负责人确认；见 [R02_ACCEPTANCE_REPORT.md](R02_ACCEPTANCE_REPORT.md)） |
| R-03 M11 重复实现 M10 成绩规则 | M10 `modules/grading/service.py` 是唯一成绩规则实现，提供 `course_grade_questions`、`build_submission_grade_stats`、`build_course_gradebook`、`clamp_final_total`；M11 `exports.py` 只消费 M10 读模型并负责导出过滤、列组织和文件生成 | 已完成、独立验收通过、已冻结（项目负责人确认；见 [R03_ACCEPTANCE_REPORT.md](R03_ACCEPTANCE_REPORT.md)） |
| R-04 M04/M05 AQV 级联重复实现 | 新文件 `modules/assignments/service.py`（M05）是唯一 Published AQV 级联实现；M04 `questions/router.py::publish_question_version` 调用该命令；M05 `assignments/router.py::update_assignment_question` 的 published 分支调用同一 helper，draft 分支原位更新且不触发会话失效/重判，响应/审计 `invalidatedSessions=0` | 已完成、第二次独立验收 PASS、正式冻结（冻结提交 `0618e0902fc42c46ef17ed381b2244613e9141b3`；见 [R04_SECOND_ACCEPTANCE_REPORT.md](R04_SECOND_ACCEPTANCE_REPORT.md)、[R04_FREEZE_RECORD.md](R04_FREEZE_RECORD.md)） |
| R-05 M12 Fence 直接写 M06/M09 状态机 | M06 `modules/sessions/fence_service.py::terminate_sessions_for_node_fence` 负责会话/实例终止；M09 `services/regrade_service.py::cancel_unfinished_runs_for_node_fence` 负责取消非终态 run；M12 `services/node_scheduler.py::set_node_fence` 只加锁、协调、审计并提交 | 已完成、独立验收通过、正式冻结（冻结提交 `153962af5171c1a84b1582d3863eade97b52361d`；见 [R05_ACCEPTANCE_REPORT.md](R05_ACCEPTANCE_REPORT.md)、[R05_FREEZE_RECORD.md](R05_FREEZE_RECORD.md)） |

> 截至本次同步，没有剩余待实施 P1；P2/P3 仍按 [MODULE_WORK_PLAN.md](MODULE_WORK_PLAN.md) 后续处理。18 模块独立审计尚未开始。

## 2. 模块职责边界速览

以下列出每个模块“负责什么、明确不负责什么、主要代码、上下游”。更详细的数据和事务边界见 [MODULE_BOUNDARIES.md](MODULE_BOUNDARIES.md)。

### 2.1 后端/平台模块

#### M00 平台基础设施与应用装配

- **负责**：`config.py`、`db.py`、`shared/*`、`http_idempotency.py`、`main.py` 的 FastAPI 装配、统一 `problem+json` 异常、健康检查、`bootstrap.py` 的部署引导编排、`worker.main` 的运行循环、Alembic 工具链和初始 schema 基线。
- **不负责**：认证业务规则、题目/作业/判分状态机、任何具体 API 资源授权。`shared.*` 不接收业务代码；`models.py` 只是所有模块共享的 ORM 注册表，不能把其全部业务字段归给 M00。
- **主要代码**：[main.py](../services/api/app/main.py)、[config.py](../services/api/app/config.py)、[db.py](../services/api/app/db.py)、[shared/](../services/api/app/shared/)、[http_idempotency.py](../services/api/app/http_idempotency.py)、[bootstrap.py](../services/api/app/bootstrap.py)、[worker.py 的 main/工具函数](../services/api/app/worker.py)、[alembic](../services/api/alembic/)、[shared/audit.py](../services/api/app/shared/audit.py)。
- **上游**：Python/FastAPI/SQLAlchemy/PostgreSQL 等外部依赖；不依赖业务模块的共享 primitives。
- **下游**：所有后端模块都依赖 M00 的配置、DB Session、审计、时间、错误格式和装配入口。`main.py` 作为组合根反向引用所有 API Router，这是装配依赖，不是共享内核反向调用业务。

#### M01 身份认证与账号安全

- **负责**：`User/Role/UserRole/RefreshToken/AuthSession`；Argon2 密码、JWT access token、refresh token 轮换/宽限、登出/全设备登出、强制改密、管理员创建/更新用户和角色、用户列表与重置密码；系统角色判定和 `current_role_set`。负责终端 Cookie 的签发/校验凭证语义。R-01 后还负责名册学生账号供应（`provision_roster_student_account`）和账号显示名更新（`update_account_display_name`）命令；命令只 add/flush 或内存赋值，不提交/回滚。
- **不负责**：课程成员资格和课程内角色（属于 M02）；会话容器生命周期（属于 M06）；岗位资源授权规则。账号停用/重置时对会话的终止动作由 M01 发起，但实际会话终止由 M06 提供；角色对课程权限的组合规则由 M02 判断。
- **主要代码**：[modules/auth](../services/api/app/modules/auth/)（含 `service.py` 的 R-01 账号命令）、[security.py](../services/api/app/security.py)（除 `get_db`）、[administration/{router,service,schemas} 中的用户/角色区域](../services/api/app/modules/administration/)、[auth 相关测试](../tests/)。
- **上游**：M00；M02（`/me` 课程列表、教师重置学生密码时判断共享课程）；M06（撤销登录态时终止/断开容器）。
- **下游**：M02、M03、M04、M05、M06、M07、M08、M09、M10、M11、M12 的 HTTP/API 鉴权；F01 通过 API 使用。

#### M02 课程、选课与教学管理

- **负责**：`Course/Enrollment`；课程创建/启用/归档；教师分配/移除与最后一名教师保护；名册查询/导入；学生可见课程；课程内 `student/teacher/admin` 的访问、内容编辑、提交、发布活动边界判定；课程视图。R-01 后名册导入仍由 M02 负责 CSV 校验、冲突分类、Enrollment、审计和事务提交，但账号供应/显示名更新只调用 M01 命令，不再直接写 `User/UserRole`。
- **不负责**：系统级用户的创建/角色维护（M01）；作业/题目内容（M04/M05）；班级规模或课程资源编排。课程状态约束会阻断 M05/M06/M08 等作业活动，但这些模块不拥有课程状态。
- **主要代码**：[modules/courses](../services/api/app/modules/courses/)；[bootstrap.py 的 `ensure_enrollment`](../services/api/app/bootstrap.py) 的业务所有者是 M02；前端页面 `CoursesPage` 属于 F03。
- **上游**：M00；M01（系统角色、当前用户身份）。
- **下游**：M03 概览、M04 作业题操作、M05 作业/发布、M06 会话、M08 提交、M09/M10 成绩与治理、M11 导出、F03 课程管理。

#### M03 平台配置、环境档案与管理读模型

- **负责**：`EnvironmentProfile/PlatformSetting`；环境档案版本创建/归档/解析和镜像选择；平台设置读写；管理后台 `/admin/overview` 只读统计；概览中的节点展示调用 M12；系统配置相关管理 API。
- **不负责**：节点健康、fence 和节点容量计算（M12 的底层事实）；题目版本、实验、判分或成绩的业务写入；课程/用户/题库管理本身。管理读模型只读聚合，不成为其他模块的业务服务。
- **主要代码**：[env_profiles.py](../services/api/app/env_profiles.py)、[modules/administration 的环境档案/平台设置/概览区域](../services/api/app/modules/administration/)、[models.py 的 EnvironmentProfile/PlatformSetting](../services/api/app/models.py)。
- **上游**：M00；M01（管理员鉴权）；M12（节点状态查询）；只读 M02/M04/M05/M06/M07/M08/M09。
- **下游**：M04（环境档案快照）、M06（会话镜像选择）、M09（判分工具链镜像）、F03 的 `ConfigPage`/`ProfilesPage`/`DashboardPage`。

#### M04 题库与题目版本

- **负责**：`QuestionCategory/QuestionTag/QuestionTagLink/Question/QuestionVersion/QuestionCase`；题目元数据、版本创建/更新/归档/删除、样例与 validation 用例、rubric、环境档案快照、题目包导入/导出、schema/路径/资产校验、golden-run 发布门槛、题目版本发布。发布结果触发作业应用时，M04 负责发起和记录发布动作；R-04 后只调用 M05 的统一 AQV 级联命令，不在 M04 包内维护级联实现。
- **不负责**：作业题目的稳定身份和 `max_score` 覆盖（M05）；实际判题容器和 Grader 计算（M09）；会话/快照（M06/M07）；重判队列状态（M09）；题目包参考解的实际执行结果由执行面返回，M04 只保存和判定发布门槛。
- **主要代码**：[modules/questions](../services/api/app/modules/questions/)（`service.py` 在 R-04 后仅保留题目状态/版本定位/临时文件 helper）、[question_import.py](../services/api/app/question_import.py)、[question_versions.py](../services/api/app/question_versions.py)、[deploy_rules.py 的 publish gate 函数](../services/api/app/deploy_rules.py)、前端 `QuestionListPage`/`QuestionEditPage`/`QuestionNewPage`/`QuestionBatchPage`/`TaxonomyManager`/`QuestionBankPanel` 属于 F03。
- **上游**：M00、M01、M03（环境档案）；M12（节点健康与 golden-run 的 agent 调用）；M05/M06/M09（发布应用到作业时的跨域命令）；M00 的审计/问题响应。
- **下游**：M05 选题和作业题版本、M06 题目包/会话上下文、M08 当前题目版本、M09 判分输入、M11 导出读模型、F02/F03 展示。

#### M05 作业与发布

- **负责**：`Assignment/AssignmentQuestion/AssignmentQuestionVersion`；作业草稿/发布、序号/稳定身份、加入/移除题目、题目版本选择和 `max_score` 覆盖、schedule/due、当前有效作业题版本、作业可见性和发布门槛、将已发布题目版本应用为已发布作业的新 AQV。R-04 后唯一级联实现位于 M05 `modules/assignments/service.py`：`create_assignment_question_version` 和 `apply_question_version_to_published_assignments`；后者供 M04 发布流程调用，前者也供 M05 `update_assignment_question` 的 published 分支调用。`build_rubric_snapshot`、`current_aqv`、`check_assignment_open` 是 M05 对外规则。
- **不负责**：QuestionVersion 内容本身（M04）；重判批次/判分任务和结果（M09）；会话具体容器（M06）；成绩单/调分（M10）；仅修改日程不重判，不能把重判逻辑归给 M05 的普通日程接口。
- **主要代码**：[modules/assignments](../services/api/app/modules/assignments/)，其中 [assignments/service.py](../services/api/app/modules/assignments/service.py) 为 R-04 新增的唯一 AQV 级联实现；[assignments/router.py](../services/api/app/modules/assignments/router.py) 的 published 分支调用同一 helper，draft 分支原位更新且不调用会话失效或重判。M04 [questions/router.py](../services/api/app/modules/questions/router.py) 只调用 M05 的 `apply_question_version_to_published_assignments`。
- **上游**：M00、M01、M02、M04（题目版本/用例数据）、M06（会话失效）、M09（重判编排和最新 run 查询）、M08（进度读模型读取 Submission）、M03（环境档案经 M04）。
- **下游**：M04 发布副作用、M06 会话校验、M08 提交校验、M09 重判调度、M10/M11 成绩与导出读模型、F02 实验列表/F03 实验页面。

#### M06 实验会话与交互运行时

- **负责**：`Workspace`（运行期工作区身份/节点/配额）、`LabSession`、`SandboxInstance`；会话状态机、每用户+作业题活动会话唯一性、创建/复用/恢复/结束、`generation`、`mode/gdb`、节点选择调用、终端一次性 ticket、终端 Cookie 入口和 WebSocket 代理、Agent 交互容器 create/resume/stop/delete/health/disconnect、交互镜像与 IDE 配额、会话空闲回收（Worker 中的 M06 函数）。R-02 后 `Workspace.used_bytes` 由 M06 命令 `record_workspace_snapshot_usage` 在调用方事务内维护；R-05 后 M06 `fence_service.py` 提供节点终止命令 `terminate_sessions_for_node_fence`。
- **不负责**：Workspace 文件内容与快照数据（`SnapshotBlob` 等归 M07）；`WorkspaceSnapshot` 归 M08；题目/作业规则（M04/M05）；NodeFence/节点容量底层事实（M12）；判题容器和判分（M09）。`Workspace` 行属于 M06，文件树与 `SnapshotBlob` 属于 M07，提交快照引用行 `WorkspaceSnapshot` 属于 M08，三者不是同一所有权。
- **主要代码**：[modules/sessions/service.py](../services/api/app/modules/sessions/service.py)（含 `record_workspace_snapshot_usage`）、[modules/sessions/fence_service.py](../services/api/app/modules/sessions/fence_service.py)（R-05 新增 `terminate_sessions_for_node_fence`）、[modules/sessions/router.py 的会话生命周期/终端区域](../services/api/app/modules/sessions/router.py)、[modules/sessions/{constants,rules,schemas}.py](../services/api/app/modules/sessions/)、[services/agent/app.py 的交互容器/终端/IDE 区域](../services/agent/app.py)、[services/agent/ws_registry.py](../services/agent/ws_registry.py)、[worker.py 的会话回收函数](../services/api/app/worker.py)。
- **上游**：M00、M01、M02、M03、M04（题目版本/包存在性）、M05（作业规则）、M07（准备/重置工作区的执行函数）、M12（节点选择、agent client、fence）。
- **下游**：M08（会话→快照→提交）、M03 管理计数、M07（会话访问控制）、M12（容量和 fence 读取/改动）、M09（Submission 节点的来源）、F02 工作台、F03 节点/课程页面。

#### M07 工作区文件、过程数据与快照

- **负责**：`SessionProcess/SnapshotBlob`；Agent 侧文件树、读写、重置、编译命令执行、公开 sample 预览、工作区准备函数、活动时间记录、暂停/同步/规范化/文件清单 tar.zst 快照、fsync+可靠副本、`capture_snapshot_window`、API 侧 `capture_snapshot`/`store_snapshot_blob`、文件与快照读接口、过程数据视图。R-02 后 M07 不再拥有 `WorkspaceSnapshot`。
- **不负责**：会话生命周期和容器创建/销毁（M06）；`WorkspaceSnapshot` 业务归属与提交受理/幂等（M08）；判题结果/validation（M09）；NodeFence（M12）。文件内容和 `SnapshotBlob` 内容由 M07 维护；M08 在提交事务中调用 M07 `store_snapshot_blob` 并创建自己的 `WorkspaceSnapshot` 引用行，不能绕过 M07 写文件或 blob。
- **主要代码**：[modules/sessions/router.py 的 compile/workspace/run/processes 区域](../services/api/app/modules/sessions/router.py)、[services/snapshot_service.py](../services/api/app/services/snapshot_service.py)、[services/agent/snapshot.py](../services/agent/snapshot.py)、[services/agent/app.py 的工作区/文件/编译/预览/快照区域](../services/agent/app.py)；`SessionProcess/SnapshotBlob` 在 [models.py](../services/api/app/models.py)，`WorkspaceSnapshot` 归 M08。[services/agent/ws_registry.py](../services/agent/ws_registry.py) 归 M06，文件/会话仅在连接活动管理上协作。
- **上游**：M00、M01、M04（题目包 manifest 格式/契约）、M06（会话访问和活动上下文）、M12（agent client）；不拥有也不构造作业规则或环境档案。
- **下游**：M08（提交快照）、M09（判分读取快照/blob）、M11（导出读取快照元数据）、F02（文件、运行、提交前快照）、F03（查看学生源码/过程与节点页面）。

#### M08 提交与幂等受理

- **负责**：`Submission`、`WorkspaceSnapshot`（R-02 业务 Owner 纠正）；`POST /submissions` 的请求指纹/领域幂等、归属/开放/截止校验、前台 final transaction、`attempt_no`、`due_at_snapshot`、`WorkspaceSnapshot` 登记与提交行的原子受理、提交详情/教师源码/提交列表读模型。`idempotency.py` 的三代指纹规则归 M08。M08 在提交事务中调用 M06 `record_workspace_snapshot_usage` 更新 Workspace 用量、调用 M07 `store_snapshot_blob` 存 blob，并创建自己的 `WorkspaceSnapshot` 引用行。
- **不负责**：`GradeRun/TestResult/GradeEvent` 的状态机和判分（M09）；快照的物理生成/文件格式（M07）；提交后的分数展示字段的解释（M09/M10）；通用 HTTP 幂等中间件（M00）。M08 在事务中调用 M09 创建初始 GradeRun，但初始 run 的状态和后续流转仍属于 M09。
- **主要代码**：[modules/submissions](../services/api/app/modules/submissions/)（`WorkspaceSnapshot` 唯一构造入口在 `router.py::submit`）、[idempotency.py](../services/api/app/idempotency.py)、[grading/service.py 的 `submission_view`](../services/api/app/modules/grading/service.py)（**业务归 M08**）、[worker.py 的 Submission current 更新消费关系](../services/api/app/worker.py)。
- **上游**：M00、M01、M02、M05、M06、M07、M09（创建初始 run 和最新 run/view 查询）、M03（通过 M05/M06 间接）。
- **下游**：M09（判分任务来源、当前指针）、M10（成绩/申诉读取 Submission）、M11（提交导出）、M05 进度读模型、F02 提交/成绩入口、F03 提交页面。

#### M09 判分执行、队列与重判

- **负责**：`RegradeBatch/GradeRun/TestResult/GradeEvent`；Worker 领取/租约/重试/终态写入、节点 generation 校验、结果 schema/分数校验、事件序号和 SSE 投影、manual/auto regrade 入队、批次状态和重试、Agent 一次性判题容器、Grader `grade.py` 的执行、验证器、构建/隔离/资源限制、golden-run 执行服务、判分错误分类与工具链 digest 记录。
- **不负责**：Submission 实体/幂等/截止接收（M08）；NodeFence 行和节点状态（M12）；课程成绩单、人工调分、申诉决定（M10）；题目发布门槛决定（M04，M09 只提供执行事实）；导出（M11）；交互会话（M06）和文件管理（M07）。
- **主要代码**：[worker.py 的判分类函数](../services/api/app/worker.py)、[services/regrade_service.py](../services/api/app/services/regrade_service.py)（R-05 新增 `cancel_unfinished_runs_for_node_fence`）、[modules/grading/{router,service,schemas} 的 run/SSE/regrade 区域](../services/api/app/modules/grading/)、[services/agent/app.py 的 grade/golden 区域](../services/agent/app.py)、[services/grader/grade.py](../services/grader/grade.py)、[state_rules.py 的判分规则](../services/api/app/state_rules.py)、[grading 相关测试](../tests/)。
- **上游**：M00、M01（判分 API 鉴权）、M03（环境档案/工具链）、M04（题目版本和包契约）、M05（题目版本/有效版本规则）、M06（初始 Session 上下文）、M07（快照/blob）、M08（Submission 与 current 指针）、M12（节点 fence、agent HTTP 和队列节点）。
- **下游**：M08（current_grade_run_id、受保护指针）、M10（成绩、申诉、重判请求）、M11（导出 run/tests）、M05（重判批次触发后的状态）、F02/F03 展示。

#### M10 成绩、申诉与教学治理

- **负责**：`GradeAdjustment/Appeal`；课程成绩单与 `my-grade` 的只读计算、best 规则、调分 delta 和截断、申诉创建/列表/处理、`uphold/reject/regrade` 动作；教师/学生成绩可见性投影；R-03 后 `modules/grading/service.py` 是成绩规则唯一实现，提供 `course_grade_questions`（支持 `assignment_id`/`assignment_question_id` 可选过滤）、`build_submission_grade_stats`、`build_course_gradebook`、`clamp_final_total`、`appeal_view` 等。
- **不负责**：GradeRun 的领取、执行、结果、SSE（M09）；题目/作业版本（M04/M05）；导出文件生成（M11 只消费 M10 读模型并负责导出格式/范围）；审批流（当前设计为无审批，但仍写审计）；会话/文件（M06/M07）。
- **主要代码**：[modules/appeals](../services/api/app/modules/appeals/)、[modules/grading/router.py 的 gradebook/adjustment/my-grade 区域](../services/api/app/modules/grading/router.py)、[modules/grading/service.py 的成绩区域](../services/api/app/modules/grading/service.py)（唯一规则实现）、[modules/grading/schemas.py 的 GradeAdjustmentCreateRequest](../services/api/app/modules/grading/schemas.py)、F02 `StudentAppealPanel`/学生成绩显示、F03 的申诉/成绩页面。M11 [exports.py](../services/api/app/exports.py) 只是 M10 读模型的 Consumer，不再拥有成绩规则。
- **上游**：M00、M01、M02、M04（题目数据只读）、M05（作业题版本只读）、M08（Submission 只读）、M09（GradeRun/TestResult 读与重判命令）。
- **下游**：M11 导出读模型、F02 学生成绩/申诉/导出、F03 `AppealsPanel`/`GradesPanel`。

#### M11 异步导出

- **负责**：`ExportJob`；导出类型/范围/权限校验、导出任务入队/查询/下载/重试、导出数据 cutoff、成绩单/单题/提交/用例四类读取投影的导出编排、XLSX/CSV/ZIP 文件生成、临时文件原子替换、过期清理、导出 Worker 领取与处理、导出审计。R-03 后 M11 只消费 M10 的统一成绩读模型（`build_course_gradebook`/`build_submission_grade_stats`/`course_grade_questions`），负责导出过滤、列组织、格式化和文件生成，不再自行实现 best/调分/截断规则。
- **不负责**：GradeRun 或调分/申诉的写规则（M09/M10）；成绩口径的原创规则（M10 唯一）；源码/快照泄露（导出不包含）；通用 HTTP 幂等中间件（M00）；文件快照生成（M07）。`exports.py` 不再包含 `_active_questions`、`_submission_stats`、`_clamp` 等第二套成绩实现；如导出需要展示 `bestScore`、`attempts`、`autoTotal`、`adjustmentTotal`、`finalTotal`，必须消费 M10 读模型结果，不能自行重算或改变 best/调分/截断定义。
- **主要代码**：[modules/exports](../services/api/app/modules/exports/)、[exports.py](../services/api/app/exports.py)（消费 M10 读模型，负责导出范围/列/格式/文件生成）、[worker.py 的 export claim 区域](../services/api/app/worker.py)、`exports` 相关测试、F03 `ExportsPanel` 和学生 `StudentExports`（UI 归 F03/F02）。
- **上游**：M00、M01、M02（课程访问）、M04/M05（题目/作业读）、M06（会话无直接写）、M07（快照元数据）、M08（Submission 读）、M09（GradeRun/TestResult 读）、M10（GradeAdjustment/成绩口径）。
- **下游**：F02/F03 导出页面、审计查看；没有其他业务模块写依赖。

#### M12 节点调度与执行面管理

- **负责**：`NodeFence`；A/B 节点健康、容量、IDE 配额、workspace 节点选择与内存预约、NodeFence 锁与单调 generation、fence/unfence 协调；Agent HTTP 网关 `infrastructure/agent_client.py`、Agent capacity、节点管理 API。负责 agent 请求的 token 认证和平台资源 ID 边界。R-05 后 `set_node_fence` 先锁 NodeFence/generation，再调用 M06 `terminate_sessions_for_node_fence` 和 M09 `cancel_unfinished_runs_for_node_fence`，最后审计并提交；unfence 不调用状态命令。
- **不负责**：会话状态机（M06）；GradeRun 状态机（M09）；判题结果业务判定（M09）；题目 golden-run 的门槛（M04）；容器内文件/评分规则（M07/M09）；部署层 Nginx/Compose（O01）。M12 不直接写 `LabSession`/`SandboxInstance`/`GradeRun` 状态字段，只作为 fence 事务协调者调用 M06/M09 的同事务命令；R-05 已关闭旧的直接写入例外。
- **主要代码**：[services/node_scheduler.py](../services/api/app/services/node_scheduler.py)（`set_node_fence` 为协调者/提交者）、[infrastructure/agent_client.py](../services/api/app/infrastructure/agent_client.py)、[services/agent/capacity.py](../services/agent/capacity.py)、[services/agent/app.py 的 `require_token`/`node_capacity` 等节点边界区域](../services/agent/app.py)、[administration 中 nodes/fence 区域](../services/api/app/modules/administration/)、[worker.py 的 `node_is_fenced` 与 fence 消费](../services/api/app/worker.py)、F03 `NodesPage` 是 UI 消费者。M06 [fence_service.py](../services/api/app/modules/sessions/fence_service.py) 与 M09 [regrade_service.py](../services/api/app/services/regrade_service.py) 的 fence 命令归各自模块，不属于 M12 文件。
- **上游**：M00、M01（管理/教师鉴权）、M06（LabSession 常量/状态读取）、M09（GradeRun 状态读写，fence 取消）、M03（节点展示消费）。
- **下游**：M03 节点状态、M04 golden-run、M06 会话节点/交互容器、M07 agent 文件/快照、M08 提交节点来源、M09 判分节点/agent、O01 部署与监控。

#### M13 AI 助教（预留）

- **负责**：当前只有学生工作台中的前端规则模拟区域：`assistantReply`、消息状态、演示聊天 UI、结果完成后的演示消息拼装；产品方向 `ai-ta-direction.txt` 作为未来边界输入。未来真正的模型适配、服务端上下文组装、提示分级/审查、提示引用、配额、AI 状态存储应由本模块持有；未获产品/架构批准前不得在运行时接入模型。
- **不负责**：任何现有判分、文件、终端、提交、沙箱执行、成绩写入；不拥有 `ExperimentWorkspace.tsx` 非聊天区域；现状没有后端 AI API、模型依赖、AI 数据表或 AI SSE 事件。
- **主要代码**：[ExperimentWorkspace.tsx 的 `assistantReply` 与聊天区域](../apps/web/src/ExperimentWorkspace.tsx)（**文件主责 F02，AI 区域消费者/共维护 M13**）、[ai-ta-direction.txt](../ai-ta-direction.txt)（未来方向参考，不是实现）；无后端 AI 代码。
- **上游**：未来依赖 F02 的学生上下文与 UI 容器，后端计划依赖 M01、M04/M05（公开题面/版本）、M07（学生选择文件与运行摘要）、M08（提交聚合结果）、M09（聚合判分结果）、M03（开关/设置）；当前只依赖 F02 的演示上下文。
- **下游**：当前只有 F02 学生工作台展示；未来是学生端助教功能和内部 AI 事件/UI 消费者。

### 2.2 前端模块

#### F01 Web 基础设施、认证与应用壳

- **负责**：`main.tsx` 入口；`api.ts` 的 token 存取/刷新锁/BroadcastChannel/`authFetch`/`apiJson`/通用幂等键；`App.tsx` 的启动、登录、首次改密、全局过期事件、角色分流与顶栏退出；全局/登录样式。它是所有前端模块的 HTTP/会话公共边界。
- **不负责**：实验业务页面、判分/提交交互、教师后台页面；`authFetch` 不决定服务端权限；不负责后端 M00 的幂等实现。
- **主要代码**：[main.tsx](../apps/web/src/main.tsx)、[api.ts](../apps/web/src/api.ts)、[App.tsx 的 auth/App shell 区域](../apps/web/src/App.tsx)、[styles.css 的全局与登录区域](../apps/web/src/styles.css)。
- **上游**：M01/M00 的 HTTP API（通过 `authFetch`）；无其他前端模块反向依赖。
- **下游**：F02、F03、M13 UI 全部消费其 `apiJson/authFetch` 与登录态。

#### F02 学生实验工作台

- **负责**：学生主页/实验列表/成绩概览/最近提交与导出入口；`ExperimentWorkspace` 的非 AI 区域（题目/文件树/编辑器/终端 iframe/编译运行/提交/结果/进度/布局）；`StudentAppealPanel`、`StudentExports`；`submissionEvents.ts` SSE 消费；学生端 `App.tsx` 展示区域与旧版 SSE 副本。
- **不负责**：登录/改密/应用壳（F01）；后台页面（F03）；AI 模型与助教逻辑（M13）；服务端判分、提交、会话和文件规则（M06–M10）。`App.tsx` 中旧版 `streamSubmissionEvents` 与 `submissionEvents.ts` 重复，当前均为学生学习域代码，但不是两套后端协议。
- **主要代码**：[ExperimentWorkspace.tsx（非 AI 区域）](../apps/web/src/ExperimentWorkspace.tsx)、[StudentAppeals.tsx](../apps/web/src/StudentAppeals.tsx)、[StudentExports.tsx](../apps/web/src/StudentExports.tsx)、[submissionEvents.ts](../apps/web/src/submissionEvents.ts)、[App.tsx 的学生展示区域](../apps/web/src/App.tsx)、[workspace.css](../apps/web/src/workspace.css)、[styles.css 的 `.stu-*` 区域](../apps/web/src/styles.css)。
- **上游**：F01；后端 M04/M05（题面/作业）、M06/M07（会话/文件/运行）、M08/M09（提交/判分）、M10/M11（成绩/申诉/导出）；M13 聊天区域的 UI 宿主关系。
- **下游**：无前端反向业务消费；用户直接使用。未来 M13 嵌入。

#### F03 教师与管理员后台

- **负责**：`ConsoleApp` 的 `/admin/*` 路由、菜单、角色可见性；`ConsolePages` 的仪表盘、用户、课程、配置、环境档案、节点、题库、实验、提交、申诉、成绩、导出页面；`TeacherWorkspace` 的题库/作业/提交面板；`TeacherGovernance` 的申诉/成绩/导出面板；`ConsoleUI` 组件库；console CSS。`AdminWorkspace.tsx` 与 `TeacherWorkspace` 默认入口是遗留/未被当前入口引用的 UI 所有权归本模块。
- **不负责**：学生工作台；后端业务规则和权限最终判定；`api.ts` 认证基础（F01）；模型服务（M13）。每个页面的后端业务依据见 3.2 的对应表，F03 只拥有前端展示与调用，不拥有后端实体。
- **主要代码**：[ConsoleApp.tsx](../apps/web/src/ConsoleApp.tsx)、[ConsolePages.tsx](../apps/web/src/ConsolePages.tsx)、[ConsoleUI.tsx](../apps/web/src/ConsoleUI.tsx)、[TeacherWorkspace.tsx](../apps/web/src/TeacherWorkspace.tsx)、[TeacherGovernance.tsx](../apps/web/src/TeacherGovernance.tsx)、[AdminWorkspace.tsx](../apps/web/src/AdminWorkspace.tsx)、[console.css](../apps/web/src/console.css)。
- **上游**：F01；后端 M01–M12 的 HTTP API（具体页面映射见 3.2）。
- **下游**：无前端反向业务消费；用户直接使用。

### 2.3 交付运维模块

#### O01 交付、镜像与运行运维

- **负责**：API/Agent Dockerfile、toolchain/IDE/Nginx 镜像、Compose、B 节点 Compose/SSH 隧道/DB 授权、Nginx 路由、部署脚本、防火墙、systemd、备份/PITR 脚本、快照 GC、监控/Prometheus/Alertmanager/alert sink、SBOM/配额脚本、稳定性验证、CI workflow。它是所有部署产物的 Owner，但不拥有应用业务状态机。
- **不负责**：业务代码应实现的验证、权限、队列和状态机；不决定成绩/题目/会话业务，只能消费模块提供的脚本接口；不替代各模块对测试与验收的责任。Nginx 的 `/terminal`、`/ide`、`/api` 路由和 `worker-b-grants.sql`、`gc_snapshots.sh` 属于需要跨模块协商的高风险运维文件。
- **主要代码**：[ops](../ops/)、[.github/workflows/ci.yml](../.github/workflows/ci.yml)、[services/api/Dockerfile](../services/api/Dockerfile)、[services/agent/Dockerfile](../services/agent/Dockerfile)、[services/api/requirements.txt](../services/api/requirements.txt)、[services/agent/requirements.txt](../services/agent/requirements.txt)、[requirements-dev.txt](../requirements-dev.txt)。
- **上游**：所有模块的应用代码和部署契约（只读消费）；M00 配置/启动命令、M06 Nginx 终端/IDE 契约、M09 工具链/判分容器镜像、M12 Agent 运行与 token、M07 快照路径/GC、M08/M09/M10 导出/数据保留契约。
- **下游**：部署后的 API、Worker A/B、Agent A/B、Grader、Nginx、监控与备份；各模块的运维发布和验收。AI 服务未部署。

## 3. 部署单元与模块的关系

### 3.1 进程/容器映射

| 部署单元 | 主要承载模块 | 说明 |
|---|---|---|
| Web 静态站点 | F01、F02、F03；M13 仅在 F02 文件内保留演示区域 | Nginx 托管 `apps/web/dist`；没有真正 AI 后端 |
| FastAPI API | M00 装配；M01–M12 的 HTTP 控制面；M13 未实现 | 不执行 Docker/shell；通过 M12 的 agent client 请求 Agent |
| Worker A | M00 的启动/循环；M09 判分；M11 导出；M06 会话回收/事件回收（按配置） | 与 API 共用代码和 DB 模型，独立进程/部署 |
| Worker B | M00 启动；M09 判分（节点 B） | 配置关闭会话回收/导出处理；低权限 DB 角色 |
| sandbox-agent A/B | M06 交互容器/代理；M07 文件/快照；M09 判题容器启动；M12 节点认证/容量 | 唯一挂 Docker socket 的组件；不是单一业务模块 |
| 一次性 Grader 容器 | M09 | 从只读快照和原题包提取、构建、运行 validator |
| Nginx | O01 配置；M06 终端/IDE 路径；M00 `/api` 路径 | O01 拥有配置，M00/M06 拥有对应契约 |
| PostgreSQL | 所有持久化模块；M00 负责 schema 工具链/基线 | 各实体数据所有权见边界文档 |

### 3.2 前端页面与后端模块对应

| 前端区域 | 主要后端模块 | 备注 |
|---|---|---|
| `Login`/`ChangePassword`/`App` 登录态 | M01、M00 | `App.tsx` 同时含 F02 学生展示区域 |
| `DashboardPage` | M03（概览）、M02（课程列表） | 概览只读聚合；节点部分依赖 M12 数据 |
| `UsersPage` | M01 | 系统用户/角色管理 |
| `CoursesPage` | M02、M01 | 课程、名册、教师关系 |
| `ConfigPage`/`ProfilesPage` | M03 | 平台设置、环境档案 |
| `NodesPage` | M12 | 节点容量/健康/fence |
| `QuestionListPage`/`QuestionEditPage`/`QuestionNewPage`/`QuestionBatchPage`/`TaxonomyManager`/`QuestionBankPanel` | M04 | 题目导入、版本、校验、发布 |
| `ExperimentListPage`/`ExperimentNewPage`/`ExperimentEditPage`/`AssignmentCard` | M05 | 选题、日程、发布、重判入口（重判后端属 M09） |
| `SubmissionsPage`/`SubmissionsPanel` | M08（提交视图）、M09（run/tests 读） | 页面不拥有成绩判定 |
| `AppealsPage`/`GradesPage`/`AppealsPanel`/`GradesPanel` | M10 | 申诉、调分、成绩单 |
| `ExportsPage`/`ExportsPanel`/`StudentExports` | M11（导出）；M10/F02 展示 | 学生导出入口在 F02 |
| `ExperimentWorkspace` 非聊天区域 | M04/M05/M06/M07/M08/M09/M10 | 工作台通过多个 API 组合 |
| `ExperimentWorkspace` 聊天区域 | M13（当前 F02 文件宿主） | 纯前端规则模拟，无模型调用 |

## 4. 目录结构与阅读入口

本次按当前 Git 跟踪文件检查了以下范围（不包含历史证据、生成物、虚拟环境）：

```text
apps/web/                       React 18 + TypeScript 前端
  src/
    App.tsx, ConsoleApp.tsx     入口壳与角色分流
    ExperimentWorkspace.tsx     学生工作台（含 AI 演示区域）
    ConsolePages.tsx, TeacherWorkspace.tsx, TeacherGovernance.tsx, AdminWorkspace.tsx
    api.ts, submissionEvents.ts
    *.css
services/api/app/
  main.py, config.py, db.py, models.py, security.py
  modules/{auth,courses,administration,questions,assignments,sessions,submissions,grading,appeals,exports}/
  modules/assignments/service.py        R-04 M05 AQV 级联唯一实现
  modules/sessions/fence_service.py     R-05 M06 节点终止命令
  services/{node_scheduler,regrade_service,snapshot_service}.py
  infrastructure/agent_client.py
  shared/{audit,db_errors,problem,time}.py
  bootstrap.py, bootstrap_credentials.py, deploy_rules.py, env_profiles.py
  http_idempotency.py, idempotency.py, state_rules.py
  exports.py, question_import.py, question_versions.py, worker.py
services/api/alembic/          Alembic 配置与 13 个版本迁移
services/agent/                FastAPI sandbox-agent
services/grader/grade.py       一次性判题程序
ops/                           Compose、Nginx、镜像、备份、监控、安全与验证脚本
tests/                         单元/契约/并发/PostgreSQL 测试
questions/                     历史题目私有资产（不作生产实现依据）
dist/                          构建产物/题库包（不手工维护）
docs/                          设计、运行和实现记录
OSPilot-Audit/                 审计/研究文档（本组文档所在目录）
artifacts/                     历史 PoC/证据工件
```

`questions/` 当前只有历史 `private/` 资产，不含可直接说明的完整 `question.yaml`；当前题目包以导入的包和 `dist/question-bank/packages/` 生成内容为实际数据形态。题目包格式与校验契约归 M04，具体题目内容不由某个运行时模块“拥有”。

## 5. 关键结论

1. **模块总数为 18**：13 个已实现的后端/平台业务模块、1 个预留 AI 模块、3 个前端模块、1 个交付运维模块。
2. 每个业务能力有唯一主责模块；P1 涉及的高风险归口已收口：R-01 账号命令归 M01、R-02 `WorkspaceSnapshot` 归 M08 且 Workspace 用量命令归 M06、R-03 成绩规则唯一归 M10、R-04 AQV 级联唯一归 M05、R-05 fence 状态命令分别归 M06/M09 而 M12 只协调提交。M06/M07 会话/文件、M08/M09 提交/判分、M10/M11 读模型/导出之间仍有正常的业务依赖，不等于所有权重叠。
3. R-01～R-05 均已完成、独立验收通过并冻结；P2/P3 尚未全部关闭。18 模块独立审计尚未开始，下一步按 [MODULE_WORK_PLAN.md](MODULE_WORK_PLAN.md) 的只读审计计划推进。
4. 当前没有可归属于“真实 AI 服务”的后端文件或数据实体；`assistantReply` 为 M13 当前唯一业务区域。
5. 文件级执行细节见 [MODULE_FILE_OWNERSHIP.md](MODULE_FILE_OWNERSHIP.md)；依赖与调用链见 [MODULE_DEPENDENCIES.md](MODULE_DEPENDENCIES.md)。

## 6. 验收问题速答

1. **整个项目划分为多少模块？**<br>
   18 个：M00–M13（其中 M13 为尚未实现的预留 AI 模块）、F01–F03、O01。

2. **每个模块的唯一职责是什么？**<br>
   见第 2 节每个模块的“负责/不负责”卡片；唯一职责速查为：M00 技术底座与装配、M01 身份认证/账号、M02 课程/选课、M03 配置/环境档案/管理读模型、M04 题库/题目版本、M05 作业/发布、M06 会话/交互运行时、M07 文件/过程/快照、M08 提交/幂等受理、M09 判分/队列/重判、M10 成绩/申诉/治理、M11 导出、M12 节点调度/执行面管理、M13 AI 助教预留、F01 前端基础/认证壳、F02 学生工作台、F03 教师/管理员后台、O01 交付运维。

3. **每个文件由谁负责？**<br>
   见 [MODULE_FILE_OWNERSHIP.md](MODULE_FILE_OWNERSHIP.md) 第 2、3、5、6、7 节；所有检查到的源码、测试、迁移和部署文件已按 Owner/Shared/Frozen 标记，`Shared` 文件再按函数/类/区域归属。

4. **混合职责文件的关键函数属于谁？**<br>
   见 [MODULE_FILE_OWNERSHIP.md](MODULE_FILE_OWNERSHIP.md) 第 4 节；重点包括 `models.py` 的 35 个实体 Owner、`worker.py` 的 18 个顶层函数、`node_scheduler.py`、`main.py`、`security.py`、`agent/app.py` 的 63 个顶层函数/类、`grader/grade.py`、`administration`/`grading`/`sessions` 的混合文件、`assignments/router.py` 的 M05/M09 分工，以及前端 `api.ts`/`App.tsx`/`ExperimentWorkspace.tsx`。R-04 后 `questions/service.py` 已收敛为 M04 独占 helper，不再是混合文件。

5. **哪些文件最容易产生修改冲突？**<br>
   首要为 `models.py`、`worker.py`、`agent/app.py`、`ConsolePages.tsx`、`App.tsx`、`ExperimentWorkspace.tsx`、`administration`/`grading`/`sessions` 大 Router、`assignments/router.py`、`state_rules.py`、`deploy_rules.py`、`bootstrap.py`，以及 Nginx、快照 GC、Worker B 授权、工具链镜像等运维共享文件；完整排行见文件所有权文档第 8 节。

6. **模块之间如何调用？**<br>
   控制面通过 Python 函数/服务和共享 ORM 直接调用，前端通过 `/api/v1`，Worker 通过共享业务代码和 PostgreSQL 队列，API/Worker 通过 M12 的 Agent client 调 Agent，Agent 启动 M09 的 Grader 容器，终端/IDE 经 Nginx auth_request → M06；矩阵与调用图见 [MODULE_DEPENDENCIES.md](MODULE_DEPENDENCIES.md)。

> 以下第 7–10 问所述门禁用于后续 18 模块审计发现和 P2/P3 整改；R-01～R-05 已完成并冻结，不属于“待修复 P1”，未经变更审批不得重新打开。

7. **哪些模块可以并行交给不同 AI Agent？**<br>
   只读审计可按 A0–A6 或 6 个只读工作包并行；修复阶段明确可并行的是 F01 完成后的 **F02 与 F03**。其他看似独立的模块若共享受保护文件或跨域事务，必须先串行/拆分，不得并行盲改，见 [MODULE_WORK_PLAN.md](MODULE_WORK_PLAN.md)。

8. **哪些模块必须串行实施？**<br>
   修复门禁为 F0→F1→F2→F3→F4→F5→F6→F7→F8；强串行链包括 M00→M01→M02、M12→M03、M04→M05、M06→M07、M08→M09、M10→M11，以及所有共享文件修改。审计不受这个写入门禁限制。

9. **如果一个模块需要修改其他模块的文件，应该怎么办？**<br>
   按 [CHANGE_COORDINATION.md](CHANGE_COORDINATION.md) 提交申请：写明原因、文件/函数、影响模块、最小方案、回归测试，先获得文件 Owner/共享 Owner/Frozen 批准人同意；共享文件同一时间只有一个写者，Frozen 不得直接改，禁止覆盖其他人的未提交修改。

10. **后续如何保证模块独立验收而不破坏整体系统？**<br>
   以数据所有权和单一事务协调者为准；按函数/区域修改共享文件；每个模块有独立审计/测试交付，同时跨模块流程执行 J-01–J-09 联合验收；阶段出口冻结契约，改动经变更协议和 CI/PostgreSQL 并发/grader-container/前端构建；证据链与回滚点必须记录。具体门禁见 [MODULE_WORK_PLAN.md](MODULE_WORK_PLAN.md) 与 [CHANGE_COORDINATION.md](CHANGE_COORDINATION.md)。

## 7. 最终结论

- **模块划分是否完成：是。** 已形成 18 个模块、完整数据/事务边界、文件/函数级所有权、依赖矩阵、实施计划和变更协议。
- **R-01～R-05 是否已收口：是。** R-01/R-02/R-03 已完成独立验收并冻结，R-04 经第二次独立验收 PASS 后正式冻结，R-05 独立验收 PASS 后正式冻结；R-04/R-05 冻结记录分别为 [R04_FREEZE_RECORD.md](R04_FREEZE_RECORD.md)、[R05_FREEZE_RECORD.md](R05_FREEZE_RECORD.md)。
- **是否存在无法明确归属的代码：** 在本次检查到的已实现运行时源码、测试、迁移和运维文件中，没有发现业务归属不明且无法按上述规则归类的代码；真实 AI 后端不存在，不虚构归属。仍需后续人工确认/处理的主要是遗留前端入口、运维共享文件边界、M13 未来实现方式及 [MODULE_WORK_PLAN.md](MODULE_WORK_PLAN.md) 第 8 节列出的剩余 P2/P3 事项。M05 apply 函数位置、M10/M11 成绩口径统一已分别由 R-04/R-03 收口，不再是待确认项。
- **是否存在高风险共享文件：是。** 已列入文件所有权文档第 3、8 节：`models.py`、`worker.py`、`agent/app.py`、大型 Router/前端文件、Nginx、快照 GC、Worker B 授权、工具链镜像等。
- **当前模块边界是否足以支持后续独立审计和修复：** 足以进入 18 模块独立只读审计；P1 冻结范围内不得直接修改，其他修复仍需遵守 Owner/Shared/Frozen、[CHANGE_COORDINATION.md](CHANGE_COORDINATION.md) 与串行门禁。若要在同一时间并行修复共享文件相关模块，必须先按变更协议协调或拆分到独立文件/契约。P2/P3 及后续审计发现不因 P1 冻结而自动关闭。
- **仍需人工确认的架构决策：** 见 [MODULE_WORK_PLAN.md](MODULE_WORK_PLAN.md) 第 8 节，主要包括 18 模块基线、后续审计范围、M03 只读读模型、M09 Worker 对 M08 current 指针的剩余例外（R-06）、M13 真实 AI 不实现、遗留前端入口、共享/Frozen 审批人、运维共享 Owner 清单、迁移只新增 revision。M05 AQV 级联归属与落点、M10/M11 成绩口径统一分别已确认并冻结。
- **本轮同步状态：** 本次仅同步六份模块文档的 R-01～R-05 归属、依赖、函数位置和冻结结论；未修改生产代码、测试、模型、迁移、配置、既有冻结记录或验收报告。独立提交 SHA 见 `git log`。
