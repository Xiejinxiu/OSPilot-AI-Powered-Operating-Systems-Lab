# OSPilot 模块依赖

> 原调用基线：`M2` / `9a735f535daa0129a98bc11bfda146acf83940844`（2026-12-28）。
>
> 本次同步基线：`M2` / `0618e0902fc42c46ef17ed381b2244613e9141b3`（`docs(assignments): record R-04 formal freeze`）；同步日期：2027-01-02。
>
> 本文记录**R-01～R-05 完成后的真实调用、数据和状态依赖**，并给出目标边界下应保持的方向。R-01～R-05 均已独立验收通过并冻结（R-04/R-05 见 [R04_FREEZE_RECORD.md](R04_FREEZE_RECORD.md)、[R05_FREEZE_RECORD.md](R05_FREEZE_RECORD.md)）；没有剩余待实施 P1。18 模块独立审计尚未开始；跨模块事务与剩余 P2/P3 例外见 [MODULE_BOUNDARIES.md](MODULE_BOUNDARIES.md)。

## 1. 矩阵口径

- **●**：直接函数调用、服务命令、状态写入或必须共同完成的协调。
- **○**：只读数据、快照/配置消费或只读报表依赖。
- **空白**：无直接业务依赖。
- `M00`（基础 primitives）是所有模块的通用上游，不重复在每行展开。`M01` 的 HTTP 鉴权依赖（`get_current_user/require_roles`）对所有对外 API 模块普遍存在，也不在“业务依赖”格里重复；下表 M01 列只保留 M01 的业务身份/令牌规则依赖。
- 矩阵中的依赖是**模块级业务/数据依赖**，不是 Python import 的逐文件图，也不表示上游可以反向调用下游。

## 2. 后端模块依赖矩阵

| 消费方 ↓ / 提供方 → | M01 | M02 | M03 | M04 | M05 | M06 | M07 | M08 | M09 | M10 | M11 | M12 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **M01 认证/账号安全** | — | ● |  |  |  | ● |  |  |  |  |  |  |
| **M02 课程/选课** | ● | — |  |  |  |  |  |  |  |  |  |  |
| **M03 配置/概览** | ● | ○ | — | ○ | ○ | ○ | ○ | ○ | ○ |  |  | ● |
| **M04 题库/题目版本** |  |  | ● | — | ● | ● |  |  | ● |  |  | ● |
| **M05 作业/发布** |  | ● |  | ● | — | ● |  | ○ | ● |  |  |  |
| **M06 会话/交互运行时** |  | ● | ● | ○ | ● | — | ● |  |  |  |  | ● |
| **M07 文件/过程/快照** |  |  |  | ○ |  | ● | — |  |  |  |  | ● |
| **M08 提交/幂等受理** |  | ● |  |  | ● | ● | ● | — | ● |  |  |  |
| **M09 判分/队列/重判** |  |  | ● | ○ | ● | ○ | ● | ● | — |  |  | ● |
| **M10 成绩/申诉/治理** |  | ● |  | ○ | ○ |  |  | ○ | ● | — |  |  |
| **M11 导出** |  | ● |  | ○ | ○ |  | ○ | ○ | ○ | ● | — |  |
| **M12 节点调度/执行管理** |  |  |  |  |  | ● |  |  | ● |  |  | — |

### 2.1 矩阵读法要点

1. **M00 双向关系是组合根/共享内核特例**：`main.py` 导入所有 Router 做装配；各模块依赖 M00 的配置/DB/错误/审计等 primitives。其约束是 M00 primitives 不得导入业务模块；`main.py` 只做装配；`worker.main` 只调度已归属的模块函数。
2. **M01/M02/M06、M04/M05/M09、M06/M07/M12、M08/M09/M12** 的相互依赖见第 5 节；不能把矩阵中的双向格子理解为任何一方可修改另一方的代码或数据。R-01～R-05 已把原先的直接写入改为命令或读模型依赖，方向仍可能双向，但数据所有权不因此改变。
3. M03 的概览行包含对 M02/M04/M05/M06/M07/M08/M09 的只读报表依赖，所以形成“配置消费 + 只读报表”的回环；M03 不因此获得写权限。
4. M09 对 M06 的 ○ 来自 Submission/initial run 的会话来源和判分上下文读取；M09 不拥有会话。M09 对 M04 的 ○ 是题目包/manifest/validation 配置的契约消费；判分实现仍归 M09。
5. M10 对 M04/M05/M08 的 ○ 是成绩单和申诉读取；只有重判命令/成绩相关读取 M09 是 ●。
6. M11 对 M02–M09 的 ○ 是导出只读投影；对 M10 的 ● 表示直接调用 M10 的成绩读模型（`build_course_gradebook`/`build_submission_grade_stats`/`course_grade_questions`）且只读、不写源业务；M11 不再实现第二套 best/调分/截断规则。M03/M10/M11 的报表不能成为反向业务命令入口。
7. R-01～R-05 后的关键依赖语义：M02→M01 为名册账号命令调用；M08→M06 为 `record_workspace_snapshot_usage`，M08→M07 为 `store_snapshot_blob`，M08 自己拥有 `WorkspaceSnapshot`；M04→M05 为发布时调用统一 AQV 命令，M06/M09 的会话失效/重判由 M05 命令内部触发；M12→M06/M09 为 fence 同事务命令，不是直接状态写入。

## 3. 模块上下游与对外契约

| 模块 | 直接上游（业务，除 M00/HTTP 鉴权外） | 主要下游使用者 | 对外提供的逻辑接口 | 涉及的主要实体 | 跨模块事务 |
|---|---|---|---|---|---|
| M00 | 无业务上游；作为组合根装配所有模块 | 全部后端、O01 | `get_db`、配置、`audit`、时间、`problem+json`、HTTP 幂等、应用/Worker 入口、Alembic | `AuditLog`、`IdempotencyRecord` | `bootstrap` 引导（TX-11） |
| M01 | M02、M06 | 全部 HTTP 模块鉴权；F01 | 认证/刷新/登出/账号 API、`get_current_user/require_roles`、角色/账号锁、JWT/Cookie | `Role/User/UserRole/RefreshToken/AuthSession` | 登出/重置终止会话（TX-09） |
| M02 | M01（系统角色/身份/名册账号命令） | M03–M11、F02/F03 | 课程/名册/教师 API、`can_*`/`require_*`、`course_view`；消费 M01 `provision_roster_student_account`/`update_account_display_name` | `Course/Enrollment` | 名册导入事务由 M02 协调并提交，账号写入经 M01 命令完成（TX-13）；与 M01 的教师/管理员并发协调 |
| M03 | M01、M12；只读 M02/M04–M09 | M04、M06、M09（环境档案）；F03 | `env_profiles.*`、配置/概览 API | `EnvironmentProfile/PlatformSetting` | 无写其他模块；配置变更影响 M04/M06/M09 后续执行 |
| M04 | M03、M05、M06（经 M05 命令）、M09（经 M05 命令）、M12 | M05、M06、M08、M09、M11、F02/F03 | 题库/版本/导入/校验/发布 API、`validate_version`、publish gate；发布时调用 M05 `apply_question_version_to_published_assignments` | 题目/版本/用例/分类/标签 | 发布应用（TX-05，M04 发起并提交，经 M05 统一命令） |
| M05 | M02、M04、M06、M08（读）、M09 | M04、M06、M08、M09、M10、M11、F02/F03 | 作业/作业题/发布 API、`current_aqv`、`check_assignment_open`、`build_rubric_snapshot`；`assignments/service.py::create_assignment_question_version`/`apply_question_version_to_published_assignments` | `Assignment/AssignmentQuestion/AssignmentQuestionVersion` | 改题/改分值（TX-06）；发布应用（TX-05）；Published 级联调用 M06/M09 命令，draft 不触发失效/重判 |
| M06 | M01、M02、M03、M04（读）、M05、M07、M12 | M03、M07、M08、M09（会话上下文）、M12、F02/F03 | 会话/终端 API、`launch_or_resume_session`、`terminate_user_sessions`、`invalidate_question_sessions`、`record_workspace_snapshot_usage`、`terminate_sessions_for_node_fence`、交互容器端点 | `Workspace/LabSession/SandboxInstance` | 会话创建/回收（TX-10）；提交事务中的用量命令（TX-01）；fence 终止命令（TX-04） |
| M07 | M04（包契约）、M06、M12 | M08、M09、M11、F02/F03 | 文件/编译/运行 API、`capture_snapshot`、`store_snapshot_blob`、快照窗口/Agent 端点 | `SessionProcess/SnapshotBlob`（`WorkspaceSnapshot` 归 M08） | 作为 TX-01/TX-03 参与者；只提供不提交的 blob 命令，自己不提交跨域事务 |
| M08 | M02、M05、M06（用量命令）、M07、M09 | M09、M10、M11、M05 进度读模型、F02/F03 | 提交/详情/源码/列表 API、请求指纹函数、提交接收契约、`WorkspaceSnapshot` 创建 | `Submission/WorkspaceSnapshot` | TX-01/TX-02；提交事务唯一协调并提交 |
| M09 | M03、M04、M05、M06（上下文）、M07、M08、M12 | M05、M08、M10、M11、F02/F03 | 判分/SSE/重判/批次 API、`create_initial_grade_run`、`enqueue_*_regrade`、`cancel_unfinished_runs_for_node_fence`、`claim_run/process_run`、Grader 结果契约 | `RegradeBatch/GradeRun/TestResult/GradeEvent` | TX-02/TX-03/TX-08；TX-04 的 fence 取消命令；golden 执行与 M04 契约 |
| M10 | M02、M04（读）、M05（读）、M08（读）、M09 | M11（只读消费读模型）、F02/F03 | 成绩单/`my-grade`/调分/申诉 API、`course_grade_questions`、`build_submission_grade_stats`、`build_course_gradebook`、`clamp_final_total`、`appeal_view` | `GradeAdjustment/Appeal` | TX-07（申诉+重判）；向 M11 提供唯一成绩读模型 |
| M11 | M02、M04–M09（读）、M10（直接读模型） | F02/F03；O01（导出作业处理） | 导出 API、`export_view`、`build_export_rows`、`process_export_job` | `ExportJob` | TX-12（只读源表）；只调用 M10 读模型，不重算/不写成绩 |
| M12 | M06（会话命令/常量）、M09（fence 取消命令/run 状态） | M03、M04、M06、M07、M08（节点来源）、M09、O01 | 节点调度/预约/fence 协调、Agent client、容量、节点管理 API；`set_node_fence` 调用 M06/M09 命令并唯一提交 | `NodeFence` | TX-04 协调者/提交者；同时是 TX-03 的锁提供方 |
| M13 | 当前仅 F02 演示宿主；未来 M01/M03–M09（拟） | 当前 F02；未来学生端 | 当前 `assistantReply`；未来 AI API/事件待批准 | 当前无；未来 AI 表归 M13 | 当前无；未来 AI 调用不得进入业务事务 |
| F01 | 浏览器/外部无；依赖 M00/M01 HTTP 契约 | F02、F03、M13 UI | `api.ts` 接口、登录态、`App` 壳 | 浏览器 token/锁状态 | 无 |
| F02 | F01；M04–M11 HTTP 契约 | 用户；未来 M13 嵌入 | 学生工作台组件、SSE 客户端、学生页面 | 浏览器 UI/布局状态 | 无 |
| F03 | F01；M01–M12 HTTP 契约 | 用户 | 后台路由/页面/面板 | 浏览器 UI 状态 | 无 |
| O01 | 读取所有应用代码/部署契约 | 全部部署单元、CI、运维 | Compose/Nginx/镜像/备份/监控/CI/脚本 | 不拥有业务实体 | 不参与应用业务事务；GC/授权 SQL 需按 Owner 规则 |

## 4. 核心调用关系

### 4.1 贯穿全局的访问/配置关系

```text
所有 HTTP 模块 ──鉴权/当前用户/系统角色──→ M01
课程内容/会话/提交/成绩/导出 ──课程内角色与课程状态──→ M02
M04/M06/M09 ──环境档案快照/工具链镜像──→ M03
M03 概览 ──只读统计──→ M02/M04/M05/M06/M07/M08/M09；节点信息 ──→ M12
M01 的 /me 结果/账号重置范围 ──→ M02
M01 的登出/重置 ──终止/断开会话──→ M06
```

对应代码证据：`security.py` 的 M01 依赖被 M02/M06 等直接导入；`auth/router.py` 导入 `courses.service` 和 `sessions.service`；`administration/{router,service}.py` 同文件混合三个模块（函数表见文件所有权文档）。

### 4.2 题目 → 作业 → 重判

```text
教师
  → M04 题目包导入/版本/校验/golden-run 门槛
  → M04 发布 QuestionVersion
        └─ 调用 M05 assignments/service.py::apply_question_version_to_published_assignments
              └─ create_assignment_question_version：创建 AssignmentQuestionVersion / 切 current
                    ├─ M06 invalidate_question_sessions
                    └─ M09 enqueue_auto_regrade → RegradeBatch + 每份 Submission 的 auto_regrade GradeRun
  → M05 作业选题/发布/改 max_score
        ├─ published 分支：调用同一 AQV helper → M06 失效 → M09 自动重判
        └─ draft 分支：原位更新 AQV，不创建新 AQV/重判批次，不调用 invalidate
```

- M04 读取 M03 环境档案并调用 M12 的 Agent golden-run 网关；实际判题执行由 M09 的 Agent/Grader 契约完成；发布应用到作业的 AQV 级联实现位于 M05 `assignments/service.py`，M04 只调用命令，不在 M04 包内保留第二套实现。
- M05 对 M04 是数据消费者（QuestionVersion/QuestionCase/题目包），对 M09 是重判命令发起者；M09 对 M05 只消费 `current_aqv`/rubric/版本判定，不修改作业。R-04 P1-01 修复后，draft 编辑不触发 `invalidate_question_sessions`，响应/审计 `invalidatedSessions=0`。

### 4.3 学生交互与受理

```text
F02 工作台
  → M06 创建/恢复会话（M12 选节点/预约，M07 准备 workspace，Agent 建交互容器）
  → M07 文件读写/编译/公开预览（M06 会话守卫，M12 agent 网关）
  → M08 提交受理（M08 是 WorkspaceSnapshot 业务 Owner）
        ├─ M07 暂停/快照/Blob/可靠副本 + store_snapshot_blob
        ├─ M06 record_workspace_snapshot_usage（Workspace.used_bytes，行锁 + max）
        ├─ M08 写 WorkspaceSnapshot/Submission/幂等/截止快照
        └─ M09 在 M08 事务内创建初始 GradeRun
  → M09 Worker 领取 → M12 agent → M09 一次性 Grader 容器 → 终态/事件
  → M08 当前指针（M09 授权更新）→ F02/M10 读取成绩；M09 SSE → F02
```

这条链路跨越 `M06 → M07 → M08 → M09 → M12`，但每个事务协调者固定（TX-01/02/03）；文件/快照物理操作与容器动作是外部副作用，不是 DB 原子事务的一部分。M08 通过 M06/M07 的不提交命令参与同一事务，不直接写 `Workspace.used_bytes`，也不再越权写 M07 的快照实体。

### 4.4 成绩、申诉与导出

```text
M09 GradeRun/TestResult ──只读──→ M10 成绩单/best/调分
M10 Appeal 处理 ──resolve(regrade)──→ M09 创建 manual GradeRun（同一 M10 事务）
M08 Submission / M04/M05 题目作业 / M09 run ──只读──→ M11 导出
M10 GradeAdjustment 与统一成绩读模型（build_course_gradebook/build_submission_grade_stats/course_grade_questions）
      ──只读函数调用──→ M11 exports.py::_build_gradebook（列组织/格式化/文件生成）
```

导出不参与 M09/M10 写事务；R-03 后 M11 不再复制 best/调分/截断实现，`exports.py::_build_gradebook` 直接消费 M10 的统一成绩读模型，只做导出过滤、列组织、格式化和文件生成。成绩规则变化只应修改 M10 并回归 M11。

### 4.5 节点隔离与判分

```text
M12 NodeFence（锁 + generation）
  ├─ M06 会话创建/恢复：先检查 fenced/generation 相关约束后创建
  ├─ M09 claim_run：NodeFence→GradeRun 固定锁序，写入 node_generation
  ├─ M09 process_run：Agent 调用前后重新校验 generation/lease
  └─ M12 set_node_fence（fenced=true）：
        ├─ 调用 M06 modules/sessions/fence_service.py::terminate_sessions_for_node_fence（终止会话/实例、清 ticket）
        └─ 调用 M09 regrade_service::cancel_unfinished_runs_for_node_fence（取消非终态 run）
```

### 4.6 名册导入与账号供应

```text
M02 courses/router.py::import_roster（协调并提交）
  ├─ CSV 校验/冲突分类 → 只读查询 User/Role/UserRole
  ├─ 新学生：M01 auth/service.py::provision_roster_student_account（创建 User/UserRole、初始密码、must_change_password，不 commit）
  ├─ 更新模式：M01 auth/service.py::update_account_display_name（更新 User.display_name，不 commit）
  ├─ M02 写 Enrollment、审计并 db.commit()
  └─ 任何后续步骤失败：M02 rollback，M01 命令在同一事务内一并回滚
```

- R-01 后 M02 不再直接构造 `User`/`UserRole`、调用 `hash_password`/`secrets` 或直接写 `User.display_name`；M01 独占账号供应与身份规则，M02 独占名册、Enrollment 和事务协调。

## 5. 循环依赖与共享状态

### 5.1 业务/代码循环

| 编号 | 循环 | 证据/实际方向 | 性质与边界建议 |
|---|---|---|---|
| C-01 | M00 ↔ 所有业务模块 | M00 `main.py` 导入所有 Router；各模块导入 M00 shared/config/DB | 组合根 + 共享内核。接受但仅限当前结构；M00 primitives 禁止导入业务模块，`main.py` 不写业务 |
| C-02 | M01 ↔ M02 | M02 service 使用 M01 `current_role_set`/安全；M01 auth router 使用 M02 `courses_for_user`、读 Enrollment 判断重置范围 | 访问控制与课程成员关系互相依赖。系统角色归 M01、课程角色归 M02；先联审 access 规则再串行改动，禁止互相直接写表 |
| C-03 | M01 ↔ M06 | M06 service 用 M01 `lock_user/get_active_auth_session/decode_jwt`；M01 logout/reset 调 M06 `terminate_user_sessions/disconnect...` | 安全撤销与会话终止的必要联动。M01 负责授权/发包，M06 负责实际终止；保持对 M06 命令调用，不反向写认证表 |
| C-04 | M04 ↔ M05 | M04 发布时调用 M05 `assignments/service.py` 的统一 apply 命令；M05 读 M04 QV/Case 数据 | 题目与作业版本强关联。R-04 后发布应用实现唯一归 M05，M04 只发起调用；共享发布事务仍需联验 |
| C-05 | M04/M05 ↔ M09 | M05 统一 AQV 命令调 M09 `enqueue_auto_regrade`；M05 自身也触发重判；M09 读取 M04/M05 版本、rubric、包/manifest 与当前版本规则 | 内容版本与判分证据链耦合。判分执行归 M09；版本规则归 M05；M09 不修改内容/版本。M04 只经 M05 命令间接联动 M09 |
| C-06 | M04/M05 ↔ M06 | M05 统一 AQV 命令调用 M06 `invalidate_question_sessions`；M04 发布仅经 M05 命令触发；M06 启动会话读 M04 QuestionVersion 和 M05 作业规则 | 版本变更使旧运行时失效是业务要求。M06 只处理会话 generation/失效；M04/M05 不直接写会话状态机；M05 draft 分支不调用 invalidate |
| C-07 | M06 ↔ M07 | M06 `create_sandbox` 调 M07 `prepare_workspace`；M07 工作区 handler 调 M06 `_workbench_session`/`_touch_session`，M07 的文件操作调 M06 `mark_activity` | 同一实验会话的容器与工作区强绑定。M07 通过 M06 会话守卫；M06 通过 M07 工作区准备；不在文件操作里创建容器或改会话状态 |
| C-08 | M06 ↔ M12 | M06 调 M12 `reserve_workspace_node/agent_client`；M12 `node_scheduler.set_node_fence` 调用 M06 `modules/sessions/fence_service.py::terminate_sessions_for_node_fence`，该命令负责终止会话/标记实例 stopped 并清 ticket | 执行节点和会话节点绑定互相依赖。M12 是节点/fence Owner 和提交者，M06 是会话/实例状态 Owner；R-05 后通过同事务领域命令联动，M12 不再直接写会话状态字段 |
| C-09 | M08 ↔ M09 | M08 在提交事务中调 M09 创建初始 run；M09 Worker 终态更新 M08 Submission 的 current 指针并读 Submission | 提交身份与判分历史强耦合。M08 是 Submission Owner，M09 是 run Owner；指针更新是唯一授权的值写入例外；不改 attempt/幂等/截止 |
| C-10 | M09 ↔ M12 | M09 Worker 锁 M12 NodeFence/用 agent_client；M12 `set_node_fence` 调用 M09 `regrade_service::cancel_unfinished_runs_for_node_fence` 取消非终态 run | 队列隔离纪元必须由节点模块提供，fence 必须失效判分。R-05 后 M12 不再直接写 GradeRun；M09 命令按 id 升序加锁、不 commit、不改 NodeFence；保持 NodeFence→GradeRun 锁序，不把 generation 逻辑复制到 M09 |
| C-11 | M05 ↔ M08（弱数据环） | M05 `assignment_progress` 读 Submission/最新 run；M08 读 M05 作业题/开放规则 | 只读进度与提交上下文，不是相互写状态。M05 不写 Submission，M08 不写作业；允许保留只读环 |
| C-12 | M03 ↔ M04/M06/M09（只读报表环） | M04/M06/M09 消费 M03 profile；M03 概览只读这些域的数据 | 配置下游 + 只读报表回环。M03 概览必须只读；未来如需聚合服务，优先保持只读并明确 SLA，不做业务写 |

### 5.2 设计目标

- 接受 C-01 作为进程装配/共享内核特例，但不允许共享模块扩张业务。
- C-02–C-10 是业务强依赖，不需要为了“无环”制造新服务。通过**函数 Owner、数据 Owner、单一事务协调者、锁序/版本契约**控制，而不是强行把同一个事务拆成分布式调用。
- 前端 F01/F02/F03 之间无业务循环：F01 是基础，F02/F03 只消费 `api.ts`；M13 当前嵌入 F02 的演示区域，未来必须通过独立模块契约松耦合。

## 6. 隐式耦合清单

| 编号 | 隐式耦合 | 位置/表现 | 风险与边界建议 |
|---|---|---|---|
| I-01 | 直接 ORM 跨域读写 | 如 `grading/service.py` 读 Submission/GradeRun/TestResult；`administration` 查询所有域；`assignments/router.py` 读 QuestionVersion/Case；`sessions/service.py` 写/查多实体 | 当前没有 repository 层，模块通过共享 ORM 直接访问。按数据 Owner 和只读契约使用；不得把“能导入模型”视为可随意写表 |
| I-02 | 直接写其他模块状态 | R-01/R-02/R-04/R-05 的直接写入已收口；当前仍存在的例子：M09 Worker 写 `Submission.current_grade_run_id`（R-06，P2 例外）；`bootstrap` 写 M01/M02（R-13，P3）；O01 运维脚本直接处置数据（R-08，P2）；`AuditLog` 直接 ORM 写入（R-12，P3） | 已登记为剩余 P2/P3/运维例外；修改这些函数时必须联合 Owner 回归；禁止新增类似“顺手跨写”。M01 调 M06 终止会话、M12 调 M06/M09 fence 命令已是公开命令边界，不属于直接跨写 |
| I-03 | 重复成绩投影（已关闭，R-03） | 旧的 `exports.py::_build_gradebook` 复制 M10 best/调整/截断已删除；现由 `exports.py` 直接调用 M10 的 `build_course_gradebook`/`build_submission_grade_stats`/`course_grade_questions` | 成绩规则唯一 Owner M10，M11 只消费读模型并负责导出格式/范围；变更成绩规则只改 M10 并回归 M11；任何重新复制公式的改动都必须拒绝 |
| I-04 | 重复 SSE 消费实现 | `App.tsx` 的旧 `streamSubmissionEvents` 与 `submissionEvents.ts` | 学生旧界面与工作台各自维护 SSE；M09 事件协议变更需两处同步回归；建议后续统一但本轮不改 |
| I-05 | 遗留/重复前端入口 | `AdminWorkspace.tsx` 未被引用；`TeacherWorkspace` 默认入口未被直接引用，只有面板被现行后台使用 | 易误以为要维护两套页面；F03 明确标记遗留区域，未经确认不修改/不删除 |
| I-06 | 静态文件/包协议直接读取 | `modules/assignments/router.py` 直接读 `question.yaml`/README；M07 Agent `load_question_manifest` 直接读题包文件；M09 Grader 直接读包 | 文件格式 Owner M04；M05/M07/M09 是消费者。manifest schema/路径变化需 M04 发起并通知 M05/M07/M09 |
| I-07 | 共享文件内多 Owner | `models.py`、`worker.py`、`agent/app.py`、`administration`/`grading`/`sessions`、`assignments/router.py`、`state_rules.py`、`deploy_rules.py`、`App.tsx`、`ExperimentWorkspace.tsx`；R-04 后 `questions/service.py` 已是 M04 独占 helper，不再是混合文件 | 任何 diff 都要先查函数归属；文件主责只负责保管/整合，不替代业务 Owner |
| I-08 | 状态/权限常量被多处引用 | `sessions/constants.py` 被 M06/M03/M12；`state_rules` 被 M06/M09；`security` 的角色集合被 M02/M03/M04... 使用；迁移里的 partial index 状态列表复制 | 状态词表变化需 M06 等 Owner 同步所有引用方和迁移约束；不要让前端/运维脚本自行定义另一套状态值 |
| I-09 | 幂等三层协议 | F01 自动生成 `Idempotency-Key`；M00 中间件保存通用写响应；M08 领域提交指纹+唯一约束 | 三层各自职责不能互相替代；改动 F01 头、M00 缓存规则或 M08 指纹需联合测试（`test_http_idempotency`, `test_idempotency`, auth/敏感路径） |
| I-10 | 默认环境/镜像/容量配置跨模块 | M03 profile 快照 → M04 固定 → M06/M09 选择镜像；M12 Agent capacity/IDE quota 配置；O01 Compose 注入 | 配置名称/默认值/镜像 digest 变化涉及 M03/M04/M06/M09/M12/O01；不能只改代码常量或只改 Compose |
| I-11 | 运维脚本绕过服务写数据 | `ops/backup/gc_snapshots.sh` 删除 SnapshotBlob/WorkspaceSnapshot/IdempotencyRecord；`worker-b-grants.sql` 直接授予列级写权；`ops/verify_grader_root.py` 跑 Grader | O01 脚本执行需按 M00/M07/M08/M09 等 Owner 的引用/保留/权限契约；不能因在生产执行就绕过变更协议 |
| I-12 | “共享大文件”可被无意并发改 | 多个模块均可能需要改 `models.py`/`worker.py`/`agent/app.py`/`ConsolePages.tsx` 等 | 通过文件主责/共享登记和协调锁处理；修改前查第 4 节函数映射；同一时间只允许一个 Agent/工作流修改同一共享函数区 |
| I-13 | 错误/事件/审计投影的可见性规则跨模块 | M09 `build_run_view`/SSE teacher_view；M10 成绩单学生范围；M11 导出范围；F02/F03 展示 | 学生可见性/validation 隐藏是共享业务约束，不是前端单独决定；变更任何投影需 M09/M10/M11 + 对应前端联合验收 |

## 7. 跨模块流程协调矩阵

| 变更领域 | 发起/Owner | 必须咨询/联合修改 | 必跑回归（示例） |
|---|---|---|---|
| 认证/角色/会话撤销 | M01 | M02（课程角色范围）、M06（终止容器/WS）、M00（敏感路径幂等） | `test_auth_flows`、`test_auth_origin`、`test_password_reset`、`test_refresh_lock`、`test_m02_users_courses`、`postgres/test_m01_*` |
| 名册导入/账号供应 | M02（事务与 Enrollment）；M01（账号供应命令） | M01（User/UserRole、密码、must_change_password、display_name）、M06（登录/会话验证边界）、M00（幂等敏感路径） | `test_p1_r01_roster_identity`、`postgres/test_r01_roster_identity_postgres`、`test_m02_users_courses`、`postgres/test_m02_phase1_concurrency` |
| 课程/作业可见性/截止 | M02/M05 | M04、M06、M08、M09、M10、M11 | `test_m02_users_courses`、`test_progress_permission`、`test_gradebook_visibility`、`test_idempotency` |
| 题目包/版本/发布门槛 | M04 | M05（统一 AQV 级联命令，当前唯一实现位于 `assignments/service.py`）、M06（由 M05 命令触发会话失效）、M09（重判/golden）、M12（agent） | `test_new_features`、`test_p1_r04_assignment_question_version`、`test_m04_question_taxonomy`、`test_question_export`、`test_deploy_safety`、`postgres/test_m04_taxonomy_concurrency`、`postgres/test_r04_assignment_question_version_postgres` |
| 作业题版本/分值/重判触发 | M05 | M04、M06、M08、M09、M10/M11 读口径 | `test_p1_r04_assignment_question_version`、`postgres/test_r04_assignment_question_version_postgres`、`test_worker_current_guard`、`test_grade_appeals` |
| 会话/终端/IDE/Agent 交互容器 | M06 | M01（会话撤销）、M07（工作区）、M08（会话来源）、M12（节点/agent）、O01（Nginx/镜像） | `test_agent_ws_registry`、`test_auth_flows`、`test_auth_origin`、`postgres/test_m03_p0_fence_session`、`test_snapshot_consistency` |
| 文件/编译/运行/快照 | M07 | M04（题包）、M06（会话守卫）、M08（提交调用）、M09（判分读取）、M12（agent）、O01（快照 GC/镜像） | `test_snapshot_consistency`、`test_agent_golden_snapshot`（golden 归 M09）、`test_deploy_safety`、相关 Agent 测试 |
| 提交/幂等/截止 | M08 | F01（幂等头）、M00（中间件）、M05（截止/版本）、M06（会话 + `record_workspace_snapshot_usage` 命令）、M07（`store_snapshot_blob`）、M09（初始 run/current） | `test_p1_r02_submission_boundary`、`postgres/test_r02_submission_workspace_usage_postgres`、`test_idempotency`、`test_http_idempotency`、`test_worker_current_guard`、`test_progress_permission` |
| 判分/事件/重判 | M09 | M03（镜像）、M04/M05（版本/rubric）、M06/M07（快照/会话上下文）、M08（Submission/current）、M12（fence/agent）、M10/M11（口径/导出）、F02/F03（事件/显示） | `test_grader_isolation`、`test_p1_r05_fence_dispatch`、`test_worker_current_guard`、`test_worker_event_sequence`、`test_sse_reset`、`test_grade_appeals`、`postgres/test_r05_fence_commands_postgres`、`postgres/test_m03_p0_fence_worker`、`postgres/test_m03_p0_fence_cleanup` |
| 成绩/调分/申诉 | M10 | M02、M08、M09、M11（只读消费 M10 读模型）、F02/F03 | `test_p1_r03_grade_projection`、`postgres/test_r03_grade_projection_postgres`、`test_grade_appeals`、`test_gradebook_visibility`、`test_password_reset`（范围）、相关导出 |
| 导出格式/范围 | M11 | M01/M02（权限/课程）、M04–M09（只读投影）、M10（成绩读模型）、F02/F03（UI） | `test_p1_r03_grade_projection`、`postgres/test_r03_grade_projection_postgres`、`test_exports`、`test_gradebook_visibility` |
| 节点/fence/容量/Agent 网关 | M12 | M01/M03（管理/显示）、M04（golden）、M06（fence 终止命令）、M07/M08（资源/消耗）、M09（fence 取消命令/agent）、O01（部署/监控） | `test_p1_r05_fence_dispatch`、`postgres/test_r05_fence_commands_postgres`、`test_agent_capacity`、`test_api_permissions`、`postgres/test_m03_*`、`test_worker_current_guard` |
| 前端后台页面/学生工作台 | F03/F02 | F01；对应后端模块（API 契约）；M09/F02/F03 SSE 契约 | 前端 `npm ci && npm run build` + 对应模块自动化/手工验收（当前无前端自动化测试） |
| 部署/镜像/备份/授权 | O01 | 全部受影响模块 Owner；数据保留涉及 M00/M07/M08/M09/M10/M11；镜像涉及 M06/M07/M09/M12 | `.github/workflows/ci.yml`、`postgres` 并发 job、`grader-container`、部署/稳定性脚本；不得只跑单测 |

## 8. 结论

- **P1 依赖已按最终归属同步**：R-01 由 M02 调 M01 账号命令；R-02 由 M08 调 M06 用量命令/M07 blob 命令并自有 `WorkspaceSnapshot`；R-03 由 M11 只读消费 M10 唯一成绩读模型；R-04 由 M04/M05 共同调用 M05 `assignments/service.py` 的 AQV 级联（M05 draft 不触发失效/重判）；R-05 由 M12 同事务调用 M06/M09 fence 命令。R-01～R-05 均已验收通过并冻结，没有剩余待实施 P1。
- 后端模块之间有明确业务环：M01↔M02、M01↔M06、M04↔M05↔M09、M06↔M07↔M12、M08↔M09↔M12；这些环主要来自强业务一致性和共享状态，不是允许互相修改代码的理由。
- M03/M10/M11 等只读报表方向必须保持只读，不能反向成为状态写入方；M00 是唯一进程装配/技术共享边界。
- 最需要联合审计/验收的跨模块流程是：发布→作业版本→会话失效→重判、提交→快照→判分→事件、fence→会话/判分取消、成绩→申诉→重判→成绩/导出、前端→API→SSE 的可见性投影。
- R-01～R-05 的冻结不关闭剩余 P2/P3（如 R-06 Worker 写 current 指针、R-08 O01 特权数据操作、R-12 AuditLog 直接写入、R-13 bootstrap 写入清单、R-14 密码重置隐式读取）或未来 18 模块审计发现；这些事项按 [MODULE_WORK_PLAN.md](MODULE_WORK_PLAN.md) 后续处理。
