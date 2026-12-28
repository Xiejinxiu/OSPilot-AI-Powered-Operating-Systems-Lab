# M04 独立只读代码审计

- 审计日期：2026-12-28
- 基线分支：`M2`
- 基线 HEAD：`dbf57d57463304f58811527b3b8591bd4383e00c`
- 审计方式：只读核对当前源码、schema、迁移、测试、运行中的独立测试服务和真实浏览器；本轮未修改业务代码、测试或迁移，未提交、未推送。
- 审计结论：**M04 范围内未发现未处理的 P0/P1；原有七个问题、标签筛选交叉误命中、N-01、并发锁和导入保留名称均已落实，原生桌面 D-01 至 D-10 已完成并通过。**
- 已知边界/遗留：M04 目录创建、删除和导入不共享父级更新所用 advisory lock（不能单独制造环，但跨操作并发异常可能由数据库约束拒绝并冒泡为 500）；标签名称未增加数据库唯一约束；目录 PATCH 响应中的 `questionCount` 仍为默认 0。上述均列为 P2/P3 观察项，不属于本轮批准的 P0/P1 修复范围。

## 1. 审计快照与工作区隔离

- 审计开始与结束 HEAD 均为 `dbf57d57463304f58811527b3b8591bd4383e00c`，分支 `M2`。
- M04 受跟踪修改严格限定在 5 个文件：
  - `apps/web/src/ConsolePages.tsx`
  - `apps/web/src/TeacherWorkspace.tsx`
  - `services/api/app/modules/questions/router.py`
  - `services/api/app/modules/questions/schemas.py`
  - `services/api/app/question_import.py`
- M04 新增测试为 `tests/test_m04_question_taxonomy.py`、`tests/postgres/test_m04_taxonomy_concurrency.py`。
- M04 没有修改 `services/api/alembic`；迁移目录无 M04 diff。
- 启动时记录的 18 个 M02/M03 基线文件哈希全部一致（`CHECKED=18, MISMATCH=0`）。
- 审计期间工作区存在并行任务改动：`services/api/app/models.py`、`services/api/app/services/node_scheduler.py`、`services/api/app/worker.py`、`tests/test_worker_current_guard.py`，以及新增未跟踪迁移 `services/api/alembic/versions/c4f5a6b7d8e9_m03_fence_generation.py` 等。它们不属于 M04，本审计未触碰。
- 因此当前 Alembic head 已从 M04 实施时的 `b2c3d4e5f6a7` 前进为并行 M03 工作带来的 `c4f5a6b7d8e9`；M04 自身仍无迁移。验收/提交时必须将 M04 文件与并行工作区分开。

## 2. 对十个审查点的独立结论

| # | 检查点 | 结论 | 证据与说明 |
|---|---|---|---|
| 1 | 七个原始问题是否全部解决 | **是** | 逐项见第 3 节；17 个功能测试与 1 个真实 PostgreSQL 并发测试通过 |
| 2 | 新增前端标签筛选交叉误命中 | **已解决** | `ConsolePages.tsx:2316` 只比较 `tag.code === selectedTag`；后端 code 优先解析；原生 D-09 通过 |
| 3 | N-01 是否完整实现 | **是** | `blockedParentIds` 从编辑中目录向下遍历全部后代；父级选项改为排除集合；原生 D-03 列出 11 个选项、排除当前/子/孙 3 个 |
| 4 | advisory lock 事务边界和覆盖 | **满足防环目标** | `_lock_category_tree()` 在路由开头、任何父级读取前获取事务级锁（`router.py:69-75,206`）；锁在 Session commit/rollback 释放；真实 PG 测试确认第二个请求阻塞且成环不可发生 |
| 5 | 是否有其他目录写入路径绕过锁 | **有，但均不修改现有节点的父级，不能单独成环** | `create` 只给新节点设置 `parent_id`；`delete` 只删除节点；导入只创建新根目录；只有 `update_question_category` 修改现有节点父级并持锁。跨操作并发仍可能由 FK/唯一约束报错，见 4.1 |
| 6 | 标签唯一性约束是否可靠 | **code 唯一可靠；name 无数据库唯一约束，按确定性语义消歧** | `question_tags.code` 模型/迁移唯一；名称重复被允许。筛选同名取全部并集，元数据按重名关联返回 400，导入按 code 查找；未合并/删除任何历史标签 |
| 7 | 导入是否保留管理员自定义名称 | **是** | `question_import.py:525-539` 已无 `tag.name = name`；全库搜索标签名称写入只剩管理员重命名路由；新 code 仍按包名称创建；两条导入路径和数据库终态测试通过 |
| 8 | 是否存在成功但数据库未改变 | **批准范围内未发现** | 显式 `categoryId: null` 现在在写标签前 400；空白名称校验失败无落库；前端“未分类”选项已移除且空目录阻止请求；未知/歧义标签在替换前失败。仅见低风险响应字段问题，见 4.2 |
| 9 | 是否有权限绕过 | **未发现** | 字典读需登录；目录/标签写仅 admin；题目列表与元数据写 teacher/admin；原生教师 D-10 管理区隐藏但可编辑题目；测试 F 的拒绝请求均验证数据库未变 |
| 10 | 是否产生其他模块非预期修改 | **M04 范围内无** | M04 diff 仅 5 个文件；18 个 M02/M03 基线哈希一致；并行 M03/M01 改动已单独识别，不属于本模块 |

## 3. 七个原始问题与 N-01 逐项复核

### 3.1 M04-01 未分类选项 — 已解决

- `TeacherWorkspace.tsx:689-710` 保存前检查 `categoryId`，为空直接显示“请选择目录”并不发送请求。
- `TeacherWorkspace.tsx:724-731` 目录下拉不再包含“未分类”选项。
- 原生桌面 D-07：编辑题目打开“分类 / 标签”，目录下拉共 13 个真实目录选项，无“未分类”，当前选中“M04 父目录”。
- 功能测试 `test_null_category_rejected_without_partial_tag_changes` 验证后端配套行为。

### 3.2 M04-02 后端拒绝显式 null — 已解决

- `router.py:403-405` 使用 `model_fields_set`，显式 `categoryId: null` 在 `before`、目录修改和标签重写之前返回 400。
- `router.py:409-413` 仅对非空有效 UUID 修改目录；字段省略继续不修改目录。
- 测试验证：与 `tags` 同时提交 null 时返回 400，数据库目录保持原值、原标签关联保持原样；省略字段可正常只改标签；有效目录变更落库。

### 3.3 M04-03 名称 strip 后非空 — 已解决

- `schemas.py:9-12` 定义 `TaxonomyName`：strip 后 `min_length=1`、`max_length=128`。
- 覆盖目录创建/更新、标签创建/更新四个请求模型。
- 路由仍保留 `.strip()` 防御，但不再可能因校验后 strip 产生空名称。
- 前端目录/标签内联编辑不再 `trim() || 旧值` 静默保存，空值明确报错。
- 测试覆盖创建和更新的纯空白、前后空格、正常落库；原生 D-04 验证目录和标签空白保存被前端拒绝，刷新/取消后名称保持。

### 3.4 M04-04 删除标签展示数量并确认 — 已解决

- `ConsolePages.tsx:2750-2759` 使用 `tag.questionCount ?? 0`；有题目时确认文案包含标签名、关联题数和“删除后将解除这些题目的该标签关联”。
- 原生桌面 D-06：实际 Chrome 原生 `window.confirm` 展示“标签「重复标签」当前关联 1 道题。删除后将解除这些题目的该标签关联，确认删除？”；取消后标签仍在数据库；确认后标签及关联删除、列表刷新。
- 后端删除语义未变，确认要求属于 UI 层，符合批准范围。

### 3.5 M04-05 父目录子树计数 — 已解决

- `router.py:120-139` 新增 `_category_subtree_question_counts`，按直接题数对子树求和，visited 防止历史异常环死循环。
- `router.py:161-172` 目录接口返回子树题数。
- 测试 A：`6/5/3/1` → 移动后 `3/2/3/4`，每个目录计数与 `include_descendants=true` 查询长度一致；人工历史环 fixture 返回 `2/2` 不挂起。
- 原生桌面 D-02：左侧父/子/孙计数 4/3/2，点击筛选后页面“共 4/3/2 道题目”一致。

### 3.6 M04-06 标签名称/code 歧义 — 已解决

- `router.py:142-146` 筛选先精确 code，找不到再取全部同名标签；`list_questions()` 用 `IN(tag_ids)` 实现同名并集、参数间仍为 AND。
- `router.py:149-158` 元数据解析 code 优先；无 code 时恰好一个同名可用；多个同名返回 400 `ambiguous tag name, use code`，不再 `.first()` 任取。
- `ConsolePages.tsx:2316` 只用 code 匹配选中的标签，消除标签名称恰好等于另一标签 code 的误命中。
- 测试覆盖同名并集、重复参数 AND、code 优先、按同名关联 400 且失败无部分更新、唯一名称仍可关联。
- 原生桌面 D-09：选择“Alpha 标签”只出现 Alpha 题，选择“alpha（beta 标签）”只出现 Beta 题。

### 3.7 M04-07 导入保留管理员名称 — 已解决

- `question_import.py:525-539` 已删除覆盖名称分支；code 不存在才创建，存在只复用。
- 全库搜索 `tag.name =` 只在管理员重命名路由 `router.py:295` 出现。
- 测试 E 经真实导入路由、临时 `DATA_ROOT`/`LABS_ROOT`：首次创建、管理员改名、再次新建题目导入、替换草稿导入后，标签数据库名称仍为管理员自定义值，题目关联和版本落库正确；新 code 按包名称创建。

### 3.8 M04-08 / M04-09 PostgreSQL 并发 — 已解决并验证

- 新增真实 PostgreSQL 16.16 并发测试，每个 HTTP 请求由独立 SQLAlchemy Session/连接处理。
- 测试通过 CommitGate 在第一个请求提交前挂起：修复前红测得到 `first=200, second=200, outcome=finished` 且 A/B 互指成环；该历史结果由 M04 实施报告记录。
- 当前代码在 `update_question_category()` 入口最先调用 `_lock_category_tree(db)`，PostgreSQL 执行 `pg_advisory_xact_lock(hashtextextended('question_categories:tree', 0))`；其他方言 no-op。
- 当前测试断言：
  - 第二请求阻塞（`outcome=blocked`）；
  - 第一请求 200，第二请求 400/409；
  - 仅建立 A.parent=B 一边，父链无环；
  - 至少两个独立 PostgreSQL 事务后端 PID。
- 独立复跑 `tests/postgres/test_m04_taxonomy_concurrency.py`：`1 passed`；全部 PostgreSQL：`51 passed`。

### 3.9 N-01 父级下拉排除当前及后代 — 已解决

- `ConsolePages.tsx:2767-2783` 从 `editingCategory` 出发遍历所有后代并加入 `blockedParentIds`。
- `:2800-2805` 父级选项过滤 `!blockedParentIds.has(item.id)`。
- 后端自身父级和后代成环检查保留（`router.py:210-218`）。
- 原生桌面 D-03 选项列表为“顶级目录”加上 10 个其他合法目录，共 11 个，无 M04 父/子/孙三项；后端测试仍覆盖直调防环。

## 4. 锁定边界与其他写入路径

### 4.1 advisory lock 覆盖范围

所有可能写目录父子关系的入口已逐一核对：

| 入口 | 是否获取目录树锁 | 对 `parent_id` 的实际作用 | 能否单独成环 |
|---|---|---|---|
| `POST /admin/question-categories` | 否 | 仅为新插入的行设置 `parent_id` | 否，新节点尚无后代 |
| `PATCH /admin/question-categories/{id}` | **是** | 修改现有节点的父级 | **唯一能改变现有边的入口，已锁** |
| `DELETE /admin/question-categories/{id}` | 否 | 删除节点 | 否 |
| `import_question_batch` 自动建目录 | 否 | 只创建无父级的新根目录 | 否 |
| `PATCH /teacher/questions/{id}` | 不适用 | 只改题目目录 id，不改目录树 | 否 |

结论：

- **成环不变量在应用 API 范围内已被覆盖**：只有父级更新会重连现有节点，该入口统一持同一事务级锁。
- **锁不是所有目录写入的全局串行化**：创建、删除、导入自动建分类绕过锁。它们不会直接制造环，但与并发父级更新/删除组合时可能出现检查后 FK 或 unique 约束冲突，当前全局异常处理可能将这类竞争转为 500。该风险未在本轮复现，列为 P2 范围边界，不构成已批准的 P0/P1。
- `pg_advisory_xact_lock` 在 PostgreSQL 事务内持有，异常 400 后的依赖会话关闭会回滚释放；锁键固定、范围仅目录父级更新，不扩散到其他模块。

### 4.2 接口成功与数据库状态

- 已移除“前端成功但后端忽略 null”的路径；后端 null 为 400。
- 名称校验与标签解析均发生在写关联/修改目录之前，失败请求不会部分提交。
- 未发现批准范围内的“成功返回但关键数据库状态未改变”。
- 低风险观察（P3）：`PATCH /admin/question-categories/{id}` 返回 `_category_dict(category)` 时 `questionCount` 使用默认 0，若目录已有题目，响应字段不反映实际子树题数；数据库修改本身成功，前端也会重新拉取列表。该问题不是本轮功能缺陷，但外部 API 调用者应注意。

### 4.3 标签唯一性与历史数据

- `question_tags.code` 有数据库唯一约束且模型/迁移一致，可靠。
- `question_tags.name` 没有唯一约束；同名标签存在是当前允许的数据状态。
- 语义处理不依赖名称唯一：
  - 按名称筛选 = 命中全部同名标签的题目并集；
  - 按名称关联元数据 = 仅唯一同名可解析，否则 400；
  - 导入/筛选/前端选中都以 code 为主；
  - code 和另一标签 name 相同时 code 优先。
- 本轮未检查生产历史标签分布、未新增名称唯一约束、未合并或删除历史标签。原因是不得连接开发/生产库且用户明确要求不擅自清理数据；“历史数据检查后加约束”不在本轮已批准变更中。若后续要求 DB 级名称唯一，需要独立数据审计和去重迁移。

### 4.4 导入逻辑

- `_set_question_tags()` 仅创建缺失 code、复用已有 code、维护题目关联。
- 现有已发布/已存在标签不因新题包或替换草稿改变显示名。
- 导入范围仍遵循原有整题标签全量替换语义，未扩展到其他模块。

### 4.5 权限

| 能力 | 未登录 | student | teacher | admin |
|---|---|---|---|---|
| 读目录/标签字典 | 401 | 200 | 200 | 200 |
| 读题目列表 | 401 | 403 | 200 | 200 |
| 改题目目录/标签 | 401 | 403 | 200 | 200 |
| 创建/修改/删除目录 | 401 | 403 | 403 | 200 |
| 创建/修改/删除标签 | 401 | 403 | 403 | 200 |

- 后端独立门禁，不依赖前端隐藏。
- 原生桌面 D-10 验证教师看不到目录/标签管理区，但能进入题目编辑并保存分类/标签。
- 功能测试 F 对拒绝请求核对数据库无变化。

## 5. 原生桌面交互验收（本轮实际完成）

### 5.1 授权与环境

- 本轮 `cua.getCapabilities()` 返回桌面未锁定、可访问性/屏幕录制可用。
- 对 Chrome 的授权请求本轮成功，无超时；未再尝试 Edge。
- 通过 CUA 新建了独立 Chrome 窗口，原用户 Gemini 窗口未操作；桌面验收结束后已关闭自己打开的窗口，用户窗口保留。
- 测试页面为独立 UI PostgreSQL 库 + 本地测试 API（8000）/Vite（18080）；不是生产实例，也未连接用户现有 Chrome 内容。

### 5.2 D-01 至 D-10 结果

| 编号 | 验收动作 | 结果 | 证据 |
|---|---|---|---|
| D-01 | 管理员登录并打开题目列表，确认管理区与 4 道测试题可见 | **通过** | 原生 Chrome 页面显示题目列表、“目录与标签管理”、4 题 |
| D-02 | 点击父/子/孙目录，核对计数与列表筛选 | **通过** | 左侧 4/3/2，页面“共 4/3/2 道题目” |
| D-03 | 编辑父目录，展开父级下拉 | **通过** | 11 个选项；当前、子、孙 3 个被排除；“顶级目录”存在 |
| D-04 | 目录与标签名称改纯空格并保存 | **通过** | 原生页面提示“请输入目录名称/请输入标签名称”，取消后名称保持 |
| D-05 | 新建目录、改名与排序、删除并确认 | **通过** | 新目录 `d05-ui-accept` 创建为“D-05 验收目录”，改为“D-05 验收目录已改”、排序 998；原生确认删除后数据库无该行 |
| D-06 | 删除使用中标签，取消再确认 | **通过** | 原生确认框含“当前关联 1 道题”“将解除…关联”；取消后标签保留；确认后 `dup-1` 与关联消失、列表刷新 |
| D-07 | 打开题目编辑分类/标签，展开目录下拉 | **通过** | 13 个真实目录选项，无“未分类”；当前“M04 父目录” |
| D-08 | 给题目增加第二个标签并保存，刷新后核对；再恢复单标签 | **通过** | DB 中 `q-alpha` 标签集合由 `['alpha']` 变为 `['alpha','beta']`，刷新后仍两标签；恢复后回到 `['alpha']` |
| D-09 | 标签筛选：#Alpha 标签 与 #alpha | **通过** | 前者仅 Alpha 题，后者仅 Beta 题，清除后恢复 4 题；未发生 name/code 交叉误命中 |
| D-10 | 教师登录，确认管理区隐藏、可进入题目编辑并保存 | **通过** | 教师页面无“目录与标签管理”，分类/标签保存显示“分类与标签已保存” |

### 5.3 UI 测试库终态

- `d05-ui-accept` 目录不存在（D-05 删除成功）。
- `dup-1` 标签不存在（D-06 删除成功），`dup-2` 名称仍为“重复标签”。
- `m04-ui-q-alpha` 标签恢复为仅 `alpha`。
- 原生交互结果由真实桌面 Chrome 的页面文本、原生确认框和数据库查询共同确认；**没有使用无头浏览器结果冒充原生桌面验收**。

## 6. 独立复跑的测试与构建

### 6.1 功能测试

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_m04_question_taxonomy.py
```

结果：`17 passed, 1 warning in 5.04s`（独立复跑；警告为既有 Starlette/httpx 弃用提示）。

### 6.2 M04 PostgreSQL 并发

```powershell
$env:TEST_DATABASE_URL = "postgresql+psycopg2://<test-user>:<test-password>@127.0.0.1:55432/ospilot_m04_test"
$env:REQUIRE_POSTGRES_TESTS = "1"
.\.venv\Scripts\python.exe -m pytest -q tests/postgres/test_m04_taxonomy_concurrency.py
```

结果：`1 passed, 1 warning in 2.37s`（稍后再次针对当前并行工作区状态复跑：`1 passed`）。

### 6.3 全部 PostgreSQL

```powershell
.\.venv\Scripts\python.exe -m pytest -q -m postgres
```

结果：`51 passed, 130 deselected, 1 warning in 44.09s`。包含其他并行模块新增 PostgreSQL 测试，没有跳过或用 SQLite 代替。

### 6.4 全量测试

```powershell
.\.venv\Scripts\python.exe -m pytest -q -rs
```

结果：`179 passed, 2 skipped, 1 warning in 59.80s`。

跳过原因与 M04 无关：

- `tests/test_bootstrap_credentials.py:37`：Windows 无 POSIX 文件模式。
- `tests/test_grader_isolation.py:58`：Windows 一般不允许创建 symlink。

当前全量计数高于第二阶段报告的 175，是并行 M03 测试增加所致；M04 功能/并发专项本身仍为 17+1。

### 6.5 前端构建

```powershell
cd apps\web
npm run build
```

结果：成功；`tsc -b && vite build`，43 modules transformed，`dist/assets/index-DGFqfOGI.css`、`dist/assets/index-XvmygQSS.js`，`built in 680ms`。

### 6.6 当前迁移

- `alembic heads`：`c4f5a6b7d8e9 (head)`（并行 M03 工作引入的未跟踪迁移）。
- M04 在审计前后均没有迁移 diff；M04 编写于 `b2c3d4e5f6a7` head 之上，不依赖 `c4f5a6b7d8e9`。

## 7. 残余问题与风险（均非本轮 P0/P1）

| 编号 | 级别 | 内容 | 处理建议 |
|---|---|---|---|
| R-01 | P2 | 锁只覆盖父级更新；创建/删除/导入绕锁，跨操作并发可能因 FK/unique 冲突返回 500 | 记录范围边界；若未来要求全局目录写入串行化或统一 4xx，另行设计并测试 |
| R-02 | P3 | 目录 PATCH 成功响应的 `questionCount` 使用默认 0 | 前端已重新拉取；外部客户端应重新查询，后续可在返回前计算子树计数 |
| R-03 | P3/范围外 | 题目标题纯空格仍可能在校验后 strip 成空串（既有 N-03） | 不属于目录/标签本轮范围，记录待后续处理 |
| R-04 | P3/设计边界 | 标签名称无数据库唯一约束；同名标签合法 | 保持确定性筛选/关联规则；若新增 DB 唯一约束需先做历史数据审计与迁移 |
| R-05 | P3/设计边界 | 删除标签的数量确认只在 UI；已授权管理员直接调用 DELETE 不受 UI 确认约束 | 属已批准 API 语义；如要求服务端强制确认需单独变更契约 |
| R-06 | 范围外 | `npm ci` 报告既有依赖树 2 个 audit 漏洞（1 moderate / 1 critical） | 非 M04 引入，后续依赖治理处理 |

## 8. 审计结论

- 七个原始问题全部解决；前端标签筛选交叉误命中、N-01 已解决。
- advisory lock 在唯一能改变现有父子边的入口上正确生效，并通过真实 PostgreSQL 双会话阻塞测试。
- 标签歧义处理、导入名称保留、权限和接口/数据库一致性均通过代码与测试核对。
- 原生桌面 D-01 至 D-10 全部通过，桌面验收不再缺失。
- M04 代码与测试改动局限于 M04 五个源码文件和两个新增测试文件；18 个 M02/M03 基线文件哈希未变。
- **M04 范围内没有未处理的 P0/P1。建议进入冻结评审；但当前工作区含并行 M02/M03/M01 改动，不得把整个工作区一并作为 M04 冻结或提交内容。**
