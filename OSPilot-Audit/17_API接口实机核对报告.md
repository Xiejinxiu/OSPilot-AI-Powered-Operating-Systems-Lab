# OSPilot API 接口实机核对报告

> 核对日期：2026-12-20  
> 核对对象：v1.5.2 当前部署版本（A/B 节点，镜像与生产实例一致）  
> 核对依据：[功能全景文档](16_功能全景文档.md) 附录 A 的 100 个外部 API 操作；运行实例 OpenAPI 1.5.2  
> 相关文档：[整体审查报告](00_项目整体审查报告.md)、[问题清单](13_问题清单.md)、[整改实施计划](15_整改实施计划.md)
>
> **2026-12-21 修复验证更新**：AUDIT-011、AUDIT-012、AUDIT-013 已完成修复并部署 A/B。强化后的 harness 在隔离测试库复跑：`100/100` 操作，`failedCalls=[]`，`logicalFailures=[]`；原 13 个“通过*”端点全部在真实判分 `done` 条件下通过。本报告第 1-8 节保留为 2026-12-20 修复前实例的核对记录；修复后状态见 [19_API修复验证与部署记录](19_API修复验证与部署记录.md)。

## 1. 结论

**本次接口核对不通过。** 100 个外部 API 操作全部被实际调用，HTTP 状态码均在预期范围；但若按“接口是否能完成其业务契约”判断，存在两类新的 P1 功能阻断和一类 P2 协议异常：

| 编号 | 等级 | 接口/链路 | 结果 |
|---|---|---|---|
| AUDIT-011 | P1 | 提交、判分、自动重判、手动重判、申诉重判 | 所有新 run 均以 `worker_error` 结束，核心判分链路不可用 |
| AUDIT-012 | P1 | 题目 golden-run 与发布 | golden-run 返回 `snapshot_extract_failed`，新题版本无法按正常流程发布 |
| AUDIT-013 | P2 | `/api/v1/internal/terminal-auth` | 返回 204 后触发 ASGI `Response content longer than Content-Length`，连接被重置 |

历史 21 个 `done` 判分 run 全部产生于 2026-12-14 至 2026-12-15，即 **2026-12-20 部署之前**；当前部署后的生产库没有新的成功判分记录。因此，旧报告中的 21 个 done run 不能再作为当前版本判分链路正常的证据。

当前可用的部分主要是：登录与账号管理、课程/名册、题库草稿与版本编辑、校验、作业组题与发布、会话启动/编译/快照、导出、节点 fence/unfence。不可用或受阻的是：**新提交判分、自动/手动/申诉重判、新题 golden-run 与发布**。

## 2. 核对环境与方法

- 核对在 A 机（`81.70.224.98`）上执行，使用独立测试数据库 `ospilot_audit_e2e`，没有向生产数据库写入测试数据。
- 临时 API 和 Worker 使用与生产完全相同的 `ospilot-api:dev` 镜像；API 连接同一 A 节点上的 `ospilot-agent:dev`；测试期间设置 `AGENT_URL_B=""`，因此本次接口链路全部走 A 节点。
- 生产与测试容器中 `worker.py`、`main.py`、`db.py` 的 SHA-256 完全一致，说明下面的缺陷不是测试库数据或另一版代码造成的。
- 测试数据是新建隔离数据：新建测试课程、临时学生、临时作业、临时题目、临时会话与提交；使用 Admin/Student 真实登录与真实 token。
- 为覆盖“只有失败状态才可调用”的接口，做了两类受控测试夹具：
  - 将一个自动重判 run 标记为失败，以测试批次重试；
  - 插入一个失败的导出任务，以测试导出重试。
- 在确认 golden-run 失败后，为继续验证 publish/archive 的接口代码路径，向测试库写入了带审计说明的 `golden_result` 夹具；这只能证明“有合法 golden 记录时 publish 路径可返回 200”，不能证明正常 golden-run → publish 流程可用。
- 核对完成后已删除测试 API/Worker、测试会话容器、测试数据库、A/B 上的测试 labs/workspaces/snapshots/exports 及临时文件。生产库仍为 7 用户、21 个历史 grade run、5 题、8 个版本，生产 `/api/v1/healthz` 为 200。

## 3. 新发现

### AUDIT-011：Worker 判分事件序号冲突，所有新判分失败（P1）

**现象**

隔离测试库本轮产生 5 个新的 `grade_runs`：

| 类型 | 状态 | 错误码 | 数量 |
|---|---|---|---:|
| initial / auto_regrade / regrade / 申诉重判 | error | `worker_error` | 4 |
| auto_regrade（核对中人为置错以测试批次重试） | error | `audit_forced_failure` | 1 |

- 初次提交判分、自动重判、自动重判批次重试、手动重判、申诉重判全部失败。
- 自动重判批次最终为 `failed`。
- 每个失败 run 的 `grade_events` 中都记录了重复键错误：

```text
(psycopg2.errors.UniqueViolation) duplicate key value violates unique constraint "uq_grade_event"
DETAIL: Key (grade_run_id, seq)=(<run-id>, 2/3) already exists.
```

**根因**

- `services/api/app/db.py` 的 `SessionLocal` 明确设置 `autoflush=False`。
- `services/api/app/worker.py:178-194` 的 `add_event()` 用 `max(GradeEvent.seq) + 1` 计算序号并只调用 `db.add()`。
- `services/api/app/worker.py:288-306` 的 `process_run()` 连续调用两次 `add_event()`（stage running、progress），中间没有 `flush()` 或 `commit()`，最后才提交。
- 在 `autoflush=False` 下，第二次查询看不到第一次待插入事件，两个事件得到同一个 `seq`，提交时违反 `uq_grade_event`。外层异常处理再把 run 标为 `worker_error`。

**影响**

- 所有新提交都无法得到正式判分结果，自动重判、批次重试、手动重判和申诉重判同样失败。
- 成绩册、SSE、导出和 validation 数据只能看到错误状态或空结果。
- 这是当前部署的核心功能回归；不能以历史 21 个 done run 证明当前判分可用。

**修复方向**

- 事件序号必须在同一事务内按 run 串行分配；每次 `add_event()` 后至少 flush，或由 run 行锁/数据库序列/每 run 计数器生成 `seq`。
- 为 `add_event()` 增加连续两条事件的回归测试，覆盖初次判分、自动重判、手动重判和批次重试。
- 验收：连续提交多次，每个 run 的 `grade_events.seq` 从 1 开始唯一递增；run 终态必须为 `done/timeout/error` 中的业务终态，不能出现事件序号唯一约束异常。

**证据**：[运行时证据](服务器实机证据/api_audit_runtime_evidence.md) §2；接口结果统计见本报告第 4 节。

### AUDIT-012：Golden-run 快照放在 agent 容器临时目录，Docker daemon 不可见（P1）

**现象**

- 对新导入题目的草稿版本调用 golden-run，两次均返回 HTTP 200，但业务结果：

```json
{
  "goldenPassed": false,
  "status": "error",
  "errorKind": "snapshot_extract_failed"
}
```

- 不预置 golden 结果时，`POST .../publish` 返回 409：

```text
golden run must pass with full max_score before publishing
```

- 现场核验：宿主机 `/tmp/ospilot-golden-*` 下出现的是名为 `snapshot.tar.zst` 的目录，而 agent 容器内同一路径下才是真正的快照文件；把 agent 实际生成的快照复制到宿主机可见位置后，用同一 `ospilot-toolchain:dev` 镜像手动运行 grader，结果为 `status=done, score=100`。因此题包、参考解和 grader 镜像本身正常。

**根因**

- `services/agent/app.py:886-961` 在 agent 容器的临时目录 `/tmp/ospilot-golden-*/` 生成黄金快照。
- `services/agent/app.py:726-791` 将该容器本地路径直接作为 Docker bind source 传给 daemon。Docker daemon 在宿主机解析路径；宿主机没有该文件，因此自动创建了同名目录。
- 结果 grader 容器把目录当作 `/input/snapshot.tar.zst`，解压必然失败。

**影响**

- 新导入题目和新建题目版本无法通过 golden-run，因而无法发布。
- 教师/管理员的题库治理链路中“导入 → 编辑 → validate → golden-run → publish”在最后两步断裂。
- 现有 5 道 seed 题仍可用于教学和作业，但不能据此认为题库版本治理完整可用。

**修复方向**

- 将 golden 临时快照建在与 Docker daemon 共享的路径下（例如 agent 已挂载的 `/data/oslab` 专属临时目录），或使用可被 daemon 访问的命名卷/宿主机目录；生成、使用、清理都要有 owner/权限保护。
- 增加容器化 agent 的 golden-run 集成测试，不能只测非容器 agent 或纯函数。
- 验收：golden-run 返回 `goldenPassed=true` 且 `score == maxScore`；publish 两个别名路径均成功，不依赖人工 fixture。

**证据**：[运行时证据](服务器实机证据/api_audit_runtime_evidence.md) §3。

### AUDIT-013：Internal terminal-auth 204 响应触发 ASGI 异常（P2）

**现象**

测试 API 日志出现：

```text
unhandled API exception path=/api/v1/internal/terminal-auth
...
RuntimeError: Response content longer than Content-Length
```

客户端收到 204 后，同一连接上的下一次请求被重置：

```text
ReadError: [Errno 104] Connection reset by peer
```

**根因**

- `services/api/app/main.py:3078-3080` 在成功路径使用 `JSONResponse(status_code=204, content=None)`，并附加 `X-Agent-Upstream`。
- 该响应构造在当前 Starlette/uvicorn 组合下产生了内容长度与 204 响应体不一致，服务端在发送响应体时抛出 ASGI 异常。
- Nginx 的 `auth_request` 只关心 204 状态，可能仍能通过鉴权，但每个终端/IDE 鉴权子请求都会在 API 侧产生异常日志和连接关闭；这属于协议层缺陷，不应保留。

**影响**

- terminal/IDE 鉴权路径每次请求都在 API 产生未处理异常；可能造成 keep-alive 连接失效、代理错误和日志噪声。
- 与 AUDIT-011/012 不同，该问题通常不阻断鉴权结果本身，但会降低终端路径的可靠性。

**修复方向**

- 改为无响应体的普通 `Response(status_code=204, headers={"X-Agent-Upstream": upstream})`（或等价实现），不要使用 JSONResponse 承载 204 内容。
- 验收：直接调用与 Nginx auth_request 两条路径均返回规范 204，无服务端异常；同一连接上的后续请求成功。

## 4. 接口结果统计

| 结果 | 数量 | 含义 |
|---|---:|---|
| 通过 | 82 | HTTP 状态符合预期，基本业务功能通过 |
| 通过* | 13 | 接口返回成功，但关联判分/重判 run 为 `worker_error`（AUDIT-011），结果数据不可用 |
| 失败 | 2 | golden-run 两条路径返回 HTTP 200 但 `goldenPassed=false` |
| 阻塞 | 2 | publish 两条别名路径在正常 golden 流程下不可达；预置 golden 夹具后返回 200 |
| 异常 | 1 | internal terminal-auth 返回 204 后连接重置/服务端 ASGI 异常 |
| **合计** | **100** | **每条外部 API 操作均已实际调用** |

**通过* 的接口**：`POST /api/v1/submissions`、`GET /api/v1/submissions/{submission_id}`、`GET /api/v1/submissions/{submission_id}/events`、`GET /api/v1/grade-runs/{run_id}`、`GET /api/v1/teacher/submissions`、`POST /api/v1/teacher/submissions/{submission_id}/regrades`、`PUT /api/v1/teacher/assignments/{assignment_id}/questions/{aq_id}`、`GET /api/v1/teacher/regrade-batches/{batch_id}`、`POST /api/v1/teacher/regrade-batches/{batch_id}/retry`、`POST /api/v1/teacher/appeals/{appeal_id}`、`GET /api/v1/teacher/courses/{course_id}/gradebook`、`GET /api/v1/courses/{course_id}/my-grade`、`GET /api/v1/assignments/{assignment_id}/progress`。

- 这些接口本身能正确受理请求或返回错误状态；问题在它们依赖的判分 Worker（AUDIT-011）。
- 2 个导出任务均完成，其中 1 个走经过测试库强制失败后的重试路径；导出功能本身通过。
- 题库导入、草稿版本、用例、校验、归档、删除等接口通过；问题在 golden-run 及由它决定的发布流程。
- 会话创建、编译、快照、结束、恢复、terminal 入口、节点 fence/unfence 等接口通过（其中 internal-auth 的 204 异常单列）。

## 5. 逐接口核对

> 说明：下表按 [功能全景文档](16_功能全景文档.md) 的同一功能域分组。HTTP 列是实际调用的状态码；结论列是本报告的功能判断，不以“看到 200”冒充业务通过。  
> `通过*` 的说明见第 4 节；`阻塞` 的 publish 路径在第一次正常调用中实际返回 409，后经测试库预置 golden 记录才返回 200。

### 身份、会话与账号（12 个操作）

| 方法 | 路径 | HTTP | 结论 |
|---|---|---|---|
| GET | `/api/v1/admin/roles` | 200 | 通过 |
| GET | `/api/v1/admin/users` | 200 | 通过 |
| POST | `/api/v1/admin/users` | 201 | 通过 |
| PATCH | `/api/v1/admin/users/{user_id}` | 200 | 通过 |
| POST | `/api/v1/auth/change-password` | 200 | 通过 |
| POST | `/api/v1/auth/login` | 200 | 通过 |
| POST | `/api/v1/auth/logout` | 200 | 通过 |
| POST | `/api/v1/auth/refresh` | 200 | 通过 |
| GET | `/api/v1/healthz` | 200 | 通过 |
| GET | `/api/v1/me` | 200 | 通过 |
| POST | `/api/v1/users/{user_id}/reset-password` | 200 | 通过 |
| GET | `/healthz` | 200 | 通过 |

### 平台配置（2 个操作）

| 方法 | 路径 | HTTP | 结论 |
|---|---|---|---|
| GET | `/api/v1/admin/settings` | 200 | 通过 |
| PUT | `/api/v1/admin/settings` | 200 | 通过 |

### 环境档案（4 个操作）

| 方法 | 路径 | HTTP | 结论 |
|---|---|---|---|
| GET | `/api/v1/admin/env-profiles` | 200 | 通过 |
| POST | `/api/v1/admin/env-profiles` | 201 | 通过 |
| POST | `/api/v1/admin/env-profiles/{profile_id}/archive` | 200 | 通过 |
| GET | `/api/v1/env-profiles` | 200 | 通过 |

### 课程与名册（4 个操作）

| 方法 | 路径 | HTTP | 结论 |
|---|---|---|---|
| GET | `/api/v1/courses` | 200 | 通过 |
| POST | `/api/v1/courses` | 200 | 通过 |
| GET | `/api/v1/courses/{course_id}/roster` | 200 | 通过 |
| POST | `/api/v1/courses/{course_id}/roster/import` | 200 | 通过 |

### 题库（33 个操作）

| 方法 | 路径 | HTTP | 结论 |
|---|---|---|---|
| GET | `/api/v1/question-categories` | 200 | 通过 |
| GET | `/api/v1/questions` | 200 | 通过 |
| POST | `/api/v1/questions/{question_id}/versions` | 200 | 通过 |
| DELETE | `/api/v1/questions/{question_id}/versions/{version}` | 200 | 通过 |
| GET | `/api/v1/questions/{question_id}/versions/{version}` | 200 | 通过 |
| PUT | `/api/v1/questions/{question_id}/versions/{version}` | 200 | 通过 |
| POST | `/api/v1/questions/{question_id}/versions/{version}/archive` | 200 | 通过 |
| DELETE | `/api/v1/questions/{question_id}/versions/{version}/cases` | 200 | 通过 |
| PATCH | `/api/v1/questions/{question_id}/versions/{version}/cases` | 200 | 通过 |
| POST | `/api/v1/questions/{question_id}/versions/{version}/cases` | 200 | 通过 |
| PUT | `/api/v1/questions/{question_id}/versions/{version}/cases` | 200 | 通过 |
| DELETE | `/api/v1/questions/{question_id}/versions/{version}/cases/{test_id}` | 200 | 通过 |
| PUT | `/api/v1/questions/{question_id}/versions/{version}/cases/{test_id}` | 200 | 通过 |
| POST | `/api/v1/questions/{question_id}/versions/{version}/golden-run` | 200 | 失败：goldenPassed=false |
| POST | `/api/v1/questions/{question_id}/versions/{version}/publish` | 200 | 阻塞：正常 golden 流程不可达 |
| PUT | `/api/v1/questions/{question_id}/versions/{version}/rubric` | 200 | 通过 |
| POST | `/api/v1/questions/{question_id}/versions/{version}/validate` | 200 | 通过 |
| POST | `/api/v1/questions/import` | 200 | 通过 |
| POST | `/api/v1/teacher/questions/{question_id}/versions` | 200 | 通过 |
| DELETE | `/api/v1/teacher/questions/{question_id}/versions/{version}` | 200 | 通过 |
| GET | `/api/v1/teacher/questions/{question_id}/versions/{version}` | 200 | 通过 |
| PUT | `/api/v1/teacher/questions/{question_id}/versions/{version}` | 200 | 通过 |
| POST | `/api/v1/teacher/questions/{question_id}/versions/{version}/archive` | 200 | 通过 |
| DELETE | `/api/v1/teacher/questions/{question_id}/versions/{version}/cases` | 200 | 通过 |
| PATCH | `/api/v1/teacher/questions/{question_id}/versions/{version}/cases` | 200 | 通过 |
| POST | `/api/v1/teacher/questions/{question_id}/versions/{version}/cases` | 200 | 通过 |
| PUT | `/api/v1/teacher/questions/{question_id}/versions/{version}/cases` | 200 | 通过 |
| DELETE | `/api/v1/teacher/questions/{question_id}/versions/{version}/cases/{test_id}` | 200 | 通过 |
| PUT | `/api/v1/teacher/questions/{question_id}/versions/{version}/cases/{test_id}` | 200 | 通过 |
| POST | `/api/v1/teacher/questions/{question_id}/versions/{version}/golden-run` | 200 | 失败：goldenPassed=false |
| POST | `/api/v1/teacher/questions/{question_id}/versions/{version}/publish` | 200 | 阻塞：正常 golden 流程不可达 |
| PUT | `/api/v1/teacher/questions/{question_id}/versions/{version}/rubric` | 200 | 通过 |
| POST | `/api/v1/teacher/questions/{question_id}/versions/{version}/validate` | 200 | 通过 |

### 作业（11 个操作）

| 方法 | 路径 | HTTP | 结论 |
|---|---|---|---|
| GET | `/api/v1/teacher/assignments` | 200 | 通过 |
| POST | `/api/v1/teacher/assignments` | 200 | 通过 |
| GET | `/api/v1/teacher/assignments/{assignment_id}` | 200 | 通过 |
| PUT | `/api/v1/teacher/assignments/{assignment_id}/due` | 200 | 通过 |
| POST | `/api/v1/teacher/assignments/{assignment_id}/publish` | 200 | 通过 |
| POST | `/api/v1/teacher/assignments/{assignment_id}/questions` | 200 | 通过 |
| DELETE | `/api/v1/teacher/assignments/{assignment_id}/questions/{aq_id}` | 200 | 通过 |
| PUT | `/api/v1/teacher/assignments/{assignment_id}/questions/{aq_id}` | 200 | 通过* |
| PUT | `/api/v1/teacher/assignments/{assignment_id}/schedule` | 200 | 通过 |
| GET | `/api/v1/teacher/regrade-batches/{batch_id}` | 200 | 通过* |
| POST | `/api/v1/teacher/regrade-batches/{batch_id}/retry` | 200 | 通过* |

### 作业与实验题（4 个操作）

| 方法 | 路径 | HTTP | 结论 |
|---|---|---|---|
| GET | `/api/v1/assignments` | 200 | 通过 |
| GET | `/api/v1/assignments/{assignment_id}` | 200 | 通过 |
| GET | `/api/v1/assignments/{assignment_id}/progress` | 200 | 通过* |
| GET | `/api/v1/assignments/{assignment_id}/questions/{aqid}` | 200 | 通过 |

### 实验会话与编译（8 个操作）

| 方法 | 路径 | HTTP | 结论 |
|---|---|---|---|
| POST | `/api/v1/assignment-questions/{aq_id}/sessions` | 200 | 通过 |
| GET | `/api/v1/internal/terminal-auth` | 204 | 异常：204 后连接重置 |
| DELETE | `/api/v1/sessions/{session_id}` | 200 | 通过 |
| GET | `/api/v1/sessions/{session_id}` | 200 | 通过 |
| POST | `/api/v1/sessions/{session_id}/compile` | 200 | 通过 |
| GET | `/api/v1/sessions/{session_id}/processes` | 200 | 通过 |
| POST | `/api/v1/sessions/{session_id}/resume` | 200 | 通过 |
| GET | `/api/v1/terminal/enter` | 303 | 通过 |

### 提交、判分与事件（8 个操作）

| 方法 | 路径 | HTTP | 结论 |
|---|---|---|---|
| GET | `/api/v1/grade-runs/{run_id}` | 200 | 通过* |
| POST | `/api/v1/submissions` | 202 | 通过* |
| GET | `/api/v1/submissions/{submission_id}` | 200 | 通过* |
| GET | `/api/v1/submissions/{submission_id}/events` | 200 | 通过* |
| GET | `/api/v1/teacher/submissions` | 200 | 通过* |
| POST | `/api/v1/teacher/submissions/{submission_id}/regrades` | 200 | 通过* |
| GET | `/api/v1/teacher/submissions/{submission_id}/snapshot` | 200 | 通过 |
| GET | `/api/v1/teacher/submissions/{submission_id}/source` | 200 | 通过 |

### 申诉（5 个操作）

| 方法 | 路径 | HTTP | 结论 |
|---|---|---|---|
| GET | `/api/v1/submissions/{submission_id}/appeals` | 200 | 通过 |
| POST | `/api/v1/submissions/{submission_id}/appeals` | 201 | 通过 |
| GET | `/api/v1/teacher/appeals` | 200 | 通过 |
| GET | `/api/v1/teacher/appeals/{appeal_id}` | 200 | 通过 |
| POST | `/api/v1/teacher/appeals/{appeal_id}` | 200 | 通过* |

### 成绩与调分（3 个操作）

| 方法 | 路径 | HTTP | 结论 |
|---|---|---|---|
| GET | `/api/v1/courses/{course_id}/my-grade` | 200 | 通过* |
| GET | `/api/v1/teacher/courses/{course_id}/gradebook` | 200 | 通过* |
| POST | `/api/v1/teacher/grade-adjustments` | 201 | 通过 |

### 导出（4 个操作）

| 方法 | 路径 | HTTP | 结论 |
|---|---|---|---|
| POST | `/api/v1/exports` | 202 | 通过 |
| GET | `/api/v1/exports/{export_id}` | 200 | 通过 |
| GET | `/api/v1/exports/{export_id}/download` | 200 | 通过 |
| POST | `/api/v1/exports/{export_id}/retry` | 200 | 通过 |

### 节点与 fencing（2 个操作）

| 方法 | 路径 | HTTP | 结论 |
|---|---|---|---|
| POST | `/api/v1/teacher/nodes/{node_id}/fence` | 200 | 通过 |
| POST | `/api/v1/teacher/nodes/{node_id}/unfence` | 200 | 通过 |

## 6. 核对范围与限制

- 本次核对的是 **外部 API 100 个操作**（功能文档附录 A/OpenAPI 1.5.2）；内部 sandbox-agent API、terminal/IDE 的 WebSocket 代理、Nginx `auth_request` 后的完整浏览器链路未按 100 条的同一标准逐条复核。Agent 的 health/capacity 及沙箱创建、编译、快照、恢复、删除等被外部 API 间接调用；此限制不影响 AUDIT-011/012/013 的代码与环境根因判断。
- B 节点在本次 API 核对中禁用（`AGENT_URL_B=""`），因此本次不验证 B Worker 的实际判分执行；A/B 使用同一镜像和同一 Worker 代码，AUDIT-011 对 B 同样成立。
- 未执行浏览器 E2E、真实 WebSocket/SSE 长连接、容量/长稳、恢复/PITR、破坏性安全测试。
- 本次使用独立测试库；生产库未写入测试数据，生产历史数据也不能替代当前版本的运行证据。
- 真实登录测试使用了测试库内临时账号，临时密码与 token 未写入本报告或证据文件。

## 7. 建议与发布门禁

具体代码修改设计、测试分层、部署与回滚步骤见 [18_修复方案](18_修复方案.md)。

1. **先修复 AUDIT-011**：这是当前最严重的问题；在修复前，任何“提交→判分→成绩”演示都会得到错误结果。修复后必须用新提交验证 `done` 状态和事件序号唯一性，不能只看 HTTP 202。
2. **修复 AUDIT-012**：将 golden 快照移到宿主机可见路径并补容器化 agent 集成测试；在修复前不能新增/发布题目版本。
3. **修复 AUDIT-013**：204 响应改为无体 Response；验证 Nginx auth_request 与 keep-alive。
4. 修复后重新执行本 100 操作 harness，并要求 golden-run、提交判分、自动重判、手动重判、申诉重判都产生真实 `done` 结果。
5. 在上述三项关闭前，原“56/100”及“核心主体功能已实现”的结论已不能作为当前发布依据；整体审查评分已按本轮结果重估为 **43/100**，当前状态应标记为**核心判分与题目发布链路不可用，禁止正式教学上线**。问题清单见 [13_问题清单](13_问题清单.md)，整改任务见 [15_整改实施计划](15_整改实施计划.md)。

## 8. 证据文件

- 接口级结果（100 行）：[api_result_table.md](服务器实机证据/api_result_table.md)
- 测试 harness：[api_audit_harness.py](服务器实机证据/api_audit_harness.py)
- 机器可读核对结果：[api_audit_results.json](服务器实机证据/api_audit_results.json)
- 运行时根因证据：[api_audit_runtime_evidence.md](服务器实机证据/api_audit_runtime_evidence.md)
- OpenAPI 快照：[openapi.json](服务器实机证据/openapi.json)
