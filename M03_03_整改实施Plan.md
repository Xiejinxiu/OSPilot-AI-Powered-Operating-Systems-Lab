# M03 Phase 1：整改实施 Plan

- 基线：HEAD `dbf57d57463304f58811527b3b8591bd4383e00c`（分支 `M2`，与 `main`/`origin/main` 一致）。
- 本文件是**计划**，不是已实现功能。代码位置以 HEAD 行号为准；并行 M02 改动不影响 M03 逻辑但可能使 `administration/router.py` 行号偏移。
- 证据标注：**[已证实]** 当前代码直接可见；**[推断]** 由代码/框架语义推导；**[待验证]** 需要 PostgreSQL/Agent 并发或故障注入实验确认。

## 0. 整改目标与原则

1. **先安全/正确性后治理**：先关闭 fence 结果安全、隔离竞态、容量超卖与资源泄漏；再处理环境 digest、配置 Schema、可观测性。
2. **隔离依赖数据库，不依赖 Agent 可用性**：fenced 状态、run 取消/失效、新会话/新任务阻断、成绩拒绝必须在数据库事务内生效；Agent 容器清理异步可靠化（Outbox）只做资源最终一致性。
3. **单 API 进程优先**：当前部署为单 uvicorn API；数据库行锁/advisory lock/DB Outbox 足够，不为此引入 Redis/MQ。多 API 副本作为条件项实施 DB 预留。
4. **向后兼容**：新增字段/索引/任务表均为加法；先加可空列 → 回填/预置 → 再启用严格校验；不改变既有 API 字段语义、不破坏既有题目快照与历史成绩。
5. **每个修复有回归测试**：并发/锁行为用真实 PostgreSQL（不能用 SQLite 证明 `FOR UPDATE`/锁竞争）；Agent/Worker 交互用 stub + 集成测试分层（详见测试矩阵）。

## 1. 优先级总览

| 优先级 | 编号 | 项目 | 触发条件/依赖 |
|---|---|---|---|
| P0 | M03-P0-01 | Fence Generation + 取消所有非终态 run | 先迁移 generation 列；需与 P0-02 同锁顺序设计 |
| P0 | M03-P0-02 | Worker 提交新鲜行锁校验 / 租约归属 / 成绩原子性 | 依赖 P0-01 generation 字段 |
| P0 | M03-P0-03 | Fence 与新会话创建/resume 的 TOCTOU | 依赖 P0-01；会话提交前校验 generation/fence |
| P0 | M03-P0-04 | Fence 清理 Outbox（异步 stop/delete/disconnect + 重试/幂等） | 可与 P0-01 同事务写入；依赖新表 |
| P1 | M03-P1-01 | Agent 总容量硬限制 + IDE 单节点预检 + 容量口径统一 | 不依赖 DB 迁移（API/Agent 代码） |
| P1 | M03-P1-02 | 已有会话/Workspace resume 纳入容量准入 | 依赖 P1-01 统一口径/预留 |
| P1 | M03-P1-03 | 数据库级原子 Reservation + TTL 回收 | 先决定是否支持多 API 进程；默认单进程可后置但表结构一次设计好 |
| P1 | M03-P1-04 | 会话创建事务拆分/幂等/Saga 补偿/孤儿清理 | 与 P1-03 的预留生命周期协同 |
| P1 | M03-P1-05 | SandboxInstance↔Docker 对账 + Reaper 扩展 | 依赖 Agent 列表接口；与 P0-04 互补 |
| P2 | M03-P2-01 | 环境档案版本并发保护/约束/输入校验 | 需迁移部分唯一索引 + 应用锁 |
| P2 | M03-P2-02 | 最后 active 版本保护/显式停用 | 无需迁移；先定产品语义 |
| P2 | M03-P2-03 | 镜像 digest 锁定/快照完整性与静默回退消除 | 需迁移 digest 列；需镜像分发/检查能力 |
| P2 | M03-P2-04 | 一次性终端票据与 HTTP 幂等回放冲突 | 无迁移（幂等中间件/响应处理） |
| P2 | M03-P2-05 | 节点拓扑变更（B 下线）保护 | 无迁移；与 Agent 路由相关 |
| P3 | M03-P3-01 | 平台配置 Schema/白名单/运行时加载/审计 | 无迁移（可复用 key/value）；先定运行时可调白名单 |
| P3 | M03-P3-02 | 总览/前端数据新鲜度与轮询保护 | 无迁移；前端 + API 追加字段 |
| P3 | M03-P3-03 | 监控指标与对账看板（容量差异、Outbox 积压、孤儿数、租赁过期、fence 事件） | 依赖 P0-04/P1-05；无迁移（或独立指标表） |

## 2. 详细整改项

### M03-P0-01 Fence Generation + 取消所有非终态判题 run

| 项目 | 内容 |
|---|---|
| 问题 | Fence 只取消 queued run，preparing/running 不失效；`node_fences` 只有布尔 `fenced`，没有隔离代次；fence→unfence 后旧 Worker 可提交成绩；fence 与会话/claim/commit 之间存在 TOCTOU。 |
| 代码位置 | `services/api/app/services/node_scheduler.py:119-195`（`set_node_fence`）；`worker.py:214-261,277-558`；`models.py:113-119,407-438`；迁移 `f6a7b8c9d0e1_node_fences.py`。 |
| 证据 **[已证实]** | `node_scheduler.py:164-174` 仅 `GradeRun.status == "queued"` 被取消；`node_scheduler.py:133-151` 会话/实例清理在 commit 前同步调用 Agent 且吞异常；`worker.py:468-480` 最终只查 `NodeFence` 布尔值；`node_fences` 模型无 generation 字段。 |
| 风险 | 隔离节点在途判题结果被写入；fence→unfence 后学生成绩被本应隔离的节点产生；fence 与新会话并发时新会话在 fenced 节点 ready；无法形成可审计的隔离周期。 |
| 修改方案 | ① 迁移 `node_fences.generation BIGINT NOT NULL DEFAULT 0`，预置/按需 upsert A、B 节点行；② `set_node_fence(fenced=True)` 在同一事务先锁 NodeFence 行并 `generation += 1`，再锁并取消该 node 上 `queued/preparing/running` 全部非终态 run（置 `cancelled, error_code='node_fenced', finished_at, lease_expires_at=NULL`，建议清 `lease_token`），写事件与审计（含 generation）；③ fence 同时终止 sessions/标记 SandboxInstance，并写 Outbox（见 P0-04）；④ `claim_run` 先锁/读 NodeFence 行：fenced=true 不领取，否则将 generation 写入 run；⑤ Worker 提交在事务内锁 NodeFence 行 + GradeRun 行并校验 generation/status/token（见 P0-02）；⑥ unfence 仅置 false、不重置 generation。 |
| 涉及模块 | API（node_scheduler、administration）、Worker、DB、审计/SSE（可选事件） |
| 数据库影响 | 需要迁移：`node_fences.generation`、`grade_runs.node_generation`；建议索引 `grade_runs(node_id,status)`；预置 node 行（A/B 或按配置）。 |
| 兼容性 | 新列有默认值，旧 Worker 部署期间需版本兼容：旧 Worker 不写 node_generation 时校验会失败而拒绝提交（安全侧）；滚动升级需先升级 Worker/API 或短暂清空/兼容 null=0（明确策略：发版窗口停止 Worker 或把 null/0 视作旧代次并禁止在 fence 后提交）。既有 done/error/timeout/cancelled 历史行保持不动。 |
| 测试 | PG 并发：fence 与 claim、fence 与成绩提交、fence→unfence（旧 Worker 不能提交）、重复 fence generation 单调、generation 审计；Worker 单元测试（新鲜读、token 不匹配拒绝）；见 `M03_04` T-05..T-08、T-10。 |
| 优先级 | P0 |

### M03-P0-02 Worker 提交前新鲜行锁校验、租约归属与成绩原子性

| 项目 | 内容 |
|---|---|
| 问题 | `process_run` 在 commit 后保留 identity-mapped 的 GradeRun（`expire_on_commit=False`），后续 `db.get` 可能不刷新；租约/状态检查可能基于旧对象；最终写成绩没有 NodeFence/GradeRun 行锁；无租约心跳续租；fenced 分支提交残留 TestResult。 |
| 代码位置 | `services/api/app/db.py:6-10`；`worker.py:277-318,349-415,431-480,493-544,545-556`；`grading/router.py:57`；`state_rules.py:11-13`。 |
| 证据 **[已证实]** | `SessionLocal(..., expire_on_commit=False)`；`worker.py:318` commit 后对象未过期；`worker.py:431` 只 `db.get(GradeRun, run.id)`；`worker.py:468` 只普通 `db.get(NodeFence)`；`worker.py:440-480` TestResult 在 fence 判断前构造/加入；lease 只在 245-246、300-301 设置。 |
| 风险 | fence/unfence、租约过期重领、其它 Worker 取消后，旧 Worker 仍提交 done/score 并覆盖状态；同一 run 被两个 Worker 处理产生双份结果；租约过长判题被误重领；cancelled run 仍留 TestResult。 |
| 修改方案 | ① 所有提交/状态变更事务内用 `SELECT ... FOR UPDATE` 或 `populate_existing=True` 重新读取 GradeRun，禁止依赖 identity map 旧值；② 最终提交统一事务：锁 NodeFence 行（FOR SHARE/UPDATE，锁顺序固定）→ 锁 GradeRun 行 → 校验 `node_id==WORKER_NODE、status=="running"、lease_token==token、node_generation==generation、fenced==false`、submission/snapshot/版本有效 → 写 TestResult/score/done/current 指针/事件 → commit；失败则保持/写 cancelled 或 error，不写分数；③ fence 分支写 cancelled 前不要提交已构造的 TestResult（先判断再构造，或回滚该部分）；④ 增加 lease 续租（心跳）或明确超时策略：长判题期间定时更新 `lease_expires_at`（独立连接/线程或分阶段续租），并保证 fetch token 最新；⑤ 增加 `lease_heartbeat_at`（可选，或复用 expires_at）用于观测；⑥ 保留 `claim_run` 的 `SKIP LOCKED`，节点 fence 检查移入同一 NodeFence 行锁事务。 |
| 涉及模块 | Worker、DB、Agent（超时/取消配合，可选） |
| 数据库影响 | 复用 `lease_expires_at` 无需新列（可选加 `lease_heartbeat_at`/attempt 记录）；P0-01 的 `node_generation` 必填。 |
| 兼容性 | 不改 API 字段；Worker 与 API 同版本部署；旧 Worker 滚动期间需按 P0-01 发版策略处理。 |
| 测试 | PG 并发：两个 Worker 同时 claim 同一 run（一个成功）、旧 lease 持有者在重领后提交被拒、fence/unfence 提交竞态、TestResult 残留检查、lease 过期与心跳；见 `M03_04` T-07、T-08、T-10、T-11。 |
| 优先级 | P0 |

### M03-P0-03 Fence 与新会话创建/恢复的 TOCTOU

| 项目 | 内容 |
|---|---|
| 问题 | `launch_or_resume_session` 只在创建流程中读一次 `NodeFence`（普通 SELECT，无锁）；fence 事务看不到未提交的新 session；Agent 创建期间/之后可能 fence 提交，新会话随后 ready 在 fenced 节点。已有 session/workspace resume 也只查一次且绕过容量。 |
| 代码位置 | `services/api/app/modules/sessions/service.py:184-239,268-306,307-309`；`node_scheduler.py:49-57,119-195`；`sessions/router.py:64-85,282-311`。 |
| 证据 **[已证实]** | `service.py:220-222` 只 `db.get(NodeFence, node_id)`；之后无再次检查；`node_scheduler.py` fence 查询 sessions 与会话事务无共同锁；`service.py:212-218` 已有 session/workspace 不 reserve。 |
| 风险 | 管理员隔离后新学生会话仍被创建/运行；容器/工作区落在故障节点；容量按节点统计失真。 |
| 修改方案 | ① 节点选择/预留时对 NodeFence 行加共享锁或把 generation 读入预留记录；② 在 Agent 返回后、写 `ready` 与 commit **之前**重新加锁校验节点仍未被 fence 且 generation 未变（对新建与重建路径都执行）；若已变化：终止/失败该会话、释放预留，并触发对 Agent 已创建容器的清理（Outbox/补偿）；③ 已有 session/workspace 恢复同样校验 fence+generation，且接入容量准入（P1-02）；④ 与 P0-01 统一 NodeFence 行锁顺序，避免死锁。 |
| 涉及模块 | API（sessions/service、node_scheduler）、DB、Agent（清理补偿）、前端（错误码展示可选） |
| 数据库影响 | 依赖 P0-01 generation 列；如需在预留中记录 generation，可在会话/预留行记录（`node_reservations.generation` 建议）。 |
| 兼容性 | 正常无 fence 流程行为不变；被 fence 的创建返回明确的 409/503，不再静默成功；错误响应为新增情形。 |
| 测试 | PG 并发（带 commit gate）：session 创建与 fence 交错、fence 先/后提交、恢复会话遇 fence、Agent 成功后 fence 触发清理；见 `M03_04` T-05、T-06。 |
| 优先级 | P0 |

### M03-P0-04 Fence 清理 Outbox（可靠异步 Agent 清理）

| 项目 | 内容 |
|---|---|
| 问题 | Fence 在数据库事务内同步调用 Agent stop（失败被吞），DB 仍标 terminated/stopped；无重试/执行记录；不 disconnect；不 delete 容器；fence 把 stopped 会话改 terminated 后 reaper 不再 destroy；Agent 不可用时残留容器/连接，DB 无法观测。 |
| 代码位置 | `node_scheduler.py:133-189`；`services/agent/app.py:894-904,907-933`；`worker.py:79-146`；迁移（新增表）。 |
| 证据 **[已证实]** | `node_scheduler.py:141-147` try/except 吞异常，148-150 无条件置 terminated；152-159 无条件 SandboxInstance stopped；未调用 `disconnect_sandbox`/`delete_sandbox`；`worker.py:128-146` 仅 stopped 会被 destroy；fence 后 stopped 变 terminated。 |
| 风险 | 被隔离节点上容器仍运行/可连接（已有 WS 未断）、磁盘容器泄漏、隔离不彻底；无法知道哪些清理失败；重复 fence 重复调用 Agent。 |
| 修改方案 | ① 新增 Outbox 表（建议名 `m03_cleanup_jobs` 或通用 `outbox_jobs`）：id、node_id、session_id、action(stop/delete/disconnect)、payload JSONB、dedupe_key unique、status、attempts、available_at、lease_until、last_error、created_at、processed_at；② `set_node_fence` 事务内为每个被终止会话写入清理 jobs（可包含 stop+delete+disconnect；对 queued run 可选写取消事件/清理）；与 fence 状态同事务 commit；③ 后台 Worker 轮询 `FOR UPDATE SKIP LOCKED`，调用 Agent（幂等；404 视为已清理），成功 done、失败退避重试、超阈值 dead 并告警；④ Agent 可新增/复用 `DELETE /v1/sandboxes/{id}`（删除容器）与 `/disconnect`，清理语义为停止+删除容器并断开代理 WS；⑤ fence 仍是快速路径可保留 best-effort stop 但不得因失败改变 DB 安全语义；⑥ 扩展 reaper 覆盖 failed/creating 过期/terminated 遗留（见 P1-05），Outbox 不替代对账。 |
| 涉及模块 | API（node_scheduler、new cleanup worker）、Worker、Agent、DB、审计/监控 |
| 数据库影响 | 新增 Outbox 表及索引（status, available_at; dedupe key；node_id）。 |
| 兼容性 | 需要 Worker 新循环/功能开关；旧版本部署期间 jobs 可积压；Agent 已有 stop/delete/disconnect 接口，无需破坏性改动（如需 bulk 清理仅新增）。 |
| 测试 | 故障注入：Agent 不可用/超时/404、Outbox 重复消费、Worker 崩溃重领、Outbox 积压；集成验证容器最终删除/WS 断开；见 `M03_04` T-09、T-12、T-13。 |
| 优先级 | P0 |

### M03-P1-01 Agent 总会话容量硬限制、IDE 配额预检统一与容量口径

| 项目 | 内容 |
|---|---|
| 问题 | Agent `create_sandbox` 只对 IDE 配额加锁校验，总容量 `NODE_SESSION_CAPACITY` 只上报不拦截；API 单节点分支不预检 IDE 配额；API 与 Agent 各自配置 `ide_quota`/`node_session_capacity` 可漂移；Agent 的 active 容器口径与 DB 会话/预留口径不一致。 |
| 代码位置 | `services/agent/app.py:53-54,219-221,533-542,545-692,624-630`；`services/agent/capacity.py:6-33`；`services/api/app/services/node_scheduler.py:49-100`；`services/api/app/config.py:28-31`；`administration/service.py:102-144`。 |
| 证据 **[已证实]** | `create_sandbox` 中终端分支无容量检查；IDE 分支仅 `ide_quota_used() >= IDE_QUOTA`；`NODE_SESSION_CAPACITY` 仅见 `node_capacity()`；单节点调度 `if len(nodes)==1` 仅查健康与总容量（`node_scheduler.py:69-74`）。 |
| 风险 | 调度计数偏差/恢复绕过时节点实际超容量；IDE 配额在单节点调度不预检，等 Agent 返回 409 才失败；API/Agent 配置不一致造成行为不可预测；容量显示误导。 |
| 修改方案 | ① Agent `create_sandbox` 在进程锁内（或 per-node admission lock）统计活跃会话容器 + **正在创建中的占位**，同时检查总容量上限与 IDE 配额；超限返回固定 409 错误码（如 `NODE_CAPACITY_FULL`/`IDE_QUOTA_EXHAUSTED`）；终端/IDE 都走准入；准入函数抽纯函数供单测；② API `choose_workspace_node` 单节点分支也按同一 IDE 配额逻辑预检；③ 统一口径：明确环境变量为部署硬上限，`platform_settings`（若 P3 启用）为运行时策略且不能超过硬上限；Agent 收到的限额以 API 传入并取 min(硬上限, 策略) 或 API 读取一致值；至少记录/展示两处值并告警漂移；④ 管理视图展示 DB 在线数、API 预留数、Agent active/IDE 及最后探测时间（见 P3-02），差异可见。 |
| 涉及模块 | Agent、API（scheduler、administration）、配置/部署（不改部署文件，但需说明 env 语义）、前端（容量展示可选） |
| 数据库影响 | 无（API/Agent 代码）；如记录限额来源/版本可在审计/日志中体现。 |
| 兼容性 | Agent 新增 409 错误码；API 映射为既有 `node capacity full`/`IDE_QUOTA_EXHAUSTED` 或新增 detail；不改变 API 字段。部署硬上限仍兼容 env；不将配额强拉到 platform_settings 直到 P3 决策。 |
| 测试 | Agent 单元（准入纯函数、并发创建不超总容量/IDE）、Agent 集成（fake Docker）；API 调度单节点/双节点 IDE 与容量边界；见 `M03_04` T-02、T-14、T-15。 |
| 优先级 | P1 |

### M03-P1-02 已有会话/Workspace 恢复纳入容量准入

| 项目 | 内容 |
|---|---|
| 问题 | 已有作业会话（ready/idle/stopped）或 Workspace 直接复用原节点，不调用 `choose_workspace_node`/不检查健康与容量；stopped 恢复会重新创建容器，可能突破节点上限。 |
| 代码位置 | `services/api/app/modules/sessions/service.py:194-239,240-281`；`node_scheduler.py:49-116`；`models.py:270-281,284-314`。 |
| 证据 **[已证实]** | `service.py:212-218` 仅无 session 且无 workspace 才 reserve；`service.py:240-281` 恢复/重建容器；`service.py:236-239` ready/idle 同模式直接回票据；只有 fence 检查在 220-222。 |
| 风险 | 学生通过反复恢复已有 stopped/workspace 会话绕过容量上限；单 API 进程下也会超卖；节点过载/健康恶化时仍继续创建容器。 |
| 修改方案 | ① 恢复需要重建容器（stopped、或模式/gdb 变化）时执行容量准入：优先原节点容量/健康检查，满则按策略拒绝（409）或迁移（若产品允许；需同步工作区，先不做自动迁移）；ready/idle 同模式仅发票据不新建容器，可不检查总容量但需检查节点健康/fence（可按产品）；② 将 node_id 绑定语义明确为偏好节点，容量检查必须每次容器创建都做；③ 可引入“已有会话预留”概念，确保并发恢复不超限；④ 与 P1-03 数据库预留统一。 |
| 涉及模块 | API（sessions/service、node_scheduler）、DB、前端（409 提示） |
| 数据库影响 | 依赖 P1-03 若用 DB 预留表；无新增会话状态。 |
| 兼容性 | 满容量时原本成功的恢复可能收到 409（为正确行为）；不改变字段；节点不可用时 fail-fast。 |
| 测试 | 单节点填满后恢复 stopped 会话被拒/不超容量、双节点节点满/不健康时行为、ready 同模式不创建容器；见 `M03_04` T-02、T-03。 |
| 优先级 | P1 |

### M03-P1-03 数据库级原子 Reservation 与 TTL 回收

| 项目 | 内容 |
|---|---|
| 问题 | `_NODE_RESERVATIONS`/`_NODE_IDE_RESERVATIONS` + `threading.Lock` 仅在单 API 进程有效；无 TTL/owner；release 用 max(0,count-1)；多进程/多副本下互相不可见，预留无法跨实例、崩溃后无法回收。 |
| 代码位置 | `services/api/app/services/node_scheduler.py:27-36,103-116`；`modules/sessions/service.py:216-218,307-309`；`ops/docker-compose.yml:40`（当前单进程 API）；`agent_client.py` 超时设置。 |
| 证据 **[已证实]** | 模块级 dict + Lock；`reserve_workspace_node` 只在内存增减；未持久化；部署 compose 当前单 uvicorn（无 `--workers`）。[推断] 扩容/多副本即失效。 |
| 风险 | 多 API 进程/多副本同时为最后容量创建容器导致超卖；异常/长请求占预留（无 TTL）；未来释放逻辑错误会扣减他人配额。 |
| 修改方案 | ① 明确拓扑决策：默认单 API 进程时可先保留进程内预留但必须在 P1-02/Agent 硬限制后仍安全；一旦支持多进程/滚动发布多实例，实施 DB 预留表 `node_reservations(id, node_id, mode, owner_request_id, generation, created_at, expires_at)`，预留与 release 在短事务中原子写入/删除/过期；调度统计 = DB LIVE 会话 + 未过期预留；② 预留带 TTL（如覆盖 create_sandbox 超时 + 余量）与可重领/清理任务；③ release 按 id/owner 删除，不用计数器 `max(0, -1)`；④ 若暂时不支持 DB 预留，需在部署/启动检查中强制单 API 进程并加运行契约/文档；⑤ 与 Agent 硬限制双保险。 |
| 涉及模块 | API（node_scheduler、sessions）、DB、部署/运维（进程模型约束） |
| 数据库影响 | 如实施：新增 `node_reservations` 表/索引与清理；如坚持单进程可延后迁移，但 P1-02 所需准入逻辑仍需要可靠计数。 |
| 兼容性 | 新增表/行为对既有 API 无破坏；多进程扩容前必须完成；单进程模式可保持接口不变。 |
| 测试 | PG 并发：两个会话同时争抢最后一个容量（仅一个成功）、预留 TTL 过期回收、release 幂等、多连接并发；见 `M03_04` T-02、T-03（并发测试需真实 PG）。 |
| 优先级 | P1（若立即扩容则升为 P0） |

### M03-P1-04 会话创建事务拆分、幂等与失败补偿

| 项目 | 内容 |
|---|---|
| 问题 | `launch_or_resume_session` 在单个数据库事务/用户行锁内同步执行 Agent delete/create（60s/120s 超时）；API 崩溃/超时/commit 失败会产生孤儿容器或 DB/容器状态错配；failed 会话不清理；HTTP 幂等回放一次性票据；Agent 创建无幂等请求 ID。 |
| 代码位置 | `modules/sessions/service.py:159-309`；`infrastructure/agent_client.py:61-78`；`http_idempotency.py:36-44,115-284`；`worker.py:79-146`；`services/agent/app.py:545-692,894-933`。 |
| 证据 **[已证实]** | 用户行锁/DB 事务跨越 Agent HTTP；异常 `except HTTPException` commit failed；Agent 同名容器替换；failed 不在 reaper；`terminalUrl` 可被幂等缓存。 |
| 风险 | 长事务/锁等待拖慢全站；API 崩溃后容器/DB 不一致且无法自动恢复；用户重试产生新 session/孤儿；一次性票据回放；同模式不同请求相互影响。 |
| 修改方案 | ① 缩短事务：先在短事务内锁定用户、校验认证/作业、创建/更新 Workspace、LabSession（creating）与持久化创建意图（含 node_id、generation、request_id），提交后再调用 Agent；Agent 返回后用新短事务校验 fence/generation/容量并写 SandboxInstance/ready/ticket；② 补偿/状态：失败时短事务置 failed 并写清理任务（Outbox/reconcile）删除可能已创建的容器；API 崩溃后由后台对账将过期 creating/failed 与 Agent 标签容器收敛；③ 每个创建请求带 `request_id` 传到 Agent，Agent 侧做成幂等（同名替换可保留但需记录/拒绝不同 request 的重放，或按 session+generation 命名）；④ 恢复路径同样拆事务；⑤ 对 `terminalUrl` 响应：不纳入通用幂等缓存或改为返回一次性票据获取接口（GET/POST 重新签发）；明确幂等键只缓存非票据字段。 |
| 涉及模块 | API（sessions、middleware、worker/reaper）、Agent、DB、前端（重试语义） |
| 数据库影响 | 可选新增创建意图/请求表或复用 sessions 状态+字段（如 `client_request_id`、`cleanup_status`）；`failed`/过期 `creating` 的处理无需新状态（建议仍保留 failed 语义）；Outbox 表见 P0-04。 |
| 兼容性 | API 路径/响应字段保持，错误语义更明确；Agent 新增 request_id 字段（可选）需兼容旧 payload；HTTP 幂等行为对含 ticket 响应需调整，可能影响依赖重放 terminalUrl 的客户端（需检查，当前应无此契约依赖）。 |
| 测试 | Agent 超时但创建成功、API 在 Agent 前后崩溃（故障注入/PG 事务门控+stub Agent）、幂等重放、长耗时 Agent 不长期持锁、失败清理；见 `M03_04` T-03、T-04、T-16。 |
| 优先级 | P1 |

### M03-P1-05 SandboxInstance ↔ Docker 对账与 Reaper 扩展

| 项目 | 内容 |
|---|---|
| 问题 | 无容器清单对账；reaper 只处理 ready/idle 空闲停止与 stopped→terminated 删除；failed/creating 遗留、fence 后 terminated 的停止/遗留容器不会清理；Agent 实际容器与 DB 状态可长期不一致；fence 停止而不删除容器。 |
| 代码位置 | `worker.py:79-146`；`node_scheduler.py:133-159`；`sessions/service.py:312-331`；`services/agent/app.py:533-542,894-933,916-933`（capacity/health/list 能力）；`models.py:317-331`。 |
| 证据 **[已证实]** | reaper 查询条件仅 ready/idle、stopped；fence 将 stopped 改为 terminated 并跳过 reaper destroy；Agent 只有按 session_id 的 stop/delete/health，没有列容器接口；`SandboxInstance` 无对账逻辑。 |
| 风险 | 孤儿容器占容量/磁盘/端口；DB 显示 live 但容器已停/不存在；管理页容量与实际不一致；fenced 节点残留可访问容器（已有 WS）。 |
| 修改方案 | ① Agent 新增只读 `GET /v1/nodes/containers`（要求 token），返回带 `ospilot.session_id` 等标签的容器摘要（session_id、status、mode、container_id、image digest、created_at）；② 后台对账任务：拉取 Agent 清单与 DB LIVE/SandboxInstance 比较；孤儿（无 DB 或 DB 非 live 且超宽限期）→ stop/delete + 审计；DB live 但 Agent 缺失 → 标记异常/告警/按策略重建；③ 扩展 reaper：处理过期 creating/failed 的清理、fence 后 terminated 的容器回收（通过 Outbox/对账）；④ 统一 Docker 状态与 SandboxInstance.status 的映射并记录最后校验时间/health 错误；⑤ 可作为 P0-04 Outbox 的处理动作或独立对账 worker。 |
| 涉及模块 | Agent、API/Worker、DB、运维/监控、审计 |
| 数据库影响 | 可新增对账状态/最后检查时间字段到 SandboxInstance（可选），或只存审计/日志；无需修改会话状态枚举。 |
| 兼容性 | Agent 新接口为只增；旧 Agent 不支持时对账降级告警；不改变既有会话/成绩 API。 |
| 测试 | 故障注入（DB 会话无容器、容器无 DB、状态不匹配、标签/命名）、对账幂等、reaper 边界；见 `M03_04` T-13、T-14（需 Agent 集成/fake Docker）。 |
| 优先级 | P1 |

### M03-P2-01 环境档案版本创建并发保护、约束与输入校验

| 项目 | 内容 |
|---|---|
| 问题 | `max(version)+1` 无锁/无冲突处理，并发创建同 code 触发唯一约束 `IntegrityError`→500；数据库无 active 唯一约束/状态 CHECK；name/description 纯空白被接受后 strip 为空。 |
| 代码位置 | `administration/router.py`（`admin_create_env_profile`，HEAD `202-252`）；`schemas.py:27-34`；`env_profiles.py:11-17`；`models.py:549-569`；迁移 `d0e1f2a3b4c5_admin_profiles_idempotency.py:45-63`。 |
| 证据 **[已证实]** | `router.py` 查询 max 后无锁、无 IntegrityError 捕获；迁移仅 `(code,version)` 唯一约束；`payload.name.strip()` 可空；无 CHECK。 |
| 风险 | 管理员并发创建 500；不变量仅应用层保证；空名称档案污染 UI/选择。 |
| 修改方案 | ① 迁移增加部分唯一索引 `CREATE UNIQUE INDEX uq_env_profile_active_code ON environment_profiles(code) WHERE status='active'`（迁移前检查/清理重复 active）；② 创建以事务级 advisory lock（key=hash(code)）或锁 code 父行串行化；捕 `IntegrityError` → rollback/重试/返回 409 明确错误；③ Pydantic/路由拒绝纯空白 name（description 可空但 trim 合约明确）；④ 可加 status CHECK（active/archived）；⑤ 返回版本号稳定。 |
| 涉及模块 | API、DB、前端（409/错误显示） |
| 数据库影响 | 需要迁移：部分唯一索引（+可选 CHECK/锁用表/advisory lock 无需迁移）；先清理重复 active 数据。 |
| 兼容性 | 新增约束可能暴露历史脏数据（需迁移前检查/人工处理）；正常 API 字段不变；并发失败从 500 变为 409。 |
| 测试 | PG 并发两个管理员同 code 创建（恰好一个成功、另一个 409、无重复 active）；纯空白校验；迁移后约束；见 `M03_04` T-01。 |
| 优先级 | P2 |

### M03-P2-02 最后一个 active 档案保护 / 显式退场

| 项目 | 内容 |
|---|---|
| 问题 | 归档接口可归档某 code 最后一个 active 版本，使该 code 无法再被新题目版本选择；partial snapshot 题目还可能回退失败到 Agent 默认镜像。 |
| 代码位置 | `administration/router.py` `admin_archive_env_profile`（HEAD `255-276`）；`env_profiles.py:33-61`；`question_versions.py:161-169,459-462,533-535`；`question_import.py:91-118`。 |
| 证据 **[已证实]** | 归档无 last-active 计数/保护；active map 过滤；选择与校验检查 active。 |
| 风险 | 误归档导致教师无法出题/校验，且旧数据回退异常；运维困惑。 |
| 修改方案 | ① 归档前检查该 code 是否还有其它 active；若是最后一个，默认返回 409 并提示先创建替代版本；② 提供显式 `force=true` 或独立“停用环境”接口并写审计/原因（产品确认）；③ 前端对最后 active 展示保护提示/禁用按钮；④ 与 P2-03 结合，保证归档后仍能运行完整快照题目且不静默回退默认镜像。 |
| 涉及模块 | API、DB（无需迁移）、前端、审计 |
| 数据库影响 | 无必须迁移；可选数据约束。 |
| 兼容性 | 默认行为更严格（从允许变 409），需在发布说明和 UI 提示；显式退场保持管理员能力。 |
| 测试 | 归档最后 active 409/显式 force；归档非最后成功；历史完整快照文件仍运行；见 `M03_04` T-14、T-15。 |
| 优先级 | P2 |

### M03-P2-03 镜像 digest 锁定、快照完整性与历史可复现性

| 项目 | 内容 |
|---|---|
| 问题 | 档案只校验镜像引用格式字符串，不解析/验证镜像存在或 digest；tag 可重新推送；快照只含引用字符串、无 digest；完整性检查忽略 ideImage；缺失/无 active 时静默回退 Agent 默认镜像；重判镜像不匹配只记录不拒绝；无法端到端追溯三类镜像。 |
| 代码位置 | `env_profiles.py:11-17,20-30,56-67`；`administration/router.py` 创建；`question_versions.py:492,567`；`question_import.py:624,771`；`sessions/service.py:172-179,286-298`；`worker.py:319-343,372-436`；`services/agent/app.py:95-99,553-554,691,1086-1089,1140-1152,1171-1183`。 |
| 证据 **[已证实]** | 上述代码只保存/传递引用与运行后 image id；`safe_image_ref` 仅正则；`selected_image` 空串回退；快照完整性只查两字段。 |
| 风险 | 镜像 tag 被覆盖后同一题目不同时间判题结果变化；Agent 默认镜像与档案不一致（IDE/工具链/终端）；无法审计“当时实际用了什么”；重判不可复现。 |
| 修改方案 | ① 部署镜像带不可变 tag + digest；激活档案时通过 Agent（或本地 docker）解析三类镜像的 repo digest 并锁定/校验，不可解析则拒绝激活；② `environment_profiles` 增加 terminal/ide/toolchain digest 列（或 JSON digest），快照写入 digest 与 schema 版本；Agent 创建/判题请求显式携带期望 digest 并校验，不一致拒绝或至少按产品策略强校验；③ 快照完整性校验要求三类镜像与 digest 齐全；缺失/不完整/无 active 时**显式报错**（不让 `""` 回退 Agent 默认）；④ 回填历史快照/镜像（迁移计划见 §3）；不能回填的明确标记 legacy 并给告警；⑤ `SandboxInstance.profile_digest`/`GradeRun.image_digest` 记录实际 digest 与期望 digest，重判 mismatch 策略需产品明确（建议拒绝/需显式确认而非静默接受）；⑥ 审计记录 digest 与解析来源。 |
| 涉及模块 | API（env_profiles、question versions/import、sessions、worker）、Agent、DB、部署/镜像流水线、前端（展示 digest/错误） |
| 数据库影响 | 需要迁移：三 digest 列（可空→回填→约束）；快照 JSON 内新增字段（无列变更）；可选 `grade_runs.expected_image_digest` 已有 `image_digest` 可复用；需兼容 `SandboxInstance.profile_digest`。 |
| 兼容性 | 历史题目快照缺 digest 时不能直接强制拒绝，需版本化兼容/回填窗口；旧 Agent 不支持 digest 参数需版本协商；新字段加法；错误响应更严格可能影响既有流程。 |
| 测试 | tag 重推/mismatch、缺失/不完整快照、归档后历史运行、digest 校验路径、Agent 集成；见 `M03_04` T-14、T-15、T-17。 |
| 优先级 | P2 |

### M03-P2-04 一次性终端票据与 HTTP 幂等回放冲突

| 项目 | 内容 |
|---|---|
| 问题 | 会话创建响应含一次性 `terminalUrl` ticket，通用 HTTP 幂等中间件可缓存并在重试时回放；ticket 60s 过期/仅可消费一次，回放可能无效。 |
| 代码位置 | `modules/sessions/service.py:41-73,236-239,302-306`；`http_idempotency.py:36-44,115-284`；`sessions/router.py:334-394`。 |
| 证据 **[已证实代码路径]** | 中间件仅对 auth 前缀、reset-password、admin/users、roster/import 永不缓存；`terminalUrl` 不在敏感键集合；ticket hash 存 `terminal_ticket_hash` 且 `enter_terminal` 检查 consumed/expires/status。 |
| 风险 | 客户端带 Idempotency-Key 重试拿到旧/已消费 URL；用户误以为会话创建失败；幂等语义与一次性凭据冲突。 |
| 修改方案 | ① 把含一次性票据的响应排除出通用幂等缓存（路径级/响应字段级），改为幂等重放只返回会话 ID/状态，客户端再调用一个显式 `POST /sessions/{id}/ticket`（需鉴权）获取新票据；或 ② 在命中幂等缓存时重新签发新票据而非回放旧 URL（需要中间件支持后处理/替换），并保持幂等请求的幂等语义；③ 增加测试。 |
| 涉及模块 | API（middleware、sessions）、前端（取票流程若改）、测试 |
| 数据库影响 | 无。 |
| 兼容性 | 不改变既有不带 Idempotency-Key 的响应；对带 key 重试的客户端行为变化需前端同步，建议先禁用此类响应缓存。 |
| 测试 | 带 Idempotency-Key 重复创建：响应仅回放一次且票据可重新签发/仍可用；票据消费/过期边界；见 `M03_04` T-16。 |
| 优先级 | P2 |

### M03-P2-05 节点拓扑变更（B 下线/改名）保护

| 项目 | 内容 |
|---|---|
| 问题 | 节点集合由 `agent_url_b` 是否配置决定，但已有会话/任务/workspace 仍可引用 node_id=B；B 下线后 `agent_client._base_url("B")` 回退到 `agent_url`（A），导致用 A 的 Agent 地址处理 B 资源；终端 upstream 也可能回退 A。 |
| 代码位置 | `infrastructure/agent_client.py:13-18`；`administration/service.py:98-99`；`node_scheduler.py:49-57`；`sessions/router.py:462-464`。 |
| 证据 **[已证实代码路径]** | `_base_url` 当 B 未配置时落入 `return settings.agent_url`；`terminal_auth` 仅当 `node_id=="B" and agent_upstream_b` 才用 B upstream；既有记录无迁移/拒绝逻辑。 |
| 风险 | 对 B 会话执行 stop/delete/health 时误操作 A 上同名/不存在资源；终端路由指向错误节点；运维禁用 B 时产生不可预期行为。 |
| 修改方案 | ① `_base_url` 对未配置节点 B 明确抛 503/400（不要静默回退 A）；② 禁用 B 前要求节点上无 active 会话/任务或走 fence/迁移流程；③ 启动/健康检查校验已配置节点与存量记录一致性并告警；④ 提供节点下线检查清单/接口（只读统计）与审计。 |
| 涉及模块 | API（agent_client、administration、sessions）、部署/运维、可能 Worker（B worker） |
| 数据库影响 | 无（或仅审计/检查记录）。 |
| 兼容性 | 未配置 B 且无存量 B 数据时行为不变；有存量 B 时从“可能错路由”变为明确报错（更安全）；需发版说明。 |
| 测试 | B 未配置时对 B 调用报错、存量 B 会话行为、终端 upstream 选择；见 `M03_04` T-18（小型集成）。 |
| 优先级 | P2 |

### M03-P3-01 平台配置 Schema/白名单/运行时加载与审计

| 项目 | 内容 |
|---|---|
| 问题 | `platform_settings` 可读写但运行时无消费者；值无类型/范围/大小校验；key 无白名单；null 可删任意键；审计只有 keys 无前后值；同一策略在 API/Agent/Worker 多处定义易漂移。 |
| 代码位置 | `models.py:572-577`；`administration/router.py` settings 路由（HEAD `282-327`）；`administration/service.py:91-95`；`config.py:6-42`；`worker.py:33-44`；`services/agent/app.py:41-67`；`node_scheduler.py:24,68,96`。 |
| 证据 **[已证实]** | 全仓 grep `PlatformSetting` 仅 admin service/router；调度读取 `settings.node_session_capacity`/`ide_quota`（环境配置）；PUT 校验只有 key 正则。 |
| 风险 | 管理员误以为配置生效；错误值无提示；审计无法还原变更；配置多处漂移；未来接入运行时可能被非法值破坏。 |
| 修改方案 | ① 先分类：部署级（DB/JWT/Agent Token/URL/根目录/镜像默认等）留在 env/secret；运行时业务策略仅少量白名单（如 `node_session_capacity`、`ide_quota`、`node_health_ttl_seconds`、`node_health_timeout_seconds`），明确 key 命名/默认值/类型/上下界/≤部署硬上限；② 新增配置 Schema 注册表与校验（PUT 时对已知 key 校验类型/范围，未知 key 可保留为 generic 或标记未生效）；null 删除受保护 key 拒绝；③ 运行时读取：短 TTL 缓存从 DB 读取，缺失回退默认/环境值，多进程最终一致；记录生效时间/版本；Agent 侧策略通过 API 请求带入或读取一致配置（结合 P1-01），不要两处各自为政；④ 审计记录 key + before/after（值非敏感项可记录摘要）；⑤ 可增加 `config_version`/审计事件但非必需（表已有 updated_by/updated_at；是否需要版本表由需求决定，勿过度设计）；⑥ 前端标注“运行时生效/仅存储”、默认/范围提示。 |
| 涉及模块 | API（administration、config、scheduler）、Agent、Worker、前端、DB（可选无迁移） |
| 数据库影响 | 现有 key/value 表可复用，无必须迁移；若增加 schema 元数据/版本表为可选。 |
| 兼容性 | 既有任意 key 不应被突然删除；未知 key 仍可读写（标记未生效）以避免破坏；已知 key 校验在 PUT 时新增 400；运行时接入后修改行为在发布说明中说明。 |
| 测试 | 单元/API：局部更新、null 删除、key/值校验、受保护 key、审计 before/after、缓存失效/TTL、默认值；见 `M03_04` T-19、T-20。 |
| 优先级 | P3 |

### M03-P3-02 总览/节点/前端数据新鲜度与轮询保护

| 项目 | 内容 |
|---|---|
| 问题 | 管理视图实时探测与调度缓存口径不标注；无最后探测时间/数据来源/缓存标记；`heartbeat` 只是 Agent 响应时间；Dashboard 加载一次不刷新，Nodes 每 5s 轮询无请求取消/并发保护，慢请求可能乱序覆盖；两页重复探测；无缓存状态/数据年龄展示。 |
| 代码位置 | `administration/service.py:102-144`；`administration/router.py:329-428`；`apps/web/src/ConsolePages.tsx:150-176,2061-2107`；`node_scheduler.py:27-46`；`agent_client.py:48-58`。 |
| 证据 **[已证实]** | `_node_health_view` 每次 `agent_health` + `node_capacity`；无 lastProbe/cache 字段；NodesPage `setInterval(load,5000)` 无 abort/in-flight 保护；Dashboard 仅 `useEffect(() => void load(), [])`；`heartbeat=int(time.time())`。 |
| 风险 | 管理员误读容量/健康数据；闪烁、旧数据覆盖新数据；Agent 慢时请求堆积；故障定位困难；容量口径差异无解释。 |
| 修改方案 | ① API 节点视图新增 `probedAt`、`capacity.source`/`cached`（若复用缓存）、`agentReportedAt`（heartbeat 语义重命名/保留兼容）、`reservation` 数据（若实施 P1-03），区分 `sessionsSource=db` 与 `capacitySource=agent`；② 总览/节点页采用带缓存的探测（如共享短 TTL）减少重复且保留手动刷新；③ 前端：请求序号/AbortController 防乱序，卸载取消，轮询在文档隐藏时暂停或降低频率，避免与手动刷新重叠；明确自动刷新间隔；④ UI 标注“心跳=Agent 上报时间”、错误与最后探测时间；⑤ 增加监控（见 P3-03）。 |
| 涉及模块 | API（administration、node_scheduler）、前端、Agent（heartbeat 语义文档） |
| 数据库影响 | 无必须迁移；如需持久化探测时间/状态表为可选。 |
| 兼容性 | API 新字段为加法；既有字段保留；前端旧版本不受影响。 |
| 测试 | API 字段/错误表达单测、前端轮询乱序/降频行为（可选 Playwright/单测），心跳/探测时间语义；见 `M03_04` T-20、T-21。 |
| 优先级 | P3 |

### M03-P3-03 监控指标与对账看板

| 项目 | 内容 |
|---|---|
| 问题 | 无指标/告警覆盖容量差异、Outbox 积压/失败、孤儿容器、租约过期/重试、fence 次数/清理失败、探测延迟；只有日志。 |
| 代码位置 | `worker.py`、`node_scheduler.py`、`administration/service.py`、`services/agent/app.py:533-542`；现有监控配置 `ops/monitoring/prometheus.yml`、`alerts.yml`（部署侧，本轮不改）。 |
| 证据 **[已证实]** | 当前仅 `print`/audit/log，无指标导出；管理 API 返回节点/容量但无历史/差异告警。 |
| 风险 | 故障无法提前发现；容量超卖/清理积压无感知；恢复后坏状态长期存在。 |
| 修改方案 | ① 暴露/记录关键指标（按节点：DB live、Agent active、预留、容量；Outbox pending/oldest age/dead；孤儿容器/DB 缺失；lease 过期重领、fence 次数、成绩拒绝原因、健康探测耗时/失败）；② 对账 worker 将差异写审计/告警；③ 阈值告警与运维看板（复用现有 Prometheus/Alertmanager 体系，不改变部署配置在本阶段）；④ 日志结构化。 |
| 涉及模块 | API/Worker/Agent（指标导出）、运维监控、前端可选 |
| 数据库影响 | 可选指标快照/审计表；无必须迁移。 |
| 兼容性 | 只增指标/日志，不改业务 API；需注意隐私/敏感信息不进入指标。 |
| 测试 | 指标存在/值正确（集成）、告警规则演练；无破坏性。 |
| 优先级 | P3 |

## 3. 数据库迁移计划

> 本阶段不执行迁移；以下为实施阶段建议顺序与兼容策略。全部使用 Alembic 新 revision，不改已有迁移文件。

### M03-M1（配合 P0-01/P0-02/P0-03）：隔离代次与任务/会话索引

1. `ALTER TABLE node_fences ADD COLUMN generation BIGINT NOT NULL DEFAULT 0;`
2. 预置节点行：`INSERT INTO node_fences(node_id, fenced, generation) VALUES ('A', false, 0), ('B', false, 0) ON CONFLICT DO NOTHING`（或运行期 upsert；B 未配置也无害）。若产品只支持 A 单节点，也可仅 A；建议 A、B 都预置避免首次 fence 的行存在性竞态。
3. `ALTER TABLE grade_runs ADD COLUMN node_generation BIGINT NULL;`（新 run 领取时写入；历史行保留 NULL，按旧代次/兼容策略处理）。可加 `INDEX ix_grade_runs_node_status ON grade_runs(node_id, status)` 支撑 fence 扫描/认领。
4. 可选 `node_fences.fence_seq`/`fenced_at` 仅用于可观测性，不是必须。
5. 兼容：先发布增列迁移（旧代码忽略新列），再滚动发布 API/Worker 新代码；滚动期旧 Worker 不写 generation，需按策略（例如在发版窗口暂停 Worker/要求冻结节点，或新代码对 null 采用“旧代次=0 且仅当从未 fence 才允许”），不要静默放行旧提交。迁移可回滚 `DROP COLUMN`。

### M03-M2（配合 P0-04/P1-05）：清理 Outbox 与对账

1. 新增 `m03_cleanup_jobs`（建议字段见 P0-04）：`id UUID PK, node_id VARCHAR(32), session_id UUID NULL, action VARCHAR(32), payload JSONB NOT NULL DEFAULT '{}', dedupe_key VARCHAR(256) UNIQUE, status VARCHAR(16) NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0, available_at TIMESTAMPTZ NOT NULL DEFAULT now(), lease_until TIMESTAMPTZ NULL, last_error TEXT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), processed_at TIMESTAMPTZ NULL`。索引 `(status, available_at)`、`(node_id)`。
2. 可选对账记录表（`m03_reconcile_runs`或只审计日志）；可选在 `sandbox_instances` 增加 `last_seen_at`/`last_reconciled_at` 以展示新鲜度。
3. 兼容：新表加法；旧版本不读无影响；上线后给 fence 写 jobs 需要新 API；清理 worker 功能开关可逐步启用；旧的直接 stop 快速路径可保留。

### M03-M3（配合 P1-03，条件性）：数据库容量预留

- 仅在需支持多 API 进程/副本或 rollout 无法保证单进程时实施：
  `node_reservations(id UUID PK, node_id VARCHAR(32) NOT NULL, mode VARCHAR(16) NOT NULL, owner_request_id VARCHAR(128) NOT NULL, generation BIGINT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), expires_at TIMESTAMPTZ NOT NULL)`；索引 `(node_id, expires_at)`、`(owner_request_id)`。
- 旧进程内字典可保留作同进程快速路径/缓存，但不得作为唯一容量真相；清理过期预留的后台任务/事务内机会清理；release 按 id/owner。
- 兼容：新表加法；调度查询改 DB 后需压测/索引；回滚可先停用开关。

### M03-M4（配合 P2-01/P2-02/P2-03）：环境档案约束与 digest

1. 迁移前数据检查：`SELECT code, count(*) FROM environment_profiles WHERE status='active' GROUP BY code HAVING count(*)>1`；如有重复先确定保留版本并归档其余（需人工/运维审批）。
2. `CREATE UNIQUE INDEX uq_environment_profiles_active_code ON environment_profiles (code) WHERE status='active';`（Postgres 部分唯一索引）。
3. 可选 `CHECK (status IN ('active','archived'))`；如加需先校验历史数据。
4. 新增 `terminal_digest`, `ide_digest`, `toolchain_digest`（VARCHAR(128) NULL）或 JSON 列；先可空，回填/解析后启用应用层强制；不修改旧快照 JSON 即可读取（应用层兼容），必要时提供快照 backfill 脚本（需审批、不属本阶段）。
5. 兼容：新索引可能导致脏数据迁移失败，必须先清理；旧代码写入不会填 digest 时需在滚动期间保持可空/告警；历史题目缺 digest 采用 legacy 策略而非直接拒绝；回滚删除新列/索引需评估被引用数据。

### M03-M5（配合 P3-01，可选）：配置元数据

- 现有 `platform_settings` 表可复用；如仅应用层 Schema 注册表，无需迁移。只有在需要配置版本/生效审计表/历史时才新增（避免过度设计）。

## 4. 模块依赖与实施顺序

### 4.1 依赖关系

```text
[测试基础设施：PG fixture 扩展 + Agent/Worker stub + 故障注入]  ← 贯穿
        │
        ├─ M03-M1 迁移（generation/node_generation）──► P0-01（fence/gen/取消）
        │                                           ├──► P0-02（worker 行锁/提交）
        │                                           └──► P0-03（session fence TOCTOU）
        │
        ├─ M03-M2 迁移（Outbox）──────────────────────► P0-04（Outbox）──► P1-05 对账补充
        │
        ├─ P1-01（Agent 总容量硬限制 + IDE 预检 + 口径）─► P1-02（恢复准入）
        │                                           └──► P1-03（DB 预留，若多进程）
        │
        └─ P1-04（事务拆分/幂等/补偿）─ 依赖 P0-04/P1-05 清理通道；与 P1-03 预留协同
             P2-01/P2-02（档案约束/最后 active）
             P2-03（digest；依赖部署/镜像能力；迁移 M4）
             P2-04/P2-05（幂等票据/节点下线）
             P3-01（配置） / P3-02（可观测 + 前端） / P3-03（监控）
```

### 4.2 推荐波次

**Wave 0（准备，不改生产行为）**

- 扩展 `tests/postgres/` fixture 以支持 M03 场景（已有 commit gate、Agent stub、Postgres 16+ 强校验）；建立 Agent fake 容器 fixture；定义 `M03_04` 测试基线。
- 确认产品语义：Generation 计次点（每次 fence 调用递增 vs 仅转换）、Outbox 清理动作（stop→delete→disconnect）、是否删除容器、unfence 是否重排/重试、多 API 进程支持决策、运行时可配置白名单。

**Wave 1（P0，必须先做且同一发版窗口协调）**

1. 迁移 M03-M1。
2. P0-01 Generation + 取消所有非终态 run。
3. P0-02 Worker 新鲜行锁校验 + lease/score 原子提交 + fence 分支 TestResult 顺序修正。
4. P0-03 会话创建/恢复重新 fence 校验 + 补偿清理。
5. 迁移 M03-M2 并实现 P0-04 Outbox + 清理 Worker（可先 dry-run/快速路径保留）。
6. 回归测试（T-05..T-12 等）通过后，再上线 P0。

**Wave 2（P1）**

1. P1-01 Agent 总容量硬限制 + IDE 预检 + 容量口径/展示字段。
2. P1-02 恢复会话/workspace 准入。
3. P1-03（若多 API/要求强单进程保护则实现 DB 预留；否则在部署/启动校验中锁定单进程并在规划中保留表设计）。
4. P1-04 会话创建拆事务/幂等/补偿；P1-05 对账/reaper 扩展（与 P0-04 协同）。
5. 回归测试 T-02、T-03、T-04、T-13、T-16 等。

**Wave 3（P2）**

1. P2-01 档案并发/约束/输入校验（M03-M4 索引）。
2. P2-02 最后 active 保护。
3. P2-03 digest 冻结/快照完整性与错误显式化（先可空迁移 → 回填 → 强制；考虑旧 Agent/旧快照兼容）。
4. P2-04 票据幂等；P2-05 节点下线保护。
5. 环境相关测试 T-01、T-14、T-15、T-17、T-18、T-19。

**Wave 4（P3）**

1. P3-01 平台配置白名单/Schema/运行时加载/审计。
2. P3-02 总览/前端数据新鲜度与轮询；P3-03 指标/对账看板。
3. 测试 T-20、T-21 与运维演练。

### 4.3 发布/回滚注意

- Generation 与 Worker 校验是耦合变更：需要协调 API、Worker 部署；建议发版窗口先暂停 Worker 处理/或保持旧 Worker 在无 fence 条件下短暂运行并禁止 fence？**不能**依赖禁止 fence；更安全是同时升级并让旧 Worker 的提交被新规则拒绝（可能丢失在途任务，但可由租约/重排恢复）。需在运维手册明确升级步骤。
- 迁移均为加法；回滚顺序：先回滚应用（新列/表存在但旧代码忽略）再回滚迁移；部分唯一索引/CHECK 回滚前确认数据已符合旧约束。
- Outbox 上线后监控 pending/积压；Agent 旧版本对 delete/disconnect 已具备；新增 list 接口时旧 Agent 返回 404 需对账降级。
- 任何 fence 修复后应更新运维手册（现有 `docs/ops/教学运行手册.md` 等）和 API 契约文档，但不属本轮代码修改。

## 5. 验收标准（分阶段）

| 阶段 | 验收标准 |
|---|---|
| P0 完成 | ① fence 事务内 generation 单调递增、所有非终态 run 被取消并可审计；② Worker 在同一事务/行锁内验证 lease/status/generation 后写成绩，任何 fence→unfence 场景下旧任务不能提交；③ fence 与新会话并发测试中新会话不能在已 fence 节点 ready；④ Agent 不可用时 fence 仍阻止新工作/旧结果提交，清理任务持久化并在恢复后完成；⑤ P0 测试矩阵全通过（真实 PG 并发 + Agent 故障注入），无残留 TestResult 写入已取消 run 的分数。 |
| P1 完成 | ① 单节点/双节点容量与 IDE 配额在 API 预检和 Agent 硬限制双层一致，并发创建不超过硬上限；② 恢复已有会话/workspace 也受容量约束；③ 多 API 进程（若支持）不会超卖，或部署强制单进程并有检查；④ 会话创建失败/API 崩溃/Agent 超时后无未清理孤儿容器，DB 与 Agent 对账可收敛；⑤ P1 测试通过。 |
| P2 完成 | ① 并发创建档案不产生 500/双 active，约束由 DB 强制；② 最后一个 active 受保护并有显式退场路径；③ 新档案/新快照锁定三类 digest，旧题目可复现；缺失/不完整快照显式失败而非静默默认镜像；重判 mismatch 策略明确；④ 历史兼容/回填步骤验证通过。 |
| P3 完成 | ① 配置仅白名单运行键生效，非法值被拒，有默认/来源/生效说明和审计前后值；② 节点/总览展示最后探测时间、数据来源/缓存/预留/Agent 口径，前端轮询不重叠/不乱序；③ 关键指标/告警可观测 Outbox、容量差异、孤儿、租约/成绩拒绝。 |
| 原 M03 验收映射 | 环境档案版本化/创建/归档且只允许 approved 档案 → P2 补强并发/约束/digest（当前基本功能已有）；平台配置读取修改 → 现有功能 + P3 治理；节点健康/容量上报/总览 → P1/P3 统一与可观测；fence 后终止会话与取消 queued → P0 扩展为全部非终态/隔离代次/可靠清理。 |

## 6. 明确不做 / 避免过度设计

- 不引入 Redis/消息队列作为 M03 的 P0 前提；DB 行锁/advisory lock/DB Outbox/对账足以覆盖当前单 API 进程与每节点单 Worker 的规模。若未来 API 多副本且 DB 预留成为瓶颈，再评估专用协调服务。
- 不把所有环境变量迁入 `platform_settings`；DB 密码、JWT、Agent Token、内部 URL、数据目录等部署配置继续走环境/密钥。
- 不为所有字段建立事件溯源或通用 Saga 框架；只为会话创建/清理这类跨 Agent 副作用的路径引入最小持久化意图/Outbox。
- 不通过自动迁移把旧题目强制切新镜像；历史兼容与回填需显式计划/审批。
- 不在本阶段修改 API 协议/前端行为；除 P2-04（票据）与 P3-02（前端）确有必要外，前端只做兼容性展示。
