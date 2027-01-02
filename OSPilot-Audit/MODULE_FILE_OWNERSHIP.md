# OSPilot 文件所有权

> 原文件基线：`M2` / `9a735f535daa0129a98bc11bfda146acf83940844`（2026-12-28）。
>
> 本次同步基线：`M2` / `0618e0902fc42c46ef17ed381b2244613e9141b3`（`docs(assignments): record R-04 formal freeze`）；同步日期：2027-01-02。
>
> 本文是 [模块边界](MODULE_BOUNDARIES.md) 的落地表：对主要文件给出 **Owner / Consumer / Shared / Frozen** 权限、文件主责、函数级归属和修改保护规则。**R-01～R-05 已完成、独立验收通过并冻结，没有剩余待实施 P1**；本次同步已按最终代码更新新增文件、函数/类归属、行号和测试归属。本文不移动、拆分或重命名任何现有文件；R-04/R-05 冻结记录见 [R04_FREEZE_RECORD.md](R04_FREEZE_RECORD.md)、[R05_FREEZE_RECORD.md](R05_FREEZE_RECORD.md)。

## 1. 所有权模型

| 标记 | 含义 | 允许的 AI Agent 行为 |
|---|---|---|
| **Owner** | 唯一负责模块；文件/函数由该模块持有 | 可修改自己拥有的代码；修改前遵守本文的共享/冻结限制 |
| **Consumer** | 调用/读取其他模块公开接口或数据 | 可读、可调用；不得修改实现；需要变动时走变更协作 |
| **Shared** | 多模块共同依赖或共同维护的文件/区域 | 只能改自己负责的函数/区域；跨模块改动需文件主责和涉及 Owner 协调 |
| **Frozen** | 历史迁移、历史证据、已验收遗留物等冻结内容 | 不得直接编辑；需要新版本/新迁移/新文件时必须走审批 |

文件级状态和函数级归属可以不同：例如 `models.py` 是 Shared/Mixed，但 `User` 类仅归 M01；`worker.py` 是 Shared/Mixed，但 `claim_run` 仅归 M09。**修改函数时看函数归属，修改共享文件时看文件主责和保护规则。**

范围说明：所有 `__init__.py` 为包标记文件（当前均为空或仅包导出），归所在目录所属模块；目录有混合 Owner 时按该目录对应模块归属，不构成独立业务代码。生成物/本地缓存（`dist`、`node_modules`、`__pycache__`、`tsconfig.tsbuildinfo`、`.venv` 等）不归业务代码 Owner，不在本轮修改范围。

## 2. 独占文件清单

### 2.1 后端/平台

| 模块 | 文件/目录 | 权限 | 说明 |
|---|---|---|---|
| M00 | `services/api/app/main.py` | Owner | FastAPI 装配、中间件、异常处理、健康检查、Router 注册 |
| M00 | `services/api/app/config.py`、`db.py` | Owner | 配置与 DB Session/Base；修改会影响所有后端模块，需按共享参数清单协调 |
| M00 | `services/api/app/http_idempotency.py` | Owner | 通用 HTTP 写幂等；敏感路径/不缓存规则需 M01/M02 协调 |
| M00 | `services/api/app/shared/{audit,db_errors,problem,time}.py` | Owner | 审计、时间、错误响应、唯一约束判断；不承载业务 |
| M00 | `services/api/app/bootstrap_credentials.py` | Owner | 初始凭证文件权限/写入 |
| M00 | `services/api/alembic.ini`、`alembic/env.py`、`alembic/script.py.mako` | Owner | Alembic 工具链；迁移文件见第 6 节 |
| M01 | `services/api/app/modules/auth/**` | Owner | 登录/刷新/登出/改密/重置密码 API、schema、refresh 服务；R-01 的 `service.py::provision_roster_student_account`/`update_account_display_name` 账号命令（不提交） |
| M02 | `services/api/app/modules/courses/**` | Owner | 课程、名册、教师、课程权限规则/API；`router.py::import_roster` 负责名册事务并调用 M01 账号命令，不直接写 User/UserRole |
| M03 | `services/api/app/env_profiles.py` | Owner | 环境档案版本解析、快照与镜像选择 |
| M04 | `services/api/app/question_import.py`、`question_versions.py`、`modules/questions/**` | Owner | 题目包导入、schema/资产校验、版本/用例读写；`questions/service.py` 在 R-04 后仅为 M04 状态/版本/临时文件 helper，不再含 M05 apply |
| M05 | `services/api/app/modules/assignments/rules.py`、`schemas.py`、`service.py` | Owner | 作业规则、请求 schema、R-04 统一 AQV 级联（`service.py::create_assignment_question_version`/`apply_question_version_to_published_assignments`）；`router.py` 为 Shared/Mixed |
| M06 | `services/api/app/modules/sessions/{service,rules,constants,fence_service}.py` | Owner | 会话生命周期/用量命令/终端票据/状态常量/R-05 fence 终止命令；`router.py`/`schemas.py` 为 Shared/Mixed |
| M06 | `services/agent/ws_registry.py` | Owner | Agent WebSocket 注册/按 `auth_jti` 断开 |
| M07 | `services/api/app/services/snapshot_service.py` | Owner | API 侧快照捕获/`SnapshotBlob` 登记；不拥有/不构造 `WorkspaceSnapshot` |
| M07 | `services/agent/snapshot.py` | Owner | 暂停/同步/清单/归档窗口 |
| M08 | `services/api/app/modules/submissions/**` | Owner | 提交 API/schema；文件内 handler 归 M08；`router.py::submit` 是 R-02 后 `WorkspaceSnapshot` 的唯一构造入口 |
| M08 | `services/api/app/idempotency.py` | Owner | 提交请求指纹/历史指纹兼容 |
| M09 | `services/api/app/services/regrade_service.py` | Owner | 自动/人工重判入队；R-05 fence 取消命令 `cancel_unfinished_runs_for_node_fence` |
| M09 | `services/grader/grade.py` | Owner | 判题程序、validator、结果输出；全部为 M09 |
| M10 | `services/api/app/modules/appeals/**` | Owner | 申诉 API/schema/view |
| M11 | `services/api/app/modules/exports/**` | Owner | 导出 API/schema/权限 helper |
| M11 | `services/api/app/exports.py` | Owner | 导出投影/列组织/文件生成/处理；只消费 M10 唯一成绩读模型，不实现/复制 best、调分、截断规则 |
| M12 | `services/api/app/services/node_scheduler.py` | Owner | 节点选择/预约/fence 协调与提交；R-05 后 `set_node_fence` 调用 M06/M09 命令，不直接写其他模块状态 |
| M12 | `services/api/app/infrastructure/agent_client.py` | Owner | Agent HTTP 网关与所有内部请求函数 |
| M12 | `services/agent/capacity.py` | Owner | Agent 容量 payload |
| M13 | 当前无独占后端代码文件 | Owner（预留） | `ai-ta-direction.txt` 是 Frozen 产品方向参考，不是实现 |

### 2.2 前端

| 模块 | 文件/目录 | 权限 | 说明 |
|---|---|---|---|
| F01 | `apps/web/src/main.tsx` | Owner | React 挂载入口 |
| F01 | `apps/web/src/api.ts` | Owner | 所有前端的 token/刷新/幂等/HTTP 基础；其他前端模块为 Consumer |
| F01 | `apps/web/index.html`、`apps/web/vite.config.ts`、`apps/web/tsconfig.json`、`apps/web/package.json`、`apps/web/package-lock.json` | Owner | 前端入口 HTML、构建/TypeScript 配置与依赖清单；依赖/构建变化需 F02/F03 回归、O01 CI 验证；锁文件不手工重写 |
| F02 | `apps/web/src/StudentAppeals.tsx`、`StudentExports.tsx` | Owner | 学生申诉/导出 UI |
| F02 | `apps/web/src/submissionEvents.ts` | Owner | 学生 SSE 消费（与 `App.tsx` 旧副本同业务，见混合表） |
| F02 | `apps/web/src/workspace.css` | Owner | 学生工作台样式 |
| F03 | `apps/web/src/ConsoleApp.tsx` | Owner | 后台壳、菜单、路由与角色页面分流 |
| F03 | `apps/web/src/ConsolePages.tsx` | Owner | 后台全部页面（页面到后端模块的对应关系见总览 3.2） |
| F03 | `apps/web/src/ConsoleUI.tsx` | Owner | 后台通用 UI 组件/格式化 |
| F03 | `apps/web/src/TeacherGovernance.tsx` | Owner | 申诉/成绩/导出面板 UI |
| F03 | `apps/web/src/TeacherWorkspace.tsx` | Owner | 题库/作业/提交面板 UI；默认导出入口是遗留区域 |
| F03 | `apps/web/src/AdminWorkspace.tsx` | Owner / 遗留 Frozen 待确认 | 当前无入口引用，保留为历史后台实现；未经 F03 批准不修改 |
| F03 | `apps/web/src/console.css` | Owner | 后台样式 |

### 2.3 交付运维与依赖清单

| 文件/目录 | 权限 | Owner | 说明 |
|---|---|---|---|
| `ops/**` 中未在第 4 节列为 Shared 的文件 | Owner | O01 | Compose、镜像 Dockerfile、systemd、监控、备份、部署/防火墙、安全/配额/稳定性脚本、b-node 隧道配置等 |
| `.github/workflows/ci.yml` | Owner | O01 | CI job 与测试执行入口；测试内容归测试 Owner |
| `pytest.ini` | Owner | O01 | 测试工具链入口；测试 Owner 提需求、O01 执行与版本控制 |
| `.gitattributes`、`.gitignore` | Owner | O01 | 仓库文件属性/忽略规则；改变忽略范围需确认不会吞掉证据/源码；不清理未知文件 |
| `services/api/Dockerfile`、`services/agent/Dockerfile` | Owner | O01 | 运行镜像打包；API/Agent 模块为 Consumer |
| `services/api/requirements.txt`、`services/agent/requirements.txt`、`requirements-dev.txt` | Owner | O01 | 依赖清单；新增依赖需对应 API/Agent 模块向 O01 提变更申请 |
| `ops/backup/README.md`、`ops/monitoring/README.md`、`ops/b-node/README.md`、`ops/security/README.md` | Owner（文档） | O01 | 运行说明 |

> 现有设计/研究/证据文档（`docs/**`、`OSPilot-Audit/**`、根目录审计报告、`artifacts/**`）不属于运行时业务代码，不分配业务 Owner；其中历史/证据文档为 Frozen 参考。本组新增的六份模块文档由架构负责人维护，验收后按 Frozen 管理。

## 3. 共享/混合职责文件登记

下列文件不能整体交给一个模块“随便改”。表中“允许修改范围”是建议的操作边界；**本轮未请求移动代码，只是明确归属。**

| 文件 | 角色/主责（保管） | 所有涉及模块 | 允许修改范围（后续） | 必须协调 | 保护规则 |
|---|---|---|---|---|---|
| `services/api/app/models.py` | Shared；M00 文件保管 | M00–M12（按类/字段） | 只改自己数据实体的字段/关系；不改其他类；修改表结构配迁移 | M00 + 该实体 Owner + Alembic/部署 O01 | 类表见第 4.1 节；任何字段/约束变化需新迁移；不能借共享文件添加业务函数 |
| `services/api/app/security.py` | Shared；M01 主责 | M01、M00（`get_db`） | M01 改认证/授权函数；M00 只改 `get_db` DB 生命周期 | M01 + M00；终端调用方 M06 | 不在该文件放课程/会话业务；`get_db` 变更需所有 DB 消费者回归 |
| `services/api/app/state_rules.py` | Shared；M09 主责 | M06、M09 | M06 只改 `effective_gdb_requested`；M09 改判分规则 | M06 + M09 | 分函数保护；判分规则变化需回测 worker/grade view |
| `services/api/app/deploy_rules.py` | Shared；M00 主责 | M00、M04 | M00 改 bootstrap/demo/seed 规则；M04 改发布门槛函数 | M00 + M04 | 发布 gate 变化需 M04 与 golden 执行 M09 联合回归 |
| `services/api/app/bootstrap.py` | Shared；M00 编排 | M00、M01、M02 | M00 改引导流程；M01/M02 提供实体写入语义 | M00 + M01 + M02 | 只部署引导使用；不得在 M00 复制账号/课程业务规则 |
| `services/api/app/modules/administration/router.py` | Shared；M01 文件保管（账号区域较大） | M01、M03、M12 | 按第 4.8 节函数表修改自己 handler；共享 schema 改动需三方 | M01 + M03 + M12 | 新账号路由不得写配置/节点；新配置路由不得写账号；`admin_overview` 只读 |
| `services/api/app/modules/administration/service.py` | Shared；M01 文件保管 | M01、M03、M12 | 按第 4.8 节函数表；角色/管理员计数归 M01，profile/settings 归 M03，节点归 M12 | M01 + M03 + M12 | 不新增跨域写 helper；节点只经 M12 agent client |
| `services/api/app/modules/administration/schemas.py` | Shared；M01 文件保管 | M01、M03、M12 | 每个 schema 类按第 4.8 节归属 | 同文件全部 Owner | 修改共享 schema 前确认所有引用方 |
| `services/api/app/modules/grading/router.py` | Shared；M09 文件保管 | M08、M09、M10 | 第 4.9 节：run/SSE/regrade 由 M09 改；gradebook/adjustment/my-grade 由 M10 改 | M08 + M09 + M10 | 不能把成绩规则写入 SSE/run handler；学生可见性变化需 M09/M10 联测 |
| `services/api/app/modules/grading/service.py` | Shared；M09 文件保管 | M08、M09、M10、M11（只读消费） | `create_initial_grade_run/get_latest_run/build_run_view/latest_runs_by_submission` 归 M09；`submission_view` 归 M08；`clamp_final_total/course_grade_questions/build_submission_grade_stats/grade_adjustment_view/build_course_gradebook` 归 M10 | M08 + M09 + M10（M11 只消费 M10 读模型，不修改该文件） | 函数按归属；R-03 后成绩规则唯一在 M10；成绩投影不得反向修改 run/result；M11 不得重新实现 best/调分/截断 |
| `services/api/app/modules/grading/schemas.py` | Shared；M09 文件保管 | M09、M10 | `ManualRegradeRequest` M09；`GradeAdjustmentCreateRequest` M10 | M09 + M10 | 类级归属；不新增未知业务 schema |
| `services/api/app/modules/sessions/router.py` | Shared；M06 文件保管 | M06、M07 | 第 4.10 节：会话生命周期/终端归 M06；compile/workspace/run/process 归 M07 | M06 + M07 | 工作区接口只能调用 M06 访问守卫；M06 不直接实现文件/编译逻辑 |
| `services/api/app/modules/sessions/schemas.py` | Shared；M06 文件保管 | M06、M07 | `SessionRequest` M06；`WorkspaceFileWriteRequest`/`WorkspaceRunRequest` M07 | M06 + M07 | 类级归属；请求字段变化需对应前端/调用方联测 |
| `services/api/app/modules/assignments/router.py` | Shared；M05 文件保管 | M05、M09（仅重判 handler）；读 M08/M09 | M05 改作业/作业题 handler；`regrade_assignment_question` 归 M09；`update_assignment_question` published 分支调用 M05 `assignments/service.py`，draft 分支原位更新且不失效/重判 | M05 + M09 + M06 | 重判入口必须调用 M09 入队；普通作业接口不写 GradeRun；R-04 后 AQV 级联只能在 `assignments/service.py` 维护；M05 改动需 M06/M09 回归 |
| `services/api/app/worker.py` | Shared；M09 文件保管（判分主体） | M00、M06、M09、M11、M12 | 第 4.5 节：运行循环/工具 M00；回收 M06；判分 M09；导出 M11；fence 判断 M12 | M00 + M06 + M09 + M11 + M12 | 新增 job 类型必须同时经过模块 Owner 与进程 Owner；不得把新业务塞进 main |
| `services/agent/app.py` | Shared；M06 文件保管/应用装配 | M06、M07、M09、M12 | 第 4.6 节：按端点/函数表；M09 grade/golden；M07 文件/快照；M06 容器/代理；M12 token/容量 | M06 + M07 + M09 + M12 + O01（镜像同步） | 修改共享 app 头/常量/token 需四模块协商；端点签名变化需 `agent_client` M12 同步 |
| `apps/web/src/App.tsx` | Shared；F01 文件保管（应用壳） | F01、F02 | F01 改登录/改密/启动/角色分流/退出；F02 改学生列表/成绩/最近提交/旧 SSE 区域 | F01 + F02 | 认证壳逻辑与学生展示不混改；教师/管理员转交 F03 不在此重写 |
| `apps/web/src/ExperimentWorkspace.tsx` | Shared；F02 文件保管（主体） | F02、M13 | F02 改非 AI 工作台；M13 只改第 4.14 节 AI 区域 | F02 + M13 + 后端 M06–M10（契约） | M13 不得改文件/提交/会话逻辑；接入真实 AI 前需新合同/新文件/审批 |
| `apps/web/src/styles.css` | Shared；F01 文件保管 | F01、F02 | F01 改全局 reset/登录；F02 改 `.stu-*` 学生样式 | F01 + F02 | 不跨入后台 `.adm-*`（后台在 `console.css`） |
| `ops/nginx/conf.d/default.conf` | Shared；O01 配置 Owner | O01、M00（`/api`）、M06（`/terminal`、`/ide`、auth_request） | O01 改代理/头/静态；M00/M06 只提供路由/鉴权契约 | O01 + M00 + M06 | 终端 auth_request 与 Cookie/header 契约改动需 M06 联验；不暴露 Agent 端口 |
| `ops/nginx/nginx.conf` | Owner；O01 | O01（时间/上传/连接配置消费者 M00/M06） | 全局 Nginx 主配置由 O01 改；超时/上传大小/连接数变化需 M00/M06 确认 | O01 + M00 + M06（涉及全局时） | 不改变路由业务语义（路由契约在 `conf.d/default.conf`）；改动需 Nginx 语法/部署验证 |
| `ops/b-node/nginx/default.conf` | Shared；O01 配置 Owner | O01、M06、M12 | O01 改 B 节点私有入口；转发 header 需 M06/M12 认可 | O01 + M06 + M12 | 只允许私有网络；不绕过 A 节点鉴权 |
| `ops/backup/gc_snapshots.sh` | Shared；O01 脚本 Owner | O01、M00、M07、M08 | O01 改执行计划/日志；SQL 需引用保留规则归属模块确认 | O01 + M00 + M07 + M08 | 只能删除满足已定义 orphan/expiry 条件的数据；不得扩大到有引用快照/提交 |
| `ops/b-node/worker-b-grants.sql` | Shared；O01 权限脚本 Owner | O01、M03、M04、M05、M07、M08、M09、M12 | O01 执行授权变更；列级/表级权限需表 Owner 审批 | O01 + 上述数据 Owner | 最小权限；新增写列/写表需 Owner 明确批准；保留 Worker B 低权限边界 |
| `ops/images/toolchain.Dockerfile` | Shared；O01 镜像 Owner | O01、M07（工作区工具）、M09（Grader 运行环境） | O01 构建依赖；工具链/Grader 路径变化需 M09 评审 | O01 + M09（+M07 若影响工作区） | 镜像 digest/工具变化需记录并回归 grader-container；不把私有题包写入镜像 |
| `ops/verify_grader_root.py` | Shared；O01 验证脚本 Owner | O01、M09 | O01 维护运行脚本；合成参考解/断言变化需 M09 评审 | O01 + M09 | 不引用真实私有资产；保持 root→student UID 的真实路径验证 |

> R-04 后 `questions/service.py` 已从本表移出：它现在只含 M04 helper，M05 AQV 级联位于 M05 独占的 `assignments/service.py`。`grading/service.py` 仍为 M08/M09/M10 混合文件，但 R-03 后其成绩规则函数归 M10 唯一维护，M11 只读消费。

## 4. 重点文件函数/类级归属

### 4.1 `services/api/app/models.py`

文件为 Shared（M00 文件保管）。每个类的业务 Owner 如下；修改类字段/约束时，数据 Owner 是业务审批人，M00 负责 schema 注册与迁移协调。

| 类/函数（行） | 业务 Owner | 说明 |
|---|---|---|
| `utcnow`（23–24） | M00 | 通用时间 helper |
| `Role`（27–31）、`User`（34–48）、`UserRole`（51–55） | M01 | 系统身份/账号/角色；R-01 后 M02 名册导入只经 M01 `provision_roster_student_account`/`update_account_display_name` 写入；bootstrap 直接初始化路径仍为 R-13 P3 例外 |
| `RefreshToken`（78–98）、`AuthSession`（101–111） | M01 | refresh 链与 access 会话 |
| `Course`（58–65）、`Enrollment`（68–75） | M02 | 课程生命周期/选课/课程角色 |
| `NodeFence`（114–124） | M12 | 节点 fence 与 generation |
| `QuestionCategory`（127–137）、`QuestionTag`（140–145）、`QuestionTagLink`（148–152） | M04 | 题库分类、标签 |
| `Question`（155–162）、`QuestionVersion`（165–184）、`QuestionCase`（187–202） | M04 | 题目/不可变版本/用例 |
| `Assignment`（205–216）、`AssignmentQuestion`（219–236）、`AssignmentQuestionVersion`（239–251） | M05 | 作业与作业题版本链 |
| `RegradeBatch`（254–272） | M09 | 重判批次（`QuestionVersion` 发布触发，但状态 Owner M09） |
| `Workspace`（275–286）、`LabSession`（289–319）、`SandboxInstance`（322–336） | M06 | 会话运行身份/状态/实例；`Workspace.used_bytes` 由 M06 `record_workspace_snapshot_usage` 在调用方事务内维护；R-05 后 M12 仅调用 M06 fence 命令终止会话/实例 |
| `SessionProcess`（339–353） | M07 | 编译/运行过程数据 |
| `SnapshotBlob`（356–366） | M07 | 快照内容 blob；`store_snapshot_blob` 归 M07，调用方事务提交 |
| `WorkspaceSnapshot`（369–377） | M08 | R-02 后业务 Owner 为 M08；唯一构造入口为 `submissions/router.py::submit`，M07 不再拥有 |
| `Submission`（380–409） | M08 | 提交/attempt/幂等/截止；`current_grade_run_id` 字段定义归 M08，M09 获准更新值 |
| `GradeRun`（412–450）、`TestResult`（453–466）、`GradeEvent`（469–478） | M09 | 判分任务/结果/事件；`node_generation` 列归 M09、值取 M12 |
| `GradeAdjustment`（481–496）、`Appeal`（499–518） | M10 | 调分/申诉 |
| `ExportJob`（521–542） | M11 | 导出任务 |
| `AuditLog`（545–558） | M00 | 审计表；模块为事件产生方 |
| `EnvironmentProfile`（561–581）、`PlatformSetting`（584–589） | M03 | 环境档案/平台设置 |
| `IdempotencyRecord`（592–607） | M00 | 通用 HTTP 幂等记录 |

### 4.2 `services/api/app/main.py`

Owner：M00（独占文件）。全部函数归 M00。

| 符号（行） | Owner | 说明 |
|---|---|---|
| 应用创建、中间件、CORS、异常 handler、Router include（37–49、54–93） | M00 | 装配；导入各模块 Router 是组合根依赖 |
| `http_exception_problem`（55–61） | M00 | 统一 problem+json |
| `validation_exception_problem`（65–68） | M00 | 请求校验错误，不回显原始输入 |
| `unhandled_exception_problem`（72–74） | M00 | 未处理异常统一 500 |
| `healthz`（79–81） | M00 | DB 健康探针 |

### 4.3 `services/api/app/security.py`

文件主责/保管：M01；M00 仅拥有 `get_db`。

| 函数（行） | Owner | 说明 |
|---|---|---|
| `get_db`（139–144） | M00 | DB Session 依赖；不含认证逻辑 |
| `hash_password`（27–28）、`verify_password`（31–35）、`hash_token`（38–39）、`new_refresh_token`（42–43） | M01 | 密码/refresh/token 哈希 |
| `trusted_browser_origins`（46–54）、`_origin_from_request`（57–66）、`require_trusted_browser_origin`（69–85） | M01 | 浏览器 Origin 白名单/CSRF 边界 |
| `create_access_token`（88–105）、`create_terminal_cookie`（108–129）、`decode_jwt`（132–136） | M01 | access/终端 Cookie 凭证语义 |
| `user_roles`（147–154）、`get_current_user`（157–200）、`lock_user`（203–214）、`get_active_auth_session`（217–236）、`require_roles`（239–246）、`current_role_set`（249–250） | M01 | 系统身份/角色/当前用户/账号锁 |

### 4.4 `services/api/app/services/node_scheduler.py`

Owner：M12（独占文件）。R-05 后为 fence 事务协调者/唯一提交者；不再直接写 M06/M09 状态，fenced=true 时调用 M06 `fence_service` 和 M09 `cancel_unfinished_runs_for_node_fence` 同事务命令。

| 函数（行） | Owner | 说明 |
|---|---|---|
| `node_healthy`（34–41） | M12 | 节点健康/缓存 |
| `lock_node_fence`（44–65） | M12 | NodeFence 行锁；M09 Worker 也调用 |
| `choose_workspace_node`（68–119） | M12 | 健康/容量/IDE 配额/节点选择 |
| `reserve_workspace_node`（122–128） | M12 | 事务内存预约 |
| `release_workspace_node`（131–135） | M12 | 释放预约 |
| `set_node_fence`（138–180） | M12 | 锁 NodeFence/generation；fenced=true 时调用 M06 `terminate_sessions_for_node_fence` 和 M09 `cancel_unfinished_runs_for_node_fence`；审计后唯一 commit；unfence 不调用状态命令 |

### 4.5 `services/api/app/worker.py`

文件主责/保管：M09（判分主体）；进程入口由 M00 负责。函数归属如下：

| 函数（行） | Owner | 事务/说明 |
|---|---|---|
| `utcnow`（49–50）、`as_utc`（53–56） | M00 | 本地通用时间 helper；可后续复用 `shared.time`，本轮不动 |
| `clear_ticket`（59–62） | M06 | 清终端票据 |
| `audit_session`（65–77） | M06 | 会话审计直接插入 `AuditLog`（现状例外，表 Owner M00） |
| `reap_sessions`（80–158） | M06 | 空闲停容器/过期销毁；M06 会话生命周期 |
| `reap_grade_events`（161–178） | M09 | 判分事件过期清理 |
| `add_event`（181–207） | M09 | 事件序号分配与写入 |
| `node_is_fenced`（210–212） | M12 | NodeFence 只读 helper |
| `_lock_run_fresh`（215–223）、`_lease_is_valid`（226–227）、`_finish_run_without_result`（230–251） | M09 | 判分锁/租约/失败终态 |
| `_lock_claimed_run`（254–298）、`_lock_valid_running_run`（301–354） | M09 | 判分状态转换前校验 fence/generation/租约 |
| `claim_run`（357–409） | M09 | 领取任务，NodeFence→GradeRun 锁序 |
| `parse_result`（412–422） | M09 | Agent/Grader 结果解析 |
| `process_run`（425–714） | M09 | 调 Agent、校验结果、写 TestResult/GradeEvent/终态、替换 M08 current 指针 |
| `claim_export_job`（717–766） | M11 | 导出任务领取与过期清理 |
| `main`（769–812） | M00 | Worker 进程循环/装配；调用 M06、M09、M11 公开函数 |

### 4.6 `services/agent/app.py`

文件主责/保管：M06（App 装配与交互运行时主体）。所有模块共用进程壳、`AGENT_TOKEN`、路径/镜像/资源常量、`app = FastAPI` 和异常处理器；这些共享头部发生变化必须 M06+M07+M09+M12+O01 协调。函数/类归属：

| 符号/行范围 | Owner | 说明 |
|---|---|---|
| `normalize_image_digest`（88–89） | M09 | 判题镜像 digest 归一化 |
| `safe_image_ref`（95–99） | M12 | Agent 执行边界的镜像引用安全校验；M06/M09 共用 |
| `SandboxCreate`（107–115）、`DisconnectRequest`（151–154） | M06 | 交互沙箱创建/断开契约 |
| `SnapshotRequest`（118–119）、`WorkspaceFileWriteRequest`（122–124）、`SandboxRunRequest`（127–128） | M07 | 文件/预览/快照契约 |
| `GradeRequest`（131–141）、`GoldenRequest`（144–148） | M09 | 判题/golden 请求 |
| `require_token`（157–159）、`validate_uuid`（162–165） | M12 | Agent token 与平台资源 ID 边界 |
| `ensure_network`（168–181）、`control_gateway`（184–195）、`published_bind`（198–208）、`terminal_bind`（211–212）、`ide_bind`（215–216）、`ide_quota_used`（219–221）、`wait_for_port`（224–234） | M06 | 交互容器网络/端口/IDE 名额与就绪 |
| `workspace_path`（237–238）、`chown_tree`（241–247）、`prepare_workspace`（250–260）、`workspace_for_container`（267–278）、`load_question_manifest`（281–291）、`workspace_relative_path`（294–301）、`workspace_target`（304–314）、`workspace_file_read_only`（317–326）、`build_workspace_tree`（329–372）、`read_workspace_text`（375–386）、`write_workspace_text`（389–406）、`reset_workspace_contents`（409–419）、`sample_command`（422–443）、`run_preview_command`（446–493） | M07 | 工作区准备、文件树/读写/重置、公开 sample 命令与运行 |
| `find_free_port`（496–499）、`container_name`（502–503）、`get_sandbox_container`（506–510）、`mark_activity`（516–517）、`last_activity`（520–525） | M06 | 交互容器发现/活动时间；M07 可调用 `mark_activity` |
| `healthz`（529–530）、`node_capacity`（534–542） | M12 | Agent 健康/容量端点 |
| `create_sandbox`（546–692） | M06 | 交互容器创建、资源限制、挂载、配额；调用 M07 `prepare_workspace`；产物 `SandboxInstance` 的 Agent 事实归 M06 |
| `compile_sandbox`（696–745） | M07 | 固定题目构建命令，返回有界日志 |
| `list_sandbox_files`（749–757）、`read_sandbox_file`（761–776）、`write_sandbox_file`（780–795） | M07 | 文件 API |
| `run_sandbox_preview`（799–806）、`reset_sandbox_workspace`（810–818） | M07 | 公开预览/重置 |
| `snapshot_sandbox`（822–878） | M07 | 一致快照 + 哈希 + 可靠副本 |
| `resume_sandbox`（882–891）、`stop_sandbox`（895–904）、`disconnect_sandbox`（908–913）、`sandbox_health`（917–923）、`delete_sandbox`（927–933） | M06 | 交互容器生命周期/断开/健康/删除 |
| `terminal_http`（938–991）、`reject_unexpected_origin`（994–999）、`terminal_ws`（1003–1071） | M06 | 终端 HTTP/WS 代理、Origin 校验、活动注册 |
| `_run_grade_container`（1074–1188） | M09 | 一次性判题容器：只读快照/原题包、`network_mode=none`、资源/权限、超时/digest |
| `grade_run`（1192–1220） | M09 | 判题 Agent 端点 |
| `_safe_package_path`（1223–1234）、`_cleanup_stale_golden_dirs`（1237–1247）、`_build_golden_snapshot`（1250–1328） | M09 | golden 资产路径/临时目录/参考解快照构建 |
| `golden_run`（1332–1361） | M09 | golden 执行服务 |
| `ide_http`（1366–1433）、`ide_ws`（1438–1512） | M06 | IDE HTTP/WS 代理 |

> `services/agent/app.py` 的 `WS_REGISTRY` 是 M06 连接注册表实例；`_activity` 是 M06 会话活动缓存；`GOLDEN_TMP_ROOT`、`SNAPSHOT_LOCK`、判题镜像常量归 M09，路径/工作区常量归 M07，token/容量常量归 M12，共用应用壳归 M06 文件保管。

### 4.7 `services/grader/grade.py`

Owner：M09（独占文件；所有函数均为 M09）。这是一次性判题容器的程序，不是 M04 的题库校验器。

| 函数组（行） | Owner | 说明 |
|---|---|---|
| `_result_identity`、`emit`、`fail_platform`、`safe_path`、`normalize`（54–100） | M09 | 结果契约、路径边界、规范化 |
| `_student_credentials`、`_student_env`、`_allow_student_writes`、`_contains_symlink`、`_student_can_execute`（103–150） | M09 | 降权学生执行安全 |
| `parse_segment`、`parse_output`、`case_argv`、`parse_page_input`、`parse_page_output`、`check_page_invariants`、`check_format`、`check_invariants`、`parse_banker_state`、`find_banker_sequence`、`verify_banker_sequence`、`banker_request_decision`、`check_banker_semantic`（153–551） | M09 | 输出/页面/银行家等 OS 特定 validator |
| `scale_points`、`run_command`、`sanitize_build_output`（554–596） | M09 | 有效分值重分配、受限运行、编译日志清洗 |
| `prepare_work_dirs`、`prepare_build`（599–732） | M09 | 解压、构建、隐藏 overlay、Makefile/产物规则 |
| `main`（735–958） | M09 | validation 执行、错误分类、结果 JSON |

### 4.8 `services/api/app/modules/administration/*`

文件 Owner/保管：M01（账号区域较大）；三模块按以下函数/类归属。路径均为 `services/api/app/modules/administration/`。

**router.py**

| 函数（行） | Owner |
|---|---|
| `admin_list_users`（64–66）、`admin_create_user`（70–123）、`admin_update_user`（127–196）、`admin_list_roles`（200–204） | M01 |
| `admin_list_env_profiles`（208–217）、`list_env_profiles`（221–226）、`admin_create_env_profile`（230–279）、`admin_archive_env_profile`（283–303）、`admin_get_settings`（307–311）、`admin_update_settings`（315–350）、`admin_overview`（362–452） | M03 |
| `admin_nodes`（354–358）、`fence_node`（456–462）、`unfence_node`（466–472） | M12 |

**service.py**

| 函数（行） | Owner |
|---|---|
| `_role_codes`（27–28）、`lock_admin_role`（31–33）、`_admin_user_view`（36–46）、`_active_admin_count`（49–59）、`_replace_user_roles`（62–77） | M01 |
| `_env_profile_view`（80–93）、`_platform_settings_view`（96–100） | M03 |
| `_configured_node_ids`（103–104）、`_node_health_view`（107–149） | M12 |

**schemas.py**

| 类（行） | Owner |
|---|---|
| `AdminUserCreateRequest`（12–17）、`AdminUserUpdateRequest`（20–24） | M01 |
| `EnvProfileCreateRequest`（27–34）、`PlatformSettingsRequest`（37–38） | M03 |
| `NodeFenceRequest`（8–9） | M12 |

### 4.9 `services/api/app/modules/grading/*`

文件 Owner/保管：M09（run/SSE 主体）。路径为 `services/api/app/modules/grading/`。

**router.py**

| 函数（行） | Owner |
|---|---|
| `grade_run_detail`（61–87） | M09 |
| `submission_events`（91–209） | M09 |
| `manual_regrade`（213–239） | M09 |
| `teacher_course_gradebook`（243–248）、`create_grade_adjustment`（252–329）、`my_course_grade`（333–353） | M10 |
| `get_regrade_batch`（357–431）、`retry_regrade_batch`（435–538） | M09 |

**service.py**

| 函数（行） | Owner |
|---|---|
| `create_initial_grade_run`（31–66）、`get_latest_run`（69–79）、`build_run_view`（82–128） | M09 |
| `submission_view`（131–143） | M08 |
| `clamp_final_total`（146–147）、`course_grade_questions`（150–178）、`build_submission_grade_stats`（181–237）、`grade_adjustment_view`（240–253）、`build_course_gradebook`（256–343） | M10 |
| `latest_runs_by_submission`（346–354） | M09 |

> R-03 后 M10 是唯一成绩规则实现：`course_grade_questions` 支持可选 `assignment_id`/`assignment_question_id` 过滤，`build_course_gradebook` 复用 `build_submission_grade_stats` 与 `clamp_final_total`。M11 `exports.py` 只调用上述 M10 读模型，不得在导出中重新实现 best/调分/截断。

**schemas.py**

| 类（行） | Owner |
|---|---|
| `ManualRegradeRequest`（8–9） | M09 |
| `GradeAdjustmentCreateRequest`（12–17） | M10 |

### 4.10 `services/api/app/modules/sessions/*`

文件 Owner/保管：M06；router/schemas 为 M06/M07 Shared。路径为 `services/api/app/modules/sessions/`。

**router.py**

| 函数（行） | Owner | 说明 |
|---|---|---|
| `_request_auth_jti`（57–61）、`create_session`（65–85）、`session_detail`（89–99）、`_can_access_session`（102–103）、`_workbench_session`（106–112）、`_touch_session`（115–119）、`resume_session`（283–311）、`end_session`（315–331）、`enter_terminal`（335–394）、`terminal_auth`（398–468） | M06 | 会话生命周期、访问守卫、ticket/终端鉴权；`_workbench_session` 可被 M07 工作区 handler 使用 |
| `_process_view`（122–136）、`compile_session`（140–164）、`session_workspace`（168–176）、`session_workspace_file`（180–189）、`save_session_workspace_file`（193–207）、`reset_session_workspace`（211–219）、`run_session`（223–259）、`list_session_processes`（263–279） | M07 | 过程数据、固定编译、文件、公开预览、重置 |

**schemas.py**

| 类（行） | Owner |
|---|---|
| `SessionRequest`（8–10） | M06 |
| `WorkspaceFileWriteRequest`（13–15）、`WorkspaceRunRequest`（18–20） | M07 |

**其余文件**：`service.py`、`rules.py`、`constants.py`、`fence_service.py` 全部 Owner M06。

- `service.py`：R-02 新增 `record_workspace_snapshot_usage`（41–60），在调用方事务内对 Workspace 行加锁并用 `max` 维护 `used_bytes`，Workspace 缺失时 no-op，不 commit/rollback；`invalidate_question_sessions`（334–353）仍是 M06 的会话失效命令；`launch_or_resume_session` 调用 M12 节点调度和 Agent 创建容器（`create_sandbox` 内部再调用 M07 工作区准备）。这些调用不改变 M06 的会话业务 Owner，也不使 M06 拥有 M07/M12 的规则。
- `fence_service.py`（R-05 新增，M06 独占）：`terminate_sessions_for_node_fence`（15–58）只处理活动会话的 best-effort `stop_sandbox`、标记 terminated、更新 `updated_at`、清 ticket，并将 creating/running/stopped 实例标记 stopped；不 commit/rollback，不导入 `sessions.service` 或 `node_scheduler`。由 M12 在持有 NodeFence 锁和事务时调用。

### 4.11 `services/api/app/modules/assignments/router.py`

文件 Owner/保管：M05；仅重判 handler 归 M09。

| 函数（行） | Owner | 说明 |
|---|---|---|
| `list_assignments`（62–94）、`assignment_detail`（98–154）、`assignment_question_detail`（158–223）、`assignment_progress`（227–275）、`teacher_assignments`（279–295）、`create_assignment`（299–343）、`teacher_assignment_detail`（347–391）、`update_assignment_schedule`（395–432）、`update_assignment_due`（436–443）、`update_assignment_question`（447–575）、`add_assignment_question`（636–736）、`archive_assignment_question`（740–772）、`publish_assignment`（776–819） | M05 | 作业/作业题/进度/发布；`assignment_progress` 是 M05 只读投影；`update_assignment_question` 的 published 分支调用 M05 `assignments/service.py`（内部调 M06/M09），draft 分支原位更新且不调用 invalidate/不创建重判批次，响应/审计 `invalidatedSessions=0` |
| `regrade_assignment_question`（579–632） | M09 | 重判批次入口；放在 M05 路由文件中，业务/事务归 M09；M05 提供作业题定位/授权上下文 |

`rules.py`（20–63）与 `schemas.py` 全部 Owner M05。

**R-04 新增 `services/api/app/modules/assignments/service.py`（M05 独占）**

| 函数（行） | Owner | 说明 |
|---|---|---|
| `create_assignment_question_version`（23–64） | M05 | 唯一 Published AQV 级联：计算版本号、创建新 AQV 并 flush、切换 `aq.current_version_id`、调用 M06 `invalidate_question_sessions`、调用 M09 `enqueue_auto_regrade`；只 add/flush，不 commit/rollback |
| `apply_question_version_to_published_assignments`（67–126） | M05 | 查找使用该题目的已发布作业题，逐个调用 `create_assignment_question_version`；由 M04 `questions/router.py::publish_question_version` 调用，也供 M05 统一级联；不提交 |

> `assignments/service.py` 是 M05 独占业务命令文件，不是 M04 文件或共享文件；它内部调用 M06/M09 命令属于 M05 领域的跨模块事务委托。M04 `questions/router.py` 只导入并调用 `apply_question_version_to_published_assignments`，不拥有 AQV 级联实现。

### 4.12 `services/api/app/modules/questions/service.py`

文件相对路径 `services/api/app/modules/questions/service.py`，R-04 后为 M04 独占 helper，M05 不再共维护。

| 函数（行） | Owner | 说明 |
|---|---|---|
| `refresh_question_status`（12–27）、`_require_question_version`（30–43）、`_remove_temp_file`（46–50） | M04 | 题目状态/版本定位/临时文件；R-04 后文件内不再包含任何 AQV 级联或 M05 业务函数 |

> R-04 后原 `apply_question_version_to_published_assignments` 已从本文件删除并迁移到 M05 `services/api/app/modules/assignments/service.py`（67–126）；M05 统一实现还包括 `create_assignment_question_version`（23–64）。M04 `questions/router.py::publish_question_version` 在第 55 行导入该命令并在第 626 行调用；M05 `assignments/router.py::update_assignment_question` 的 published 分支同样调用 M05 helper。`questions/service.py` 因此不再是 M04/M05 混合文件。

### 4.13 规则、引导与跨域服务文件

| 文件 | 函数/位置 | Owner | 协调/说明 |
|---|---|---|---|
| `services/api/app/state_rules.py` | `run_belongs_to_current_version`（11–13）、`is_build_case`（21–23） | M09 | 判分当前版本门禁/构建结果识别 |
| 同上 | `effective_gdb_requested`（16–18） | M06 | 会话 gdb 需求判定 |
| `services/api/app/deploy_rules.py` | `bootstrap_should_create_demo_data`（17–25）、`seed_should_publish`（28–35） | M00 | 部署引导/seed 规则 |
| 同上 | `publish_gate_satisfied`（38–45）、`golden_matches_content`（48–60） | M04 | 题目发布门槛；改后需 M09 golden 执行联测 |
| `services/api/app/bootstrap.py` | `ensure_role`（14–20）、`ensure_user`（23–36）、`ensure_role_for_user`（39–44） | M01 | 引导创建身份实体；M00 只编排 |
| 同上 | `ensure_enrollment`（47–50） | M02 | 引导创建选课实体 |
| 同上 | `main`（53–119） | M00 | 一次性部署引导流程 |
| `services/api/app/services/node_scheduler.py` | 全部函数（34–180） | M12 | 见 4.4；R-05 后 `set_node_fence` 调用 M06/M09 fence 命令，不再直接写状态 |
| `services/api/app/services/regrade_service.py` | `enqueue_auto_regrade`（23–95）、`cancel_unfinished_runs_for_node_fence`（98–125）、`enqueue_manual_regrade`（128–180） | M09 | M05/M10 通过 enqueue 命令触发，不能自行写批次/run；fence 取消命令由 M12 在 TX-04 调用，只处理 queued/preparing/running、按 id 升序加锁、不 commit/不改 NodeFence |
| `services/api/app/services/snapshot_service.py` | `capture_snapshot`（15–20）、`store_snapshot_blob`（23–48） | M07 | M08 受理时调用；不在服务内 commit；M07 不创建/修改 `WorkspaceSnapshot`（归 M08） |
| `services/api/app/infrastructure/agent_client.py` | 全部函数 | M12 | Agent HTTP 契约；M04/M06/M07/M08/M09 是调用消费者，修改端点/错误映射需协调 |
| `services/api/app/env_profiles.py` | 全部函数 | M03 | M04/M06/M09 消费 profile snapshot/image |
| `services/api/app/idempotency.py` | 全部函数 | M08 | 提交请求指纹 |
| `services/api/app/http_idempotency.py` | 全部函数/类 | M00 | 通用 HTTP 幂等；认证/账号/名册敏感路径清单需 M01/M02 同意 |
| `services/api/app/exports.py` | 全部函数 | M11 | R-03 后 `_build_gradebook` 等只消费 M10 的 `build_course_gradebook`/`build_submission_grade_stats`/`course_grade_questions`；负责导出过滤、列组织、格式化和文件生成，不重算成绩、不修改源表 |

### 4.14 前端混合文件

#### `apps/web/src/api.ts`

Owner：F01；全部函数归 F01：

`getToken`、`setToken`、`notifyAuthExpired`、`ensureAuthChannel`、`broadcastToken`、`broadcastClear`、`withRefreshLock`、`performRefresh`、`refreshAccessToken`、`authFetch`、`apiJson`、`newIdempotencyKey`（1–179）。F02/F03 只消费，不直接修改。

#### `apps/web/src/App.tsx`

文件主责：F01（应用壳）；F02 共维护学生展示区域。

| 符号/区域（行） | Owner | 说明 |
|---|---|---|
| `Role`/`User` 等认证通用类型、`ChangePassword`（153–205）、`Login`（207–270） | F01 | 登录/改密/认证输入与错误处理 |
| `formatShortTime`（129–140）、`assignmentPhase`（142–151）、`streamSubmissionEvents`（272–330） | F02 | 学生时间/阶段显示和旧版 SSE |
| `App`（332–825）中的启动恢复、认证状态、登录态失效事件、登出/登出全部、角色分流（含教师转交 `ConsoleApp`）、权限过期清理 | F01 | 认证/应用壳区域；F02 只读该状态 |
| `App` 中的 `loadAll` 学生数据、实验/题目/成绩概览/最近提交/学生申诉/导出渲染 | F02 | 学生展示区域；与 F01 区域不能混改 |

#### `apps/web/src/ExperimentWorkspace.tsx`

文件主责：F02（工作台主体）；M13 共维护 AI 演示区域。

| 符号/区域（行） | Owner | 说明 |
|---|---|---|
| 所有文件树/代码编辑器/终端 iframe/布局/编译运行/提交/结果/进度/SSE 处理，以及 `FileTree`、`ResultsPane`、`MarkdownContent`、`escapeHtml`、`highlightCode`、`renderInline`、`markdownBlockStart`、`CodeEditor`、`fileIcon`、`formatClock`、`formatDate`、`errorMessage`、`clamp`、`readLayout`、`normalizeOutput`、`terminalUrl`、`flattenFiles`、`pickDefaultFile`、`commandText`、`processLog` 等 | F02 | 工作台非 AI 区域；后端契约见总览 3.2 |
| `Message`/`Reply` 类型（163–176）、`assistantReply`（552–701） | M13 | 纯前端规则模拟；不得冒充真实模型 |
| 聊天状态（727–729 的 `messages/ask/typing`、762 的 `chatRef`）、AI 初始问候（1058 附近）、聊天滚动（1078–1079）、评测完成后的演示消息拼装（1216–1225）、`handleAsk`（1284–1310）、AI 标识/聊天渲染（1375、1537–1579） | M13 | 只允许改 AI 演示区域；消息数据来源需保持服务端事实边界 |

#### `apps/web/src/ConsolePages.tsx`、`TeacherWorkspace.tsx`、`TeacherGovernance.tsx`、`ConsoleUI.tsx`、`ConsoleApp.tsx`

全部前端 Owner 为 F03。文件内部业务归属（用于与后端协作）：

- `ConsolePages.tsx`：`DashboardPage`→M03；`UsersPage`→M01；`CoursesPage`→M02；`ConfigPage`/`ProfilesPage`→M03；`NodesPage`→M12；`QuestionListPage`/`TaxonomyManager`/`QuestionEditPage`/`QuestionNewPage`/`QuestionBatchPage`→M04；`ExperimentListPage`/`ExperimentNewPage`/`ExperimentEditPage`→M05；`SubmissionsPage`→M08（run 展示由 M09 契约）；`AppealsPage`/`GradesPage`→M10；`ExportsPage`→M11；`useCourses` 是 F03 内部复用的课程下拉辅助。**这些页面的 Owner 仍是 F03，不因后端模块对应而改变文件所有权。**
- `TeacherWorkspace.tsx`：`AssignmentCard`（304–665）→M05（含重判批次入口展示，后端 M09）；`QuestionMetaEditor`（666–768）/`QuestionBankPanel`（769–1767）→M04；`SubmissionsPanel`（1768–1992）→M08/M09 读契约；`RegradeBatchView`（227–303）→M09；默认 `TeacherWorkspace`（1994–2145）当前未被入口直接引用，属 F03 遗留入口，建议 Frozen 待人工确认。
- `TeacherGovernance.tsx`：`AppealsPanel`/`GradesPanel`→M10；`ExportsPanel`→M11。
- `ConsoleUI.tsx`：F03 内部共享组件库，不是后端模块共享文件；只有 F03 修改。
- `ConsoleApp.tsx`：F03 应用壳；路由 `ADMIN_PAGES`/菜单把所有页面限制为 F03 拥有，管理员/教师角色显示差异属于 UI，不是权限最终判定。
- `ConsolePages.tsx`、`TeacherWorkspace.tsx`、`TeacherGovernance.tsx`、`ConsoleUI.tsx` 内部的 `responseError`、`pad`、`statusTone`、`statusText`、`formatTime` 等格式/辅助函数全部归 F03；`App.tsx` 中 F02 学生域 helper 全部归 F02。

#### `apps/web/src/AdminWorkspace.tsx`、`Student*`、CSS

| 文件/区域 | Owner | 状态/说明 |
|---|---|---|
| `AdminWorkspace.tsx` | F03 | 当前无入口引用；遗留/候选 Frozen，删除需人工确认 |
| `StudentAppeals.tsx`、`StudentExports.tsx`、`submissionEvents.ts`、`workspace.css` | F02 | 学生 UI/SSE/样式 |
| `ConsoleUI.tsx`、`ConsoleApp.tsx`、`TeacherGovernance.tsx`、`ConsolePages.tsx`、`TeacherWorkspace.tsx`、`console.css` | F03 | 后台 UI/组件/样式 |
| `styles.css` 全局与登录区域 / `.stu-*` 区域 | F01 / F02 | Shared；F01 文件保管；后台不使用该文件中的 `.adm-*`（后台在 console.css） |

### 4.15 R-01～R-05 最终归属对照（本次同步）

| 问题 | 文件/函数（当前行） | Owner 与事务 | 最终边界 |
|---|---|---|---|
| R-01 | `modules/auth/service.py::provision_roster_student_account`（28–51）、`update_account_display_name`（54–66）；`modules/courses/router.py::import_roster`（316–501） | M01 命令；M02 协调名册事务并提交 | M01 负责 User/UserRole/初始密码/must_change_password/display_name；M02 负责 CSV、冲突分类、Enrollment、审计、commit/rollback；M01 命令不提交 |
| R-02 | `modules/sessions/service.py::record_workspace_snapshot_usage`（41–60）；`modules/submissions/router.py::submit`（46–151） | M06 命令；M08 提交事务唯一协调者 | `Workspace.used_bytes` 经 M06 命令以行锁 + `max` 维护；`WorkspaceSnapshot` Owner 为 M08，唯一构造入口为 M08 `submit`；M07 只保留 `SnapshotBlob`/快照捕获 |
| R-03 | `modules/grading/service.py::course_grade_questions`（150–178）、`build_submission_grade_stats`（181–237）、`build_course_gradebook`（256–343）、`clamp_final_total`（146–147）；`exports.py::_build_gradebook`（164–276） | M10 唯一规则；M11 只读 Consumer | M10 拥有 best/统计/调分/截断规则；M11 调用 M10 读模型后只做导出过滤、列组织、格式化和文件生成 |
| R-04 | `modules/assignments/service.py::create_assignment_question_version`（23–64）、`apply_question_version_to_published_assignments`（67–126）；`modules/assignments/router.py::update_assignment_question`（447–575）；`modules/questions/router.py::publish_question_version`（586–654）；`modules/questions/service.py`（仅 M04 helper） | M05 AQV 级联；M04 发布发起/提交；M05 作业更新提交 | M05 `assignments/service.py` 是唯一 Published AQV 级联；M04 发布路由只调用它；M05 published 分支调用同一 helper；draft 分支原位更新、不创建重判、不调用 invalidate，响应/审计 `invalidatedSessions=0` |
| R-05 | `modules/sessions/fence_service.py::terminate_sessions_for_node_fence`（15–58）；`services/regrade_service.py::cancel_unfinished_runs_for_node_fence`（98–125）；`services/node_scheduler.py::set_node_fence`（138–180） | M06/M09 命令；M12 协调并唯一提交 | M12 锁 NodeFence/generation 后调用 M06/M09 命令；M06 命令终止会话/实例并清 ticket；M09 命令取消 queued/preparing/running run，按 id 升序加锁，不 commit、不改 NodeFence；unfence 不调用状态命令 |

> 以上归属与 [MODULE_BOUNDARIES.md](MODULE_BOUNDARIES.md) 的 TX-01/TX-04/TX-05/TX-06/TX-13 一致。R-01～R-05 均已独立验收通过并冻结；R-04/R-05 的正式冻结记录为 [R04_FREEZE_RECORD.md](R04_FREEZE_RECORD.md)、[R05_FREEZE_RECORD.md](R05_FREEZE_RECORD.md)。本次仅为文档同步，没有修改上述生产代码、测试或冻结记录。

## 5. 测试文件所有权

测试文件由被验证的模块主责；跨模块测试必须联合修改/验收。当前仓库未发现针对前端 `apps/web` 的自动化测试（前端主要靠构建/手工或后续补充）。

| 测试文件 | 主 Owner | 共同 Owner/说明 |
|---|---|---|
| `tests/test_agent_capacity.py` | M12 | Agent 容量 helper |
| `tests/test_agent_golden_snapshot.py` | M09 | golden 快照/清理 |
| `tests/test_agent_ws_registry.py` | M06 | 终端/IDE 连接注册表 |
| `tests/test_api_permissions.py` | M12 | 与 M01（角色权限）、M08（教师提交列表/审计）联合 |
| `tests/test_auth_flows.py` | M01 | M06（登出终止会话/终端绑定）、M00（幂等敏感响应）联合 |
| `tests/test_auth_origin.py` | M01 | M06（终端 Cookie/epoch）联合 |
| `tests/test_bootstrap_credentials.py` | M00 | 启动引导凭证 |
| `tests/test_config_security.py` | M00 | 配置密钥校验 |
| `tests/test_contract_routes.py` | M00 | Router 契约别名 |
| `tests/test_deploy_safety.py` | M00/M04/M09 | M00 bootstrap/seed；M04 publish gate；M09 学生/教师 run 投影 |
| `tests/test_exports.py` | M11 | 导出格式/安全 |
| `tests/test_gradebook_visibility.py` | M10 | 与 M11（导出成绩单查询）联合 |
| `tests/test_grade_appeals.py` | M10 | 与 M09（`latest_runs_by_submission`）联合 |
| `tests/test_grader_isolation.py` | M09 | Grader 隔离 |
| `tests/test_http_idempotency.py` | M00 | 通用 HTTP 幂等 |
| `tests/test_idempotency.py` | M08 | 与 M09（current version/build case）、M06（gdb rule）联合 |
| `tests/test_m02_users_courses.py` | M01/M02 | 账号/课程/名册联合 |
| `tests/test_m04_question_taxonomy.py` | M04 | 分类/标签/题目元数据 |
| `tests/test_me_courses.py` | M01/M02 | `/me` 课程列表联合 |
| `tests/test_new_features.py` | M04 | 部分管理/题目路由也涉及 M01；以题目版本/导入校验为主 |
| `tests/test_password_reset.py` | M01 | 与 M02（教师课程范围）联合 |
| `tests/test_problem_json.py` | M00 | 与 M01（登录锁/错误）联合 |
| `tests/test_progress_permission.py` | M05 | 作业进度可见性；读取 M08/M09 数据 |
| `tests/test_question_export.py` | M04 | 题目包导出 |
| `tests/test_refresh_lock.py` | M01 | refresh 轮换锁 |
| `tests/test_snapshot_consistency.py` | M07 | 快照窗口 |
| `tests/test_sse_reset.py` | M09 | SSE/事件重放 |
| `tests/test_worker_current_guard.py` | M09 | 与 M08（current 指针）、M12（generation）、M07（image/snapshot 上下文）联合 |
| `tests/test_worker_event_sequence.py` | M09 | 事件序号 |
| `tests/test_p1_r01_roster_identity.py` | M01/M02 | R-01 账号供应命令/名册事务边界结构性测试 |
| `tests/test_p1_r02_submission_boundary.py` | M08 | R-02 提交受理边界结构性测试（M06 用量命令、M07 blob、M08 自有 WorkspaceSnapshot） |
| `tests/test_p1_r03_grade_projection.py` | M10/M11 | R-03 成绩唯一规则与导出消费读模型结构性测试 |
| `tests/test_p1_r04_assignment_question_version.py` | M05/M04 | R-04 AQV 级联唯一实现、M04 发布调用、draft 不失效/重判的结构性测试 |
| `tests/test_p1_r05_fence_dispatch.py` | M12/M06/M09 | R-05 fence 命令委派结构测试：M12 调 M06/M09，不直接改状态 |
| `tests/postgres/test_m01_auth_concurrency.py` | M01 | auth 并发/账号锁 |
| `tests/postgres/test_m02_phase1_concurrency.py` | M01/M02 | 管理员/教师/课程并发联合 |
| `tests/postgres/test_m03_p0_fence_cleanup.py` | M12 | 与 M06（会话清理/停止）、M09（run 取消）联合；R-05 后 `stop_sandbox` patch 接缝迁到 `fence_service`，断言保持 |
| `tests/postgres/test_m03_p0_fence_session.py` | M12 | 与 M06（会话创建/恢复）联合；R-05 后使用 M06 fence 命令接缝 |
| `tests/postgres/test_m03_p0_fence_worker.py` | M09/M12 | 与 M08（current 指针）联合；R-05 后使用 M06/M09 fence 命令接缝 |
| `tests/postgres/test_m04_taxonomy_concurrency.py` | M04 | 分类树并发 |
| `tests/postgres/test_r01_roster_identity_postgres.py` | M01/M02 | R-01 真实 PostgreSQL：账号事务/回滚/显示名更新/角色边界 |
| `tests/postgres/test_r02_submission_workspace_usage_postgres.py` | M08/M06 | R-02 真实 PostgreSQL：Workspace 用量命令、快照/提交原子性与失败回滚 |
| `tests/postgres/test_r03_grade_projection_postgres.py` | M10/M11 | R-03 真实 PostgreSQL：成绩读模型与导出投影一致性 |
| `tests/postgres/test_r04_assignment_question_version_postgres.py` | M05/M04 | R-04 真实 PostgreSQL：Published AQV 级联、draft 原位更新且 session/ticket 不变、invalidatedSessions=0、重判/响应/审计 |
| `tests/postgres/test_r05_fence_commands_postgres.py` | M12/M06/M09 | R-05 真实 PostgreSQL：同事务终止/取消、锁序、无直接跨写、unfence 不调用 |
| `tests/conftest.py`、`tests/postgres/conftest.py`、`tests/postgres/pg_support.py` | M00 | 测试基础设施；不是业务实现 |
| `tests/postgres/m03_support.py` | M12/M09 | M03 fence 场景测试支持；修改需 M06/M08/M09/M12 回归相关并发套件 |

## 6. 迁移文件所有权

工具链（`alembic.ini`、`env.py`、`script.py.mako`）Owner M00。所有**既有迁移文件均视为 Frozen 历史**：不得直接编辑已发布的 revision；新增 schema 变更由数据 Owner 提出，由 O01/M00 的部署窗口执行新迁移。`services/api/alembic/versions/.gitkeep` 是目录占位文件，归 M00、无业务语义。下表是各 revision 的业务归属/未来修改协调方：

| 迁移文件 | 业务 Owner/协调方 | 说明 |
|---|---|---|
| `4d03cdbc8955_init.py` | M00 保管；全部持久化模块为 consumer | 初始全量 schema 基线；只保留历史，不能改 |
| `8f3a1c2b7d90_grade_adjustments_appeals.py` | M10 | 调分/申诉表 |
| `a7b8c9d0e1f2_question_taxonomy_and_regrade.py` | M04（主）+ M09（regrade 约束/索引） | 分类树/标签与重判批次唯一约束调整混合 |
| `b1d2e3f4a5c6_export_jobs.py` | M11 | 导出任务表 |
| `b2c3d4e5f6a7_refresh_rotation_grace.py` | M01 | refresh 替换链/宽限 |
| `b8c9d0e1f2a3_user_session_epoch.py` | M01 | 用户 session epoch |
| `c3d4e5f6a7b8_submission_node.py` | M08 | Submission.node_id |
| `c4f5a6b7d8e9_m03_fence_generation.py` | M12（主）+ M09（GradeRun.node_generation/索引） | NodeFence.generation 与 GradeRun.node_generation 混合，必须联合 |
| `c9d0e1f2a3b4_state_constraints.py` | M00 保管 + M05/M06/M08/M09 | 作业题当前版本 FK、Submission current FK、GradeRun superseded FK、活动会话部分唯一索引 |
| `d0e1f2a3b4c5_admin_profiles_idempotency.py` | M00 保管 + M01/M03/M04/M06/M07 | 环境档案/设置、题目版本 metadata、refresh 父链、沙箱 mode/gdb、幂等记录、SessionProcess 混合迁移 |
| `d4e5f6a7b8c9_workspace_node.py` | M06 | Workspace 节点字段 |
| `e5f6a7b8c9d0_auth_sessions.py` | M01 | AuthSession/认证元数据 |
| `f6a7b8c9d0e1_node_fences.py` | M12 | 节点 fence 表 |

**迁移变更规则**：任何模块修改自己实体导致 schema/约束变化时，必须（1）由该实体 Owner 发起；（2）M00 检查 ORM 与迁移链；（3）涉及跨模块表/列时通知对应 Owner；（4）新增 revision，禁止改动 Frozen 历史迁移；（5）回归相关 PostgreSQL 并发测试和部署启动。

## 7. 交付运维文件所有权

| 文件/组 | 权限 | Owner | 共同确认/保护规则 |
|---|---|---|---|
| `ops/docker-compose.yml`、`ops/b-node/docker-compose.yml`、`ops/b-node/*.service`、`ops/systemd/**` | Owner | O01 | Compose 服务/启动命令/环境变量变化需涉及模块及部署负责人评审；不改变业务 API 契约 |
| `ops/images/{toolchain,ide,nginx}.Dockerfile` | Owner | O01 | toolchain 变更需 M09（+M07）确认；ide 变更需 M06；Nginx 需 M00/M06 确认 |
| `ops/.env.example` | Owner | O01 | 变量名/默认值为部署契约；不写真实密钥；业务参数变化需对应模块确认 |
| `ops/deploy.sh`、`ops/firewall.sh`、`ops/stability_m1.py`、`ops/monitoring/**`、`ops/security/**` | Owner | O01 | 稳定性/告警/配额脚本不改变业务规则；监控告警阈值/规则变更需 O01+被监控模块 |
| `ops/backup/{pg_backup.sh,replicate.sh,encrypt_backups.sh,backup-gpg-setup.sh,*.service,*.timer,README.md}` | Owner | O01 | 备份/PITR/恢复验证；不写业务表以替代修复；保留策略需数据 Owner 确认 |
| `.github/workflows/ci.yml` | Owner | O01 | CI 入口；改动测试选择/依赖需各模块 Owner 回归对应测试 |
| `services/api/Dockerfile`、`services/agent/Dockerfile`、三份 requirements | Owner | O01 | 镜像/依赖改动需 API/Agent 相关模块确认；不绕过依赖锁定/供应链评审 |
| `ops/nginx/conf.d/default.conf`、`ops/b-node/nginx/default.conf`、`ops/backup/gc_snapshots.sh`、`ops/b-node/worker-b-grants.sql`、`ops/verify_grader_root.py` | Shared | O01 配置/脚本 Owner | 共同 Owner/修改规则见第 3 节；这些是最高风险运维共享文件 |

### 7.1 O01 运维目录文件分组

以下分组均在 `ops/` 下，除第 3 节已列出的 Shared 文件外，均归 O01 独占。分组用于覆盖当前 Git 跟踪的全部运维文件，不需要把每个 YAML/systemd/JSON 再拆成业务所有权：

| 目录/文件组 | 包含的当前文件（组内全部 O01 Owner） | 特例/说明 |
|---|---|---|
| `ops/b-node/` | `docker-compose.yml`、`README.md`、`ospilot-agent-tunnel.service`、`ospilot-db-tunnel.service`、`nginx/`、`worker-b-grants.sql` | `nginx/default.conf` 与 `worker-b-grants.sql` 为 Shared，见第 3 节；tunnels 仅私有网络运维 |
| `ops/backup/` | `README.md`、`backup-gpg-setup.sh`、`encrypt_backups.sh`、`gc_snapshots.sh`、`pg_backup.sh`、`replicate.sh`、`ospilot-pg-backup.{service,timer}`、`ospilot-replicate.{service,timer}`、`ospilot-snapshot-gc.{service,timer}` | `gc_snapshots.sh` 为 Shared，见第 3 节；备份/复制/PITR 保留策略回归需相关数据 Owner |
| `ops/images/` | `ide.Dockerfile`、`nginx.Dockerfile`、`toolchain.Dockerfile` | toolchain 为 Shared（M09/M07）；其余 O01 |
| `ops/monitoring/` | `README.md`、`alert_sink.py`、`alertmanager.yml`、`alerts.yml`、`backup_health.sh`、`blackbox.yml`、`docker-compose.yml`、`install.sh`、`monitoring.env.example`、`prometheus.yml`、`ospilot-alert-sink.service`、`ospilot-backup-health.{service,timer}` | 告警阈值/监控目标改变需 O01 + 被监控模块确认 |
| `ops/security/` | `README.md`、`generate_image_sbom.py`、`image-lock.json`、`ospilot-workspace-quota.{service,timer}`、`sbom-syft.tar.gz`、`sbom/*`、`vuln-scan-summary.json`、`workspace_quota.sh` | `sbom/*`、`vuln-scan-summary.json`、`image-lock.json`、`sbom-syft.tar.gz` 是生成/供应链证据，按 Frozen/再生成流程处理；不手工编辑；工具链/镜像变化需 M09/M06 审核 |
| `ops/systemd/` | `ospilot-firewall.service` | 与 `ops/firewall.sh` 配套，O01 |
| `ops/` 根文件 | `.env.example`、`deploy.sh`、`docker-compose.yml`、`firewall.sh`、`stability_m1.py`、`verify_grader_root.py` | `verify_grader_root.py` 为 Shared（M09）；其余 O01；部署变量/启动命令变化按契约评审 |

`services/api/requirements.txt`、`services/agent/requirements.txt`、`requirements-dev.txt`、`pytest.ini`、`.gitignore`、`.gitattributes`、`apps/web/{package.json,package-lock.json,tsconfig.json,vite.config.ts,index.html}` 的归属分别见第 2 节和 O01 清单；不在上面的 `ops` 分组内重复。

## 8. 高冲突文件排行与保护建议

1. **`services/api/app/models.py`**：所有实体集中，任何模块都可能改；按数据 Owner + M00 保管 + 新迁移。
2. **`services/api/app/worker.py`**：M00/M06/M09/M11/M12 共用；判分 M09 主责，进程循环 M00；新任务类型必须联合。
3. **`services/agent/app.py`**：M06/M07/M09/M12 共用同一 FastAPI/Docker 边界；按函数区间修改，端点/鉴权/镜像参数联合回归。
4. **`apps/web/src/ConsolePages.tsx`**：F03 独占但跨几乎所有后端业务页面，文件大；按页面函数修改，API 契约变更需对应后端模块与 F03 联验。
5. **`apps/web/src/App.tsx`/`ExperimentWorkspace.tsx`**：认证壳 + 学生业务；工作台 + AI 演示；按区域/函数保护。
6. **`services/api/app/modules/{administration,grading,sessions}` 大 Router/Service，以及 `assignments/router.py`**：函数级多 Owner；不得按“目录归属”直接整体改动。`assignments/service.py` 是 M05 独占业务命令文件，不在混合文件之列，但其内部跨调 M06/M09 命令需按 TX-04/TX-06 联合回归。
7. **`services/api/app/modules/grading/service.py`、`assignments/router.py`、`sessions/router.py`、`state_rules.py`、`deploy_rules.py`、`bootstrap.py`**：跨模块函数同文件；变更前先查第 4 节归属。R-04 后 `questions/service.py` 已是 M04 独占 helper，不再是共享文件。
8. **Ops 高风险共享项**：Nginx 终端路由、B Worker DB 授权、快照 GC、toolchain 镜像；任何“顺手修改”都可能越过业务 Owner。

## 9. 文件所有权结论

- **R-01～R-05 最终归属已同步**：`modules/auth/service.py` 账号命令、`modules/assignments/service.py` 唯一 AQV 级联、`modules/sessions/fence_service.py` 会话终止命令、`modules/sessions/service.py::record_workspace_snapshot_usage`、`services/regrade_service.py::cancel_unfinished_runs_for_node_fence` 已登记；`WorkspaceSnapshot` 从 M07 移至 M08；M10 `grading/service.py` 统一成绩规则，M11 `exports.py` 仅消费读模型。R-01～R-05 均已独立验收通过并冻结。
- 代码、测试、迁移、运维文件均已落入明确模块；混合文件已有函数/类/区域级归属，而不是笼统目录归属。
- 当前无法明确归属真实 AI 后端的文件：不存在；M13 仅拥有前端演示区域与未来预留职责。
- 高风险共享文件集中在第 3 节和第 8 节；它们不要求现在拆分，但必须按 Owner/Shared/Frozen 规则修改。
- 全部既有迁移、遗留未引用前端文件、历史证据与生成物建议保持 Frozen；任何删除/重构需人工确认。
- 本次同步只修改六份模块文档；未移动/拆分/重命名生产文件，未修改任何测试、模型、迁移、配置或冻结记录。P2/P3（如 R-06 Worker current 指针、R-08 O01 运维处置、R-12 AuditLog 直接写入、R-13 bootstrap 写入清单、R-14 密码重置读取）继续按后续计划处理；18 模块独立审计尚未开始。
