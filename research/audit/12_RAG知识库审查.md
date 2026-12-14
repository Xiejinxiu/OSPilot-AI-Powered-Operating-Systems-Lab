# 12 RAG 知识库审查

> 审查对象：`schema.sql` 的 `kb_documents/kb_chunks/error_cases`、`tools.json` 的 `kb_search`、`prompts/system.md` 的引用规则、`docs/archive/18`、`docs/project-plan/04/06` 的 RAG 规划
> 验证边界：无文档导入代码、无 embedding 服务、无 Qdrant、无模型 API；**无法执行检索/评测**
> 结论先行：**RAG 实现度为 0。** 仓库只有 3 张知识库表 + 1 个 `kb_search` 工具 Schema + Prompt 里的引用格式；没有解析、切分、embedding、向量库、混合检索、rerank、实验范围过滤、引用校验、知识库更新或质量评估。项目文档也明确把 RAG 放在 MVP 之后（`18:125`、`04:32,147`），因此它不是当前 MVP 的阻断项，但用户要求的"教材/PPT/指导书导入与检索"目前完全不存在

---

## 1. 需求矩阵

| 能力 | 目标 | 实际 | 状态 |
|---|---|---|---|
| PDF 导入 | 解析教材/论文 | 无 | ❌ |
| DOCX/PPT 导入 | 解析讲义/PPT | 无 | ❌ |
| Markdown 导入 | 指导书 | 无 | ❌ |
| 文档解析可靠性 | 版式/表格/公式/代码块 | 无 | ❌ |
| Chunk 切分 | 按标题/语义/代码块，带 anchor | 无 | ❌ |
| Embedding 模型 | bge-m3/OpenAI 等 | 无配置/无调用 | ❌ |
| 向量数据库 | Qdrant（二期） | 无；schema 只有 `qdrant_point_id` 列 | ❌ |
| 混合检索 | 向量 + BM25/关键词 | 无；`tsv` 用 `simple` 配置 | ❌ |
| Reranker | 交叉编码/LLM rerank | 无 | ❌ |
| 元数据过滤 | collection/lab_scope/版本 | 有列，无检索代码 | ❌ |
| 知识来源引用 | doc_id#anchor | Prompt 要求；无校验 | ❌ |
| 知识库更新 | 增量/重建/失效 | 无 | ❌ |
| 检索质量评估 | 召回/准确/引用命中 | 无 | ❌ |
| 按当前实验过滤 | 不跨实验泄题 | `lab_scope` 列；`kb_search` 描述声称已过滤 | ❌ 未实现 |
| 版权/许可 | license_note | 有列；无数据/无流程 | ❌ |

**完成度：0 个能力实现；只有 3 张表和 1 个工具描述。**

---

## 2. 仓库里实际有什么

### 2.1 数据库表

| 表 | 字段 | 评价 |
|---|---|---|
| `kb_documents` | `collection`（lab_guide/textbook/kernel_code/error_cases/rubric/faq）、`lab_scope text[]`、`title/source_uri/license_note/s3_key/checksum/chunk_count/status` | 设计覆盖较全；但 `s3_key` 是 MinIO 时代，v2 用本地 `storage_key`；`status` 无更新代码 |
| `kb_chunks` | `document_id/ordinal/anchor/content/token_count/tsv/qdrant_point_id` | `tsv` 用 `to_tsvector('simple', content)`，中文不切分；`qdrant_point_id` 只是列，无 Qdrant |
| `error_cases` | `case_key/lab_scope/layer/signature/root_cause/hint_ladder/evidence_fields/success_count/fail_count` | 这是比 RAG 更实用的"错误案例库"，但 0 条数据、0 代码 |

### 2.2 工具定义

`tools.json:289-312` `kb_search`：

```json
{
  "query": "...",
  "collections": ["lab_guide","textbook","kernel_code","error_cases","faq"],
  "top_k": 1..10
}
```

描述声称："结果已按当前实验强制过滤，不会返回其他实验内容。" **这是描述，不是实现**；没有检索服务、没有 filter 代码。

### 2.3 Prompt 引用规则

`system.md:23-28` 要求每条技术结论标注 `[日志]/[代码 file:line]/[知识库 doc_id#anchor]/[评测 test_id]`；`tools.json:323-335` 的 `hint_emit.citations` 允许 `type=kb, ref, anchor`。
**没有引用校验器**：模型可以编造 `doc_id`，没有代码验证该 doc 存在、属于当前实验、内容支持结论。

---

## 3. 为什么说"0 实现"

仓库中没有任何：

- `kb/`、`rag/`、`ingest/`、`embedding/` 目录；
- PDF/DOCX/PPT 解析依赖（`pypdf/pdfplumber/python-docx/python-pptx`）；
- embedding 客户端（OpenAI/BGE/本地模型）；
- Qdrant/pgvector/FAISS 客户端；
- chunker/cleaner/anchor 生成；
- 检索/重排/过滤/引用校验代码；
- 知识库管理 API/CLI；
- 评测集/召回率/准确率脚本。

`docs/06:465-466` 明确说 `kb_documents/kb_chunks` 在 v1 **不建**，`0006_kb` 预留到 M4 之后；`schema.sql` 虽然建了表，但没有任何数据/代码。**表存在 ≠ 能力存在。**

---

## 4. 设计层面的风险

### 4.1 中文检索不可用

`schema.sql:492`：

```sql
tsv tsvector GENERATED ALWAYS AS (to_tsvector('simple', content)) STORED
```

`simple` 配置不做中文分词，整句/整段会变成少数 token；中文查询几乎无法命中。需要 `zhparser`/`pg_jieba`/应用层分词，或直接用向量检索。

### 4.2 实验范围过滤是"安全关键"

`kb_documents.lab_scope text[]` 设计正确，但没有：
- 导入时强制填写 `lab_scope`；
- 检索时 `WHERE lab_scope && current_lab`；
- 跨实验/隐藏用例的 ACL；
- 引用返回后的二次校验。

如果未来把所有实验共用一个知识库，学生可能通过 AI 拿到其他实验的答案/隐藏用例；这属于泄题风险，不是普通召回问题。

### 4.3 版权/许可

- `license_note` 只有列，没有必填/审核流程；
- CS:APP 官方教材/实验材料有版权限制，不能随意入库/对外服务；
- 需要"教材只存校内、按课程授权、可删除"的策略。

### 4.4 知识时效/版本

- 教材/指导书更新后，旧 chunk 不应继续被检索；
- `status` 有 `stale`，但没有失效/重建流程；
- 没有 `document_version`/`effective_at`；
- 没有"引用到旧版本"的检测。

### 4.5 评测缺失

没有：
- 问题集/标准答案/引用标注；
- 召回率@k、MRR、引用准确率；
- 幻觉率/无依据回答率；
- 按实验分组的评测。

**没有这些，无法判断 RAG 是否"有用"，只能凭感觉。**

---

## 5. 是否应该现在做 RAG？

项目文档的结论是**不**：

- `18:125`："RAG MVP 不做；二期再上 Qdrant；先验证学生到底问什么。"
- `18:233`："先做最简版：读答案 + 编译输出 + 判题结果就够，不要一上来做 LabContext/工具调用/RAG。"
- `04:32,147`：RAG 与工具调用推迟到 M4 之后。

这个判断是合理的：
1. 还没有 Chat/上下文/工具，RAG 没有落点；
2. 没有真实学生问题分布，无法设计 chunk/检索；
3. 教材版权/导入成本高；
4. 先用"错误案例库 + 关键词搜索"能覆盖大量编译/运行问题。

**因此本报告不把"RAG 未实现"列为 MVP 的 P0/P1 缺陷，而列为"二期能力缺口"。**

---

## 6. 建议的渐进路线

### 阶段 0（现在，1 周）
- 不做向量库；先把 `error_cases` 做成**结构化错误案例库**：编译错误签名 → 根因 → 分级提示 → 证据字段。
- 用 `LIKE/tsvector` 或简单关键词检索；AI 只引用 `error_cases.case_key`。
- 目标：覆盖 20-30 个常见 GCC/链接/运行时错误。

### 阶段 1（有 Chat 后，2-3 周）
- 导入实验指导书（Markdown）+ 课程 FAQ；按标题/代码块切分；带 `lab_scope`。
- 用 BM25/关键词 + 元数据过滤，不接 embedding；先验证引用准确率。
- 建立 50 条问题评测集（问题/期望文档/期望引用）。

### 阶段 2（M4 后，3-4 周）
- 接 embedding（bge-m3/OpenAI）+ Qdrant；混合检索 + rerank。
- 加引用校验：`doc_id` 必须存在、属于当前 lab、chunk 内容与回答语义相关。
- 加知识库管理 API（上传/审核/失效/重建）与版权字段。

### 阶段 3（可选）
- 教材/PPT 导入；表格/公式/代码块解析；增量更新；按课程授权。
- 评测：召回@5、引用准确率、无依据率、学生有用率。

---

## 7. 验收标准（如果要做）

1. 上传 PDF/DOCX/MD 后，能在 1 分钟内完成解析/切分/索引；失败有可读错误。
2. 每个 chunk 有 `doc_id#anchor`、`lab_scope`、`version`、`license_note`。
3. 检索结果 100% 限定当前实验；跨实验/隐藏用例 0 泄露。
4. 每条 AI 结论的 `[知识库]` 引用都能解析到真实 chunk；引用准确率 ≥90%（50 条评测集）。
5. 教材更新后旧版本不再被引用；删除文档后检索不再返回。
6. 中文查询召回@5 ≥80%（自建评测集）。
7. 有版权/授权记录；可导出/删除。

---

## 8. 结论

1. **RAG 当前是 0 实现**：只有表 + 工具 Schema + Prompt 引用格式；没有导入/切分/embedding/检索/重排/过滤/校验。
2. **这不是 MVP 阻断项**：项目文档明确把 RAG 放在二期；当前更缺的是 Chat、LabContext、只读工具、判分可信。
3. **如果现在强行做 RAG**，会得到"能上传文档但检索不准、引用造假、跨实验泄题"的系统，反而增加风险。
4. **建议**：先做 `error_cases` 结构化案例 + 关键词检索；有真实问题分布后再上向量库；把 `lab_scope` 过滤和引用校验作为硬门槛。
