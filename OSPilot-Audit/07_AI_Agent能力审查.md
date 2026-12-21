# AI Agent 能力审查

## 1. 结论

当前没有 AI Agent 运行时。README 和设计基线明确写明“本期不做 AI（含 RAG/MCP/多 Agent）”。因此不能把 prompt、roles.yaml、tools.json 或历史 OpenAPI 设计文件计为 Agent 能力。

## 2. 证据

- `README.md` 一页纸：AI “本期不做”，仅保留未来扩展占位。
- `docs/project-plan/03_系统总体架构.md` §10：不建 AI 服务、不接模型、不做 RAG/MCP/多 Agent。
- `artifacts/agent/prompts/*`、`artifacts/agent/tools.json`、`artifacts/agent/roles.yaml` 位于 artifacts，且 README 将 artifacts 定义为历史 PoC/证据工件，不作生产实现依据。
- `services/api/app`、`services/agent`、`services/grader` 没有模型 SDK、模型供应商客户端、Agent conversation 路由、tool registry 或多步 planner。

## 3. 需求问题逐项结论

| 问题 | 结论 |
|---|---|
| 是否知道当前实验 | 未实现 |
| 是否读取当前代码 | 未实现 |
| 是否读取编译错误/成绩 | 仅 API 已保存这些事实，未有 Agent 消费者 |
| 是否调用实验工具 | 未实现 |
| 是否分析错误并指导修复 | 未实现 |
| 是否有工具权限边界 | 无运行时 Agent，因此无 Agent 工具权限 |
| 是否有多步任务规划/恢复 | 未实现 |

## 4. 风险判断

这是范围内缺失，不应按 P0/P1 安全漏洞处理；但如果产品宣传仍称“AI Powered”，会造成能力误导。编号 AUDIT-005，P2 产品能力缺口。

## 5. 若启动后续 Agent 项目

应先冻结只读上下文和权限模型：实验 ID、公开题面、用户主动选择的代码片段、构建摘要和聚合成绩；模型不得写文件、执行工具、触发提交或改变成绩。Agent 不能直接读取 private/validation/reference。

## 6. 服务器实机复核（2026-12-20）

- A/B 运行容器只有 API、Worker、agent、PostgreSQL、Nginx 和监控组件；没有 AI、模型网关、Agent 对话、MCP 或工具执行服务。
- OpenAPI 1.5.2 共 79 条路径/100 个操作，未出现 Agent 对话、tool、planner、model 等路由；34 张 public 表中也没有 Agent 会话/工具/模型相关表。
- 结论：当前服务器上不存在 AI Agent 运行时；AUDIT-005 仍按“范围内明确排除”记录，不评级为安全漏洞。
