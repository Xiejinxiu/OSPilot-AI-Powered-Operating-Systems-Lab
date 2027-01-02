# OSPilot 模块实施计划

> 原计划基线：`M2` / `9a735f535daa0129a98bc11bfda146acf83940844`（2026-12-28）。
>
> 当前同步基线：`M2` / `0618e0902fc42c46ef17ed381b2244613e9141b3`（`docs(assignments): record R-04 formal freeze`）；同步日期：2027-01-02。
>
> 当前状态：R-01～R-05 均已实现、独立验收通过并冻结；没有剩余待实施 P1。18 模块独立审计尚未开始；P2/P3 仍按本计划后续处理。本文保留模块审计/修复/验收顺序，作为 P1 收口之后的工作计划；文中“审计”仍指按模块边界独立审查，不预设问题结论。

## 0. 当前状态与 P1 收口

| 项目 | 当前状态 | 证据/说明 |
|---|---|---|
| R-01 名册导入直接写 M01 账号 | 已完成、独立验收通过、已冻结（项目负责人确认） | 验收见 [R01_ACCEPTANCE_REPORT.md](R01_ACCEPTANCE_REPORT.md)；最终实现为 M01 `modules/auth/service.py` 命令 + M02 `courses/router.py::import_roster` 调用 |
| R-02 M08 直接写 M06/M07 数据 | 已完成、独立验收通过、已冻结（项目负责人确认） | 验收见 [R02_ACCEPTANCE_REPORT.md](R02_ACCEPTANCE_REPORT.md)；最终实现为 M06 `record_workspace_snapshot_usage`、M08 提交事务、M07 `store_snapshot_blob`、`WorkspaceSnapshot` 归 M08 |
| R-03 M11 重复实现 M10 成绩规则 | 已完成、独立验收通过、已冻结（项目负责人确认） | 验收见 [R03_ACCEPTANCE_REPORT.md](R03_ACCEPTANCE_REPORT.md)；最终实现为 M10 唯一规则、M11 只消费读模型 |
| R-04 M04/M05 AQV 级联重复 | 已完成、第二次独立验收 PASS、正式冻结 | 冻结提交 `0618e0902fc42c46ef17ed381b2244613e9141b3`；第二次验收见 [R04_SECOND_ACCEPTANCE_REPORT.md](R04_SECOND_ACCEPTANCE_REPORT.md)，冻结见 [R04_FREEZE_RECORD.md](R04_FREEZE_RECORD.md)；M05 `assignments/service.py` 唯一级联，draft 不触发失效/重判 |
| R-05 M12 Fence 直接修改 M06/M09 状态 | 已完成、独立验收通过、正式冻结 | 冻结提交 `153962af5171c1a84b1582d3863eade97b52361d`；验收见 [R05_ACCEPTANCE_REPORT.md](R05_ACCEPTANCE_REPORT.md)，冻结见 [R05_FREEZE_RECORD.md](R05_FREEZE_RECORD.md)；最终实现为 M06 `modules/sessions/fence_service.py::terminate_sessions_for_node_fence`、M09 `services/regrade_service.py::cancel_unfinished_runs_for_node_fence` 同事务命令，M12 `services/node_scheduler.py::set_node_fence` 只协调/提交 |
| 18 模块独立审计 | 尚未开始 | 本次只做六份模块文档同步；后续按 A0–A6 计划执行 |
| P2/P3 | 未全部关闭 | R-07 的事务协调者文档标注已随本次同步澄清；R-06、R-08、R-09、R-10、R-11、R-12、R-13、R-14 等仍按后续审计/整改或人工例外处理 |

> R-04/R-05 的正式冻结记录和当前 HEAD 构成新的文档基线。P1 冻结不是全部模块契约冻结；本计划的 FR-* 模块合同冻结仍需按后续审计结果和人工决策推进。

## 1. 计划目标与硬约束

1. 先固定模块、数据所有权和共享文件协议，再开始任何模块级修改。
2. 有强依赖的模块不同时修复；共享文件、共享事务、共享状态机不得由两个 AI Agent 同时改。
3. 审计（只读）可以并行；修复（写代码）必须按门禁串行或明确并行对。
4. 任何跨模块/共享/Frozen 修改必须有申请、Owner 确认、影响分析和回归计划，详见 [CHANGE_COORDINATION.md](CHANGE_COORDINATION.md)。
5. 每次修改前记录真实 Git 分支/HEAD/工作区状态；不覆盖、清理或回滚其他人的未提交修改。
6. 本轮之后若真实 AI 接入未获人工批准，M13 只能继续保持演示/预留状态，不得在修复阶段顺带接入模型。

截至当前，上述约束继续适用于后续审计和 P2/P3 整改；已冻结的 R-01～R-05 不属于 WP-F0～WP-F8 的待修复项，不得作为普通修复工作包重新实现。

## 2. 推荐审计顺序（只读，可并行）

> 以下 A0–A6 和 6 个只读工作包**尚未开始**。启动时应以本组六份已同步文档、当前 HEAD `0618e090...`、R-04/R-05 冻结记录和 R-01～R-05 验收报告为输入，不得继续以 9a735f53 的旧归属作为审计前提。

### 2.1 审计波次

| 波次 | 可并行审计的模块 | 前置输入 | 建议输出 | 说明 |
|---|---|---|---|---|
| A0 | M00、O01（基线/交付契约）；同时可由一个 Agent 做全仓基线只读核对 | 本文六份文档、Git 基线 | 基线与共享文件清单、测试/部署入口索引 | 先确认谁拥有什么、哪些是 Frozen；不修改代码 |
| A1 | M01、M02、M03 | A0 的 M00 基线、共享文件表 | 认证/账号审计、课程/名册审计、配置/管理读模型审计 | M01/M02/M03 可只读并行；M01↔M02、M03↔M12 的边界在评审中联合确认；暂不改共享 `administration` |
| A2 | M04、M05、M12 | A0 基线、A1 的访问/配置结论 | 题库/版本/发布审计、作业/发布审计、节点/fence/Agent 网关审计 | 可只读并行；重点联合确认发布应用（TX-05/06）、golden 与 fence 契约；不并行修复 |
| A3 | M06、M07、M08 | A2 的版本/节点契约、A1 的访问结论 | 会话/容器/代理审计、文件/快照审计、提交/幂等审计 | 可只读并行；重点联合确认 TX-01/TX-02、generation 与文件/快照边界 |
| A4 | M09、M10、M11 | A3 的提交/快照结论、A2 的版本/fence 契约 | 判分/队列/SSE/重判审计、成绩/申诉审计、导出审计 | 可只读并行；重点联合确认 TX-03/TX-07/TX-08、学生可见性、成绩口径与导出 |
| A5 | F01、F02、F03、M13（仅边界） | A1–A4 的 API/事件/可见性契约 | 前端壳与认证审计、学生工作台审计、后台审计、AI 预留边界审查 | 可只读并行；M13 只评估预留边界/演示隔离，不接入模型 |
| A6 | O01 最终交付审计、跨模块集成审计 | A0–A5 审计结果、所有提议的接口/变更 | 部署/Nginx/备份/监控/授权审计、端到端集成验收方案 | 与业务审计并行可只读进行；任何部署修改必须等对应模块门禁 |

### 2.2 审计并行规则

- 同一波次的模块可以做**只读**审计并行；不同波次也可提前只读，但不得因此提前修改代码。
- 一个 AI Agent 的只读范围可跨越波次，但不得同时修改共享文件。推荐审计工作流：
  1. Agent-A：M00 + M01 + M02 + M03（基础/访问/配置）；
  2. Agent-B：M04 + M05（题库/作业）；
  3. Agent-C：M12 + M06 + M07 + M08（执行/会话/提交）；
  4. Agent-D：M09 + M10 + M11（判分/治理/导出）；
  5. Agent-E：F01 + F02 + F03 + M13（前端与 AI 预留）；
  6. Agent-F：O01 + 集成/运维。
- 上述工作流是**审计并行建议**，不是修复并行建议；Agent-C 中的 M12 与 Agent-A 的 M01/M03 共用 `administration` 文件，只读阶段可并行，修复阶段必须按第 3 节串行。
- 每个模块审计输出至少包含：Owned 文件/函数清单、依赖输入输出、数据写入权核对、跨模块风险、建议修复项、建议回归测试、需要协调的模块；不得直接修改其他模块文件。

## 3. 推荐修复顺序（写代码，严格门禁）

### 3.1 串行修复阶段

> R-01～R-05 已完成并冻结，不是 F0～F8 的待修复内容。下表用于后续 18 模块审计发现、P2/P3 整改和新增变更；任何涉及 AQV 级联、Workspace 用量/快照、成绩规则或 fence 状态机的改动，必须先按冻结边界回归，不能在普通阶段中重写 R-01～R-05 的已冻结实现。

| 阶段 | 修复范围 | 前置门禁 | 必须串行的原因 | 阶段出口 |
|---|---|---|---|---|
| F0 | M00：技术底座、models 归属、schema 基线/迁移规则、审计/idempotency 契约；必要时 M00 文档/测试基础设施 | 基线记录；确认本组模块定义 | 所有模块依赖 M00/共享模型；共享模型不能与其他模块同时改 | M00 primitives/共享文件协议冻结；数据 Owner 表生效；相关基础测试回归 |
| F1 | M01 先；M02 后（同一阶段内串行，不并行） | F0 完成；M01/M02 访问契约只读联审完成 | M01↔M02 角色/课程权限循环；`administration`/`security` 共享 | 认证/账号/课程测试与 PostgreSQL 并发测试通过；访问契约冻结 |
| F2 | M12 先；M03 后（如两者都要改 `administration`，必须严格串行） | F0；M12 节点/agent 契约与测试；M03 profile/config 审计完成 | M12↔M03 通过节点展示/概览和共享 administration；M12 generation 是后续执行基础 | NodeFence/Agent 契约、环境档案/设置契约冻结；节点/配置相关回归 |
| F3 | M04 先；M05 后（R-04 已冻结 AQV 级联；其他整改不得在两边复制级联） | F2 完成；M04/M05 发布事务契约联审、题目包/golden 接口冻结 | M04↔M05 通过 M05 `assignments/service.py` 唯一 AQV 级联和题目版本契约联动；R-04 冻结内容禁止重开；M05 命令内部调用 M06/M09 | 其他题目/作业整改与发布→作业版本→自动重判联合验收；不得破坏 R-04 冻结测试；F3 内容契约冻结 |
| F4 | M06 先；M07 后 | F2/F3 完成；M06/M07 会话/Agent 接口只读联审 | M06↔M07 共享 `agent/app.py`、会话 guard、`prepare_workspace` 和文件/快照调用 | 会话/终端/IDE/文件/快照/Agent 交互契约冻结；相关回归与联合验收 |
| F5 | M08 先；M09 后 | F2–F4 完成；M08/M09 提交/队列/current 指针契约冻结 | M08↔M09 共享初始 run 创建、Submission.current、`grading/service.py`；M09 Worker 共享 `worker.py` | 提交受理/判分/事件/重判/fence 联合验收；判分契约冻结 |
| F6 | M10 先；M11 后（R-03 已冻结统一成绩规则） | F5 完成；成绩读模型/导出合同评审完成 | R-03 后 M10 是唯一成绩规则实现，M11 只消费 `build_course_gradebook`/`build_submission_grade_stats`/`course_grade_questions`；M11 还依赖 M09 run/test 契约；M10 规则变更需 M11 回归 | 其他成绩/导出整改与四类联合验收；不得恢复导出内第二套成绩规则；报表口径冻结 |
| F7 | F01 先；F02 与 F03 可并行；M13 保持 Frozen/仅边界确认 | 后端 M04–M11 API/SSE 契约冻结；F01 API 层回归 | F01 是 F02/F03 的共享基础设施，先冻结；F02/F03 不共享业务文件，可并行 | 前端构建通过；学生工作台/后台手工或新增自动化验收；M13 未真实接入 |
| F8 | O01 部署/镜像/Nginx/备份/监控/授权更新；最终跨模块集成验收 | F0–F7 完成；所有共享文件变更已批准并合并 | 运维脚本触及业务数据、Nginx 权限、镜像/DB 授权；必须基于冻结契约 | 完整 CI、PostgreSQL 并发、grader container、部署/恢复/集成验收通过 |

### 3.2 不能并行修复的明确组合

以下任一组合不得同时由不同 AI Agent 修改：

- M00 与其他模块修改同一 `models.py`/共享契约。
- M01 与 M02（access/账号课程共享，且 M01↔M02）。
- M01 与 M06（logout/reset 终止会话、`security.py`/sessions 调用）。
- M04 与 M05（发布应用、题目版本；R-04 后统一级联在 M05 `assignments/service.py`，不得在 M04 或 M05 router 重新实现）。
- M04/M05 与 M06/M09（R-05 及 R-04 后的跨模块命令/事务联动；除非只是只读审计）。
- M06 与 M07（Agent app、工作区/session guard、C-07）。
- M06 与 M12（节点选择/fence/会话状态、C-08）。
- M08 与 M09（初始 run/current/worker/grading service、C-09）。
- M09 与 M12（NodeFence/GradeRun、Worker fence 锁、C-10）。
- M10 与 M11（M10 唯一成绩规则、M11 消费读模型与导出投影；M10 规则变更需 M11 回归，M11 不得重算）。
- F01 与 F02/F03 在 F01 基础 API 尚未冻结时。
- O01 与任何模块在运维/Nginx/授权/镜像契约尚未冻结时。
- 任何两个 Agent 同时修改同一 Shared 文件中的同一函数/区域、同一 Frozen 文件中任一内容。

### 3.3 可并行修复的范围

- **F02 与 F03**：在 F01 完成且后端 API/SSE 契约冻结后，可以并行修复；二者业务文件不重叠，当前只有对 F01 `api.ts` 的消费关系。
- **只读审计**可在任意模块并行，不受修复串行约束。
- **模块内非共享子文件**若确认不触及 Shared 文件/跨模块事务，可在该阶段门禁内并行（例如 M03 的纯 `env_profiles.py` 小改动与 M12 的纯 `capacity.py` 小改动在理论上独立），但若任务同时改 `administration` 共享文件则必须串行；建议不要以“理论独立”绕过阶段门禁。
- **F02/F03 内部页面**属于同一模块的并行工作包时，也不能同时改同一组件/同一 `api.ts`；应由 F03/F02 模块 Owner 在内部再分配文件区域。

## 4. 必须联合验收的任务

| 编号 | 联合验收对象 | 参与模块 | 联合验收条件（建议） |
|---|---|---|---|
| J-01 | 认证撤销 → 会话/容器/WebSocket 终止 | M01 + M06（+ M00 幂等敏感路径，涉及 M12 时含 fence） | 登录/刷新/登出/重置/改密流程；当前/全部会话、终端 Cookie/ticket、WS 断开与容器停止；`test_auth_*`、PostgreSQL M01 并发、终端/WS 相关回归 |
| J-02 | 课程/账号/名册并发与访问边界 | M01 + M02 + M05/M06（只读使用） | 管理员/教师/最后一名教师保护、课程状态边界、名册幂等/冲突、账号供应/回滚/显示名更新；`test_p1_r01_roster_identity`、`postgres/test_r01_roster_identity_postgres`、`test_m02_users_courses`、`postgres/test_m02_phase1_concurrency`、`test_password_reset`、`test_me_courses` |
| J-03 | 题目发布 → 作业版本 → 会话失效 → 自动重判 | M04 + M05 + M06 + M09（+ M12 golden） | R-04 后仅 M05 `assignments/service.py` 实现 AQV 级联；新题目版本发布、AQV 创建/current 切换、旧会话失效、全部 Submission 入队；golden 门槛/内容哈希；`test_p1_r04_assignment_question_version`、`postgres/test_r04_assignment_question_version_postgres`、`test_new_features`、`test_deploy_safety`、题目包/发布/重判相关测试 |
| J-04 | 修改已发布作业题/分值、draft 编辑、手动重判与重试 | M05 + M06 + M08/M09（只读/写指针） | published 新 AQV/失效/重判；draft 原位更新、不创建新 AQV/重判、session/ticket 不变、`invalidatedSessions=0`；旧 current 在重判完成前继续有效、失败保留旧 current、批次状态/重试正确；`test_p1_r04_assignment_question_version`、`postgres/test_r04_assignment_question_version_postgres`、`test_worker_current_guard`、`test_grade_appeals` |
| J-05 | 工作台会话/文件/预览 → 一致快照 → 提交 | M06 + M07 + M08 + M12 | 会话 generation/mode/gdb、文件读写/重置/编译/预览、暂停快照/清单/tar/sha/可靠副本、M06 用量命令、M08 自有 WorkspaceSnapshot、提交原子受理；`test_p1_r02_submission_boundary`、`postgres/test_r02_submission_workspace_usage_postgres`、`postgres/test_m03_p0_fence_session`、`test_snapshot_consistency`、`test_idempotency`、相关 auth/terminal 测试 |
| J-06 | 判分队列 → Worker → Grader → 事件/结果 → 当前指针 | M08 + M09 + M12（+ 题目/环境上游只读） | 领取/租约/重试/终态、generation/fence、只读快照/private 隔离、结果 schema、SSE/Last-Event-ID、current 指针；`test_p1_r05_fence_dispatch`、`postgres/test_r05_fence_commands_postgres`、`test_grader_isolation`、`test_worker_*`、`test_sse_reset`、`postgres/test_m03_p0_fence_worker/cleanup`、root grader 验证 |
| J-07 | 成绩/调分/申诉 → 重判 → 成绩单/导出 | M09 + M10 + M11 | M10 唯一成绩规则；best/同分最早、调分截断、申诉 `update/reject/regrade`、新 run 结果替换规则；M11 只消费 M10 读模型，四类导出与权限/过期；`test_p1_r03_grade_projection`、`postgres/test_r03_grade_projection_postgres`、`test_grade_appeals`、`test_gradebook_visibility`、`test_exports` |
| J-08 | 前端学生/教师/管理员 → API/SSE → 可见性投影 | F01 + F02 + F03 + 涉及的后端模块（M01–M12） | 构建通过；登录/刷新/幂等/错误提示；工作台/后台关键路径；学生隐藏 validation、教师/管理员可见性；M13 演示隔离；手工/新增自动化验收记录 |
| J-09 | 部署/镜像/授权/备份/恢复 | O01 + 所有受影响 Owner | CI（pytest、PostgreSQL 并发、grader-container）、Nginx 终端/IDE/API 路由、工具链 digest、Worker B 最小权限、快照 GC 引用安全、备份/PITR 验证 |
| J-10 | M13 真实 AI 接入（**未来，非本轮**） | M13 + F02 + M01/M04/M05/M07/M08/M09/M03 + 人工架构/安全负责人 | 需单独产品批准、数据最小化/不泄题、上下文裁剪、模型审查/拒答、配额和失败隔离；未批准前不启动 |

## 5. 模块冻结顺序（合同冻结，不等于文件全部禁用）

“冻结”指该模块/契约进入 Frozen 状态：后续改动必须走 [CHANGE_COORDINATION.md](CHANGE_COORDINATION.md) 的跨模块申请；不是在当前轮冻结全部业务代码。**R-01～R-05 已完成针对 P1 的定向冻结（R-04/R-05 有正式冻结记录），但这不等于下面 FR-* 全部模块合同已冻结。** 推荐顺序：

| 冻结顺序 | 冻结对象 | 依赖/生效范围 | 冻结前必须完成 |
|---|---|---|---|
| FR-0 | 基线、模块目录/ID、六份架构文档（已同步 R-01～R-05） | 全体 | 本文档验收；Git 基线记录；R-04/R-05 冻结记录与 P1 验收证据可追溯 |
| FR-1 | M00 技术 primitives、共享文件/数据 Owner 协议、数据库迁移规则 | 所有后端/测试/O01 | 数据所有权/迁移 owner 确认；基础测试基线 |
| FR-2 | M01/M02 认证与课程访问契约（系统角色/课程角色/撤销接口） | 所有 API/前端 | 访问联审；认证/课程/并发回归；共享 `administration`/`security` 保护规则确认 |
| FR-3 | M12 NodeFence/Agent 接口契约 + M03 环境档案/配置契约 | M04/M06/M07/M09/前端/O01 | Agent capacity/fence/节点管理验证；profile/config 契约；M12/M03 的共享 `administration` 串行完成 |
| FR-4 | M04 题目包/版本/发布门槛 + M05 作业/作业题版本/发布应用契约（R-04 AQV 子契约已冻结） | M06/M08/M09/M10/M11/F03 | 其余题目包/发布/golden/作业契约联合验收；R-04 已冻结的唯一级联与 draft 语义不得回退；`questions/service.py` 保护范围确认 |
| FR-5 | M06 会话/终端/Agent 交互运行时 + M07 文件/快照契约 | M08/M09/M12/O01/F02 | J-05/J-06 中会话/文件/快照部分联合验收；Agent 共享文件归属确认 |
| FR-6 | M08 提交/幂等/current 指针 + M09 判分/队列/事件/重判契约 | M10/M11/F02/F03 | J-06/J-07 的提交/判分部分；`worker.py`/`grading` 共享文件归属确认 |
| FR-7 | M10 成绩/申诉/治理 + M11 导出契约（R-03 唯一成绩规则/读模型子契约已冻结） | F02/F03/O01 | J-07；其余导出契约联合验收；R-03 已统一的 M10 规则与 M11 消费边界不得恢复第二套实现 |
| FR-8 | F01 HTTP/认证壳 → F02 学生工作台/F03 后台 UI（M13 预留保持 Frozen） | 用户/O01 | 前端构建与 J-08；AI 未真实接入确认 |
| FR-9 | O01 部署/运维契约（Nginx/Compose/镜像/备份/DB 授权/CI） | 全部运维 | J-09；生产变更评审/回滚方案；最终集成验收 |

> 冻结顺序建议按上表执行；若实际平台上线/安全窗口需要调整，必须由人工架构负责人重新确认依赖和回归范围，不能两个模块自行交换顺序。

## 6. 推荐 AI Agent 工作包

### 6.1 只读审计工作包（可并行）

| 工作包 | 模块范围 | 可并行对象 | 交付物 |
|---|---|---|---|
| WP-A0 | 基线 + M00 + O01 资料索引 | A1–A5（只读） | 基线/共享文件/测试/部署契约清单 |
| WP-A1 | M01 + M02 + M03 | WP-A2–A5 | 认证/课程/配置审计报告与访问/配置契约建议 |
| WP-A2 | M04 + M05 | WP-A1/A3/A4 | 题库/作业/发布事务边界与回归建议 |
| WP-A3 | M12 + M06 + M07 + M08 | WP-A1/A2/A4 | 节点/会话/文件/提交联合边界审计 |
| WP-A4 | M09 + M10 + M11 | WP-A1/A2/A3 | 判分/治理/导出联合边界审计 |
| WP-A5 | F01 + F02 + F03 + M13 边界 | 只读其他 | 前端/API/SSE 契约与 AI 预留边界审计 |

### 6.2 后续修复工作包（受门禁；不含已完成并冻结的 R-01～R-05）

> 本表用于 18 模块审计发现和 P2/P3 整改。R-01～R-05 已验收冻结，不重新列入 WP-F 的待修复内容；若后续确需变更其行为，必须另行走 [CHANGE_COORDINATION.md](CHANGE_COORDINATION.md) 的冻结变更审批。

| 工作包 | 修复内容 | 并行约束 |
|---|---|---|
| WP-F0 | M00 | 串行，所有修复前 |
| WP-F1 | M01 → M02 | 同一 Agent 串行；不与 M06/M12 同时改共享函数 |
| WP-F2 | M12 → M03 | 同一 Agent 串行；`administration` 不与 M01 冲突 |
| WP-F3 | M04 → M05 | 同一 Agent 串行；不与 M06/M09 修复同时改发布应用 |
| WP-F4 | M06 → M07 | 同一 Agent 串行；`agent/app.py` 不与 M09/M12 同时改 |
| WP-F5 | M08 → M09 | 同一 Agent 串行；`worker.py`/`grading` 与 M00/M11/M12 协调 |
| WP-F6 | M10 → M11 | 同一 Agent 串行；导出/WP-F7 不与 WP-F5/M12 同时改共享文件 |
| WP-F7 | F01 →（F02 ∥ F03）；M13 仅边界 | F02、F03 是唯一明确可并行修复对；不与后端 API 契约变更同时进行 |
| WP-F8 | O01 + 最终集成 | 最后执行，需所有门禁；不与其他修复并行改部署/授权/镜像 |

## 7. 阶段验收门禁

每个模块/阶段的“完成”至少满足：

1. **归属正确**：修改仅落在本模块 Owner 文件/函数；共享文件改动有 M00/文件主责与所有涉及 Owner 的批准记录。
2. **数据和事务一致**：未新增未登记的跨模块写入；跨域事务符合 [MODULE_BOUNDARIES.md](MODULE_BOUNDARIES.md) 的协调者和锁序；未改 Frozen 历史迁移/证据。
3. **契约稳定**：API/SSE/Agent/Grader 输入输出、错误、权限/可见性、幂等语义与依赖矩阵一致；如需变化，消费者/前端/F03/F02 已纳入联验。
4. **回归测试**：本模块最小测试集通过；涉及跨模块流程的 J-* 联合验收集通过。当前自动化由 O01 CI 执行，前端当前无自动化测试，需显式补充手工/后续测试证据。
5. **证据与审计**：记录修改文件、函数、原因、影响模块、授权/批准、测试命令/结果、回滚点；不把本文档或历史文档当作已实施修复。
6. **冻结生效**：阶段出口明确哪些契约/文件进入 Frozen；后续变更走正式变更协议。
7. **P1 冻结保护**：不得以普通 WP-F 任务重新打开 R-01～R-05；涉及被冻结文件的修改必须附冻结范围核对、基线回归和人工变更批准。R-01～R-05 的检查失败不得被“测试通过”掩盖，仍需按真实行为与边界证据验收。

## 8. 需要人工确认的架构决策

以下不由 AI Agent 自行决定，需项目架构负责人/人工负责人确认后才能进入后续变更：

1. 是否接受本方案 **18 个模块、ID/命名、M00–M13/F/O 分类**作为后续审计与责任矩阵的正式基线。
2. **已确认并冻结（R-04）**：M05 拥有 AQV 级联业务/事务语义，唯一实现位于 M05 `modules/assignments/service.py`；M04 发布路由只调用命令，M05 published 分支调用同一 helper，draft 分支原位更新且不触发失效/重判。原位于 M04 包的 apply 已删除，无需后续迁移。
3. **待确认的剩余例外**：M09 Worker 在判分终态事务中更新 M08 `Submission.current_grade_run_id`（R-06，P2）是否改为 M08 同事务命令，或继续作为受控共享写协议。R-05 的 M12 fence 直接写入、R-02 的 M08 直接写 Workspace/WorkspaceSnapshot、R-01 的 M02 直接写账号均已由已完成冻结的 P1 解决，不再是待确认例外。
4. 是否确认 **M03 管理概览就是只读读模型**，不承担聚合写服务；是否允许 M03 继续直接查询多域表。
5. **已确认并冻结（R-03）**：M10 是成绩口径唯一规则 Owner，M11 导出只消费 M10 读模型；`exports.py::_build_gradebook` 已改为调用 `build_course_gradebook`/`build_submission_grade_stats`/`course_grade_questions`，不再复制 best/调分/截断，无需另行统一实现。后续导出需求变化仍需保持该单向规则归属。
6. 是否确认 **M13 当前只保留演示区域**，真实 AI 接入需另立项目/ADR、单独威胁评估与验收，不得在普通模块修复中顺带实现。
7. 是否确认遗留前端 `AdminWorkspace.tsx`、`TeacherWorkspace` 默认入口的 Frozen/删除/保留策略；以及 `App.tsx` 旧 SSE 与 `submissionEvents.ts` 的未来统一方案。
8. 是否确认共享文件/数据 Owner 保护、Frozen 定义、跨模块申请审批人（谁拥有最终批准权）以及紧急变更/回滚流程。
9. 是否确认运维共享文件（Nginx 终端/IDE、Worker B 授权、快照 GC、工具链镜像）各自的共同 Owner 清单和发布/回滚窗口。
10. 是否确认既有迁移全部 Frozen、未来只新增 revision，以及目标数据库/部署环境的迁移审批流程。

## 9. 本轮结论

- **R-01～R-05 已全部完成、独立验收通过并冻结，没有剩余待实施 P1。** R-04 的 draft 不触发会话失效语义、R-05 的 M12 委托 M06/M09 命令语义均为冻结范围；六份模块文档已按最终归属同步。接下来可以按 A0–A6 做**18 模块独立只读审计**。
- F0–F8 是后续审计发现和 P2/P3 整改的修复门禁，不是 R-01～R-05 的待办；必须串行的组合已在 3.2 明确，F02 与 F03 在 F01/API 冻结后可并行修复。
- J-01–J-10 是联合验收清单；J-10（真实 AI）当前不启动。
- 本次同步仅修改六份模块文档，不修改生产代码、测试、模型、迁移、配置、既有冻结记录或验收报告；18 模块独立审计尚未开始。P2/P3（如 R-06、R-08～R-14 等）仍需后续处理，任何后续修改均受 [CHANGE_COORDINATION.md](CHANGE_COORDINATION.md) 约束。
