# OS 算法与系统编程实验平台（v1.5.2）

> **当前阶段：M1/M2 与 M3 技术演练已完成；2026-12-15 安全事件已完成 P0 止损，但仍有 P1 风险和外部门禁，当前不能正式开课/上线。**
> 唯一设计基线：[docs/project-plan/13_v1.5设计基线与修订记录.md](docs/project-plan/13_v1.5设计基线与修订记录.md)
> 总览：[docs/project-plan/00_项目总览.md](docs/project-plan/00_项目总览.md)
> 实施计划：[docs/implementation/实施计划.md](docs/implementation/实施计划.md) ｜ [M1 验收记录](docs/implementation/M1验收记录.md) ｜ [M2 进展](docs/implementation/M2进展记录.md)
> 设计评审：[research/design-review/README.md](research/design-review/README.md)
> 安全事件处置：[安全事件处置记录-20261215](docs/implementation/安全事件处置记录-20261215.md) ｜ [M3 就绪检查与灰度上线清单](docs/implementation/M3就绪检查与灰度上线清单.md)

---

## 一页纸

| 问题 | 结论 |
|---|---|
| 做什么 | 面向 OS 课程的 **C 语言算法与系统编程**实验平台：浏览器进容器 → gcc 编译 → 运行/调试 → 提交 → 自动判分；**本期不做 AI** |
| 题目 | **平台共享题库**（按 OS 算法分类）+ 5 道 seed 题；教师和管理员都可导入/编辑/发布/归档；老师选题组成**作业**，可含多题，每题单独提交/判分，发布时设 `opens_at`/`due_at`；作业题版本化 |
| 改题 | 改题面/验证/分值 = 新 `assignment_question_version`，**自动重判该题全部已接受提交，学生无需重交**；旧版本/旧 run 保留 |
| CS:APP | **本期不留**（未来如需要另立题包/许可/适配器） |
| 内核/QEMU | **不做**；不引入 RISC-V、QEMU、KVM |
| 规模 | **60 人同时在线**；终端优先；IDE 每节点 4-5 名额、先到先得 |
| 环境 | gcc/g++/make/gdb/valgrind；C11；pthread；gdb 按题/显式开启 |
| 判分 | 作业题目可覆盖题库默认 `max_score`，覆盖后逐例有效分值按比例重分配；**测试样例公开、验证样例仅教师/管理员可见**；学生只看总分/通过数；**编译错误可见** |
| 成绩 | 每个作业题取各提交**当前有效 run 的最高分**；**不设评分性提交次数上限**；课程总分 = 当前有效作业题目 best 原始分累加；人工调分为课程总分级 delta |
| 截止 | 作业可设 `opens_at`/`due_at`（均可选、可审计修改）；**`opens_at` 前学生列表不显示；截止后不新建会话/提交**；结果和已有会话可查看；已接受提交不追溯 |
| 导出 | **XLSX + CSV**：成绩单/单题/提交/用例；教师/管理员可导出四类，学生仅本人成绩单/提交明细；**不导出源码/快照** |
| 角色 | 学生/教师/管理员；暂时 1 位老师/1 个班级；本地账号+初始管理员+教师/管理员导入名册；**教师和管理员教学数据权限一致、可查看全部、无审批**；管理员另有账号/课程/节点/环境/角色/平台配置 |
| 部署 | 2×4C/8G；首版单机闭环；双机容量/人工恢复后置 |
| AI | **本期不做**（含 RAG/MCP/多 Agent）；仅保留未来扩展占位 |

---

## 现在能跑什么

**M1 垂直链路已部署在 A 机**（受控验收环境）：

- `services/api`：FastAPI 认证/课程/题库/作业/会话/提交/结果/SSE；
- `services/agent`：Docker 生命周期、终端代理、快照、一次性判题容器；
- `services/grader`：`os-sched` 判题脚本；`questions/os-sched` 为首题题包；
- `apps/web`：登录、开始终端、提交、查看结果/SSE 的最小前端；
- `ops/`：Compose、Nginx、Dockerfile、防火墙与部署脚本；
- 判分队列、租约、`current run`、幂等、快照、编译错误可见、5 终端并行已验证。

验收入口与证据见 [M1 验收记录](docs/implementation/M1验收记录.md)。服务器安全组当前只放行 22，验收需使用 SSH 隧道（文档中有命令）；4 h 稳定性已通过。M2 已实现题库导入、题库版本草稿/发布/归档与用例只读详情、`os-page`/`os-pc`/`os-alloc` 题包、多题作业/草稿/发布、教师端 Web 工作台（题库/组题/日程/改题重判/提交记录/申诉/成绩与调分/导出）、自动重判及失败重试、申诉/人工调分、四类导出与 IDE 模式（见 [M2 进展](docs/implementation/M2进展记录.md)）。M3 前置已完成 B 机 agent/worker、低权限 DB 角色、B 私有 Nginx、A/B node affinity 与按节点路由：B 会话的终端/IDE 入口、提交判分均已实机验证，并完成 60 终端并发 PoC-6（A/B 各 30，创建/页面/60 个回显全部成功，无 OOM；见 [M3 进展](docs/implementation/M3进展记录.md) 与 [60 终端容量测试](docs/implementation/60终端容量测试.md)）以及 50 终端 + 3 IDE 容量报告（53/53 创建与页面成功、50/50 回显、A/B 内存约 22.4%/20.2%；见 [50 终端 3 IDE 容量测试](docs/implementation/50终端3IDE容量测试.md)）和 20 IDE 容量报告（A/B 各 10，测试配额 10/节点后已恢复 4；见 [20 IDE 容量测试](docs/implementation/20IDE容量测试.md)）；100 个判分任务队列（A/B 各 50，全部 done）与过期租约恢复通过；监控告警技术栈已部署（Prometheus/Alertmanager/exporters，目标全部 up、规则与 webhook 测试通过；见 [M3 监控告警记录](docs/implementation/M3监控告警记录.md)）；PostgreSQL 已启用 WAL 归档、每日逻辑/物理备份与 B 快照/备份副本，逻辑备份和物理 base backup 均已在临时恢复中验证计数一致；基于归档 WAL 的 PITR 冷恢复已恢复到 marker2 前（WAL 段 8/9/A/B，2 秒冷恢复；见 [PITR 恢复演练](docs/implementation/PITR恢复演练.md)）；60 终端 30 分钟混合/长稳通过（心跳 840/840、回显 360/360，A/B 内存最高 22.7%/17.9%；见 [60 终端混合长稳测试](docs/implementation/60终端混合长稳测试.md)）；安全加固已覆盖 access 撤销/登录锁定、WebSocket Origin/generation、教师查看审计、前端安全头、单文件 fsize 128 MiB、禁用 sandbox swap 以及 pids/内存限制；工作区已迁移到独立 loop XFS `prjquota`，每工作区 1 GiB/100k inode 硬配额（见 [M3 安全测试记录](docs/implementation/M3安全测试记录.md)）；节点 fencing 已实现并演练（见 [M3 进展](docs/implementation/M3进展记录.md)）；B agent/worker/DB tunnel 整体失联恢复演练已完成（新会话回退 A，恢复后 B queued run 由 worker-B 完成）；孤儿快照 GC 已实现并演练（timer active，见 [备份 README](ops/backup/README.md)）；20 人灰度技术演练（20/20 构建、20/20 并发提交、20/20 判分 100）与 API 镜像回滚演练完成，并修复并发提交死锁与 snapshot blob 竞态（见 [20 人灰度与回滚演练](docs/implementation/20人灰度与回滚演练.md)）；B 端备份加密已实现（B 私钥/A 公钥、B 仅密文，见 [M3 备份加密记录](docs/implementation/M3备份加密记录.md)）；题库草稿支持同版本覆盖与 validation 用例分值在线编辑，已发布/归档版本保持不可变（见 [题库草稿覆盖与用例编辑](docs/implementation/题库草稿覆盖与用例编辑.md)）；外部镜像已固定 digest，Syft 15 镜像 SBOM 与 Grype 漏洞扫描完成、S20 导出回归通过；API/agent 已升级 FastAPI/Starlette/PyJWT/python-multipart，API、监控镜像与加固 Nginx 的 Critical 已大幅消除（扫描仍有 87 条 Critical 匹配待修复/重扫，见 [M3 供应链与镜像冻结](docs/implementation/M3供应链与镜像冻结.md)）；A 故障的 B 端逻辑备份+API 控制面恢复演练完成（见 [A 故障人工恢复演练](docs/implementation/A故障人工恢复演练.md)）；M3 技术就绪与灰度上线检查见 [M3 就绪检查与灰度上线清单](docs/implementation/M3就绪检查与灰度上线清单.md)。5 道 seed 题已完成，`os-banker` 使用内置 semantic validator 并通过参考解 100/100（A/B 均验证）。B 8100/8081/5432 私网端口尚未放行，当前使用 A→B agent 与 B→A DB 临时 SSH 隧道。域名/HTTPS、真实 5 人教学试用、真实课堂 20 人灰度/教师签字、监控外部接收人与值班演练、S18 CVE 修复/S19 安全收尾（含安全组放行）等 M3 项尚未完成。

> 不要依据旧 README/`docs/archive/18` 判断历史状态；当前进度以 [M1 验收记录](docs/implementation/M1验收记录.md) 与 [11 项目进度](docs/project-plan/11_项目进度跟踪.md) 为准；范围仍以 `docs/project-plan/13` 为准。

---

## 目录

```text
README.md
docs/
  archive/17-范围调整-CSAPP与系统编程.md   # 历史
  archive/18-当前设计基线.md               # 历史（v2）
  project-plan/
    00_项目总览.md ... 17_接口与事件契约.md
    13_v1.5设计基线与修订记录.md           # 唯一基线
  implementation/
    实施计划.md                            # 执行计划
    M1验收记录.md                          # M1 部署与验收证据
    M2进展记录.md                          # M2 自动重判切片与未完项
  ops/服务器与环境.md
  ops/教学运行手册.md                      # 值班/恢复/保留
artifacts/                                # PoC/历史工件
research/
  audit/                                  # 实施审计（18 号问题清单等）
  design-review/                          # 设计评审/16 项核对
services/ apps/ questions/ ops/ tests/    # M1 实现
```

---

## 5 道 seed 题（题库中的初始题）

| ID | 题目 | 判分 | 状态 |
|---|---|---|---|
| `os-sched` | CPU 调度（FCFS/SJF/SRTF/RR/优先级） | stdout + 不变量 | 已实现 |
| `os-page` | 页面置换（FIFO/LRU/OPT/Clock） | stdout + 不变量 | 已实现 |
| `os-banker` | 银行家算法（安全/请求） | semantic（多解） | 已实现 |
| `os-pc` | 生产者-消费者（pthread） | harness 不变量 + 重复 | 已实现 |
| `os-alloc` | 简化动态分配器（first-fit） | harness 自检 + 隐藏 trace | 已实现 |

---

## 关键原则

1. **判分独立**：本期不做 AI；判分只来自固定快照/原题包/冻结 rubric。
2. **原题包 + 验证样例判分**：学生只提交快照；validation 不进学生环境；编译错误可见；改题自动重判但保留旧版本/旧 run。
3. **快照一致性**：暂停/冻结写入 + 规范化 + 清单哈希；不把 0444 当不可变。
4. **60 人同时在线、终端优先**：IDE 只做限额；60 终端 PoC 未过不承诺。
5. **题库/作业分离**：题库平台共享；老师选题组成作业（可多题）；每题单独提交/判分；作业统一截止；作业题版本化。
6. **教师/管理员教学权限一致**：可查看全部教学数据，无审批；查看写审计；系统配置仅管理员。
7. **文档唯一基线**：`13` 为准；17/18 已归档；README 旧数字作废。

---

## 下一步

1. 按 `docs/project-plan/13-17` 实施；
2. 写 5 份 `question.yaml` + 题面 + 测试/验证样例 + 参考解；
3. 做 P0 止血（noexec/答案隔离/网络隔离/认证/资源限制）；
4. 打通 M1 单题链路，再扩 M2/M3；
5. M2 必须实现作业题版本、max_score 缩放、改题自动重判批次、教师/管理员教学权限和会话 ready 校验。

---

*历史入口：[docs/archive/18-当前设计基线.md](docs/archive/18-当前设计基线.md)（v2，已被 v1.5 取代）。*
