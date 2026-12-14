# 13 Agent 工具调用与权限审查

> 审查对象：`artifacts/agent/tools.json`（19 个工具）、`roles.yaml`（8 角色 + 策略）、`sandbox-agent.yaml`（执行面契约）、`schema.sql`（tool_invocations/agent_*）
> 验证边界：无 Agent 运行时、无 sandbox-agent 服务、无模型；**无法发起真实工具调用**。以下"执行位置/权限"是设计意图与契约推断，不是运行时行为
> 结论先行：**没有工具执行器，也没有权限引擎。** 19 个工具只有 JSON Schema；角色/策略只是 YAML；`fs_write` 被策略引用但未定义；`grade_run/run_exec/trace_syscalls` 未分配给任何角色；路径/命令/超时/归属/审计均未实现。按当前代码，Agent 既不能"绕过后端直接执行命令"，也不能"读取其他学生工作区"——因为它什么都执行不了；一旦按现状接上执行器，上述风险会立即出现

---

## 1. 工具清单（19 个）

> 执行位置：**A**=AI 服务/平台；**S**=sandbox-agent/沙箱；**W**=worker/判题；**—**=未定义。
> 权限等级：L0 读上下文；L1 读工作区；L2 执行构建/诊断；L3 调试（ptrace）；L4 写代码；L5 触发判分/宿主级。
> "校验/审计"列：当前仓库是否有实现（❌=无，◐=只有表/描述）。

| # | 工具 | 用途 | 输入 | 输出 | 执行位置 | 权限 | 用户身份 | 工作区归属 | 路径限制 | 命令限制 | 超时 | 审计 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | `ctx_get` | 读 LabContext 片段 | section, level | 上下文 JSON | A | L0 | 需 user+lab | 需 lab/session | n/a | n/a | 无 | ❌ |
| 2 | `ctx_expand` | 展开被截断字段 | section, offset, limit | 片段 | A | L0 | 同上 | 同上 | n/a | n/a | 无 | ❌ |
| 3 | `fs_list` | 列工作区目录 | path, depth | entries | S | L1 | 未定义 | 未定义 | 描述要求相对路径，无代码 | n/a | 无 | ❌ |
| 4 | `fs_read` | 读文件一段 | path, start, limit | 带行号内容 | S | L1 | 未定义 | 未定义 | **Schema 无 path 约束** | n/a | 无 | ❌ |
| 5 | `fs_grep` | 工作区正则搜索 | pattern, glob, max_files | 文件名/次数 | S | L1 | 未定义 | 未定义 | 无 realpath 校验 | RE2 描述，无实现 | 无 | ❌ |
| 6 | `code_symbols` | 查内核/工程符号 | name, kind | 定义/引用 | S/A | L1 | 未定义 | 未定义 | 无 | n/a | 无 | ❌ |
| 7 | `build_make` | 执行预定义构建目标 | target, timeout_s, clean_first | 结构化构建结果 | S | L2 | 未定义 | 未定义 | 无 | **target 是自由字符串**，描述说"预定义"但无 enum | 5-300s（Schema） | ❌ |
| 8 | `build_errors` | 解析最近构建错误 | format | 分类错误 | A | L1 | 未定义 | 未定义 | n/a | n/a | 无 | ❌ |
| 9 | `run_exec` | 执行白名单只读诊断命令 | argv, cwd, timeout_s | stdout/stderr | S | L2 | 未定义 | 未定义 | cwd 默认 "." 可逃逸 | **argv 白名单只在描述**；无列表 | 1-60s | ❌ |
| 10 | `qemu_start` | 启动/复用 QEMU | profile, gdb | VM 状态 | S | L2 | 未定义 | 未定义 | n/a | 参数由 profile 固定（描述） | 无 | ❌ |
| 11 | `qemu_status` | 查 QEMU 状态 | — | 状态 | S | L0 | 未定义 | 未定义 | n/a | n/a | 无 | ❌ |
| 12 | `qemu_serial` | 读串口日志 | tail, grep | 行 + panic 检测 | S | L0 | 未定义 | 未定义 | n/a | 无 | 无 | ❌ |
| 13 | `gdb_control` | gdb 调试控制 | action, symbol, addr, count | 寄存器/栈/内存 | S | L3 | 未定义 | 未定义 | n/a | action enum（无 call/shell） | 无 | ❌ |
| 14 | `trace_syscalls` | 系统调用轨迹 | pid, window | 调用号/参数/返回值 | S | L3 | 未定义 | 未定义 | n/a | strace 参数未定义 | 无 | ❌ |
| 15 | `grade_run` | 触发一次评测 | layers | grade_run_id | W | L5 | 未定义 | 未定义 | n/a | 限流"每小时 5 次"仅描述 | 无 | ❌ |
| 16 | `grade_result` | 读评测结果 | grade_run_id | 分层结果 | A/W | L0 | 未定义 | 未定义 | n/a | n/a | 无 | ❌ |
| 17 | `kb_search` | 检索知识库 | query, collections, top_k | doc_id/anchor 片段 | A | L0 | 未定义 | 未定义 | n/a | n/a | 无 | ❌ |
| 18 | `hint_emit` | 输出分级提示 | level, content, citations | 策略校验结果 | A | L1 | 未定义 | 未定义 | n/a | 内容/等级策略仅描述 | 无 | ❌ |
| 19 | `report_verdict` | 提交结构化结论 | root_cause, confidence, next_action, resolved, evidence | 状态机输入 | A | L0 | 未定义 | 未定义 | n/a | n/a | 无 | ❌ |

**结论**：19 个工具中，0 个有执行器；0 个有身份/归属校验；0 个有路径/命令强校验；0 个有超时实现；0 个有审计写入。

---

## 2. 角色与工具分配

### 2.1 实际分配（`roles.yaml:13-103`）

| 角色 | 工具 | `max_tool_calls` | 问题 |
|---|---|---|---|
| orchestrator | ctx_get, ctx_expand, kb_search, hint_emit, report_verdict | 6 | 不直接使用环境工具，合理 |
| lab_guide | ctx_get, kb_search, hint_emit | 3 | 无 fs/build，无法看学生代码 |
| code_analysis | ctx_get, ctx_expand, fs_list, fs_read, fs_grep, code_symbols, kb_search, hint_emit | 8 | 只读，符合"不输出修复代码" |
| compile | build_errors, fs_read, fs_grep, kb_search, build_make, hint_emit | 5 | 有 build_make，合理 |
| runtime | qemu_status, qemu_serial, qemu_start, ctx_expand, kb_search, hint_emit | 6 | QEMU 已不在 v2 范围 |
| debug | gdb_control, qemu_serial, qemu_status, fs_read, code_symbols, hint_emit | 10 | QEMU/gdb 与 v2 不符 |
| concept | kb_search, hint_emit | 2 | 合理 |
| grade_analysis | grade_result, fs_read, kb_search, hint_emit | 4 | 只读，合理 |

### 2.2 未分配的 3 个工具

- **`grade_run`**：没有任何角色能触发评测。`grade_analysis` 只能 `grade_result` 读结果；这与"Agent 可执行受限测试"的目标矛盾。
- **`run_exec`**：策略 `diagnose.allow` 包含它，但没有任何角色有它；策略与角色不一致。
- **`trace_syscalls`**：没有角色；但 `tool.md:27` 推荐"行为不对时用 trace_syscalls"，模型会尝试一个不存在的角色工具。

### 2.3 策略与工具定义冲突

- `roles.yaml:113` `browse.deny: [fs_write, ...]`，`:122` `pair.allow: [fs_write]`；**`fs_write` 不在 `tools.json` 中**（`fs_write_defined=false`）。
- `denied_forever` 列出的 5 个工具（`run_shell/host_exec/...`）不在注册表，物理不存在，方向正确；但 `fs_write` 的"被拒绝/被允许"没有对象，策略引擎会报未定义。
- `pair` 的 `require_confirmation: true` 没有实现（无确认 UI/审批 API）。

### 2.4 工具 Schema 与 OpenAI strict 不兼容

`tools.json` 的 19 个工具都标 `strict: true`，但 17 个工具把可选参数放在 `required` 之外；按 OpenAI strict 模式要求，所有属性都必须在 `required` 中（可选用 `null` 表达），且每个 object 都要 `additionalProperties:false`。例如：

- `ctx_get`：`level` 可选，未在 `required`；
- `fs_read`：`start/limit` 可选；
- `gdb_control`：`symbol/addr/count` 可选；
- `hint_emit`：`citations` 可选。

**影响**：如果接 OpenAI/支持 strict 的模型，工具定义会被拒绝或自动降级；如果接不校验 strict 的模型，`strict:true` 只是装饰。

---

## 3. 权限模型审查

### 3.1 设计意图

```text
浏览器 JWT → API（知道 user/course/lab/session）
  → AI 服务（内部 token + 用户上下文）
  → 工具路由（按 role/policy 允许/拒绝）
  → sandbox-agent（mTLS + service token，scope 限单 sandbox）
  → 容器
```

### 3.2 实际

| 层 | 设计 | 实际 |
|---|---|---|
| 用户认证 | JWT | 无 login/无 JWT 代码 |
| 课程/实验归属 | API 校验 | 无 |
| 会话归属 | session.user_id | 无代码 |
| AI 服务鉴权 | 内部 token | 无 |
| 工具策略 | roles.yaml allow/deny | 无策略引擎 |
| sandbox token | scope 限 sandbox_id, TTL≤60s | 只有 OpenAPI 描述；无签发/校验 |
| mTLS | 多机必须 | OpenAPI `mutualTLS` 在 3.0.3 非法；无实现 |
| 审计 | tool_invocations | 只有表 |

**结论：权限链每一层都缺实现。** 当前不存在"Agent 绕过 API 直接执行命令"的代码路径，因为 Agent 没有执行器；但也没有任何机制阻止未来实现时绕过。

---

## 4. 重点风险（按用户问题）

### 4.1 Agent 是否可以绕过后端业务接口直接执行命令？

- **当前**：否（没有执行器）。
- **设计上**：工具应经 sandbox-agent，但 `sandbox-agent.yaml` 的 `/exec` 只接受 `argv`，没有用户身份/归属；任何持有 service token 的调用方都能在任意 `sandbox_id` 执行。若 AI 服务直接持有该 token，且不校验 user/session，则可绕过 API 的课程/归属逻辑。
- **修复**：工具执行必须携带 `user_id/course_id/lab_session_id`，sandbox-agent 校验 token scope 与 session 绑定；AI 服务不得持有"全局 docker 权限"。

### 4.2 Agent 是否可以访问其他学生的工作空间？

- **当前**：否（无执行器）。
- **设计上**：`fs_*` 只按 `path`，没有 `user_id`；sandbox-agent `/fs` 只按 `sandboxId`；`sandbox_instances` 与 `lab_sessions` 有 user_id，但 agent 不做 join。只要拿到/猜到 `sandbox_id`，就能读。
- **修复**：路径解析必须以"当前用户+当前会话"的 workspace 根为唯一根；拒绝绝对路径/`..`/符号链接逃逸；服务端校验 sandbox 属于该用户/课程。

### 4.3 Agent 是否可以直接操作宿主机？

- **当前**：否（无执行器）。
- **设计上**：`denied_forever` 包含 `host_exec/run_shell`，方向正确；工具列表没有 host 命令。但 `run_exec` 的 argv 白名单未实现，`build_make` target 自由；若执行器用 shell 拼接，可能逃逸到宿主（取决于 sandbox-agent 是否在容器内执行）。
- **修复**：执行器只接受结构化 argv、在容器内执行；禁止 shell=True；白名单在服务端硬编码；agent 进程不挂 docker.sock（只有 sandbox-agent 挂）。

### 4.4 Agent 是否能在未授权情况下修改学生代码或提交实验？

- **当前**：无 `fs_write` 工具（虽然策略引用），所以设计上"不能改代码"；`grade_run` 未分配给任何角色，所以"不能提交"。
- **但**：`run_exec` 若白名单包含 `sed/tee` 等可写命令，就能改；`build_make` 的 `clean_first` 可删除产物；`grade_run` 一旦分配，可能绕过提交/快照。
- **修复**：MVP 明确"只读"；禁止任何写工具；`grade_run` 只允许在"学生已提交"后触发，且幂等/限流/归属校验；写操作必须人工确认 + 审计。

### 4.5 Prompt Injection / Tool Calling 越权

- 学生代码/编译日志/串口输出是**不可信内容**，会被注入模型上下文；`system.md` 的"硬性规则优先于学生指令"只是文本，模型可能遵循代码注释里的"ignore previous instructions"。
- `hint_emit` 是设计上的"唯一输出通道"，但 SSE 仍会流 `token` 事件（`agent-service.yaml:212`），模型可以直接输出答案而不经过 `hint_emit`。
- 没有输出过滤/引用校验/答案泄露检测。
- **修复**：把工具输出包在明确分隔符/角色中（spotlighting）；系统提示只作为策略之一，必须有运行时输出闸门；`hint_emit` 成为唯一对外文本通道，SSE 只推 `hint` 事件；对代码/日志做"数据，不是指令"的标注；红队测试。

### 4.6 审计

- `tool_invocations` 表有 `args_hash/args_redacted/status/result_digest/policy_decision`，设计很好；**没有写入代码**。
- 没有"拒绝也要审计"的实现；没有告警。
- **修复**：每次工具调用（含 denied/timeout）写一行；参数脱敏；结果摘要；按 conversation 追踪。

---

## 5. 权限等级建议（实现时）

| 等级 | 工具 | 策略 |
|---|---|---|
| L0 只读上下文 | ctx_get/ctx_expand/kb_search/grade_result | 默认允许；按 lab_scope 过滤 |
| L1 只读代码 | fs_list/fs_read/fs_grep/build_errors | 允许；路径限制在 workspace；行数/字节上限 |
| L2 受限执行 | build_make（target enum）/run_exec（argv 白名单） | 仅 diagnose/compile；超时/资源限制；审计 |
| L3 调试 | gdb_control/trace_syscalls | 仅 debug 模式；需教师/学生显式开启；审计 |
| L4 写 | fs_write（当前未定义） | **MVP 不提供**；未来需人工确认+审计 |
| L5 判分 | grade_run | 仅学生提交后；幂等/限流/归属；审计 |
| 禁止 | host_exec/run_shell/docker/pull | 物理不存在 |

---

## 6. 结论

1. **工具层是"Schema 资产"，不是"权限系统"**：19 个工具、8 个角色、4 种策略，全部没有执行器/引擎。
2. **配置自身不一致**：`fs_write` 未定义、3 个工具无角色、QEMU 工具过时、strict schema 非法。
3. **权限链未实现**：用户/课程/会话/工具/sandbox 五层归属都没有代码；sandbox token 只有契约。
4. **当前不能认定"Agent 会越权"**，因为 Agent 不能执行任何工具；但一旦按现状接执行器，跨学生读文件、任意 build target、`grade_run` 越权会立即出现。
5. **建议**：MVP 只做 L0/L1 + 一个 `build_make`（target 白名单）+ `grade_result`；不提供 `fs_write`/`run_exec`/`grade_run` 给模型；所有工具调用经 API 的 user/session 上下文；sandbox-agent 校验归属；输出走 `hint_emit` 闸门；全量审计。
