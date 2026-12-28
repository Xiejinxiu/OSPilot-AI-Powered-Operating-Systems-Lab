# M04 问题收敛与修复实施计划

- 计划日期：2026-12-28
- 复核阶段：第一阶段，只读复核
- 复核基线：分支 `M2`，提交 `dbf57d57463304f58811527b3b8591bd4383e00c`
- 迁移基线：Alembic 当前唯一 head 为 `b2c3d4e5f6a7`（`refresh_rotation_grace`）
- 复核范围：题目目录、标签字典、题目多标签关联、题目列表目录/标签筛选、题目导入中的标签处理，以及这些能力的权限和并发边界
- 本轮状态：**仅完成复核与计划；未修改业务代码、数据库模型、迁移或测试，未提交代码**

## 1. 复核结论摘要

1. 上一轮 M04 审计列出的七项问题，在当前代码中**全部仍然存在**，根因均未变化。
2. 七个问题的修复都**不需要数据库迁移**，也不需要把 `questions.category_id` 改为 nullable。
3. 目录问题数可以改为查询时按子树计算，无需冗余存储；标签歧义可以通过“code 优先、同名并集、关联必须无歧义”的确定性规则消除，无需给名称增加唯一约束。
4. 并发成环目前仍是源码级风险，尚未在本阶段用真实 PostgreSQL 复现。本地 `TEST_DATABASE_URL` 未设置，第三阶段 G 组必须接入真实 PostgreSQL 16；未取得真实结果前不得认定已修复或已关闭。
5. 除七项外，确认两处直接相关问题：
   - 前端选中标签后按 `code OR name` 匹配题目，标签名称与其他标签 `code` 相同会误命中；并入 M04-06 修复。
   - 前端目录编辑的父级下拉未排除后代目录，用户可以选择必然被后端拒绝的值；列为待确认的低风险体验修复项 N-01。
6. 当前没有 M04 专用 pytest 文件。第三阶段需新增功能回归测试和真实 PostgreSQL 并发测试，并补充前端构建与人工交互验收。

## 2. 问题总表

| 编号 | 任务优先级 | 严重程度 | 当前结论 | 根因/代码证据 | 修复方案 | 涉及文件 | 迁移 |
|---|---|---|---|---|---|---|---|
| M04-01 | P0 | 中 | 仍存在 | `apps/web/src/TeacherWorkspace.tsx:720-727` 提供“未分类”选项；`:677-697` 空目录会提交 `categoryId: null` | 删除目录下拉的“未分类”选项；空目录值在保存前报错并阻止请求；保留列表展示层的“未分类”兜底文案 | `apps/web/src/TeacherWorkspace.tsx` | 无 |
| M04-02 | P0 | 中 | 仍存在 | `services/api/app/modules/questions/router.py:353` 只在 `category_id is not None` 时更新；`schemas.py:68-72` 允许显式 null | 显式区分“字段未提供”和“显式 null”；后者返回 400，数据库保持不变；字段省略时继续不修改目录 | `services/api/app/modules/questions/router.py` | 无 |
| M04-03 | P0 | 低—中 | 仍存在 | `services/api/app/modules/questions/schemas.py:75-97` 只校验 `min_length`；`router.py:135,167,222,241` 在校验后 `.strip()`，空白名称可落成空串；`ConsolePages.tsx:2705-2708,2737-2740` 用 `trim() || 旧值` 静默提交旧名称 | 四类名称请求统一先 strip 再校验非空和最大长度；路由不再产生空白名称；前端编辑空名称时明确报错 | `services/api/app/modules/questions/schemas.py`、`router.py`、`apps/web/src/ConsolePages.tsx` | 无 |
| M04-04 | P0 | 中 | 仍存在 | `apps/web/src/ConsolePages.tsx:2746-2750` 的删除确认只包含标签名，不含关联题数或解绑后果；`router.py:247-260` 删除标签会清空全部关联 | 确认框展示 `questionCount`、说明将解除全部题目关联；沿用管理接口语义，不在后端新增二次确认令牌 | `apps/web/src/ConsolePages.tsx` | 无 |
| M04-05 | P1 | 中 | 仍存在 | `router.py:109-119` 的 `questionCount` 只按直接 `category_id` 聚合；前端 `ConsolePages.tsx:2311-2315` 按整个后代集合筛选 | 目录接口改为返回该目录整个子树的题目总数，与前端点击父目录的结果一致；算法需容忍已有异常环 | `services/api/app/modules/questions/router.py` | 无 |
| M04-06 | P1 | 中 | 仍存在，且前端有同类问题 | `router.py:287` 和 `:364` 用 `code OR name` 后 `.first()`，同名标签命中不确定；`models.py:135-140` 未约束名称唯一；`ConsolePages.tsx:2316` 对已选 code 同时比较名称 | `code` 精确匹配优先；筛选按名称时对全部同名标签取并集；元数据关联按名称命中多个标签时返回 400 要求使用 code；前端选中标签只按 code 匹配 | `services/api/app/modules/questions/router.py`、`apps/web/src/ConsolePages.tsx` | 无 |
| M04-07 | P1 | 中 | 仍存在 | `services/api/app/question_import.py:525-534` 对已存在标签执行 `tag.name = name`，覆盖管理员自定义名称 | 导入只在 code 不存在时创建标签；已存在标签只复用和建立关联，不改名称 | `services/api/app/question_import.py` | 无 |
| M04-08 | P2 | 待证实；若成环则为高 | 未实机复现 | `router.py:156-169` 的存在性/防环检查与提交之间没有共同锁，两个事务可以读到旧父子关系后分别提交 | 先用真实 PostgreSQL + CommitGate 写红测复现；记录结果，不以 SQLite 代替 | `tests/postgres/test_m04_taxonomy_concurrency.py`（新增） | 无 |
| M04-09 | P2 | 条件性高 | 待 M04-08 结论决定 | 若 M04-08 证实可成环，则当前检查不具备事务级互斥 | 仅在复现后，在目录父级更新入口增加事务级 PostgreSQL advisory lock，锁内重新读取并判断；未复现则不加机制 | `services/api/app/modules/questions/router.py` | 无 |

## 3. 分层复核证据

### 3.1 Router / Service

- `question_categories()`（`router.py:109-119`）从 `Question.category_id` 直接分组计数。
- `update_question_category()`（`router.py:146-174`）检查父目录存在、自身父级和后代成环，然后修改并 commit，全程没有 `FOR UPDATE`、advisory lock 或其他共同互斥。
- `create_question_tag()`（`router.py:210-227`）通过 `normalize_tag` 生成默认 code，随后按 code 判重；名称允许和其他标签相同。
- `update_question_tag()`（`router.py:230-244`）只允许改名称；Pydantic 校验后直接 `.strip()`，空白可变为空串。
- `delete_question_tag()`（`router.py:247-260`）显式删除 `QuestionTagLink` 后删除标签，接口不要求确认参数。
- `list_questions()`（`router.py:263-336`）中 `category` 默认精确匹配，`include_descendants=true` 才包含子树；重复 `tag` 参数之间是 AND；单个标签键当前按 `code OR name` 后 `.first()` 解析。
- `update_question_metadata()`（`router.py:339-383`）中显式 `categoryId: null` 被忽略；标签数组为全量替换，标签名称解析同样使用 `.first()`。

### 3.2 Schema / Model / Migration

- `QuestionCategoryCreateRequest`、`QuestionCategoryUpdateRequest`、`QuestionTagCreateRequest`、`QuestionTagUpdateRequest` 的名称字段都是普通字符串加长度限制，没有 strip 后非空约束（`schemas.py:75-97`）。
- `Question.category_id` 在模型中是 `nullable=False`（`models.py:150-157`）；`QuestionTag.name` 非空但不唯一（`models.py:135-140`）；`QuestionTagLink` 为 `(question_id, tag_id)` 联合主键并级联删除（`models.py:143-147`）。
- 初始迁移创建目录表和题目非空外键；分类扩展迁移 `a7b8c9d0e1f2_question_taxonomy_and_regrade.py:31-64` 增加树字段/排序，创建标签表、标签关联表，并预置 10 个目录。未发现后续迁移修改这些约束。
- 当前迁移图只有一个 head：`b2c3d4e5f6a7`。本计划不新增迁移。

### 3.3 Frontend

- `QuestionListPage`（`ConsolePages.tsx:2256-2632`）一次加载全部题目/目录/标签；目录筛选按后代集合，标签筛选当前为 `tag.code === selectedTag || tag.name === selectedTag`（`:2316`），`selectedTag` 实际存的是 `tag.code`。
- `TaxonomyManager`（`:2634-2930`）仅管理员显示；目录改父级下拉仅排除自身（`:2774-2777`），未排除后代；删除标签确认不含题数（`:2746-2750`）。
- `QuestionMetaEditor`（`TeacherWorkspace.tsx:666-764`）目录下拉含“未分类”，保存时 `categoryId || null`（`:697`），这是 M04-01/M04-02 的前端入口。

### 3.4 Question Import

- `normalize_tag()`（`question_import.py:254-260`）把名称规范化成 code，并保留清理后的显示名称。
- `_set_question_tags()`（`:525-541`）先删除题目现有标签关联，再按 code 查询或创建标签；已存在但名称不同时会覆盖名称（`:533-534`）。
- 新建和替换草稿两条导入路径都会调用 `_set_question_tags()`（`:613-614`、`:757-758`），因此问题同时影响两类导入。

### 3.5 Tests / Environment

- `tests/` 下没有 M04 专用测试；现有测试没有覆盖目录树、标签字典、多标签关联或题库筛选。
- 已有 SQLite 功能测试模式见 `tests/test_m02_users_courses.py`，真实路由 + 真实 SQLAlchemy 会话。
- 已有真实 PostgreSQL 并发设施见 `tests/postgres/conftest.py` 和 `tests/postgres/pg_support.py`：`pg_env`、`CommitGate`、`wait_for_blocked_or_finished` 风格辅助可在新增 M04 并发测试中复用。
- 当前环境 `TEST_DATABASE_URL` 未设置，`REQUIRE_POSTGRES_TESTS` 未设置。G 组验收必须另行提供真实 PostgreSQL 16 测试库；不能用 SQLite 或跳过测试替代。

## 4. 定向修复设计

### 4.1 M04-01：删除无效的“未分类”选项

修改 `QuestionMetaEditor`：

- 删除 `<option value="">未分类</option>`。
- 保存时如果 `categoryId` 为空，在前端显示“请选择目录”并直接返回，不发送 `categoryId: null`。
- 题目列表、编辑页标题区对异常/历史空关联的展示兜底文案可以保留，它不属于可选目录项，不会改变 API 语义。

验收：题目编辑界面只能选择真实目录；无目录时不产生 PATCH 请求；正常选择/保存后数据库题目目录改变。

### 4.2 M04-02：后端明确拒绝 `categoryId=null`

修改 `update_question_metadata()`：

- 保留 `provided = payload.model_fields_set`。
- 若 `"category_id" in provided and payload.category_id is None`，返回 HTTP 400，detail 使用明确英文短句，例如 `categoryId cannot be null`。
- 若字段未提供，继续不修改目录；若提供有效 UUID，仍按现有逻辑校验目录存在并更新。
- 拒绝发生在删除/重建标签关联之前，确保整个请求不产生部分修改。

兼容性：这是对原本“静默成功但无效”的非法输入改为显式拒绝，属于缺陷修复；读取和有效写入不变。

### 4.3 M04-03：目录和标签名称统一 strip 后非空

在 `schemas.py` 引入共用的非空名称校验（例如 `Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]`，实施时先验证校验顺序）：

- 覆盖 `QuestionCategoryCreateRequest.name`、`QuestionCategoryUpdateRequest.name`、`QuestionTagCreateRequest.name`、`QuestionTagUpdateRequest.name`。
- 名称前后空格在落库前清理；仅空白、清理后为空、清理后超长均拒绝。
- 由于全局请求校验异常处理器会将校验失败转换为 HTTP 400（`app/main.py:64-68`），测试断言 400 和数据库未变化，不断言唯一错误文案。
- 路由中现有 `.strip()` 可保留作防御，但不能再是唯一的非空防线。
- 前端 `saveCategory` 和 `saveTag` 不再用 `trim() || 旧值` 静默保存旧值，改为对空编辑内容报错；创建目录/标签已有前端非空检查，保持一致。

兼容性：带首尾空格的合法名称仍可创建/更新，只是保存清理后的值；空白名称从“成功落库为空串”变为 400。`normalize_tag()` 的默认 code 生成行为对合法名称保持不变。

### 4.4 M04-04：删除标签展示关联题数并要求确认

修改 `TaxonomyManager.deleteTag`：

- 使用当前 `tag.questionCount ?? 0`。
- 关联数大于 0 时确认文案必须包含标签名、关联题数和“删除后将解除这些题目的该标签关联”的明确后果；关联数为 0 时也保留普通确认。
- 只有用户确认才发送 DELETE；取消不发生数据库变化。
- 删除成功后由现有 `run()` 刷新列表，关联题数和题目标签展示同步更新。
- 不增加后端确认令牌或新确认接口，避免改变 API 业务语义；真正的写权限仍由后端 admin 门禁控制。

前端没有独立单测运行器，因此该项通过构建 + H 组人工交互验证确认文案和取消/确认两条路径；后端删除后的数据库状态由 B 组自动化验证。

### 4.5 M04-05：目录 `questionCount` 改为子树口径

修改 `question_categories()`：

- 仍使用 `COUNT(Question.id) GROUP BY Question.category_id` 取得各目录**直接**题数。
- 读取全部目录的 `id/parent_id`，对每个目录求其可达后代集合，并对集合内直接题数求和。
- 遍历必须带 visited/已访问集合，避免历史异常环导致死循环；同一题目只计一次，因为一道题只有一个 `category_id`。
- 返回字段名、排序、响应结构保持不变，只改变父目录的计数含义为“本目录及全部后代”。
- 前端现有 `collectDescendants` 已经按子树筛选，不需要改代码。

验收等价关系：对每个目录 C，`question_categories` 返回的 `questionCount` 必须等于 `GET /api/v1/questions?category=<C.code>&include_descendants=true` 返回的题目数；调整子目录父级后计数随查询即时变化，数据库中不新增计数冗余。

兼容性：外部消费者若把旧值理解为“直接挂载题数”会看到变化；这是为了与页面交互和 `include_descendants` 语义一致而做的口径修正，接口结构不变。

### 4.6 M04-06：消除同名标签和 code/name 交叉匹配歧义

不新增名称唯一约束，不清理现有标签数据。采用以下确定性规则：

1. **目录/题库筛选的标签键解析**
   - 若存在 `QuestionTag.code == key`，只使用这个 code 对应的标签。
   - 否则查询全部 `QuestionTag.name == key` 的标签；若没有则结果为空；若有多个，将同一键展开为标签集合内的 OR，即命中任意一个同名标签的题目。
   - 多个 `tag` 查询参数之间保持 AND。
2. **题目元数据标签关联**
   - 对每个提交的标签键，先按 code 精确解析。
   - 无 code 命中时按名称解析；恰好一个则使用；多个同名则返回 HTTP 400，要求调用方改用 code，不再任取 `.first()`。
   - 任何解析失败都必须发生在删除旧关联之前，保证失败请求不改变题目标签。
3. **前端题目列表筛选**
   - `selectedTag` 来自 `tag.code`，因此只比较 `tag.code === selectedTag`，不再比较 `tag.name`。
   - 关键词搜索仍可按 name/code 搜索，不影响筛选选中语义。

标签字典仍允许同名标签，管理员界面继续展示名称和 code。导入遇到已存在 code 时按 code 关联，不按名称猜测。计划不增加名称唯一约束，因为生产历史数据是否已有同名标签无法在本地确认，贸然加约束需要清理或改名数据，超出本轮最小修复范围。

兼容性：按 code 查询/关联的行为不变；按唯一名称的行为不变；按重复名称的筛选从“任意命中一个标签”改为“确定性地命中全部同名标签”，关联从“任意挂一个”改为 400 要求消歧。需要同步更新 M04 文档说明这一规则。

### 4.7 M04-07：导入不得覆盖已存在标签的自定义名称

修改 `_set_question_tags()`：

- 按 code 查询标签。
- 不存在时创建 `QuestionTag(code=code, name=name)`。
- 已存在时只复用其 id；**删除** `elif tag.name != name: tag.name = name`。
- 去重关联逻辑保留，继续先清空该题旧关联再建立本次标签集合。

兼容性：首次导入仍按题目包名称创建标签；管理员重命名后，再次导入同 code 标签只影响题目标签集合，不再回写字典名称。新 code 标签仍会按包内名称创建。

### 4.8 M04-08 / M04-09：真实 PostgreSQL 并发验证与条件性串行化

先写 `tests/postgres/test_m04_taxonomy_concurrency.py`，用真实 PostgreSQL 16 和现有 `pg_env` 设施：

- 创建管理员、登录取得 token，创建两个顶级目录 A、B。
- 请求 1：`PATCH A {parentId: B.id}`，带测试 CommitGate，在提交前挂起。
- 请求 1 到达 gate 后启动请求 2：`PATCH B {parentId: A.id}`，不带 gate。
- 观察请求 2 是阻塞在 PostgreSQL 锁上还是已完成；释放 gate 后收集两边响应。
- 从数据库重新读取 A、B 的 `parent_id` 并走父链检测有向环，不依赖 HTTP 响应推断数据库状态。

在**未修复代码**上先运行该用例，预期得到“两次 PATCH 均成功、数据库中 A→B 且 B→A”的失败结果，并保存原始输出。若真实结果不是这样，则不为理论风险增加串行化机制，保留测试与风险分析。

若复现成环：在 `update_question_category()` 入口、任何父子关系读取之前增加事务级 PostgreSQL advisory lock，例如 `pg_advisory_xact_lock(hashtextextended('question_categories:tree', 0))`：

- 仅 PostgreSQL 执行，SQLite 功能测试保持兼容。
- 锁在请求 Session 的事务内持有到 commit/rollback，不新增数据库表、列或显式解锁状态。
- 锁内读取最新已提交的目录关系并执行原有自身/后代/父目录校验。
- 只覆盖目录父级更新入口；创建新叶子不会自行制造环，删除不会自行制造环，本轮不扩大锁范围。
- 修复后的测试应验证：一个请求 200、另一个 400/409；第二个请求在 gate 释放前阻塞；数据库中恰好一个父子边被建立，父链无环。

## 5. 其他直接相关问题与处理决定

### N-01 前端父目录下拉包含后代目录

- 证据：`ConsolePages.tsx:2769-2777` 只过滤了 `item.id !== category.id`。
- 影响：用户能选到后代，提交后由后端返回 400，体验割裂；数据不会被破坏。
- 建议：用现有后代集合过滤父级选项；若需最小变更可只过滤后端会拒绝的后代。该项是低风险体验修复，**未列入用户指定的七项必改范围**，等待确认是否并入本轮。
- 本轮计划默认：建议并入，作为 M04-05 同组 UI 修复；若不批准，则在验收报告列为已知体验遗留，不影响数据一致性结论。

### N-02 题目元数据更新的标签审计信息不足

- 证据：`router.py:373-380` 的 `after.tags` 是请求原始数组，`before` 不含标签。
- 影响：审计不能还原标签名称歧义解析结果或修改前关联。不属于功能验收阻塞项。
- 本轮决定：不扩大修复范围；记录为后续可改进审计可追溯性的事项。

### N-03 其他名称/编码输入边界

- 题目 `title` 仍可能存在“纯空格在校验后 strip 为空”的同类问题；标签/目录 `code` 的直接 API 空字符串与省略行为也未统一。
- 本轮严格按用户指定范围只处理目录和标签名称；不修改题目标题校验和 code 契约，避免扩大变更面。

## 6. 数据库迁移与兼容性汇总

### 6.1 迁移需求

- 本计划全部修复**不需要新增 Alembic 迁移**。
- 不修改 `questions.category_id nullable`，不新增/删除列，不改变外键，不新增标签名称唯一约束。
- 不修改已发布的历史迁移文件。
- 不删除任何现有目录、标签、题目或关联数据。
- 目录计数在查询时计算；同名标签通过解析规则处理；并发保护使用事务级 advisory lock，不需要 schema 变更。

### 6.2 API / UI 语义兼容性

| 行为 | 变化 | 影响 |
|---|---|---|
| `categoryId: null` | 从静默忽略改为 400 | 破坏非法调用方的“假成功”，合法写入不受影响 |
| 目录/标签名称 | 清理首尾空格；纯空白拒绝 | 合法 padded 值仍接受并规范化 |
| 父目录 `questionCount` | 从直接题数改为子树题数 | 与页面和 `include_descendants=true` 一致；外部消费者语义需知会 |
| 标签按名称筛选 | 同名标签取并集；code 优先 | 结果确定性提升；原任意命中行为改变 |
| 题目按名称关联标签 | 同名多标签返回 400 | 要求使用 code 消歧；唯一名称行为不变 |
| 导入已有标签 | 保留管理员名称 | 不再覆盖自定义显示名 |
| 标签删除 UI | 文案展示题数和解绑后果 | 后端 DELETE 语义不变 |
| 目录父级更新 | 仅复现成环时新增 PostgreSQL 事务锁 | 并发时第二个请求等待后校验；正常顺序行为不变 |

## 7. 自动化与人工测试方案

### 7.1 测试文件与通用要求

- 新增 `tests/test_m04_question_taxonomy.py`：真实 FastAPI 路由 + 真实 SQLAlchemy SQLite 会话，用于 A–F 的确定性功能/权限/导入回归。SQLite 仅用于顺序功能验证，绝不用于 G 组并发结论。
- 新增 `tests/postgres/test_m04_taxonomy_concurrency.py`：真实 PostgreSQL 16，使用 `pytest.mark.postgres` 和现有 `pg_env`、CommitGate 机制。
- 所有测试在 HTTP 请求后重新打开会话或查询独立事务，断言数据库最终状态；失败请求额外断言数据未改变。
- 测试数据均带唯一前缀或使用各自 fixture 隔离，不依赖并污染已有数据。
- 断言错误码时遵循项目约定：显式 `HTTPException(400)` 和 schema 校验失败均为 400；并发冲突可接受 400/409，但必须同时断言数据库无环。

### 7.2 分组矩阵

| 组 | 测试目的与数据 | 预期结果（HTTP + DB） | 建议测试用例 |
|---|---|---|---|
| A 目录管理 | 3 级目录 A/B/C 和另一个根 D；题目按 A/B/C/D 分布；带空格名称、纯空白名称、改父级、删除 | 创建/修改/排序/移动后数据库 parent_id 和名称正确；树顺序正确；顺序防环拒绝且无变更；空白名称 400 且无新行；删除约束保持；A/B/C 子树计数分别正确，移动 C 后即时更新 | `test_category_crud_trim_and_tree_invariants`、`test_category_subtree_counts_match_filters_after_reparent`、`test_category_delete_guards_keep_db` |
| B 标签管理 | 标签创建/重命名/删除；关联 2 道题后删除；重名标签 | 名称 trim，空白 400；重命名后数据库名称改变且关联保留；删除后 DB 中标签行及全部关联行消失，其他标签关联不受影响；同名标签可存在 | `test_tag_crud_trim_and_blank_rejected`、`test_tag_delete_removes_links_and_preserves_other_tags` |
| C 多标签关联 | 一道题同时关联两个标签；重复提交同一标签；空数组清空；未知标签；显式 categoryId null；合法改目录；按重复名称关联 | 最终 `question_tag_links` 集合精确等于预期；重复不入重；未知/歧义标签或 null category 的请求 400 且旧关联/目录不变；省略 categoryId 时目录不变；合法变更真实落库 | `test_question_tags_are_replaced_not_appended`、`test_null_category_rejected_without_partial_tag_changes`、`test_duplicate_tag_name_association_requires_code` |
| D 目录/标签筛选 | 子树题目分布；同类多标签；同名标签组的并集；标签 name 等于另一标签 code；重复 tag 的 AND；未知值 | 返回题目 id 集合精确匹配；DB 关联与 setup 一致；`include_descendants` 开关行为不变；并集/AND 规则符合 4.6；结果无重复 | `test_category_filter_exact_and_descendants`、`test_tag_filter_deterministic_with_duplicate_names`、`test_tag_code_wins_over_other_tag_name`、`test_multiple_tag_filters_are_and` |
| E 导入回归 | 题目包含 `tags: ["sched"]`；首次导入创建标签；管理员改名；再导入另一题或替换草稿携带同 code 和不同显示文本 | 已存在标签 DB 名称保持管理员值；新题/替换草稿的 `question_tag_links` 正确；仅新 code 才创建并采用包内名称；导入结果统计和版本行正确 | `test_import_preserves_existing_tag_name_and_links_new_question`、`test_import_new_tag_uses_package_name` |
| F 权限 | 未登录、student、teacher、admin 调用目录/标签读、管理写、题目元数据写；失败后查 DB | 未登录 401；student 可读字典但题目列表/元数据写 403；teacher 不能管理字典但可合法改题目元数据；admin 可管理；所有拒绝请求数据库无变化 | `test_taxonomy_permissions_and_db_unchanged_on_denial` |
| G PostgreSQL 并发 | 真实 PG 16，A、B 两个目录，管理员 token，两个交错 PATCH（见 4.8） | 当前代码先跑出成环复现；若实施锁后必须一成功一拒绝、第二请求阻塞至事务结束、DB 父链无环且恰有一个跨目录父子边 | `test_concurrent_reciprocal_reparent_cannot_form_cycle` |
| H 前端与人工 | `npm ci && npm run build`；管理员打开题目列表/编辑、教师打开题目编辑；执行目录树编辑、删除标签确认、未分类选项检查、重复名称标签筛选、父目录计数 | 构建零错误；界面无“未分类”选项；空目录被阻止；删除提示含正确题数和后果；取消不改数据、确认后刷新；父目录计数与点击结果一致；标签 chip 只命中对应 code 题目 | 人工清单 H-01 至 H-08，记录浏览器/构建输出与截图或文字结果 |

### 7.3 测试命令与阶段门槛

在仓库根目录：

```powershell
# A–F + 既有功能回归
.\.venv\Scripts\python.exe -m pytest -q tests/test_m04_question_taxonomy.py

# 全量非并发回归（现有 CI test job 同口径）
.\.venv\Scripts\python.exe -m pytest -q

# G：必须先提供真实 PostgreSQL 16 测试库
$env:TEST_DATABASE_URL = "postgresql+psycopg2://<user>:<password>@<host>:5432/ospilot_test"
$env:REQUIRE_POSTGRES_TESTS = "1"
.\.venv\Scripts\python.exe -m pytest -q -m postgres tests/postgres/test_m04_taxonomy_concurrency.py

# H：前端构建
Set-Location apps\web
npm ci
npm run build
```

额外门禁：

- G 组没有真实 `TEST_DATABASE_URL` 时，只能记录为“未验证”，不能将该组记作通过，也不能用 SQLite 结果代替。
- 每次修复完成后先跑该组测试，再跑全量。失败先定位根因，不能删除/跳过用例或放宽断言。
- E 组必须验证数据库标签行、关联行和版本行；D 组必须验证返回 id 集合和数据库种子；F 组必须验证拒绝后数据不变。
- H 组需要运行时环境可登录；如果本地无法启动完整应用，只能标记“未完成人工验证”，不能以构建成功代替人工交互。

## 8. 实施顺序与门禁

1. 先批准本计划并确认 N-01 是否纳入；确认可用的 PostgreSQL 16 测试库。
2. 增加测试骨架与 M04-08 的真实 PostgreSQL 红测；在未修复代码上运行并记录是否成环。
3. 按 P0（01–04）修复并跑对应测试；随后 P1（05–07）；每次分别复跑相关组和全量。
4. 根据 M04-08 真实结果决定是否实施 M04-09；如成环，配置 advisory lock 并跑红测转绿。
5. 完成 A–H 全组验收，检查 Git diff、迁移 head、意外修改和文档一致性。
6. 最后生成 `M04_ACCEPTANCE.md`，严格区分“已修复并验证 / 已修复未充分验证 / 尚未修复 / 已知遗留风险”。

## 9. 潜在回归风险与缓解

| 风险 | 触发点 | 缓解 |
|---|---|---|
| 子树计数在历史环上死循环或重复计数 | 旧数据已有异常父子环 | 遍历携带 visited；同一题目只按其唯一 `category_id` 计一次；A 组增加异常图容错测试/现有数据只读检查 |
| `categoryId: null` 修复误伤“未提供字段” | PATCH 只改标题或标签 | 用 `model_fields_set` 区分省略和显式 null；C 组覆盖省略路径 |
| 名称校验改变正常 padded 输入或长度边界 | 统一 StringConstraints/validator | A/B 组覆盖前后空格、空串、纯空白和 strip 后超长；断言落库为清理后值 |
| 同名标签并集导致筛选结果变大 | 历史存在同名标签 | 只对名称键展开，code 键仍精确；D 组覆盖并集、code 优先和 AND 组合；文档同步 |
| 导入不再更新名称影响依赖包名自动改名的既有流程 | 同 code 包名变化 | 管理员字典名称应保留；新 code 仍采用包名；E 组覆盖新建和再次导入 |
| advisory lock 仅在 PostgreSQL 生效，SQLite 测试不检测 | 测试用 SQLite | G 组必须真实 PG；锁入口在 dialect 判断内；锁内重读/校验，不能依赖锁前读到的关系 |
| 锁阻塞或死锁 | 并发目录更新 | 使用单一固定键，事务结束自动释放；测试断言阻塞后成功一例、失败一例；不跨表加锁 |
| 前端删除标签确认遗漏或题数过期 | 列表并发变化、刷新时序 | 确认文本使用当前 `tag.questionCount`；删除后刷新；必要时在确认前重新加载字典；后端删除语义不变 |
| 检查发现 N-01 未修导致验收体验争议 | 父级下拉可选后代 | 若批准，按 N-01 建议过滤；若不批准，验收报告显式列为已知遗留，不标为“无问题” |
| 真实 PG 环境不可用 | 本地 `TEST_DATABASE_URL` 未设置 | 在验收前准备 PG 16；没有结果就保持“未验证”，不允许冻结结论 |

## 10. 冻结判定标准

只有同时满足以下条件，才建议在本轮结束时考虑 M04 冻结：

- M04-01 至 M04-07 全部修复，且 A–F 自动化测试通过，测试包含数据库最终状态断言。
- M04-08 已在真实 PostgreSQL 16 上运行并有原始结果；若复现成环，M04-09 已实施且 G 组通过；若未复现，有完整结果和风险分析，不为理论风险增加机制。
- A–H 每组均有目的、数据、命令、实际结果、失败情况、是否通过的记录；无跳过或放宽断言。
- 前端构建通过，H 组人工交互实际完成并记录。
- Git diff 仅包含本轮批准范围内的修改；无迁移变更，或若确有迁移则经过历史数据检查且有升级/降级验证；无 M05 或其他无关模块改动。
- `M04_ACCEPTANCE.md` 对已修复并验证、已修复未充分验证、尚未修复、已知遗留风险四类内容作出真实区分。
- 用户确认后再进入第二阶段代码修改；在此之前不提交、不推送、不修改业务代码。
