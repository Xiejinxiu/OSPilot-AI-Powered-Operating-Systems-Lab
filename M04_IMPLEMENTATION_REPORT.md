# M04 实施与验收报告

- 报告日期：2026-12-28
- 实施分支：`M2`
- 基线提交：`dbf57d57463304f58811527b3b8591bd4383e00c`
- 基线 Alembic head：`b2c3d4e5f6a7`
- 实施范围：M04 目录树、标签字典、题目多标签关联、题库筛选、题目导入标签处理；按批准计划并入 N-01（父级下拉排除后代）和前端标签筛选交叉误命中修复
- 本轮结论：**P0/P1/P2 和 N-01 均已实施；自动化、真实 PostgreSQL 并发、前端构建和无头浏览器交互通过；CUA 原生桌面人工交互未完成，本轮不宣布冻结。** 未提交、未推送。

## 1. 工作区基线与保护

### 1.1 启动时基线

- HEAD：`dbf57d57463304f58811527b3b8591bd4383e00c`
- 分支：`M2`
- 已存在 M02 修改：
  - `services/api/app/modules/administration/router.py`
  - `services/api/app/modules/administration/service.py`
  - `services/api/app/modules/courses/router.py`
  - `services/api/app/modules/courses/service.py`
- 已存在 M02/M03 报告、计划及并发测试文档均保持不动。
- 启动时记录了工作区文件哈希到系统临时目录；M02/M03 相关基线文件共 18 个。

### 1.2 结束时的保护核对

- 启动时记录的 **18 个 M02/M03 基线文件全部哈希一致，MISSING=0、CHANGED=0**。
- 四份已修改的 M02 业务文件始终未被本轮触碰。
- 会话期间存在其他并行工作，新增了部分 M02/M03 文档和测试文件；这些不是本轮产物，本轮未修改。
- 启动时已存在的一份 M01 设计文档在会话期间被外部更新，非本轮改动；本轮未连接任何开发/生产数据库。
- 本轮早先失败命令误创建的一个空文件已确认属于误产物并删除，最终 `git diff --check` 无输出。

## 2. 独立 PostgreSQL 16 测试环境

本机没有 Docker 或现成 PostgreSQL 服务。为避免连接开发库，在 WSL Ubuntu 24.04 用户目录解包并启动了一个独立 PostgreSQL：

- 服务端版本：PostgreSQL `16.16 (Ubuntu 16.16-0ubuntu0.24.04.1)`
- `server_version_num`：`160016`
- 监听：`127.0.0.1:55432`
- 并发测试库：`ospilot_m04_test`
- UI 手工测试库：`ospilot_m04_ui_test`
- 未使用系统服务、未使用开发数据库、未把测试连接写入仓库。
- 并发测试的每个 HTTP 请求由 `pg_env` 创建独立 SQLAlchemy Session/连接；本轮还在测试中断言了至少两个独立 PostgreSQL 后端事务 PID。
- 临时 API/Vite 与 PostgreSQL 16.16 集群均已在验收后停止；无头浏览器使用独立临时配置，未操作现有用户浏览器窗口。

## 3. 修复内容

### 3.1 M04-01：移除无效的“未分类”选项

- `apps/web/src/TeacherWorkspace.tsx`
  - 删除目录下拉中的“未分类” `<option>`。
  - 保存前检查 `categoryId`，为空时显示“请选择目录”并阻止请求。
  - PATCH 请求不再发送 `categoryId || null`，只发送真实目录 id。
- 列表/编辑页对异常历史空关联的展示兜底文案保留，不属于可选目录项。

### 3.2 M04-02：后端拒绝显式 `categoryId=null`

- `services/api/app/modules/questions/router.py`
  - `update_question_metadata()` 仍用 `model_fields_set` 区分字段省略和显式提供。
  - 显式 `categoryId: null` 返回 HTTP 400 `categoryId cannot be null`。
  - 校验发生在任何标签关联删除前；失败请求数据库目录和标签均不变。
  - 省略 `categoryId` 只更新其他字段；有效 UUID 仍校验目录存在并更新。

### 3.3 M04-03：目录/标签名称统一 strip 后非空

- `services/api/app/modules/questions/schemas.py`
  - 新增共享 `TaxonomyName`：
    `Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]`
  - 覆盖目录新建/修改、标签新建/修改四类请求。
  - 名称先清理首尾空格，再校验非空和最大长度；纯空白输入在校验阶段被拒绝，统一返回 400。
- `apps/web/src/ConsolePages.tsx`
  - 目录/标签内联编辑不再用 `trim() || 旧值` 静默保存旧名称。
  - 空名称在前端直接提示“请输入目录名称”或“请输入标签名称”。

### 3.4 M04-04：删除标签展示题数并明确确认

- `apps/web/src/ConsolePages.tsx`
  - 删除使用中的标签时，确认框展示标签名、关联题数和“删除后将解除这些题目的该标签关联”的后果。
  - 取消确认不发 DELETE；确认后才删除并由现有 `run()` 刷新。
  - 后端 DELETE 语义保持不变，不增加确认令牌/新接口。

### 3.5 M04-05：目录 `questionCount` 改为子树口径

- `services/api/app/modules/questions/router.py`
  - 新增 `_category_subtree_question_counts()`，加载全部目录，基于直接题数按子树求和。
  - 遍历带 visited 集合，历史异常环不会死循环；同一题目只按其唯一 `category_id` 计一次。
  - `question_categories()` 返回父目录的整个子树题数，与前端 `collectDescendants` 筛选一致。
  - 测试同时验证子树计数随父级调整即时变化。

### 3.6 M04-06：同名标签与 code/name 交叉匹配消歧

- `services/api/app/modules/questions/router.py`
  - 新增 `_tag_ids_for_filter()`：先精确匹配 code；无 code 时匹配全部同名标签，按并集处理。
  - 新增 `_tag_for_metadata()`：code 精确匹配优先；仅同名且唯一时按名称解析；同名多标签返回 400 `ambiguous tag name, use code`。
  - 元数据标签解析全部发生在删除旧关联之前，歧义/未知请求不会导致部分更新。
- `apps/web/src/ConsolePages.tsx`
  - 已选标签只比较 `tag.code === selectedTag`，避免标签名称等于其他标签 code 时误命中。
  - 关键词搜索仍按名称/code 检索。
- 未新增标签名称唯一约束，未删除、合并或自动改名任何历史标签数据。

### 3.7 M04-07：导入保留管理员自定义标签名

- `services/api/app/question_import.py`
  - `_set_question_tags()` 对已存在标签只复用 code 对应记录并维护题目关联，不再执行 `tag.name = name`。
  - code 不存在时仍按包内名称创建标签；新建题目和替换草稿两条路径都覆盖。

### 3.8 M04-08 / M04-09：真实 PostgreSQL 并发

- 新增 `tests/postgres/test_m04_taxonomy_concurrency.py`。
- 修复前红测在真实 PostgreSQL 16.16 上复现：
  - 请求 1 `PATCH A {parentId: B}` 在提交前被 CommitGate 挂起；
  - 请求 2 `PATCH B {parentId: A}` 完成；
  - 两次均返回 200，最终数据库 `a.parent_id=b` 且 `b.parent_id=a`，形成 A↔B 环。
  - 因此按计划实施 M04-09。
- 修复方式：`update_question_category()` 入口在任何父子关系读取前调用 `_lock_category_tree()`：
  - 仅 PostgreSQL 执行 `pg_advisory_xact_lock(hashtextextended('question_categories:tree', 0))`；
  - SQLite 等功能测试为 no-op；
  - 锁在 Session 事务 commit/rollback 时自动释放，不新增表、列、配置或显式解锁状态；
  - 仅覆盖目录父级更新入口，不扩大到创建/删除或其他模块。
- 修复后同一真实 PostgreSQL 测试通过：第二个请求阻塞、一个 200、一个 400、数据库无环、至少两个独立后端事务参与。

### 3.9 N-01：前端父级下拉排除当前目录及全部后代

- `apps/web/src/ConsolePages.tsx`
  - 编辑目录时计算 `blockedParentIds`，包含当前目录和全部后代。
  - 父级下拉仅保留 `顶级目录` 和不在集合内的目录。
  - 后端自身/后代/成环校验保持原样。

### 3.10 未修改的相邻事项

- N-02（题目元数据标签审计信息不足）未扩大范围修复。
- N-03（题目标题空白校验、code 空串契约）未扩大范围修复。
- 无新功能、无无关重构、无 M05 改动。

## 4. 数据库迁移与语义兼容性

### 4.1 迁移

- **未新增 Alembic 迁移。**
- `questions.category_id` 保持 `NOT NULL`。
- 未改表结构、列、外键、删数据；未修改历史迁移文件。
- 最终 `alembic heads` 仍为 `b2c3d4e5f6a7 (head)`。
- `git diff --stat -- services/api/alembic` 与 `git status --short -- services/api/alembic` 均为空。

### 4.2 兼容性变化

- 显式 `categoryId: null` 从静默成功改为 400。
- 目录/标签名称首尾空格被清理，纯空白拒绝。
- 父目录 `questionCount` 从直接挂载数改为子树数。
- 同名标签按名称筛选从任取 `.first()` 改为并集；按 code 仍精确且优先。
- 同名多标签按名称关联题目改为 400 要求 code；唯一名称行为不变。
- 导入已有 code 标签不再覆盖管理员名称。

## 5. 红测记录

### 5.1 功能红测

首次修复前运行：

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_m04_question_taxonomy.py
```

结果：`11 failed, 6 passed`。

其中空名称、目录计数、null 目录、同名标签、code 优先级、筛选等产品失败已直接暴露。两个导入用例首轮先因测试自身的 multipart `Content-Type` 配置错误失败；修正测试后单独重跑：

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_m04_question_taxonomy.py -k import
```

结果：`2 failed`，失败点均为导入后已存在标签名称被覆盖为 `sched`，确认是该产品问题。

### 5.2 PostgreSQL 红测

修复前运行真实 PostgreSQL 并发测试：

```powershell
$env:TEST_DATABASE_URL = "postgresql+psycopg2://<test-user>:<test-password>@127.0.0.1:55432/ospilot_m04_test"
$env:REQUIRE_POSTGRES_TESTS = "1"
.\.venv\Scripts\python.exe -m pytest -q tests/postgres/test_m04_taxonomy_concurrency.py
```

结果：`1 failed`。失败消息包含 `outcome=finished`、`first=200`、`second=200`、`a.parent=b`、`b.parent=a`，确认可复现并发成环。

## 6. A–H 验收记录

所有最终结果来自修复后代码；每组均检查 HTTP 结果和数据库最终状态（读取类用例额外核对返回集合与种子数据）。

### A. 目录管理

- 目的与数据：3 级目录 + 独立根目录；题目分布于各层；测试正常名称带空格、纯空白名称、排序、父级移动、删除约束、历史异常环、子树计数。
- 命令：`.\.venv\Scripts\python.exe -m pytest -q tests/test_m04_question_taxonomy.py`（A 组用例在该文件内）
- 实际结果：目录 CRUD/排序/防环/删除约束均通过；`a/b/c/d` 子树计数为 `6/5/3/1`，移动 C 后为 `3/2/3/4`，与 `include_descendants=true` 结果逐项一致；子树计数在人工构造的历史环 fixture 上返回 `2/2` 且未卡死。
- 失败情况：红测失败已在第 5 节记录；修复后无失败。
- 是否通过：**通过**。

### B. 标签管理

- 目的与数据：标签创建/重命名/删除；两题关联后删除；同名标签创建；空白名称创建/重命名。
- 命令：同 A 组功能测试命令。
- 实际结果：名称 trim 正确，纯空白返回 400 且无数据库写入；重命名保留关联；删除标签的数据库行和全部关联消失、其他标签关联保留；同名标签可创建。
- 失败情况：红测空白名称被错误创建；修复后无失败。
- 是否通过：**通过**。

### C. 题目多标签关联

- 目的与数据：一题多标签全量替换、重复输入、清空、未知标签、显式 `categoryId=null` 且同时提交标签、仅省略目录、合法移动目录、同名多标签、唯一名称、code 优先于其他标签名称。
- 命令：同 A 组功能测试命令。
- 实际结果：`question_tag_links` 最终集合与预期完全一致；重复不重复落库；未知/歧义名称、null 目录请求均 400 且旧关联和旧目录未变化；合法变更真实落库；`alpha` 作为 code 时不会误关联名称为 `alpha` 的 `beta` 标签。
- 失败情况：红测 null 目录请求 200、同名名称任取、code 优先级错误；修复后无失败。
- 是否通过：**通过**。

### D. 目录与标签筛选

- 目的与数据：子树分布、同类多标签、同名标签并集、标签名称等于另一标签 code、重复 `tag` 参数的 AND、未知值。
- 命令：同 A 组功能测试命令。
- 实际结果：精确目录筛选只返回直接挂载题目；`include_descendants=true` 返回子树全部题目；同名名称筛选返回全部同名标签并集；多参数筛选保持 AND；code 精确优先；未知值返回空集；返回题目 id 集合与种子关联一致。
- 失败情况：红测同名筛选只返回部分、code 被其他标签名称误导；修复后无失败。
- 是否通过：**通过**。

### E. 题目导入回归

- 目的与数据：构造真实 question.yaml + public/private 题目包，经真实导入路由导入；首次创建标签、管理员改名、再导入新题或替换草稿时携带同 code 标签和不同显示文本；另含新 code 标签。
- 命令：同 A 组功能测试命令（导入用例在该文件内；使用独立临时 `DATA_ROOT`/`LABS_ROOT`）。
- 实际结果：已存在标签名称保留管理员自定义值；新 code 标签按包内名称创建；新题和替换草稿的题目版本、标签关联和状态均正确落库。
- 失败情况：红测两条导入路径均把自定义名覆盖回包内英文名；修复后无失败。
- 是否通过：**通过**。

### F. 权限

- 目的与数据：未登录、学生、教师、管理员访问目录/标签读、管理写、题目元数据写；拒绝后查询数据库。
- 命令：同 A 组功能测试命令。
- 实际结果：未登录 401；学生可读字典但题目列表/元数据写 403；教师可读字典、不能创建/删除字典、可合法更新题目元数据；管理员可管理；所有拒绝请求数据库无变化。前端管理区又按 `isAdmin` 隐藏。
- 失败情况：无失败。
- 是否通过：**通过**。

### G. PostgreSQL 并发

- 目的与数据：真实 PostgreSQL 16.16，两个顶级目录 A/B，两个独立请求分别把 A 挂到 B、把 B 挂到 A；CommitGate 在提交前挂起第一个请求。
- 命令：`$env:TEST_DATABASE_URL=...55432/ospilot_m04_test; $env:REQUIRE_POSTGRES_TESTS=1; .\.venv\Scripts\python.exe -m pytest -q -m postgres`
- 实际结果：
  - M04 并发用例修复后 `1 passed`；
  - 全部 PostgreSQL 测试 `47 passed, 130 deselected`；
  - 第二个请求阻塞、第一个 200、第二个 400、数据库只建立 A.parent=B 一条跨目录边、A/B 父链均无环；
  - 现场观测到至少两个独立事务后端 PID。
- 失败情况：修复前红测明确复现成环（见 5.2）；修复后无失败。
- 是否通过：**通过**。未用 SQLite 代替并发结论，未跳过。

### H. 前端构建与交互

- 前端构建命令：`npm ci`、`npm run build`（`apps/web`）。
- 构建结果：成功；`tsc -b && vite build`，43 modules transformed，产物 `dist/assets/index-XvmYgQSS.js`、`dist/assets/index-DGFqfOGI.css`。
- 无头浏览器交互：使用独立临时 Chrome 配置和临时 `playwright-core`，访问独立 UI 测试库上启动的真实 API + Vite（API `127.0.0.1:8000`，Vite `127.0.0.1:18080`）。
- 命令：临时验收脚本 `m04-ui-acceptance.js`、`m04-ui-teacher.js`（位于系统临时目录，未加入仓库）。
- 实际结果 H-01 至 H-10 全部通过：
  - 父目录计数 4/3/2，点击结果一致；
  - 编辑父目录时父级下拉有 11 个选项，当前目录、子目录、孙目录 3 个均被排除；
  - 目录/标签编辑纯空白在 UI 被拒绝，名称保持不变；
  - 选中 `Alpha 标签` 只显示 `M04 Alpha 题`，选中 `#alpha` 只显示 `M04 Beta 题`，无 name/code 交叉误命中；
  - 删除 `dup-1` 确认框显示“标签「重复标签」当前关联 1 道题。删除后将解除这些题目的该标签关联，确认删除？”；取消后标签仍在，确认后数据库该标签及关联均消失、其他标签不受影响；
  - 题目编辑下拉不含“未分类”，当前选中真实目录；
  - 教师可进入题目编辑并保存分类/标签，管理区隐藏；
  - 无未捕获页面异常，登录后无意外 4xx/5xx。
- **原生 CUA 桌面人工交互未完成**：Chrome 与 Edge 的应用授权请求均超时，未获得桌面浏览器操作授权。无头浏览器交互不能冒充人工桌面操作；如验收硬性要求人工操作，H 组人工部分应列为未完成。
- 构建工具 `npm ci` 另报告既有依赖树 2 个 audit 漏洞（1 moderate / 1 critical），非本轮引入，未扩大范围处理。
- 是否通过：**自动化浏览器交互通过；人工桌面交互未验证，H 组整体标记为部分完成。**

## 7. 全量回归与测试统计

最终执行（含真实 PostgreSQL）：

```powershell
$env:TEST_DATABASE_URL = "postgresql+psycopg2://<test-user>:<test-password>@127.0.0.1:55432/ospilot_m04_test"
$env:REQUIRE_POSTGRES_TESTS = "1"
.\.venv\Scripts\python.exe -m pytest -q -rs
```

结果：

```text
175 passed, 2 skipped, 1 warning in 49.15s
SKIPPED [1] tests\test_bootstrap_credentials.py:37: POSIX file modes are not meaningful on Windows
SKIPPED [1] tests\test_grader_isolation.py:58: symlink creation is not generally permitted on Windows
```

- M04 功能专项：`17 passed`。
- M04 PostgreSQL 并发专项：`1 passed`。
- 全部 PostgreSQL 测试：`47 passed`。
- 2 个跳过项均为 Windows 平台既有跳过，不涉及 M04，未放宽断言。
- 测试文件：`tests/test_m04_question_taxonomy.py`（新增）、`tests/postgres/test_m04_taxonomy_concurrency.py`（新增）。

## 8. Git Diff 与未提交状态

本轮 M04 代码修改的受跟踪文件：

- `apps/web/src/ConsolePages.tsx`
- `apps/web/src/TeacherWorkspace.tsx`
- `services/api/app/modules/questions/router.py`
- `services/api/app/modules/questions/schemas.py`
- `services/api/app/question_import.py`

本轮新增文件：

- `M04_FIX_PLAN.md`（第一阶段已交付）
- `M04_IMPLEMENTATION_REPORT.md`（本报告）
- `tests/test_m04_question_taxonomy.py`
- `tests/postgres/test_m04_taxonomy_concurrency.py`

核对结果：

- `git diff --check` 无输出。
- 无迁移修改。
- 无 M02/M03 基线文件修改。
- 未提交、未推送。
- 工作区仍存在其他并行任务的 M02/M03/M01 文档与测试变更，不是本轮产物。

## 9. 状态分类

### 9.1 已修复并验证

- M04-01 移除“未分类”选项与无目录保存保护。
- M04-02 显式 `categoryId=null` 返回 400 且无部分写入。
- M04-03 目录/标签名称 strip 后非空校验。
- M04-04 删除标签展示关联题数、解绑后果并确认。
- M04-05 父目录子树计数与前端筛选一致。
- M04-06 同名标签/code 与 name 交叉匹配消歧（含前端筛选）。
- M04-07 导入保留管理员自定义标签名称。
- N-01 父级下拉排除当前目录及后代。
- M04-08 真实 PostgreSQL 成环复现。
- M04-09 条件性 advisory lock 实施并通过真实 PostgreSQL 验证。

### 9.2 已修复但未充分验证

- 前端交互功能已通过无头浏览器 H-01 至 H-10 检查，但**未完成 CUA 原生桌面人工交互**。如验收流程明确要求人工桌面操作，这一项应保留为待补，不应以无头结果代替。

### 9.3 尚未修复

- 批准范围内无未修复项。
- N-02、N-03 为明确未纳入本轮的相邻事项，不是本轮遗漏的已批准问题。

### 9.4 已知遗留风险

- **标签名称唯一性**：未增加唯一约束，也未检查或合并生产历史同名标签。本轮依据“不擅自清理历史数据”处理为确定性筛选/关联规则，并在测试夹具中验证已有同名标签；由于禁止连接开发/生产库，生产历史分布未验证。若后续要加唯一约束，需另行检查历史数据并制定不丢数据的迁移方案。
- **删除标签确认只在 UI**：管理接口按原业务语义仍可由已授权管理员直接调用删除；没有新增服务端确认令牌。
- **并发锁范围**：仅覆盖批准计划中的目录父级更新入口；目录创建、删除与其他模块写入不在此锁范围。
- **无头验证不能替代人工**：CUA 授权超时导致原生桌面人工验收未完成。
- **非 M04 依赖告警**：`npm ci` 报告既有依赖树 2 个 audit 漏洞，未在本模块处理。

## 10. 冻结建议

- 代码修复、功能回归、真实 PostgreSQL 并发测试、前端构建和无头浏览器交互均已取得结果。
- **本轮不宣布 M04 冻结**，也不提交或推送。
- 剩余门禁：完成 CUA/人工桌面交互验收，或由验收方明确接受无头浏览器自动化作为 H 组人工交互的替代证据。补齐后再进行冻结评审。
