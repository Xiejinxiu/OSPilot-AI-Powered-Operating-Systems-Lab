# OSPilot 模块架构审查 01

> 审查对象：[MODULE_OVERVIEW.md](MODULE_OVERVIEW.md)、[MODULE_BOUNDARIES.md](MODULE_BOUNDARIES.md)
>
> 代码基线：分支 `M2`，HEAD `9a735f535daa0129a98bc11bfda146acf83940844`
>
> 审查日期：2026-12-29
>
> 审查性质：只读架构审查。未修改两份被审文档、业务代码、模型、迁移、API、配置或测试；未启动服务或数据库；未执行迁移。本报告新增于 `OSPilot-Audit/`。
>
> 后续同步基线：分支 `M2`，HEAD `0618e0902fc42c46ef17ed381b2244613e9141b3`（`docs(assignments): record R-04 formal freeze`）；同步日期：2027-01-02。
>
> 后续处置状态：**R-01～R-05 已全部完成、独立验收通过并冻结**；R-04 在第一次独立验收 FAIL 后经 P1-01 修复、第二次独立验收 PASS，正式冻结；R-05 独立验收 PASS 后正式冻结。当前没有剩余待实施 P1。六份模块文档已按最终代码归属同步；18 模块独立审计尚未开始；P2/P3 仍需后续处理。
>
> **阅读说明**：本报告第 3～8 节中“当前/实际/代码证据/有条件通过”等描述是 **2026-12-29、代码基线 9a735f53 的审查时事实**，用于保留问题发现过程和证据，不代表 2027-01-02 的未解决状态。R-01～R-05 的后续处置统一见第 2.4 节及各问题后的“后续处置”，当前权威归属以 [MODULE_BOUNDARIES.md](MODULE_BOUNDARIES.md)、[MODULE_FILE_OWNERSHIP.md](MODULE_FILE_OWNERSHIP.md) 为准。

## 1. 审查范围与方法

- 逐项阅读两份架构文档，并以当前 Git 工作区代码核对它们的职责、数据所有权和事务声明。
- 核查了 ORM Models、Router、Service、Worker、Agent、Grader、前端页面/API 调用、数据库迁移与跨模块事务的实际提交位置。
- 本报告只审查**模块划分与边界**，不重复开展安全、性能或缺陷审计；发现的代码问题仅作为边界判断证据。
- 审查当时两份被审文档均为未提交工作区文件，无已跟踪业务代码差异；本报告不修改它们，也不把本报告视为任何修复或模块重划。后续六份文档同步是独立的文档维护，不改变本报告的历史审查事实。
- 运行时并发正确性未在本轮通过测试/数据库执行验证；涉及锁、事务和运行时的结论均基于静态代码路径，已在相应条目说明证据边界。
- R-01～R-05 的后续实现、PASS/FAIL 验收和冻结结论以第 2.4 节及对应验收/冻结记录为准；第 3～8 节的 P1 代码行号仅用于追溯 9a735f53 基线。

## 2. 总体评价

### 2.1 总体判断

当前方案总体是一个**合理的领域导向模块草案**，不是简单按目录/进程切分：

- 课程（M02）、题库与题目版本（M04）、作业版本（M05）、实验会话（M06）、文件与快照（M07）、提交（M08）、判分（M09）、成绩治理（M10）、导出（M11）、节点执行（M12）的主要业务边界与代码中的数据流基本一致。
- 35 个 ORM 实体全部有明确归属；提交受理、判分终态、fence 等关键跨模块流程基本能找到协调者或锁顺序。
- 没有为了“模块独立”引入新的服务、Repository 层或分布式事务；当前仍是模块化单体 + 独立执行面的合理形态。
- 前端按用户旅程拆为 F01/F02/F03 总体合理；M13 被明确标为预留，没有虚构后端 AI 实现。

但当前划分**尚未完全做到“唯一数据所有权”和“业务规则唯一实现”**。最重要的偏差不是模块数量，而是：

1. 文档把某些实体写给 Owner A，实际代码由 Owner B 直接写入或直接复制其规则；
2. 少数跨模块事务虽有协调者，但协调者直接修改了其他模块的状态机字段；
3. 个别模块（M03、F03）虽然职责可描述，但内部聚合了两个变更节奏/消费者差异较大的子域，影响独立开发和并行协作；
4. 事务协调者标注、数据所有权写入清单存在与代码不一致的地方。

### 2.2 问题严重程度统计

| 严重程度 | 数量 | 含义 |
|---|---:|---|
| P0 | 0 | 没有发现必须立即停止使用当前 18 模块草案的根本性错误 |
| P1 | 5 | 违反唯一数据所有权/单一业务规则实现，必须在独立模块实施或多 Agent 并行开发前收口 |
| P2 | 5 | 高风险边界、协调负担或独立验收限制，应在后续计划中明确处理/接受 |
| P3 | 4 | 文档准确性、隐性读取或代码组织层面的低风险问题 |

> 上表是 **审查时（9a735f53）** 的统计。截至 2027-01-02，原 5 项 P1 均已关闭并冻结；P2/P3 未全部关闭，其中 R-07 的文档协调标注已随本次同步澄清，其余仍按后续计划处理。

### 2.3 本次结论

**审查时结论（2026-12-29，历史）：有条件通过**。18 个逻辑名称可作为后续审计基线继续使用（其中 17 个是当前已实现方向，M13 是预留槽位）；当时必须修正 5 项 P1 边界问题，并在进入多 Agent 并行修复前修正事务/所有权文档与 P2 风险接受条款。详见第 10 节的历史裁定。

**当前状态（2027-01-02）：P1 前置条件已满足。** 5 项 P1 已完成、独立验收通过并冻结，R-04 的 P1-01 修复已由第二次独立验收 PASS 确认；六份模块文档已同步最终归属。当前可进入 18 模块独立只读审计；P2/P3 和后续模块审计发现仍需按 [MODULE_WORK_PLAN.md](MODULE_WORK_PLAN.md) 处理。详见第 2.4 节。

### 2.4 R-01～R-05 后续处置与当前状态

| 问题 | 最终代码归属 | 验收/冻结状态 | 当前说明 |
|---|---|---|---|
| R-01 名册导入直接写 M01 账号 | M01 `modules/auth/service.py::provision_roster_student_account`、`update_account_display_name`；M02 `courses/router.py::import_roster` 调用命令 | 独立验收通过、已冻结 | M02 保留 CSV 校验、冲突分类、Enrollment、审计和提交；M01 命令只 add/flush 或内存赋值，不 commit/rollback。见 [R01_ACCEPTANCE_REPORT.md](R01_ACCEPTANCE_REPORT.md) |
| R-02 M08 直接写 M06/M07 数据 | M06 `record_workspace_snapshot_usage`；M08 `submissions/router.py::submit` 事务；M07 `store_snapshot_blob`；`WorkspaceSnapshot` Owner 纠正为 M08 | 独立验收通过、已冻结 | `Workspace.used_bytes` 经 M06 行锁 + `max` 命令维护；M08 自有 `WorkspaceSnapshot`，只调用 M07 存 blob；M07 不再拥有引用行。见 [R02_ACCEPTANCE_REPORT.md](R02_ACCEPTANCE_REPORT.md) |
| R-03 M11 重复实现 M10 成绩规则 | M10 `modules/grading/service.py`（`course_grade_questions`、`build_submission_grade_stats`、`build_course_gradebook`、`clamp_final_total`）；M11 `exports.py` 消费读模型 | 独立验收通过、已冻结 | M11 删除 `_active_questions`/`_submission_stats`/`_clamp`，不再实现 best/调分/截断；只负责导出过滤、列组织、格式和文件。见 [R03_ACCEPTANCE_REPORT.md](R03_ACCEPTANCE_REPORT.md) |
| R-04 M04/M05 AQV 级联重复 | M05 新文件 `modules/assignments/service.py`（`create_assignment_question_version`、`apply_question_version_to_published_assignments`）；M04 `questions/router.py::publish_question_version` 只调用；M05 published 分支调用同一 helper | 第一次验收 FAIL；P1-01 修复后第二次验收 PASS、正式冻结 | draft 分支原位更新 AQV，不创建新 AQV/RegradeBatch/auto_regrade GradeRun，不调用 `invalidate_question_sessions`、不改 session/ticket，响应/审计 `invalidatedSessions=0`；Published 级联/trigger/行锁/提交保持。见 [R04_SECOND_ACCEPTANCE_REPORT.md](R04_SECOND_ACCEPTANCE_REPORT.md)、[R04_FREEZE_RECORD.md](R04_FREEZE_RECORD.md) |
| R-05 M12 Fence 直接写 M06/M09 状态机 | M06 `modules/sessions/fence_service.py::terminate_sessions_for_node_fence`；M09 `services/regrade_service.py::cancel_unfinished_runs_for_node_fence`；M12 `services/node_scheduler.py::set_node_fence` 只协调/提交 | 独立验收通过、正式冻结 | M12 锁 NodeFence/generation 后同事务调用 M06/M09 命令，最后审计并唯一提交；M06 终止会话/实例并清 ticket，M09 取消 queued/preparing/running run、按 id 升序加锁、不 commit/不改 NodeFence；unfence 不调用状态命令。见 [R05_ACCEPTANCE_REPORT.md](R05_ACCEPTANCE_REPORT.md)、[R05_FREEZE_RECORD.md](R05_FREEZE_RECORD.md) |

> 六份模块文档已同步上述最终归属：`MODULE_OVERVIEW.md`、`MODULE_BOUNDARIES.md`、`MODULE_DEPENDENCIES.md`、`MODULE_FILE_OWNERSHIP.md`、`MODULE_WORK_PLAN.md`、`MODULE_ARCHITECTURE_REVIEW_01.md`。本次同步不修改生产代码、测试、模型、迁移、配置或既有冻结/验收/实施记录；18 模块独立审计尚未开始。

## 3. 18 个模块逐一审查结果

> 表中结论是 **2026-12-29、9a735f53 审查时** 的判断：“通过”表示模块边界和职责与当时代码基本匹配，不表示已做安全/缺陷审计；“有条件通过”均指向具体问题编号。R-01～R-05 的当前治理结果见第 2.4 节，不能再把本表的“有条件通过”当作当前未解决状态。

| 模块 | 职责/内聚判断（审查时） | 数据所有权判断（审查时） | 审查时结论（9a735f53） | 关联问题（历史编号） |
|---|---|---|---|---|
| M00 平台基础设施与应用装配 | 配置、DB、错误响应、审计、通用幂等、组合根；作为共享技术内核边界清楚，不放业务状态机是合理的 | `AuditLog`/`IdempotencyRecord` 表结构归 M00 合理；但 `AuditLog` 实际有 M04/M06/M11 直接 ORM 写入，bootstrap 也写其他域 | 基本通过；需记录 audit 写入者例外 | R-12、R-13 |
| M01 身份认证与账号安全 | 用户、角色、认证/refresh/session、账号管理聚合度高；终端 Cookie 签发语义归 M01 合理 | `User/UserRole` 被 M02 名册导入直接创建/更新，文档的写入清单不完整；密码重置直接查 M02 Enrollment 是只读耦合 | 有条件通过 | R-01、R-14 |
| M02 课程、选课与教学管理 | 课程生命周期、选课、名册、课程教师、课程内权限是清晰业务；但名册导入实际承担了账号供应/角色赋权 | 课程/Enrollment 归 M02 合理；`import_roster` 直接写 `User/UserRole`，越过 M01 边界 | 有条件通过；账号供应部分需收口 | R-01 |
| M03 平台配置、环境档案与管理读模型 | 环境档案是运行时配置（M04/M06/M09 直接消费）；平台设置目前只在管理 API 自用；`/admin/overview` 是跨 M02–M09 的只读报表。三者放在一个模块可理解，但内聚度偏弱 | `EnvironmentProfile/PlatformSetting` 归 M03 明确；`PlatformSetting` 未发现运行时消费者，`admin_overview` 不拥有被统计实体 | 有条件通过；建议内部子域/验收分开 | R-09 |
| M04 题库与题目版本 | 题目包 schema、版本、用例、golden 门禁、发布属于同一内容生命周期，职责清楚 | 题目/版本/用例归 M04 合理；发布时由 M04 事务调用 M05 语义的 AQV 级联，级联函数在 M04 目录且与 M05 更新逻辑重复 | 有条件通过 | R-04 |
| M05 作业与发布 | 作业、作业题、AQV、日程、发布，职责清楚 | `Assignment/AssignmentQuestion/AssignmentQuestionVersion` 归 M05 合理；但发布/改题的 AQV 级联同时存在于 M04 包函数和 M05 router | 有条件通过；必须统一 AQV 变更命令 | R-04 |
| M06 实验会话与交互运行时 | 会话状态机、容器、ticket、终端/IDE 入口均属于实验交互运行时，边界合理；M06 与 M07 的拆分是状态与内容的合理拆分 | Workspace/LabSession/SandboxInstance 归 M06 合理；M08 直接写 Workspace.used_bytes，M12 fence 直接改会话/实例状态 | 有条件通过 | R-02、R-05 |
| M07 工作区文件、过程数据与快照 | 文件、编译/预览、过程数据、快照生成共享一致性与 Agent 文件语义，拆分成立 | SnapshotBlob 归 M07 合理；`WorkspaceSnapshot` 声明归 M07，但唯一构造函数在 M08 的提交事务，M07 无创建入口，实际所有权错位 | 有条件通过 | R-02 |
| M08 提交与幂等受理 | 请求指纹、受理、幂等、截止、attempt、初始 queue 触发、提交读模型，职责清楚；与 M09 的边界可由同步受理/异步判分解释 | Submission 归 M08 合理；但直接创建 M07 的 WorkspaceSnapshot、更新 M06 的 Workspace.used_bytes；M09 写 Submission.current 指针是反向例外 | 有条件通过 | R-02、R-06 |
| M09 判分执行、队列与重判 | 队列、租约、Worker、结果、事件、重判批次、Grader 沙箱执行/验证器，整体属于判分执行生命周期；范围较大但仍内聚 | RegradeBatch/GradeRun/TestResult/GradeEvent 归 M09 合理；直接写 M08 current 指针；M12 fence 直接改 GradeRun 状态；Grader 对题目 validator 语义的依赖是契约耦合 | 有条件通过 | R-05、R-06 |
| M10 成绩、申诉与教学治理 | best/成绩单、调分、申诉、教师治理聚合合理；只读 M04–M09 的规则有明确用途 | `GradeAdjustment/Appeal` 归 M10 合理；`Submission/GradeRun/TestResult` 只读；但 M11 复制了 M10 的 best/调分计算逻辑 | 通过；但需维护单一实现（问题落在 M11） | R-03 |
| M11 异步导出 | 任务、过滤/权限、文件生成、Worker 领取、下载/过期，职责清楚 | `ExportJob` 归 M11 合理，源表只读；但 `_active_questions/_submission_stats/_build_gradebook` 与 M10 重复，导出事实上实现了第二套成绩规则 | 有条件通过 | R-03 |
| M12 节点调度与执行面管理 | 节点选择/预约、NodeFence/generation、Agent 网关/容量作为一个执行面控制域可理解；Agent 网关跨所有执行调用者 | NodeFence 归 M12 合理；`set_node_fence` 直接改 LabSession/SandboxInstance/GradeRun，成为 M06/M09 状态的第二写入者 | 有条件通过；fence 状态收口 | R-05 |
| M13 AI 助教（预留） | 当前唯一“实现”是 F02 文件里的前端规则模拟；没有后端 Router/Service/模型/数据表/SSE。把未来职责预留在 M13 方向合理，但当前不是可独立开发/验收的运行时模块 | 当前无数据实体；未来 AI 表/接口尚未设计，不能把前端 `assistantReply` 说成后端 AI 模块已实现 | 有条件通过（预留槽位，不计作当前已实现模块） | R-11 |
| F01 Web 基础设施、认证与应用壳 | 前端入口、token/refresh、请求封装、登录壳、角色分流，作为前端基础层边界清楚 | 仅客户端状态，不拥有服务端实体；`api.ts` 是所有前端共享基础但 Owner 唯一，合理 | 通过 | — |
| F02 学生实验工作台 | 学生主页、编辑/终端/运行/提交/成绩/申诉/导出、SSE 消费，符合学生用户旅程；`App.tsx` 与 F01/M13 的混合已被声明 | 仅浏览器 UI/布局状态，服务端实体由后端模块拥有；与 M13 的聊天区域是当前最小的前端功能跨界 | 通过（需接受大文件协作约束） | R-11（边界确认） |
| F03 教师与管理员后台 | 教师和管理员共享后台壳、设计系统和教师/管理功能，按用户角色聚合合理；但单模块覆盖 M01–M12 几乎全部业务页面，`ConsolePages.tsx` 3875 行，是独立并行开发的首要 UI 瓶颈 | 仅浏览器 UI 状态，不拥有服务端实体；页面与 API 的对应存在，但模块粒度过粗会限制多个 AI Agent 同时改页面/联调 | 有条件通过；建议内部按页面域拆工作包/文件 | R-10 |
| O01 交付、镜像与运行运维 | CI、Compose、Nginx、镜像、备份、监控、安全/配额脚本作为交付运维工作流是清晰的 | 不拥有业务表；但 GC 脚本直接 DELETE M00/M07/M08 数据，Worker B SQL 直接授权业务表/列，实际拥有运维级数据处置能力 | 有条件通过；必须承认并约束 privileged ops 边界 | R-08 |

### 3.1 模块质量小结

- **审查时高内聚较好的模块**：M01（除账号供应的跨域部分）、M02（除同一跨域部分）、M04/M05 各自的本体、M06、M07、M08、M09、M10、F01、F02。R-01～R-05 后，M01/M02、M04/M05、M06/M07/M08、M10/M11 的 P1 跨域问题已收口。
- **审查时需要内部再澄清的模块**：M03（运行时配置/平台设置/管理读模型）、M11（只做导出而非第二套成绩规则；R-03 后已统一）、F03（教师+管理员所有页面在一个前端模块）。
- **不作为已实现运行模块的预留**：M13。
- **没有发现需要立即增加微服务或抽象层的理由**：M06/M07/M08/M09 的拆分都对应不同的状态/数据/事务责任，R-01～R-05 收口也已证明通过同事务命令而非新服务解决边界问题。

## 4. 职责重叠与遗漏

### 4.1 职责重叠（审查时已确认；R-01～R-05 后续处置见第 2.4 节）

| 重叠点 | 涉及模块 | 审查时实际代码证据（9a735f53） | 审查时判断 |
|---|---|---|---|
| 名册导入同时做课程选课和账号供应 | M01、M02 | `modules/courses/router.py::import_roster` L390–L404 创建 `User`、`UserRole`、`Enrollment`，L443–L446 修改 `User.display_name` | 不是单纯读耦合：M02 直接写 M01 实体，且涉及密码散列/初始凭证/系统角色 |
| 已发布题目触发 AQV 级联 | M04、M05 | `modules/questions/router.py::publish_question_version` L620–L646 调 `apply_question_version_to_published_assignments`；函数在 `modules/questions/service.py` L64–L135；`modules/assignments/router.py::update_assignment_question` L496–L552 写同一套新 AQV/current/失效/重判逻辑 | 业务规则（新 AQV、失效、重判）存在两份实现；文档给 M05 所有权，但代码位置/入口跨 M04/M05 |
| 成绩单 best/调分规则 | M10、M11 | `modules/grading/service.py::build_course_gradebook` L188–L297、`clamp_final_total` L147–L148；`exports.py::_submission_stats` L180–L221、`_build_gradebook` L238–L358、`_clamp` L224–L225、`_active_questions` L140–L166 | M11 是第二套成绩规则实现，不是单纯格式投影 |
| 提交把 Workspace 用量/快照引用纳入自己的事务 | M06、M07、M08 | `modules/submissions/router.py::submit` L97–L136：创建 `WorkspaceSnapshot`、`ws.used_bytes = max(...)`，提交整个事务 | M08 在事务协调上是正确入口，但同时直接写 M06/M07 拥有的数据，所有权不唯一 |
| fence 操作直接改会话和判分状态 | M06、M09、M12 | `services/node_scheduler.py::set_node_fence` L159–L208 直接设置 `LabSession.status`、`SandboxInstance.status`、`GradeRun.status/error_code/lease_*` | M12 是协调者，但状态机字段跨到 M06/M09 两个 Owner |
| Worker 终态更新 Submission 当前指针 | M08、M09 | `worker.py::process_run` L647–L663 更新 `Submission.current_grade_run_id`、旧 run `superseded_by` | 窄而明确的既有例外，但严格来说 M08 不是唯一写入者 |
| 运维脚本删除/授权业务数据 | O01、M00、M07、M08、M09 | `ops/backup/gc_snapshots.sh` L12–L17 删除 `workspace_snapshots`，L24–L39 删除 `idempotency_records`，L42–L67 删除 `snapshot_blobs`；`ops/b-node/worker-b-grants.sql` L6–L22 直接授权/列级 UPDATE | 运维维护现实需求，但需作为特权例外处理，不能宣称业务数据唯一写入只由 Owner 完成 |
| 审计事件直接写入 | M00、M04、M06、M11 | `question_import.py`、`exports.py`、`worker.py` 存在直接 `AuditLog(...)` 构造（不都走 `shared.audit.audit()`） | 低风险实现风格问题；表结构/审计语义仍应 M00 唯一，但写入者不是单一 |

### 4.2 职责遗漏/边界未定义（审查时；已关闭项在条目末尾标注）

1. **“名册导入时创建学生账号”应由谁定义业务规则未真正收口。** 文档 M02 写“名册导入与账号创建/绑定由 M02 发起”，M01 又拥有 `User/UserRole` 和密码规则；审查时让 M02 同时做两件事，但没有明确的 M01 账号供应接口。**已关闭（R-01）**：M01 提供 `provision_roster_student_account`/`update_account_display_name`，M02 在自身事务内调用，保留 Enrollment/CSV/冲突/审计/提交。
2. **`Workspace.used_bytes` 的业务语义没有清晰归属。** M06 文档称 Workspace 配额归 M06，数据表却写 M08 只读加行锁；审查时 M08 更新 `used_bytes`。这是核算规则（Workspace 所有权/配额）和提交事务之间的遗漏。**已关闭（R-02）**：`Workspace.used_bytes` 归 M06，由 `record_workspace_snapshot_usage` 在调用方事务内以行锁和 `max` 维护；M08 只调用命令。
3. **`WorkspaceSnapshot` 的唯一构造入口在 M08，但 Owner 被写成 M07。** M07 `snapshot_service.py` 只维护 `SnapshotBlob`，没有创建 `WorkspaceSnapshot` 的命令；审查时文档用“授权例外”掩盖了实际所有权错位。**已关闭（R-02）**：按人工批准，`WorkspaceSnapshot` 业务 Owner 纠正为 M08，M08 `submissions/router.py::submit` 是唯一构造入口；M07 保留 `SnapshotBlob` 和快照捕获。
4. **M03 `PlatformSetting` 没有运行时解释者。** 全仓检索只在 ORM/管理页/管理 service 中出现，未发现 M04/M06/M09 或其他业务模块读取该设置。若它是系统级功能开关，使用语义和读取方尚未定义（**待产品/架构确认**）。
5. **M13 没有可交付的后端契约。** 当前无 AI Router/Service/模型/数据表/SSE；仅有 F02 内 `assistantReply` 演示（`ExperimentWorkspace.tsx` L552–L701、L1058、L1375、L1527）。预留合理，但不能作为当前可独立开发的模块验收。
6. **导出读取模型与成绩规则的实现边界未定义。** 审查时文档认为 M10 是口径 Owner、M11 是导出实现，但没有说明“M11 是否可以独立复制规则”或者应由 M10 提供何种只读投影；审查时代码选择了复制，导致规则实现双重化。**已关闭（R-03）**：M10 以 `course_grade_questions`/`build_submission_grade_stats`/`build_course_gradebook`/`clamp_final_total` 提供唯一规则/读模型；M11 删除 `_active_questions`/`_submission_stats`/`_clamp`，只负责导出过滤、列组织和文件格式。

## 5. 数据所有权问题

### 5.1 35 个实体的总体归属核对（R-01～R-05 后当前状态）

> 以下为 2027-01-02 当前最终归属。与审查基线 9a735f53 的主要差异：`WorkspaceSnapshot` 从 M07 移至 M08（故 M07 2 个、M08 2 个）；M02 不再直接写 User/UserRole；M12 不再直接写 M06/M09 状态。审查时的归属见第 2.4 节及第 5.2 节历史证据。

| Owner | 实体（合计，当前） | 当前状态/剩余问题 |
|---|---|---|
| M00 | `AuditLog`、`IdempotencyRecord`（2） | 表结构/通用幂等归 M00；`AuditLog` 仍有 M04/M06/M11 直接写入（R-12，P3）；bootstrap 写 M01/M02（R-13，P3） |
| M01 | `Role`、`User`、`UserRole`、`RefreshToken`、`AuthSession`（5） | 身份/认证语义归 M01；R-01 后 M02 通过 M01 账号命令写入，不再直接构造 User/UserRole；密码重置读取 M02 Enrollment 为 R-14（P3） |
| M02 | `Course`、`Enrollment`（2） | 课程/选课归 M02；名册导入仍为 M02 事务协调者但账号写入经 M01 命令；bootstrap 直接初始化 Course/Enrollment 仍为 R-13（P3） |
| M03 | `EnvironmentProfile`、`PlatformSetting`（2） | 实体归属清楚；`PlatformSetting` 无运行时消费者，R-09 的待确认项仍在 |
| M04 | `QuestionCategory`、`QuestionTag`、`QuestionTagLink`、`Question`、`QuestionVersion`、`QuestionCase`（6） | 题包/版本归属不变；R-04 后发布只调用 M05 AQV 命令，M04 不再拥有级联实现 |
| M05 | `Assignment`、`AssignmentQuestion`、`AssignmentQuestionVersion`（3） | 作业/版本归属不变；唯一 AQV 级联在 M05 `assignments/service.py`；draft 不触发失效/重判 |
| M06 | `Workspace`、`LabSession`、`SandboxInstance`（3） | 会话运行时归属不变；`Workspace.used_bytes` 由 M06 命令维护；fence 状态变更由 M06 `fence_service` 命令执行 |
| M07 | `SessionProcess`、`SnapshotBlob`（2） | 文件/过程/blob 归 M07；`WorkspaceSnapshot` 已归 M08，不再是 M07 实体 |
| M08 | `Submission`、`WorkspaceSnapshot`（2） | 提交受理与 WorkspaceSnapshot 归 M08；`Submission.current_grade_run_id` 由 M09 Worker 写仍是 R-06（P2） |
| M09 | `RegradeBatch`、`GradeRun`、`TestResult`、`GradeEvent`（4） | 判分/重判归 M09；R-05 后 M12 通过 M09 fence 命令取消 run，不再直接写 GradeRun |
| M10 | `GradeAdjustment`、`Appeal`（2） | 调分/申诉归 M10；R-03 后 `grading/service.py` 是唯一成绩规则实现，M11 只消费读模型 |
| M11 | `ExportJob`（1） | 导出任务归 M11；R-03 后导出不再复制成绩规则 |
| M12 | `NodeFence`（1） | 归属正确；R-05 后不再直接写 M06/M09 状态，只协调/提交 |

结论：**35 个实体均有明确 Owner；R-01～R-05 关闭了原先的 P1 写入错位/重复实现问题**。R-01 后 `User/UserRole` 经 M01 命令写入；R-02 后 `Workspace.used_bytes` 经 M06 命令、`WorkspaceSnapshot` 归 M08；R-03 后成绩规则唯一归 M10；R-04 后 AQV 级联唯一归 M05；R-05 后 fence 状态经 M06/M09 命令。仍保留的跨模块写入/运维写入（R-06、R-08、R-12、R-13）为 P2/P3，不再是 P1。

### 5.2 逐项数据所有权问题

#### R-01（P1，已关闭/已冻结）名册导入直接写 M01 账号实体

- **涉及模块**：M01、M02。
- **文件/函数**：`services/api/app/modules/courses/router.py::import_roster`；`models.py::User/UserRole`。
- **审查时设计**：边界文档声明 `User/UserRole` 归 M01；M02 负责课程名册。但 M02 的名册导入直接在事务中创建账号并赋系统 `student` 角色。
- **审查时代码证据**：`courses/router.py` L390–L404 用 `User(...)`、`hash_password(initial)`、`UserRole(...)` 创建账号与角色；L443–L446 在 `update_profile` 模式修改 `User.display_name`；L484 提交整个事务。对比 `MODULE_BOUNDARIES.md` L243–L244 的写入列只写 M01/`bootstrap`。
- **严重程度**：P1。
- **修改建议**：M01 提供在其事务内可调用的账号供应/身份更新命令（如 `provision_roster_student`、`update_display_name`），M02 的 `import_roster` 在同一个 DB Session/事务内调用，保留 M02 对 Enrollment 的所有权；或若业务坚持 M02 拥有名册供应，则明确把“名册产生的学生账号供应”子职责划给 M02，同时仍由 M01 规则负责密码/角色定义。无论哪种，必须消除“Owner M01、直接写入者 M02”不一致。

**后续处置（已关闭，R-01 冻结）**：M01 `modules/auth/service.py` 新增 `provision_roster_student_account`（28–51）和 `update_account_display_name`（54–66），负责 User 创建、student UserRole、初始密码生成/哈希、`must_change_password=True`、display_name 更新；命令只 add/flush 或内存赋值，不 commit/rollback/audit。M02 `courses/router.py::import_roster`（316–501）只调用上述命令，不再直接构造 User/UserRole、不调用 hash_password/secrets、不直接写 display_name；CSV 校验、冲突分类、Enrollment、审计和事务提交仍归 M02。独立验收见 [R01_ACCEPTANCE_REPORT.md](R01_ACCEPTANCE_REPORT.md)。

#### R-02（P1，已关闭/已冻结）M08 提交事务直接写 M06 Workspace 与 M07 Snapshot 数据

- **涉及模块**：M06、M07、M08。
- **文件/函数**：`services/api/app/modules/submissions/router.py::submit`；`models.py::Workspace/WorkspaceSnapshot`；`services/api/app/services/snapshot_service.py::store_snapshot_blob`。
- **审查时设计**：M08 是提交受理协调者；Workspace 归 M06，SnapshotBlob/WorkspaceSnapshot 归 M07。提交事务需要写 Snapshot 引用并更新用量。
- **审查时代码证据**：`submissions/router.py` L104–L111 创建 `WorkspaceSnapshot(...)`，L134 `ws.used_bytes = max(ws.used_bytes, blob.size)`，L136 `db.commit()`。对比文档 L259“M08 只读并加行锁”，以及数据表将 `WorkspaceSnapshot` Owner 标为 M07、把 M08 建引用列为授权例外（L264）。
- **严重程度**：P1。
- **修改建议**：M07 负责快照对象生命周期，至少提供一个“创建提交快照引用”的命令（可复用 SnapshotBlob 返回对象）；或把 `WorkspaceSnapshot`（提交时关联引用）明确划归 M08，M07 只保留内容 blob/捕获职责。`Workspace.used_bytes` 的更新应通过 M06 的配额命令完成，或者将该字段的业务所有权明确划给 M08/M07 并同步文档。所有命令仍在 M08 的提交事务内执行，不拆事务、不引入额外服务。

**后续处置（已关闭，R-02 冻结）**：按人工批准，`WorkspaceSnapshot` 业务 Owner 纠正为 M08，唯一构造入口为 M08 `submissions/router.py::submit`（46–151）；M07 仍负责 `SnapshotBlob` 和 `store_snapshot_blob`，不再拥有 `WorkspaceSnapshot`。`Workspace.used_bytes` 归 M06，由 `modules/sessions/service.py::record_workspace_snapshot_usage`（41–60）在调用方事务内以 `with_for_update().populate_existing()` 和 `max` 维护，Workspace 缺失 no-op，不 commit/rollback。M08 提交事务依次调用 M07 存 blob、M06 维护用量、创建自己的 `WorkspaceSnapshot`/`Submission`、调用 M09 初始 run，并唯一提交。独立验收见 [R02_ACCEPTANCE_REPORT.md](R02_ACCEPTANCE_REPORT.md)。

#### R-03（P1，已关闭/已冻结）M11 重复实现 M10 成绩规则

- **涉及模块**：M10、M11。
- **文件/函数**：`modules/grading/service.py::build_course_gradebook`、`clamp_final_total`、`course_grade_questions`；`exports.py::_active_questions`、`_submission_stats`、`_build_gradebook`、`_clamp`。
- **审查时设计**：文档 L133–L136 说 M10 负责 best/成绩单/调分，L141–L142 说 M11 负责导出读取投影且“必须与 M10 口径一致”；审查时导出维护独立的 best 计算和最终分计算。
- **审查时代码证据**：`exports.py` L180–L221 `_submission_stats` 独立计算有效 current run、最高分、同分最早、截止过滤；L238–L358 `_build_gradebook` 独立累加 auto/调分并截断；对照 `grading/service.py` L188–L297 的同类逻辑。两者的结构相似但不是共享函数。
- **严重程度**：P1。
- **修改建议**：M10 暴露单一的成绩/成绩单只读投影（支持导出需要的筛选和 cutoff 参数），M11 只负责导出范围、列布局、格式和文件生成；如导出性能必须保留专用查询，至少把 best/调分/截断的业务计算作为 M10 所有的共享函数调用，不能保留两套独立公式。本问题不需新增模块，但需明确 M11 不得独立改变成绩规则。

**后续处置（已关闭，R-03 冻结）**：M10 `modules/grading/service.py` 成为唯一成绩规则实现：`course_grade_questions`（150–178，支持可选 `assignment_id`/`assignment_question_id` 过滤）、`build_submission_grade_stats`（181–237）、`build_course_gradebook`（256–343，复用统一 stats 与 `clamp_final_total`）、`clamp_final_total`（146–147）。M11 `exports.py` 删除 `_active_questions`、`_submission_stats`、`_clamp`，`_build_gradebook`（164–276）改为调用 `build_course_gradebook`/`course_grade_questions` 并使用统一 stats，仅保留导出过滤、列组织、格式化和文件生成。独立验收见 [R03_ACCEPTANCE_REPORT.md](R03_ACCEPTANCE_REPORT.md)。

#### R-04（P1，已关闭/已冻结）M04/M05 的 AQV 级联有两份实现，且函数位置与声明 Owner 不一致

- **涉及模块**：M04、M05（联动 M06/M09）。
- **文件/函数**：`modules/questions/service.py::apply_question_version_to_published_assignments`；`modules/questions/router.py::publish_question_version`；`modules/assignments/router.py::update_assignment_question`。
- **审查时设计**：文档把 AQV 变更（新建版本、切 current、失效旧会话、入队重判）归 M05，把发布事务发起归 M04；审查时 M05-owned 函数放在 M04 目录，并且 M05 router 中还有一份自己的实现。
- **审查时代码证据**：`publish_question_version` L620–L646 修改 QV 状态并调用 apply 函数后提交；`questions/service.py` L64–L135 新建 `AssignmentQuestionVersion`、切 `AssignmentQuestion.current_version_id`、调用 `invalidate_question_sessions`、`enqueue_auto_regrade`。`assignments/router.py::update_assignment_question` L496–L552 也直接构造 `AssignmentQuestionVersion`（L537–L549）、调用 `invalidate_question_sessions` 与 `enqueue_auto_regrade`（L550–L552）。两者共享业务不变量但无共享命令。
- **严重程度**：P1。
- **修改建议**：由 M05 建立唯一的 AQV 级联命令（例如“创建新版本并应用副作用”），M04 的发布流程通过公开命令调用，M05 的更新路由也调用同一个命令；M04 可以继续是 `publish_question_version` 的事务协调者，但不应在 M04 文件内维护 M05 业务实现。若不迁移函数，至少要把 Owner 改为实际代码所属并消除 M05 中的重复逻辑；推荐前者以保持版本链的唯一规则实现。

**后续处置（已关闭，R-04 正式冻结）**：新增 M05 `modules/assignments/service.py`，提供 `create_assignment_question_version`（23–64）和 `apply_question_version_to_published_assignments`（67–126），为唯一 Published AQV 级联实现；M04 `questions/service.py` 删除旧 apply，只保留 M04 `refresh_question_status`/`_require_question_version`/`_remove_temp_file`，M04 `questions/router.py::publish_question_version` 只导入并调用 M05 apply。M05 `update_assignment_question` 的 published 分支调用 `create_assignment_question_version`，保留 trigger（QV 变化 `question_change`；仅满分变化 `max_score_change`）、AQV 创建/current 切换、M06 invalidate、M09 enqueue、响应/审计、AQ 行锁和提交；draft 分支原位更新、不创建新 AQV、不切换 current、不创建 RegradeBatch/auto_regrade GradeRun、不调用 `invalidate_question_sessions`、不改 session/ticket、响应/审计 `invalidatedSessions=0`。第一次验收 FAIL 的 P1-01 已由修复提交 `570cc44c` 解决，第二次独立验收 PASS，冻结记录见 [R04_FREEZE_RECORD.md](R04_FREEZE_RECORD.md)、[R04_SECOND_ACCEPTANCE_REPORT.md](R04_SECOND_ACCEPTANCE_REPORT.md)。

#### R-05（P1，已关闭/已冻结）M12 fence 直接实现 M06/M09 的状态转移

- **涉及模块**：M06、M09、M12。
- **文件/函数**：`services/api/app/services/node_scheduler.py::set_node_fence`。
- **审查时设计**：M12 拥有 NodeFence/generation 和 fence 协调；fence 需要使旧会话/实例失效并取消非终态判分任务。文档将其列为 TX-04 的显式例外，同时仍宣称 M06/M09 拥有对应状态机。
- **审查时代码证据**：`node_scheduler.py` L159–L176 遍历 `LabSession`，直接设 `status="terminated"`、`updated_at`、调用 `clear_terminal_ticket`；L178–L185 直接设 `SandboxInstance.status="stopped"`；L191–L208 锁定并直接改 `GradeRun.status="cancelled"`、`error_code="node_fenced"`、`finished_at`、清空 lease。这些字段正是 M06/M09 的运行时/判分状态机字段。
- **严重程度**：P1。
- **修改建议**：保留 M12 为跨模块 fence 协调者和唯一事务提交者，但由 M06 提供 `invalidate_sessions_for_fence(db, node_id, now)`、由 M09 提供 `cancel_runs_for_fence(db, node_id, now)` 一类的同事务领域命令；M12 只更新 NodeFence 并调用两个命令。若为并发锁/原子性需要都在同一事务内完成，命令不得切新事务。禁止两个模块分别解释 `cancelled/terminated` 的字段组合。

**后续处置（已关闭，R-05 正式冻结）**：新增 M06 `modules/sessions/fence_service.py::terminate_sessions_for_node_fence`（15–58），处理 ACTIVE 会话的 best-effort `stop_sandbox`、标记 terminated、更新 `updated_at`、清 ticket，并将 creating/running/stopped 的 `SandboxInstance` 标记 stopped；无 commit/rollback，不导入 `sessions.service`/`node_scheduler`。M09 `services/regrade_service.py::cancel_unfinished_runs_for_node_fence`（98–125）按 id 升序锁定 queued/preparing/running 的 `GradeRun`，设置 cancelled/node_fenced/finished_at、清 lease；不 commit、不改 NodeFence。M12 `services/node_scheduler.py::set_node_fence`（138–180）先锁 NodeFence/generation，fenced=true 时调用上述 M06/M09 命令，最后 audit + 唯一 commit；unfence 不调用状态命令。冻结记录见 [R05_FREEZE_RECORD.md](R05_FREEZE_RECORD.md)、验收见 [R05_ACCEPTANCE_REPORT.md](R05_ACCEPTANCE_REPORT.md)。

#### R-06（P2）M09 Worker 直接更新 M08 的 Submission 当前指针

- **涉及模块**：M08、M09。
- **文件/函数**：`services/api/app/worker.py::process_run`。
- **当前设计**：Submission 归 M08；当前指针的替换规则需要判分终态/版本信息，文档把它列为 M08 授权 M09 更新的例外。
- **代码证据**：`worker.py` L647–L663 在终态事务中检查当前 AQ 版本，更新旧 run `superseded_by`，并设置 `submission.current_grade_run_id = run.id`；`db.commit()` 在 L698。
- **严重程度**：P2（窄范围、受锁保护、文档已披露；不等于可任意扩散）。
- **修改建议**：M08 提供 `replace_current_grade_run(db, submission, run, now)`（同事务、不 commit）供 M09 终态事务调用；或在模块契约中正式把“current pointer 只能由 M09 的判分事务按 M08 规则替换”列为共享写协议并增加专门回归。前一种更能维持 M08 单一 Owner。

#### R-07（P2）事务协调者/提交方标注与代码不一致

- **涉及模块**：M08、M09、M04、M05（文档层）。
- **文件/位置**：`MODULE_BOUNDARIES.md` TX-02 L284、TX-05 L287、B-05 L321；代码 `modules/grading/service.py::create_initial_grade_run`、`modules/submissions/router.py::submit`、`modules/questions/router.py::publish_question_version`。
- **审查时设计/文档**：TX-02 的“协调者（提交方）”列为“M09（由 M08 在 TX-01 中调用）”；但 `create_initial_grade_run` 只 `db.add`/`db.flush`，没有 commit，实际提交方是 M08 的 `submit` L136。TX-05 表说发布事务由 M04 发起，但 B-05 又写“事务协调方需明确（当前为发布入口事务）”，对同一事务给出模糊表述。
- **严重程度**：P2（文档准确性/职责判断；不改变代码运行路径，但会误导后续 Agent）。
- **修改建议**：明确区分“业务命令 Owner”和“事务提交协调者”：TX-02 的命令 Owner M09、协调/提交者 M08；TX-05 的协调/提交者 M04、AQV 业务命令 Owner M05。统一 B-05 与 TX-05 的措辞，避免后续 Agent 把 M09 当提交方或另建提交点。

**后续处置（文档已同步）**：本次六份文档统一同步已把 TX-02 明确为“M08 协调并提交；M09 提供不提交命令”，TX-05 明确为“M04 发起并提交；M05 `assignments/service.py` 唯一命令”，B-05 标注为 R-04 已关闭；[MODULE_BOUNDARIES.md](MODULE_BOUNDARIES.md) 不再使用模糊的“事务协调方需明确”表述。R-07 的文档不一致已消除，无需代码修复。

#### R-08（P2）O01 运维脚本直接写/删业务数据，超出普通“只读运维”边界

- **涉及模块**：O01、M00、M07、M08、M09。
- **文件/函数/脚本**：`ops/backup/gc_snapshots.sh`；`ops/b-node/worker-b-grants.sql`；另工具链镜像/root grader 验证脚本涉及 M09 运行契约。
- **当前设计**：O01 不拥有业务表，但 O01 的定时 GC 直接 DELETE `workspace_snapshots`、`snapshot_blobs`、`idempotency_records` 及磁盘文件；B 节点 SQL 直接 GRANT 表/列读取和写入权限。文档将它们列为 Shared/数据 Owner 规则，但代码没有调用业务模块的 GC/保留命令。
- **代码证据**：`gc_snapshots.sh` L12–L17 DELETE `workspace_snapshots`、L24–L39 DELETE `idempotency_records`、L42–L67 DELETE `snapshot_blobs` 并删 A/B 文件；`worker-b-grants.sql` L6–L22 直接 GRANT SELECT/INSERT/UPDATE/DELETE 到业务表/列。
- **严重程度**：P2（运维特权例外，风险集中在数据保留/删除与最小权限）。
- **修改建议**：把保留/GC 规则和删除命令显式登记为 M00/M07/M08 的维护领域命令（可在运维脚本中调用），或由数据 Owner 会签规则、版本化并在测试库验证；`worker-b-grants.sql` 的列级写权限变更必须由对应实体 Owner 审批，不在 O01 内部独立扩大；保留现状时将其作为跨模块特权操作，不用“Owner 唯一写入”表述。

#### R-09（P2）M03 职责内聚度偏弱，包含三个不同消费者/生命周期子域

- **涉及模块**：M03。
- **文件/函数**：`services/api/app/env_profiles.py`；`modules/administration/router.py` L208–L303（环境档案）、L307–L350（平台设置）、L362–L452（概览）；`modules/administration/service.py` L80–L149。
- **当前设计**：环境档案是 M04/M06/M09 创建会话/题目版本/判分镜像的运行时输入；平台设置只在管理 API 读写；管理概览是跨 M02–M09 的只读报表。
- **代码证据**：`env_profiles.py` 的 profile snapshot/resolve 被 M04/M06/M09 消费；全仓检索 `PlatformSetting` 只在 models/administration 管理读写中出现，没有业务运行时读取；`admin_overview` 直接查询 User/Course/Question/Assignment/Submission/GradeRun/LabSession/SnapshotBlob 等并调用 M12 节点视图。
- **严重程度**：P2（模块可工作，但独立审计/多个 Agent 并行时变更频率与测试面不同）。
- **修改建议**：保留 M03 名称不改也可，但内部明确三个子域并分别定义接口/验收：运行时环境档案（配置提供者）、平台设置（管理配置；若未来成为功能开关，需指定业务消费 Owner）、管理概览（严格只读读模型）。若未来增长，优先拆出概览读模型而不是让它成为跨域聚合写服务。

#### R-10（P2）F03 单模块覆盖教师/管理员几乎全部业务页面，限制多 Agent 并行

- **涉及模块**：F03（消费者 M01–M12）。
- **文件/函数/组件**：`ConsoleApp.tsx`（后台路由/菜单）、`ConsolePages.tsx`（3875 行，DashboardPage/UsersPage/CoursesPage/ConfigPage/ProfilesPage/NodesPage/Question*Page/Experiment*Page/SubmissionsPage/AppealsPage/GradesPage/ExportsPage）、`TeacherWorkspace.tsx`（2145 行，题库/作业/提交面板）、`TeacherGovernance.tsx`（922 行，申诉/成绩/导出面板）。
- **当前设计**：F03 是教师+管理员全部后台的唯一 Owner；页面与 M01–M12 的对应在总览 3.2 已列，但同一 UI 模块承载多个后端域。
- **代码证据**：`ConsolePages.tsx` 超过 3800 行并同时实现用户、课程、配置、题库、实验、治理页面；`ConsoleApp.tsx` 的菜单/路由把它们聚于同一后台；`ConsolePages.tsx` L19–L29 直接复用 `TeacherWorkspace`/`TeacherGovernance` 的面板。多个 AI Agent 若分别开发题库/实验/成绩/系统管理页面，必须在同一模块/文件协调。
- **严重程度**：P2（功能边界可理解，但 UI 并行效率和冲突风险高，不是数据正确性问题）。
- **修改建议**：不要求本轮重新编号 18 模块；可在 F03 内按页面域拆分独立文件/工作包并指定子 Owner（题库与实验、成绩与申诉/导出、系统管理/节点、公共壳/组件），或未来把 F03 拆成多个前端子模块。当前至少不能把 F03 作为一个 Agent 独占的大任务并行分派给多个无协调的 Agent。

#### R-11（P3）M13 是预留槽位而非当前可交付模块，分类需更明确

- **涉及模块**：M13、F02。
- **文件/函数**：`apps/web/src/ExperimentWorkspace.tsx::assistantReply` L552–L701；演示 UI L1058、L1296、L1375、L1527；未发现 `services/` 下的 AI 模块/模型依赖/SSE/AI 服务。
- **当前设计**：总览把 M13 列为“后端/平台（待实现）”，但当前唯一实现是 F02 的前端规则模拟；M13 没有后端接口、数据实体、部署单元或独立验收面。
- **严重程度**：P3（预留方向合理，问题在分类/验收口径，不是现有运行时错误）。
- **修改建议**：保留 M13 作为未来槽位，但明确“当前可交付模块 = 17 个（M00–M12、F01–F03、O01）”；M13 的当前演示 UI 继续归 F02 展示域，不把 `assistantReply` 当作后端 AI 已实现证据。未来 M13 启动前需单独批准服务端 API/数据/安全契约、上下文裁剪、模型调用与独立验收标准。

#### R-12（P3）AuditLog 直接 ORM 写入破坏审计写入统一性

- **涉及模块**：M00、M04、M06、M11。
- **文件/函数**：`question_import.py` 直接构造 `AuditLog`；`exports.py::process_export_job` 直接构造 `AuditLog`；`worker.py::audit_session`/`claim_export_job` 直接构造 `AuditLog`；其余模块多通过 `shared/audit.py::audit`。
- **当前设计**：`AuditLog` 数据 Owner M00，`audit()` 是公共写入口；文档 B-17 已承认为现状例外。
- **严重程度**：P3（审计语义/表结构仍集中，属于代码组织与一致性风险；不直接改变业务事实）。
- **修改建议**：后续统一通过 `shared.audit.audit()`；若直接写入有性能/批次差异，将差异纳入 M00 审计契约而不是保持隐性第二套写入；审计表字段/语义变化仍由 M00 批准。

#### R-13（P3）数据所有权总表遗漏 bootstrap 写入路径

- **涉及模块**：M00、M01、M02（文档层）。
- **文件/函数**：`services/api/app/bootstrap.py::ensure_role`、`ensure_user`、`ensure_role_for_user`、`ensure_enrollment`、`main`。
- **当前设计**：总览/边界将 Role/User/UserRole 归 M01、Course/Enrollment 归 M02；TX-11 说明 bootstrap 协调 M01/M02 写入，但数据所有权总表对 `Course`/`Enrollment` 的写入列未标 bootstrap，`User`/`UserRole` 也未完整统一表述。
- **代码证据**：`bootstrap.py` L17 建 Role、L27 建 User、L41 建 UserRole、L49 建 Enrollment、L77 建 Course，均在 bootstrap 事务中。
- **严重程度**：P3（一次性部署引导，且 TX-11 已部分披露；文档完整性不足）。
- **修改建议**：在数据表写入列明确“仅 bootstrap 可经 M00 部署引导流程写”；更严格则由 M01/M02 提供 bootstrap 初始化命令，由 M00 只编排；保持业务 Owner 仍为 M01/M02。

#### R-14（P3）M01 密码重置显式读取 M02 Enrollment 并内嵌教师范围规则

- **涉及模块**：M01、M02。
- **文件/函数**：`services/api/app/modules/auth/router.py::reset_user_password`。
- **当前设计**：M01 负责谁可以重置学生密码；实际判断教师是否与目标学生共享课程时直接查询 M02 的 `Enrollment`，未调用 M02 的课程访问 helper。
- **代码证据**：`auth/router.py` L486–L504：查询教师所授 `Enrollment.course_id`，再查目标学生的共享课程；无 M02 课程关系服务调用。文档 L42 将其列为现状注意。
- **严重程度**：P3（只读耦合、无数据写入；但课程关系规则不应在 M01 内形成第二份实现）。
- **修改建议**：M02 提供只读授权查询（如 `teacher_shares_course_with_student`），M01 调用并保留账号安全事务/审计；或把“账号重置的学生范围”正式定义为 M01 的账号治理规则并同步数据/访问契约，避免以后两处规则漂移。

## 6. 跨模块事务问题

### 6.1 逐事务核对

> 下表是 **9a735f53 审查时** 的逐事务证据；R-01～R-05 的当前最终归属与 TX-04/TX-05/TX-06/TX-13 的更新表述见 [MODULE_BOUNDARIES.md](MODULE_BOUNDARIES.md)。

| 事务 | 文档中的协调者（审查时） | 审查时实际提交/写入证据 | 审查时结果 |
|---|---|---|---|
| TX-01 提交受理 | M08 | `submissions/router.py::submit` L90–L136：快照外部生成→写 Snapshot/Submission/初始 GradeRun→`db.commit()` | 提交协调者唯一（M08）；但 M08 直接写 M06 Workspace 用量和 M07 Snapshot 引用，见 R-02 |
| TX-02 初始 GradeRun 入队 | 文档写 M09（由 M08 调用） | `create_initial_grade_run`（`grading/service.py` L32–L67）无 commit，只 `add/flush`；实际提交是 M08 `submit` L136 | **协调者标注不准确**，见 R-07；命令归 M09、提交归 M08 |
| TX-03 判分终态 | M09 | `worker.py::process_run` L425–L714 在最终锁事务写 TestResult/GradeEvent/run，并在 L657–L663 写 Submission current，L698 commit | 单一提交事务成立；但直接改 M08 Submission 指针是已披露例外（R-06） |
| TX-04 fence | M12 | `node_scheduler.py::set_node_fence` L143–L224 锁 NodeFence 后直接改 LabSession/SandboxInstance/GradeRun，L224 commit | 协调者唯一 M12；但直接实现 M06/M09 状态转移（R-05） |
| TX-05 题目发布应用到作业 | 文档 TX-05 表写 M04 发起；B-05 又说协调方需明确 | `publish_question_version` L620–L646 调用 M05-owned apply（位于 M04 服务文件），最终 L646 commit | 实际事务提交者 M04；文档表述不一致（R-07）；AQV 级联与 M05 更新重复（R-04） |
| TX-06 修改已发布作业题 | M05 | `assignments/router.py::update_assignment_question` L496–L575 写 AQV/current，调用 M06/M09 命令，最后 commit | 协调者 M05 清楚；与 TX-05 共用业务规则但不共用实现（R-04） |
| TX-07 申诉处理并重判 | M10 | `appeals/router.py::resolve_appeal` L137–L163 调用 M09 `enqueue_manual_regrade`，写 Appeal 状态后 commit | 协调者 M10 清楚；M09 命令不自行提交 |
| TX-08 重判批次/重试 | M09 | `services/regrade_service.py::enqueue_auto_regrade`/`enqueue_manual_regrade` 只 add/flush；实际提交在调用方/M09 batch retry handler `grading/router.py` L435–L538 | 业务命令 Owner M09 清楚；提交位置按调用场景由 M05/M10/M09 各自持有，需在接口契约中明确“不 commit” |
| TX-09 登出/改密/重置 | M01 | `auth/router.py::reset_user_password` L507–L525 与 logout handlers 修改 auth 状态并调用 M06 `terminate_user_sessions`/`disconnect...`，最后 commit | M01 协调者清楚；M06 实际终止外部容器/WS，属于必要命令边界；无直接写 M06 状态 |
| TX-10 会话创建/恢复/结束 | M06 | `sessions/service.py::launch_or_resume_session` L159–L309：M12 预约、flush/写 Workspace/LabSession/SandboxInstance、创建容器、commit | M06 协调者清楚；预约/工作区准备为跨模块调用/外部副作用，不能当作 DB 事务；与 M07 的边界需保留 |
| TX-11 bootstrap | M00 | `bootstrap.py` 创 Role/User/UserRole/Enrollment/Course 后 commit | 一次性部署事务，协调者 M00 清楚；但直接写 M01/M02 实体应在数据表说明（R-13） |
| TX-12 导出与 GC | M11 / O01 | M11 导出只读源表写 ExportJob；O01 `gc_snapshots.sh` 直接 DELETE/删除文件 | 导出无源表写、协调清楚；O01 GC 是尚未收回数据 Owner 的特权直接写（R-08） |

### 6.2 总体判断

- **核心业务事务基本有唯一提交者**：M08（提交）、M09（判分终态）、M12（fence）、M04（题目发布）、M05（作业题更新）、M10（申诉/调分）、M06（会话）、M11（导出）。
- **R-01～R-05 的“协调者直接写谁的状态机/规则重复”问题已收口**：R-01 M01 账号命令、R-02 M06 用量命令与 M08 `WorkspaceSnapshot` 自有、R-03 M10 唯一成绩规则/M11 消费、R-04 M05 唯一 AQV 级联、R-05 M06/M09 fence 命令；R-05 由 M12 作为唯一协调者/提交者调用命令，不再直接改状态。R-07 的文档协调者标注已随本次同步澄清。
- **仍保留的边界问题不是 P1**：R-06（M09 Worker 写 M08 current 指针）是 P2 窄例外；R-08（O01 特权数据操作）、R-12（AuditLog 直接写入）、R-13（bootstrap 写入清单）等为 P2/P3，需按后续审计/人工接受处理。
- **不能为追求无共享事务而拆成分布式事务**：课程/题目/作业/提交/成绩链路内保持同一 PostgreSQL 事务和固定锁序是合理的；R-01～R-05 已通过同事务领域命令/读模型收口，而不是新建消息队列或服务。

## 7. 高风险边界

> 以下风险域仍成立，但 R-01～R-05 对应的 P1 已关闭并冻结；仅保留的 P2/P3 继续按原文后续处理。

1. **M01/M02 账号与选课的交叉（R-01 已关闭；R-14 仍为 P3）**：R-01 已通过 M01 账号命令/M02 名册事务收口；R-14 的密码重置仍直接读 Enrollment，作为 P3 访问规则耦合继续处理。
2. **M06/M07/M08 会话、工作区与提交快照（R-02 已关闭）**：R-02 后 M06 维护 `Workspace.used_bytes`、M08 自有 `WorkspaceSnapshot`、M07 负责 `SnapshotBlob`/捕获；领域命令已补齐，后续只需保持该边界。
3. **M04/M05 题目版本→作业题版本（R-04 已关闭）**：唯一 AQV 级联已迁入 M05 `assignments/service.py`，M04 发布只调用命令，M05 published 分支调用同一 helper、draft 不触发失效/重判；历史双实现已删除。
4. **M08/M09 提交→判分（R-06 仍为 P2）**：同步受理/异步判分分离正确；M09 Worker 写 Submission current 指针仍是窄例外，需决定改为 M08 同事务命令或正式共享写协议。
5. **M06/M09/M12 fence 状态机（R-05 已关闭）**：M12 保留 NodeFence/generation 和唯一提交者，但状态变更已通过 M06 `fence_service` 与 M09 `cancel_unfinished_runs_for_node_fence` 命令执行；后续不得直接扩展 M06/M09 状态字段。
6. **M10/M11 成绩口径（R-03 已关闭）**：M10 是唯一规则实现，M11 消费统一读模型；历史第二套 `_active_questions/_submission_stats/_clamp` 已删除，后续变更只改 M10 并回归 M11。
7. **M02/M01 数据所有权与审计/运维特权（R-01 已关闭；R-08/R-12 仍为 P2/P3）**：账号写入已通过 M01 命令收口；O01 特权 GC/DB 授权和 AuditLog 直接写入仍需按各自 P2/P3 处理。
8. **共享大文件/部署单元混合（非模块划分失败）**：`models.py`、`worker.py`、`services/agent/app.py`、`ConsolePages.tsx` 等承载多模块代码；函数级归属表已识别，但这意味着“模块独立”不等于“文件可同时并行修改”。需按文件主责/函数区串行协调，尤其 `agent/app.py` 跨 M06/M07/M09/M12、`worker.py` 跨 M00/M06/M09/M11/M12、F03 前端单文件跨多页面。
9. **M03 与 F03 的协作半径（R-09/R-10）**：M03 同时是运行时配置提供者和跨域报表、F03 同时覆盖教师/管理员所有页面；这两块在多个 Agent 并行时容易成为集成/审阅瓶颈，应在工作包/文件级拆分前不授予两个 Agent 同范围并发修改。

## 8. 必须修改的问题

### 8.1 进入多模块独立实施/多 Agent 并行前的 P1 前置条件（当前均已满足）

1. **R-01（已完成并冻结）**：M01 `modules/auth/service.py` 提供账号供应/显示名更新命令；M02 `courses/router.py::import_roster` 只调用命令，保留 CSV/冲突/Enrollment/审计/提交。见 [R01_ACCEPTANCE_REPORT.md](R01_ACCEPTANCE_REPORT.md)。
2. **R-02（已完成并冻结）**：`Workspace.used_bytes` 经 M06 `record_workspace_snapshot_usage` 命令维护；`WorkspaceSnapshot` Owner 纠正为 M08 并由 M08 `submit` 创建；M07 保留 `SnapshotBlob`/`store_snapshot_blob`。见 [R02_ACCEPTANCE_REPORT.md](R02_ACCEPTANCE_REPORT.md)。
3. **R-03（已完成并冻结）**：M10 `modules/grading/service.py` 唯一实现 best/统计/调分/截断，M11 `exports.py` 只消费 M10 读模型并负责导出范围/列/格式/文件。见 [R03_ACCEPTANCE_REPORT.md](R03_ACCEPTANCE_REPORT.md)。
4. **R-04（已完成，第二次验收 PASS，正式冻结）**：M05 `modules/assignments/service.py` 唯一 AQV 级联；M04 发布调用命令；M05 published 分支调用同一 helper，draft 不失效/不重判/`invalidatedSessions=0`。见 [R04_SECOND_ACCEPTANCE_REPORT.md](R04_SECOND_ACCEPTANCE_REPORT.md)、[R04_FREEZE_RECORD.md](R04_FREEZE_RECORD.md)。
5. **R-05（已完成，正式冻结）**：M12 仍为 fence 唯一协调者/提交者，通过 M06 `fence_service` 与 M09 `cancel_unfinished_runs_for_node_fence` 同事务命令改变状态，不直接写字段。见 [R05_ACCEPTANCE_REPORT.md](R05_ACCEPTANCE_REPORT.md)、[R05_FREEZE_RECORD.md](R05_FREEZE_RECORD.md)。

### 8.2 必须同步修正的文档/协调项（不一定先改代码）

- **R-07（本次文档同步已处理）**：`MODULE_BOUNDARIES.md` TX-02 已明确“M08 协调并提交、M09 提供不提交命令”，TX-05 已明确“M04 发起并提交、M05 命令写 AQV”，B-05 已标注 R-04 关闭；R-07 的文档不一致已消除，无需代码修复。
- **R-13**：补全 bootstrap 对 Role/User/UserRole/Course/Enrollment 的写入路径，或在代码上收口为 M01/M02 初始化命令；数据所有权表不能遗漏实际写入者。
- **R-06**：在 R-05/R-02 收口时一并决定 Worker 当前指针的正式协议（M08 命令或经批准的共享状态机写契约）；不能既写“M08 唯一 Owner”又长期允许 M09 无契约直接写。

### 8.3 非阻塞但需排期的 P2/P3

- R-06（M09 Worker 写 M08 current 指针）、R-08（O01 特权运维 SQL）、R-09（M03 内部子域）、R-10（F03 前端并行瓶颈）、R-11（M13 预留口径）、R-12（AuditLog 直接写入）、R-13（bootstrap 写入清单）、R-14（密码重置对 M02 的隐式读取）应进入对应模块审计/整改计划或形成人工接受的明确例外。

## 9. 可以保留的设计

1. **保留 18 个逻辑名称与模块编号作为审查基线**（其中 17 个当前已实现方向，M13 预留槽位）。不需要因上述边界问题立即改成微服务或重新编号；P1 主要是收口/归属修正。
2. **保留 M06 会话与 M07 文件/快照的分离，并由 M08 拥有提交快照引用**：会话状态机、容器生命周期与文件内容/一致快照是不同数据与事务责任，合在一起会让运行时和存储一致性更难独立测试；R-02 已通过 M06 `record_workspace_snapshot_usage`、M08 `WorkspaceSnapshot`、M07 `store_snapshot_blob` 补齐命令边界，应继续保持。
3. **保留 M08 提交受理与 M09 判分执行的分离**：同步“接受提交”与异步“判分/重判”是不同事务时间尺度；不能为了让 current 指针只归一方而合并成一个大模块，推荐用同事务领域命令收口。
4. **保留 M10 成绩治理与 M11 导出的分离**：导出是异步文件生成，成绩规则是教学治理；R-03 已统一规则实现与读模型，M11 只消费，两者分离有利于权限/审计和文件生成独立测试。
5. **保留 M04 题库版本与 M05 作业版本分离**：QuestionVersion 与 AssignmentQuestionVersion 是不同版本链；R-04 已删除重复级联并把唯一实现放入 M05 `assignments/service.py`，拆分本身正确。
6. **保留 M12 的 NodeFence/generation 与 Agent 网关**：节点隔离纪元应集中在执行面管理层；R-05 已把对其他模块状态的写入改为同事务领域命令，分离和命令边界均应保持。
7. **保留 M00 作为共享技术内核/组合根**：配置、DB、异常、审计、通用幂等作为基础设施不承载业务状态机；`main.py` 装配所有模块是合理组合根，不应拆成新的业务服务。
8. **保留 M03 的管理概览为只读读模型**：允许跨域统计，但不得让 M03 成为业务写/聚合服务；环境档案与平台设置的内部子域可分任务/验收（R-09）。
9. **保留 M13 作为未来 AI 预留**：其产品/安全边界（受控上下文、不读 private、不写代码、不操作沙箱、不触发判分）方向合理；当前不计入已实现模块（R-11）。
10. **不需要新增的抽象**：不建议为了消除跨模块读取而引入全新 Repository/Event Bus/分布式 saga。当前共享 ORM 的只读查询（如 M03 概览、M10 读成绩、M11 导出）属于合理读模型；真正需要的是数据 Owner 对写入的唯一性和同事务命令。大文件函数级归属、包目录与模块名不完全一致属于代码组织/协作问题，不是模块划分失败。

## 10. 最终是否批准当前模块划分

### 审查时最终裁定（2026-12-29，历史）：**有条件通过**

**当前处置结论（2027-01-02）：P1 前置条件已满足，可进入 18 模块独立只读审计。** R-01～R-05 已全部完成、独立验收通过并冻结，R-04 的第一次 FAIL 已由 P1-01 修复和第二次 PASS 关闭；六份模块文档已同步最终归属。R-06、R-08～R-14 等 P2/P3 仍需按 [MODULE_WORK_PLAN.md](MODULE_WORK_PLAN.md) 处理，当前不等于全部审查项清零。

**通过的依据：**

- 18 个逻辑名称、17 个当前已实现模块方向（M00–M12、F01–F03、O01）与业务数据流总体匹配；主要领域边界清晰。
- 35 个实体全部有明确逻辑 Owner；绝大多数归属符合业务语义；跨模块事务多数有唯一提交者/固定锁序，且没有引入不必要的运行时抽象。
- M06/M07、M08/M09、M10/M11、M04/M05 等看似细分的边界有独立的数据/事务理由，不应因存在耦合就合并成单体大模块。
- M13 被明确标为预留且未虚构后端实现；前端按用户旅程拆分总体合理。

**不无条件通过的依据：**

- **审查时**存在 5 项 P1：M02 直接写 M01 的 User/UserRole（R-01）、M08 直接写 M06/M07 数据（R-02）、M11 复制 M10 成绩规则（R-03）、M04/M05 AQV 级联双重实现（R-04）、M12 fence 直接改 M06/M09 状态机（R-05）。这些当时使“唯一数据所有权/单一业务规则实现”只是文档目标；**当前五项均已关闭并冻结，已可作为代码事实和后续审计基线**。
- 审查时存在事务文档与代码不一致（R-07）、O01 直接数据维护（R-08）、M03/F03 内聚/并行瓶颈（R-09/R-10）等 P2。R-07 文档标注已随本次同步修正；R-08/R-09/R-10 等仍需后续明确接受/收口。
- 本报告仅静态核对，未运行任何业务测试、迁移或服务；运行时并发/故障路径不在本次批准范围内。

**批准适用范围：**

- 可作为后续**只读模块审计**和按模块拆分责任范围的基线。
- 可作为继续制定代码整改/接口收口的基线，但不得以本报告为“所有模块已独立、可无协调并行开发”的证明。
- R-01–R-05 已收口并冻结，当前可进入 18 模块独立只读审计；R-07 文档标注已修正。后续若要授予多个 AI Agent 对相关模块的并行**修改**权，仍需按 [MODULE_WORK_PLAN.md](MODULE_WORK_PLAN.md) 处理 R-06/R-08/R-13 等 P2/P3 的明确接受/排期，并按共享文件/冻结变更协议协调；P1 冻结不自动等于所有模块可无协调并行修改。

**待确认事项（审查时列表中的第 1、2 项已由 R-01/R-02 关闭；以下为仍待事项）：**

1. M03 `PlatformSetting` 是否未来承担运行时功能开关；若有，需要明确其业务解释/消费模块。
2. M03 是否拆出管理概览、F03 是否拆成多个前端子模块：属于后续演进决策，不要求本轮重划。
3. M13 真实 AI 服务何时启动、由谁审批接口/数据/安全边界。
4. O01 的特权 GC/DB 授权是否维持现状并作为正式例外，还是由数据 Owner 提供统一维护命令；需人工运维/数据 Owner 确认。
5. R-06（M09 Worker 写 M08 current 指针）是改为 M08 同事务命令，还是正式作为受控共享写协议继续保留；需人工架构/数据 Owner 确认。
