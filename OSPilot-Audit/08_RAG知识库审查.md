# RAG 知识库审查

## 1. 当前状态

RAG 未实现。仓库没有文档上传、解析、切分、embedding、向量存储、Top-K 检索、rerank、引用返回或知识库管理 API。`artifacts/sql/schema.sql` 中的 `kb_documents`、`kb_chunks` 和 Qdrant 字段属于历史设计工件，当前 Alembic 模型和运行服务没有这些表/服务。

## 2. 证据

- `services/api/app/models.py` 没有 `KbDocument`、`KbChunk`、embedding 或 qdrant model。
- `services/api/requirements.txt` 没有 qdrant-client、embedding SDK 或检索框架。
- `ops/docker-compose.yml` 没有 Redis、Qdrant、向量 worker 或知识库服务。
- API 路由列表中没有 `/knowledge`、`/documents`、`/search` 或 Agent 对话路由。
- README 与设计基线将 RAG 明确排除在本期范围。

## 3. 能力结论

| 能力 | 状态 |
|---|---|
| 文档上传/解析 | 未实现 |
| chunk/metadata | 只有 artifacts SQL 设计，未运行 |
| embedding/向量存储 | 未实现 |
| Top-K/rerank | 未实现 |
| 课程/实验隔离 | 未实现 |
| 来源引用和可信度 | 未实现 |
| 更新、删除、重建索引 | 未实现 |

## 4. 评价

不能根据 SQL 草案给 RAG 评分。当前 RAG 得分为 0，但这与 v1.5.2 设计范围一致。若未来实现，必须把 `lab_scope`、文档版本、来源 URI、权限过滤、引用锚点和删除传播作为正式数据流，而不是在 prompt 中拼接文本。

## 5. 服务器实机复核（2026-12-20）

- A/B 运行容器没有 Qdrant、Redis、embedding worker、模型服务或知识库服务；A 的 34 张 public 表中没有 kb/rag/embedding/vector 表。
- OpenAPI 79 条路径/100 个操作中没有知识库上传、检索、引用或 Agent 对话路由；数据库实际表清单也没有 artifacts SQL 草案中的知识库表。
- 结论：当前服务器 RAG 能力为 0，与 AUDIT-005/008 范围的静态判断一致。
