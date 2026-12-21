# OS 算法与系统编程实验平台（v1.5.2）

> **当前状态**：M1–M3 主体功能已实现；2026-12-20 已部署 A/B 双节点，2026-12-21 增量部署管理员/教师后台改版。当前仍不能对外正式开课/上线：HTTPS/域名、安全组、真实课堂试用与教师签认、外部告警值班、S18 残留 CVE 和 S19 安全收尾未关闭。
> **唯一设计基线**：[13 v1.5 设计基线](docs/project-plan/13_v1.5设计基线与修订记录.md)
> **当前验收与运行状态**：[验收与运行摘要](docs/implementation/验收与运行摘要.md) ｜ [项目进度](docs/project-plan/11_项目进度跟踪.md)

## 一页纸

| 问题 | 结论 |
|---|---|
| 做什么 | 面向 OS 课程的 C 语言算法与系统编程实验平台：浏览器终端/IDE → gcc/make/gdb → 一致快照 → 自动判分 → 成绩/导出；**本期不做 AI** |
| 题目与作业 | 平台共享题库 + 5 道 seed 题；教师/管理员导入、编辑新版本、发布、归档；教师选题组成多题作业，作业题版本化，改题/改分值自动重判 |
| 判分与成绩 | 题库默认 `max_score`，作业题可覆盖并按比例重分配逐例分值；validation 计分且仅教师/管理员可见，sample 公开 0 分；学生看总分/通过数和编译错误；每题取当前有效 run 最高分 |
| 会话 | 终端优先；IDE 每节点限额先到先得；模式/gdb 变化重建 generation；ticket 与路由按 generation 失效 |
| 导出 | XLSX/CSV 四类：成绩单、单题、提交、用例；教师/管理员可导出四类，学生仅本人成绩单/提交明细；不导出源码/快照 |
| 规模与部署 | 60 人同时在线；2×4C/8G；A 控制面 + B 执行节点；当前 B 私网端口经临时 SSH 隧道访问 |
| AI | 本期不做（含 RAG/MCP/多 Agent），仅保留未来扩展占位 |

## 已实现与验证

- 题库版本治理、golden-run 发布门槛、管理员账号/角色/平台配置、版本化环境档案、通用写幂等、编译过程数据、申诉/调分、自动重判、四类导出、SSE。
- 终端/IDE、快照、PG 判分队列/租约、节点选择与 fence、B 端低权限 worker、备份/WAL/PITR、监控告警、工作区 XFS 配额。
- 60 终端并发、30 分钟长稳、50 终端 + 3 IDE、20 IDE、100 判分队列和 20 人技术灰度均已实测；关键数字见 [验收与运行摘要](docs/implementation/验收与运行摘要.md)。
- CI（pytest、web build、grader-container）已通过；本地前端构建通过。2026-12-20 提交 `09487e0` 已用于 A/B 部署；2026-12-21 已增量部署后台改版（API 镜像 `a4b2eb9dc5b0`，前端 bundle `assets/index-DcujH2nX.js`）。

## 文档入口

| 文档 | 作用 |
|---|---|
| [00 项目总览](docs/project-plan/00_项目总览.md) | 一页纸、范围、里程碑和文档地图 |
| [13 设计基线](docs/project-plan/13_v1.5设计基线与修订记录.md) | 唯一范围与关键口径基线 |
| [11 项目进度](docs/project-plan/11_项目进度跟踪.md) | 当前进度与未关闭项 |
| [17 接口与事件契约](docs/project-plan/17_接口与事件契约.md) | API、SSE、agent 契约 |
| [06 数据库设计](docs/project-plan/06_数据库设计.md) | 数据模型、约束、迁移与保留 |
| [08 测试与验收方案](docs/project-plan/08_测试与验收方案.md) | 测试策略、门禁和验收 |
| [验收与运行摘要](docs/implementation/验收与运行摘要.md) | M1–M3 实际结果与当前限制 |
| [功能补齐记录](docs/implementation/功能补齐记录-20261220.md) | 2026-12-20 功能修复清单 |
| [部署记录](docs/implementation/部署记录-20261220.md) | A/B 部署版本、验证与回滚 |
| [安全事件处置记录](docs/implementation/安全事件处置记录-20261215.md) | 安全止损与遗留项 |
| [服务器与环境](docs/ops/服务器与环境.md) | 两台主机、网络、部署和运维环境 |
| [教学运行手册](docs/ops/教学运行手册.md) | 值班、故障、恢复和保留 |

历史审计、旧设计基线、各里程碑长记录已清理；确需追溯时使用 git 历史。当前规则以 `docs/project-plan/` 为准，当前实施/部署详情以 `docs/implementation/` 和 `ops/` 为准。

## 目录

```text
apps/web/                 React + TypeScript 前端
services/api/             FastAPI 控制面、Alembic、worker
services/agent/           节点 sandbox-agent
services/grader/          判题器
questions/                5 道 seed 题包
ops/                      Compose、Nginx、备份、监控、安全和部署
tests/                    单元/契约/安全/判题测试
docs/project-plan/        当前设计规范
docs/ops/                 运行手册
docs/implementation/      当前验收、部署、安全和功能记录
artifacts/                历史 PoC/证据工件，不作生产实现依据
```

## 5 道 seed 题

| ID | 题目 | 判分 |
|---|---|---|
| `os-sched` | CPU 调度（FCFS/SJF/SRTF/RR/优先级） | stdout + 不变量 |
| `os-page` | 页面置换（FIFO/LRU/OPT/Clock） | stdout + 不变量 |
| `os-banker` | 银行家算法（安全/请求） | semantic |
| `os-pc` | 生产者-消费者（pthread） | harness 不变量 + 重复 |
| `os-alloc` | 简化动态分配器（first-fit） | harness 自检 + 隐藏 trace |

## 关键原则

1. 判分独立于 AI；validation 不进入学生环境，学生只看到总分/通过数/编译错误。
2. 已发布题目版本不可变；改题产生新版本，作业题版本变化触发自动重判并保留历史。
3. 快照暂停/冻结写入并做规范化和清单哈希；不把文件权限位当作不可变性。
4. 教学数据对教师/管理员一致开放且无审批，但查看写审计；系统配置仅管理员。
5. 历史材料不作规范仲裁；当前规则以 13/10 和各现行分册为准。

## 仍未关闭

- 域名/HTTPS/Secure Cookie、公网入口和安全组放行；当前依赖临时 SSH 隧道。
- 真实课堂 60 人试用、教师签认、外部监控接收人与值班演练。
- S18 残留 Critical（2026-12-15 扫描记录 87 条）和 S19 安全收尾；2026-12-20 部署后未重新扫描。
- 未提交工作区的周期复制、完整自动故障切换等后置项。
