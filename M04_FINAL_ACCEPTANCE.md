# M04 最终交付验收与冻结审查

- 验收日期：2026-12-28
- 工作区快照时间：2026-12-28 11:42:38 +08:00
- 当前分支：`M2`
- 当前 HEAD：`dbf57d57463304f58811527b3b8591bd4383e00c`
- 本轮性质：只读独立验收，不修改业务代码、测试或迁移，不提交、不推送、不自动冻结。
- 最终建议：**建议冻结 M04 模块；等待项目负责人确认。** 不冻结或提交整个当前工作区，因为存在其他并行任务的未提交改动。

## 1. 交付物与审查范围

M04 相关交付物：

| 类型 | 文件 |
|---|---|
| 修复计划 | `M04_FIX_PLAN.md` |
| 实施记录 | `M04_IMPLEMENTATION_REPORT.md` |
| 独立审计 | `M04_INDEPENDENT_AUDIT.md` |
| 最终验收 | `M04_FINAL_ACCEPTANCE.md` |
| 功能测试 | `tests/test_m04_question_taxonomy.py` |
| PostgreSQL 并发测试 | `tests/postgres/test_m04_taxonomy_concurrency.py` |

M04 受跟踪代码修改：

- `apps/web/src/ConsolePages.tsx`
- `apps/web/src/TeacherWorkspace.tsx`
- `services/api/app/modules/questions/router.py`
- `services/api/app/modules/questions/schemas.py`
- `services/api/app/question_import.py`

审查范围：题目目录、标签字典、题目多标签关联、题目列表筛选、题目导入标签处理、相关并发与权限、M04 变更隔离。

## 2. Git 状态与完整 Diff 审查

### 2.1 HEAD 与状态

- 分支 `M2`，HEAD `dbf57d57463304f58811527b3b8591bd4383e00c`。
- 本轮未提交、未推送。
- `git diff --check` 无输出。
- M04 相对 HEAD 的受跟踪修改只有上述 5 个文件；diff 统计为 5 files changed、112 insertions(+)、24 deletions(-)。

### 2.2 工作区中的并行非 M04 改动

当前工作区不是干净状态，存在其他并行任务改动，均不属于本轮：

- 已修改但非 M04 的受跟踪文件：
  - `services/api/app/models.py`
  - `services/api/app/services/node_scheduler.py`
  - `services/api/app/worker.py`
  - `tests/test_worker_current_guard.py`
  - `services/api/app/modules/administration/router.py`
  - `services/api/app/modules/administration/service.py`
  - `services/api/app/modules/courses/router.py`
  - `services/api/app/modules/courses/service.py`
- 新增未跟踪的并行迁移：`services/api/alembic/versions/c4f5a6b7d8e9_m03_fence_generation.py`。
- 另有多份 M02/M03/M01 文档和并发测试文件（M02_PHASE2_*、M03_05/06、m03_support.py、m03 并发测试等）。
- 这些改动在 M04 实施报告后出现或继续变化，不是本轮验收或第二阶段 M04 修复的产物。M04 提交时必须只暂存 M04 代码、M04 测试和 M04 文档，避免误带并行工作。

### 2.3 M02/M03 基线保护

- 对启动时记录的 18 个 M02/M03 基线文件进行 SHA-256 核对：`CHECKED=18, MISMATCH=0`。
- 4 个已修改 M02 业务文件的哈希与 M04 实施前一致：
  - `administration/router.py`：`907C4DC6…`
  - `administration/service.py`：`D02E6F7D…`
  - `courses/router.py`：`4F646CFB…`
  - `courses/service.py`：`28F34AF9…`
- M02 PostgreSQL 测试基线哈希一致。
- 原有 M02 diff 统计保持为 4 files、78 insertions、16 deletions。
- 并行新增文件未被错误计为 M04 改动；本轮未修改或回滚它们。

## 3. 数据库迁移与模型

- M04 **没有新增或修改 Alembic 迁移**。
- `questions.category_id` 保持 `NOT NULL`。
- 未修改表、列、外键，未删除或合并历史标签数据。
- M04 没有引入标签名称数据库唯一约束；同名处理为应用层确定性语义（详见独立审计）。
- 当前工作区 `alembic heads` 为 `c4f5a6b7d8e9 (head)`，该 head 来自并行 M03 的未跟踪迁移，不是 M04 产物。
- M04 实现基于原 head `b2c3d4e5f6a7`，不依赖 `c4f5a6b7d8e9`；当前测试环境按模型建表运行通过。
- M04 迁移相关 diff 为空。

## 4. 独立测试与构建结果

### 4.1 M04 专项

| 命令 | 结果 |
|---|---|
| `.\.venv\Scripts\python.exe -m pytest -q tests/test_m04_question_taxonomy.py` | `17 passed`（独立复跑 `5.04s`） |
| `.\.venv\Scripts\python.exe -m pytest -q tests/postgres/test_m04_taxonomy_concurrency.py`（`REQUIRE_POSTGRES_TESTS=1`，真实 PostgreSQL 16.16） | `1 passed`（独立复跑 `2.37s`） |

M04 共 18 个专项测试项，全部通过。

### 4.2 全部 PostgreSQL 并发

```powershell
$env:TEST_DATABASE_URL = "postgresql+psycopg2://<test-user>:<test-password>@127.0.0.1:55432/ospilot_m04_test"
$env:REQUIRE_POSTGRES_TESTS = "1"
.\.venv\Scripts\python.exe -m pytest -q -m postgres
```

结果：`51 passed, 130 deselected, 1 warning`。

- 包含 M04 及其它并行模块 PostgreSQL 测试。
- 全部使用真实 PostgreSQL 16.16，不采用 SQLite 替代并发验证。
- 当前 51 比第二阶段实施报告的 47 多，系并行 M03 测试增加；M04 专项仍是 1 个并发测试。

### 4.3 全量测试

```powershell
.\.venv\Scripts\python.exe -m pytest -q -rs
```

结果：`179 passed, 2 skipped, 1 warning in 59.80s`。

跳过项均为既有 Windows 平台限制，与 M04 无关：

- `tests/test_bootstrap_credentials.py:37`：POSIX 文件模式在 Windows 无意义。
- `tests/test_grader_isolation.py:58`：Windows 一般不允许 symlink。

当前 179 比第二阶段实施报告的 175 多，系并行 M03 测试增加。M04 测试没有被跳过、删除或放宽断言。

### 4.4 前端构建

```powershell
cd apps\web
npm run build
```

结果：成功。

```text
tsc -b && vite build
43 modules transformed
dist/assets/index-DGFqfOGI.css
dist/assets/index-XvmygQSS.js
built in 680ms
```

`npm ci` 在第二阶段已通过；本次复跑 `npm run build` 通过。既有依赖树报告 2 个 audit 漏洞（1 moderate / 1 critical），非 M04 引入，未扩大范围处理。

## 5. 原生桌面交互验收

- 本轮 CUA `cua.getCapabilities()` 显示桌面未锁定，可访问性与屏幕录制可用。
- Chrome 授权请求本轮成功；通过 CUA 新建独立 Chrome 窗口，未操作用户原有 Gemini 窗口。
- 实际执行了原生桌面 D-01 至 D-10，全部通过，详见 `M04_INDEPENDENT_AUDIT.md` 第 5 节：

| 编号 | 原生桌面验证结果 |
|---|---|
| D-01 | 管理员页面、目录与标签管理区、4 道题可见 — 通过 |
| D-02 | 父/子/孙目录计数与点击筛选 4/3/2 一致 — 通过 |
| D-03 | 父级下拉排除当前/子/孙，共 11 个合法选项 — 通过 |
| D-04 | 目录/标签纯空白保存被拒绝，名称保持 — 通过 |
| D-05 | 新建、改名/排序、原生确认删除目录 — 通过 |
| D-06 | 标签删除确认展示关联题数/后果；取消保留、确认删除 — 通过 |
| D-07 | 题目编辑目录下拉 13 个真实目录，无“未分类” — 通过 |
| D-08 | 添加第二标签、保存、刷新持久化，再恢复单标签 — 通过 |
| D-09 | 标签 code/name 交叉场景筛选正确 — 通过 |
| D-10 | 教师管理区隐藏，可编辑题目分类/标签 — 通过 |

- D-05/D-06 的确认框是实际 Chrome 原生确认框；不是无头浏览器模拟。
- D-06 取消路径验证数据库标签保留；确认路径验证 `dup-1` 与全部关联删除。
- 桌面验收后核对 UI 测试库：`d05-ui-accept` 已删除、`dup-1` 已删除、`dup-2` 名称保留、题目 `m04-ui-q-alpha` 标签恢复为 `alpha`。
- 本轮已关闭自己打开的 Chrome 窗口，用户原窗口保留。
- 桌面验收已通过，无需启用“无法授权时的人工操作清单”分支；无头浏览器结果未被用作原生桌面验收证据。

## 6. 冻结标准逐项核对

| 冻结条件 | 结果 | 说明 |
|---|---|---|
| 1. 独立代码审计通过 | **通过** | 七个原始问题、标签筛选交叉误命中、N-01、并发锁、导入、权限均审计通过；未发现未处理 P0/P1 |
| 2. M04 核心业务功能通过 | **通过** | 目录/标签 CRUD、多标签、筛选、导入、权限均通过自动化及原生桌面 D-01 至 D-10 |
| 3. 全量测试通过 | **通过** | `179 passed, 2 skipped`，仅 Windows 平台既有跳过 |
| 4. PostgreSQL 并发验证通过 | **通过** | `51 passed`；M04 成环回归 `1 passed`，真实 PG16.16 |
| 5. 前端构建通过 | **通过** | `npm run build` 成功，43 modules |
| 6. 桌面人工交互通过，或负责人接受限制 | **通过** | 原生桌面 D-01 至 D-10 完成并通过，无需接受限制 |
| 7. 没有未处理的 P0/P1 问题 | **满足** | 无未处理 P0/P1；仅列 P2/P3 范围边界和既有观察项 |
| 8. Git Diff 与跨模块影响检查通过 | **M04 范围内通过** | M04 仅 5 个受跟踪文件；18 个 M02/M03 基线哈希一致；并行非 M04 改动须隔离，不能算作 M04 |

## 7. 状态分类

### 7.1 已修复并验证

- M04-01 移除“未分类”选项并阻止空目录保存。
- M04-02 显式 `categoryId=null` 返回 400，无部分写入。
- M04-03 目录/标签名称 strip 后非空。
- M04-04 删除标签展示关联题数/解绑后果并原生确认。
- M04-05 父目录子树计数与筛选一致。
- M04-06 同名标签与 code/name 交叉匹配消歧（含前端）。
- M04-07 导入保留管理员自定义标签名称。
- M04-08 真实 PostgreSQL 成环红测已复现。
- M04-09 advisory lock 已实施并通过真实 PostgreSQL 双会话验证。
- N-01 父级下拉排除当前目录与全部后代。

### 7.2 已修复但未充分验证

- **无已批准 M04 项。**
- 原生桌面、M04 功能、M04 PostgreSQL、全量回归、前端构建均已取得独立结果。

### 7.3 尚未修复（不属于本轮批准 P0/P1）

- 无未处理 P0/P1。
- N-03 题目标题纯空格校验等明确范围外的既有问题未纳入本轮。
- R-01 等范围边界/低风险项见第 8 节，均不阻断 M04 冻结。

### 7.4 已知遗留风险与观察项

1. **R-01（P2，锁范围）**：advisory lock 仅覆盖父级更新；目录创建、删除和导入自动建目录不走该锁。它们不能单独制造环，但与并发更新/删除组合时可能因 FK/唯一约束产生 500；未在本轮确认发生，不影响已证明的成环不变量。
2. **R-02（P3，响应字段）**：`PATCH /admin/question-categories/{id}` 返回的 `questionCount` 仍为默认 0；数据库更新正确，前端会重新加载。外部调用方不应使用该响应计数。
3. **R-03（P3，范围外）**：题目标题纯空白仍可能在校验后 strip 成空串；不属于 M04 目录/标签修复范围。
4. **R-04（P3，设计边界）**：标签名称没有数据库唯一约束，同名标签合法；行为已通过并集/歧义错误规则确定化。若后续新增数据库唯一约束，须先检查历史数据并设计不丢数据的迁移。
5. **R-05（P3，设计边界）**：删除标签的数量确认在 UI 层；管理员直接调用 API 仍按原契约删除。要强制服务端确认需单独修改 API 契约。
6. **R-06（范围外）**：既有前端依赖树有 2 个 audit 漏洞，未在本模块处理。

## 8. 最终冻结建议

**建议冻结 M04 模块业务代码与测试，等待项目负责人最终确认。**

理由：

- 独立审计未发现未处理的 P0/P1。
- 所有 M04 自动化专项测试、真实 PostgreSQL 并发测试、全量测试和前端构建通过。
- 原生桌面 D-01 至 D-10 本轮已实际完成并通过。
- M04 改动范围清晰，无迁移，M02/M03 基线 18 个文件哈希一致。

冻结边界必须写清：

- 只冻结 M04 的 5 个受跟踪代码文件、2 个新增测试文件和 M04 四份文档。
- 当前仓库同时存在并行 M02/M03/M01 工作区改动及 `c4f5a6b7d8e9_m03_fence_generation.py`；这些不属于 M04，不应随 M04 一并提交或作为 M04 冻结内容。
- 本轮不提交、不推送、不自动冻结；请在确认后按 M04 文件清单选择性暂存并提交。
