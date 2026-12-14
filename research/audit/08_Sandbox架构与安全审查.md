# 08 Sandbox 架构与安全审查

> 审查对象：`artifacts/csapp/run-sandbox.sh`（交互容器）、`artifacts/csapp/README.md` 的判题容器命令、`Dockerfile`、`sandbox-agent.yaml`
> 验证边界：**本机无 Docker**，未启动容器、未做逃逸/网络/资源耗尽测试；以下安全结论来自 `docker run` 参数、Docker 默认行为与代码静态审阅，标注"未实测"的结论不能当作已复现漏洞
> 结论先行：**交互容器的加固基线不错（非 root、只读 rootfs、cap drop、资源限额、无 Docker socket），但它仍是"单机单用户 PoC"，不是多租户 Sandbox。当前最严重的是：默认 bridge + code-server `auth:none` 导致学生容器之间可互相访问 IDE；默认 bridge 允许出网；无磁盘配额；参考答案进入工作区；判题容器没有资源限制**

---

## 1. 真实边界

当前 Sandbox 不是平台服务，而是操作员在宿主机执行的 Bash 脚本：

```text
操作员（root/docker 组）
  └─ run-sandbox.sh <SID> <LAB> <PORT>
       ├─ mkdir/cp/chown 宿主 /data/oslab/ws/<SID>
       ├─ docker rm -f oslab-<SID>
       └─ docker run ... oslab/csapp-base:0.1
```

**没有**：sandbox-agent HTTP 服务、用户身份、请求鉴权、数据库绑定、调度器、网络分配、快照、回收。`sandbox-agent.yaml` 只是目标契约。

因此风险分两类：
- **当前 PoC 已成立/可推断的缺陷**：答案泄露、容器互通、出网、无配额、强删、无生命周期；
- **接入平台后会放大的风险**：`SID/LAB` 路径穿越、Docker 权限集中、agent 被攻破即宿主失陷。

---

## 2. 当前容器配置（逐项）

`run-sandbox.sh:45-66`：

| 参数 | 值 | 安全评价 |
|---|---|---|
| `--user 1000:1000` | 非 root | ✅ 基本正确 |
| `--read-only` | 根文件系统只读 | ✅；但 `/home/student` 不可写 → code-server 可能启动失败（见 §4.12） |
| `--tmpfs /tmp:rw,noexec,nosuid,size=256m` | /tmp 不可执行 | ✅ |
| `--tmpfs /run:rw,size=64m` | /run 可写 | ✅ |
| `--volume WS:/workspace:rw` | 工作区可写 | ✅；但无配额 |
| `--volume LAB:/opt/lab:ro` | 题包只读 | ✅；但题包含答案 |
| `--cap-drop ALL` | 丢弃全部 capability | ✅ |
| `--cap-add SYS_PTRACE` | gdb 需要 | ✅ 必要；但扩大了调试面 |
| `--security-opt no-new-privileges:true` | 防 setuid | ✅ |
| `--pids-limit 256` | 防 fork bomb | ✅ |
| `--memory 1500m` / `--memory-swap 1500m` | 1.5G，无额外 swap | ✅ |
| `--cpus 1.0` | 1 核 | ✅ |
| `--ulimit nofile=4096:4096` | 文件句柄 | ✅ |
| `--publish 127.0.0.1:PORT:8080` | 端口只绑 loopback | ✅ 对宿主；**不阻止容器间互通** |
| `--restart no` | 不自动重启 | ✅ |
| `--label oslab.session/lab` | 可查询 | ✅ |
| **无 `--network`** | 默认 bridge | ❌ 可出网 + 容器可互通 |
| **无 `--security-opt seccomp=...`** | Docker 默认 seccomp | ◐ 默认可用；无自定义最小规则 |
| **未显式配置 AppArmor** | 是否应用 Docker default 取决于宿主，未核验 | ◐ 无课程专用 profile；不能认定已有 MAC 兜底 |
| **无 userns-remap/rootless** | 容器 UID 1000 映射宿主 UID 1000 | ◐ 逃逸后影响面 |
| **无磁盘配额** | 工作区直接写宿主目录 | ❌ |
| **无健康等待** | `docker run -d` 立即返回 | ❌ 就绪竞态 |

---

## 3. 隔离能力判断

| 问题 | 判断 | 依据 |
|---|---|---|
| 是否 Docker 容器？ | 是（runc） | `run-sandbox.sh:45-66` |
| 是否虚拟机？ | 否 | 无 QEMU/KVM |
| 是否 privileged？ | 否 | 无 `--privileged` |
| 是否暴露 Docker Socket？ | **否** | 没有 `-v /var/run/docker.sock` |
| 是否共享宿主敏感目录？ | 仅 `/data/oslab/ws/<SID>` 与题包（ro） | 需要防路径穿越 |
| 是否限制 CPU/内存/进程？ | 交互容器是；**判题容器否** | 见 §4.8 |
| 是否限制磁盘？ | **否** | 无 quota/storage-opt |
| 是否限制网络？ | **否**（默认 bridge） | 见 §4.2/4.3 |
| 是否正确用 capabilities？ | 基本正确：drop ALL + SYS_PTRACE | 见 §4.9 |
| 是否用 seccomp/AppArmor？ | 默认 seccomp；AppArmor 取决于宿主，未核验 | 见 §4.10 |
| 能否抵御恶意内核利用？ | **没有依据** | 容器不是 VM 边界；未测试 |
| 学生之间能否互访？ | **能**（默认 bridge + ICC + auth none） | 见 §4.2，关键 |

---

## 4. 主要问题（按严重程度）

### SBX-01｜P0（教学诚信）｜参考答案进入学生工作区

**位置**：`run-sandbox.sh:32-38`、`answers.example.txt:1-5`、`/opt/lab` 挂载 `:53`

`cp -a` 复制整个题包；`/opt/lab` 只读但也含答案。学生 `cat /workspace/answers.example.txt` 或 `cat /opt/lab/answers.example.txt` 即可满分；`fake_kernel.c:37-47,70` 还直接暴露秘密常量。
**触发**：按 README 初始化即发生，无需攻击。
**影响**：示例题失去教学意义；若扩展题包沿用此打包方式，隐藏用例/私有脚本也会泄露。
**修复**：public/private 物理分离；显式白名单复制；`answers*`、`grader/`、`private/` 和秘密源码永不进交互容器；学生侧仅发放带受控调试符号的预编译二进制。
**验收**：学生容器全挂载点搜索不到答案/私有用例；自动回归测试。

### SBX-02｜P0（多租户）｜默认 bridge + code-server 无认证 → 学生可互访 IDE

**位置**：`run-sandbox.sh:45-66`（无 `--network`）；`Dockerfile:48-50,63`（`auth: none`）

Docker 默认 bridge 默认允许容器间通信（ICC），且所有学生容器都接在同一 `docker0` 网桥；code-server 监听 `0.0.0.0:8080` 且 `auth: none`。因此学生 A 在自己的容器里可以：

```bash
for ip in 172.17.0.{2..254}; do curl -m1 -s "http://$ip:8080/healthz" && echo $ip; done
```

扫描到学生 B 的 code-server 后，直接打开 B 的 IDE（无认证），读写 B 的工作区、执行命令（以 B 的 UID 1000）。
**为什么宿主端口绑 127.0.0.1 不够**：那只限制**宿主外部**访问；容器之间的 172.17.0.0/16 流量不经过宿主 loopback 发布规则。
**影响**：跨学生代码泄露/篡改/冒名提交；这是多租户平台最严重的隔离失败之一。
**未实测**：本机无 Docker；但该行为由 Docker 默认 bridge + ICC + `auth:none` 决定，属于高置信静态推断。
**修复**：
- 每会话独立 `--network internal`（无默认路由、ICC 关闭），或 `--network none`，由宿主 Nginx/agent 代理；
- code-server 必须启用认证（token/密码）或只监听 Unix socket；
- 平台侧票据绑定 user+session，跨会话访问 403。
**验收**：容器 A 访问容器 B 的 8080 被拒绝；无票据/跨学生/过期票据全部失败。

### SBX-03｜P1（安全）｜默认 bridge 允许出网，可能访问内网/云元数据

**位置**：`run-sandbox.sh:13-17` 注释自认；`:45` 无 `--network`

默认 bridge 有 NAT 出网；容器可访问公网、宿主可达的内网服务（PG、agent、Nginx），并可能访问云厂商元数据地址（如 `169.254.169.254`，是否可达取决于宿主/云网络策略，未实测）。
**影响**：学生代码可外传答案、下载恶意工具、扫描内网、尝试窃取实例凭证/访问 PG；也违反 `05` INV-6。
**修复**：交互容器用 `internal` 网络（无默认路由），需要出网时走课程级代理+域名白名单；判题容器继续 `--network none`；宿主防火墙阻断容器到 169.254.169.254 与内网控制面。
**验收**：容器内 `curl` 公网/元数据/内网 PG 均失败；经代理的白名单请求成功。

### SBX-04｜P1｜code-server 无认证，当前只适合本机单用户

**位置**：`Dockerfile:47-50,62-63`

`auth: none` 且 `bind-addr 0.0.0.0:8080`；安全性完全依赖"端口只绑 127.0.0.1"和"没有别人能进容器网络"。
**判断**：当前 loopback 发布是有效缓解；但 SBX-02 证明容器间仍可访问；一旦改绑 `0.0.0.0`/直接反代，就是未授权 RCE 入口。
**修复**：平台只通过一次性、短时效、绑定 user+session 的票据反代；code-server 自身也应有认证（纵深防御）；不要把容器端口直接暴露给学生网段。
**验收**：无票据/跨学生/过期/重放全部失败；授权用户只能进自己的会话。

### SBX-05｜P1｜工作区无磁盘/inode 配额

**位置**：`run-sandbox.sh:52`；`schema.workspaces` 无 `quota_bytes`

工作区直接写宿主 `/data/oslab/ws/<SID>`；学生可写满磁盘或创建海量小文件耗尽 inode，影响其他会话、快照、PG。
**修复**：每工作区独立 quota（XFS project quota / 独立卷 `--storage-opt size`），限制文件数/单文件/总字节；水位告警；超限拒绝写。
**验收**：写满配额只影响当前学生；宿主/其他会话正常；清理后配额与 DB 一致。

### SBX-06｜P1｜重建直接强杀同名容器，无状态协调

**位置**：`run-sandbox.sh:42-43` `docker rm -f oslab-${SID}`

重复请求/误用会中断学生进程；没有"ready 复用/提交中加锁/最后写入保护"；工作区保留不等于会话可靠。
**修复**：创建幂等（先查 label/状态）；ready 复用；销毁走状态机+租约；提交/快照期间禁止重建。
**验收**：重复创建返回同一实例；不会杀别人的容器；提交中重建被拒绝/串行化。

### SBX-07｜P1｜生命周期/垃圾回收缺失

没有心跳、idle 超时、suspend/resume、课程结束清理、孤儿卷扫描；镜像 HEALTHCHECK 没有控制面消费。
**影响**：僵尸容器、磁盘膨胀、资源泄漏；长期教学不可运维。
**修复**：单节点 reconciler，对 DB 期望状态与 Docker 实际状态对账；所有回收可审计；先做 idle 10 min stop + 7 天归档。
**验收**：杀掉 agent 后容器状态可恢复；孤儿容器/卷在 24h 内被清理；回收有审计。

### SBX-08｜P1｜判题容器没有资源限制

**位置**：`README.md:94-105` 的 `docker run`

已具备：`--network none`、`--read-only`、`--cap-drop ALL`、`--user 1000`、只读挂载、`--tmpfs /tmp noexec`。
**缺失**：`--memory`、`--memory-swap`、`--cpus`、`--pids-limit`、`--ulimit`、`--security-opt no-new-privileges`、`--label`、超时 wrapper。
**影响**：恶意/异常题包或编译过程可 fork bomb/耗尽内存/CPU，影响宿主与其他判分；`make` 可并行编译多个进程。
**修复**：判题容器固定 `--memory 512m --cpus 0.5 --pids-limit 64 --ulimit nofile=1024` + `--rm` + 超时；`no-new-privileges`。
**验收**：fork bomb/内存炸弹只影响该容器；超时后容器被销毁；宿主指标稳定。

### SBX-09｜P1（条件性）｜`SID`/`LAB` 未校验 → 路径穿越/任意挂载

**位置**：`run-sandbox.sh:21-38`

- `WS=/data/oslab/ws/${SID}` 后 `mkdir -p`、`cp -a`、`chown -R 1000:1000`；
- `LAB_DIR=.../labs/${LAB}` 只检查 `-d`；
- 两者进入容器名、label、挂载。

若未来 sandbox-agent 把低权限用户的输入直接传给脚本：
- `SID=../../etc` 可让 `chown -R` 作用于非预期宿主目录；
- `LAB=../../..` 可把任意宿主目录只读挂到 `/opt/lab`。
**当前**：输入由本机操作员提供，需要 Docker/宿主权限，**不是已证明的远程漏洞**；但这是接入平台前必须修的高风险设计缺口。
**修复**：服务端只接受 UUID `session_id` 与注册的 `env_profile_id`；LAB 由 DB 解析为固定根目录下的受控路径；解析后 `realpath` 校验仍在允许根；agent 不接收任意路径/镜像名/Docker 参数。
**验收**：`../`、绝对路径、符号链接、超长/特殊字符全部拒绝；越界路径不产生任何宿主写操作。

### SBX-10｜P1/P2｜seccomp／MAC／userns 纵深不足或未经核验

- 只用 Docker 默认 seccomp；没有按实验最小化 syscall 白名单。
- 文档记录宿主 SELinux 已关、firewalld 未启用（`docs/ops:42`）；没有课程专用 AppArmor profile，宿主是否应用 Docker default AppArmor 未核验，不能认定已有 MAC 兜底。
- 没有 userns-remap/rootless；容器 UID 1000 映射宿主 UID 1000，所有工作区都 `chown 1000:1000`。一旦容器逃逸（内核漏洞），攻击者以宿主 UID 1000 可读写**所有学生**的工作区。
**修复**：为容器建立最小 seccomp profile（允许 gcc/gdb 所需 syscall）；核验并启用适当的 AppArmor/SELinux；考虑 rootless/userns-remap 或每学生唯一 UID；工作区 0700。
**验收**：容器逃逸演练（授权环境）后无法读其他工作区；不必要的 syscall 被拒绝；`docker inspect` 显示 seccomp/AppArmor 生效。

### SBX-11｜P2｜`.gdbinit` 放宽自动加载

**位置**：`Dockerfile:52-54` `set auto-load safe-path /`

允许 gdb 从任意路径自动加载脚本；学生工作区的 `.gdbinit`/Python 脚本可能被自动执行（在 student 自己的容器内，风险有限，但违反最小权限）。
**修复**：收窄到 `/workspace` 或关闭自动加载；不要在全局 gdbinit 放开 `/`。

### SBX-12｜P1（可靠性，静态推断）｜只读 rootfs 下 code-server 的 HOME 不可写

**位置**：`run-sandbox.sh:49`；`Dockerfile:44-56`

`--read-only` + `HOME=/home/student`；只创建了 `.config/code-server`，没有 `.local/share/code-server`；容器只挂 `/workspace`、`/opt/lab`，`/home` 不可写。code-server 启动/日志/扩展可能失败。
**未验证**：无 Docker。
**修复**：给 `/home/student` 挂 tmpfs/volume，或设 `XDG_DATA_HOME=/tmp/code-server`；启动后健康检查。
**验收**：`docker run` 后 `/healthz` 200；日志/扩展可写；重启后配置仍在（或明确不持久）。

### SBX-13｜P2｜镜像供应链不可复现

- `ubuntu:24.04` 未锁 digest；
- apt 包未锁版本；
- code-server 下载无 SHA-256；
- 无 SBOM/漏洞扫描。
**修复/验收**：锁 digest、校验和、SBOM；两次构建一致；篡改下载构建失败。

### SBX-14｜P2｜无容器日志/审计采集

`docker run` 没有日志驱动/label 之外的审计；agent 契约有 `tool_invocations`，但无实现。
**修复**：统一 JSON 日志（session_id/user_id/action），docker logs 接入；敏感字段脱敏。

---

## 5. 威胁模型（STRIDE 摘要）

| 威胁 | 场景 | 当前控制 | 缺口 |
|---|---|---|---|
| 学生读他人代码 | 同 bridge 扫 8080 | 端口绑 loopback（无效） | **无网络隔离/无认证** |
| 学生改他人文件 | 同上，code-server 可写 | 无 | **跨租户 RCE** |
| 学生出网 | curl 公网/内网/元数据 | 无 | **默认 bridge** |
| 资源耗尽 | fork bomb/写满磁盘 | pids/mem/cpu；无磁盘配额 | 磁盘/inode；判题容器无限制 |
| 容器逃逸 | 内核漏洞/错误 cap | 非 root、cap drop、no-new-privs | 无 userns／自定义 seccomp／课程专用 AppArmor profile；宿主 MAC 未核验；同 UID |
| 宿主路径穿越 | 恶意 SID/LAB | 输入由操作员提供 | 无校验；接入平台后高风险 |
| 供应链 | 镜像/下载被污染 | tag 固定 | 无 digest/checksum |
| 答案泄露 | 工作区/题包含答案 | 无 | **P0** |
| Agent 越权 | agent 有 docker.sock | 无（未实现） | 需固定 profile+归属校验 |

---

## 6. 必须补做的安全测试（授权环境）

| # | 测试 | 期望 |
|---|---|---|
| 1 | 容器 A `curl` 容器 B:8080 | 拒绝 |
| 2 | 容器内 `curl https://example.com` | 拒绝 |
| 3 | 容器内 `curl 169.254.169.254` | 拒绝 |
| 4 | 容器内访问宿主 PG/agent 端口 | 拒绝 |
| 5 | `dd` 写满工作区 / 创建百万小文件 | 只影响自己，配额生效 |
| 6 | fork bomb / 内存炸弹 | pids/mem 限制生效，宿主稳定 |
| 7 | `capsh --print` / `cat /proc/self/status` | 只有 SYS_PTRACE，无其他 cap |
| 8 | 默认 seccomp 下 gdb 断点/寄存器 | 成功；不需要 seccomp=unconfined |
| 9 | `SID=../../tmp/x` / `LAB=../../etc` | 拒绝，无宿主写 |
| 10 | 删除/重建并发 | 幂等，不杀他人容器 |
| 11 | 判题 fork bomb | 只影响判题容器，超时销毁 |
| 12 | 无票据/跨学生访问 IDE | 401/403 |

---

## 7. 结论与上线门槛

**结论**：当前脚本是一个**加固过的本机单用户 PoC**，不是多租户 Sandbox。它的容器参数有不少正确项（非 root、只读 rootfs、cap drop、资源限额、无 Docker socket），但：

1. **P0**：默认 bridge + code-server `auth:none` → 学生可互访 IDE（跨租户代码泄露/RCE）；
2. **P0**：参考答案进入工作区（教学诚信）；
3. **P1**：默认可出网（含内网/元数据风险）；
4. **P1**：无磁盘配额、无生命周期、无认证、判题容器无资源限制；
5. **P1（条件性）**：`SID/LAB` 路径穿越，接入平台后会放大；
6. **P2**：seccomp/AppArmor/userns/供应链。

**上线门槛（必须全部满足）**：
1. 学生侧无答案/私有资产；
2. 默认无外网、无横向访问；IDE/终端必须鉴权；
3. 工作区字节/inode 硬上限；
4. 创建/复用/提交/销毁通过归属与并发测试；
5. 镜像 digest/校验和/环境 profile 与评分结果可关联；
6. 在授权 Linux 环境完成网络、配额、ptrace、故障回收、恶意输入测试；
7. 容器逃逸演练后无法读其他学生工作区（userns/唯一 UID）。
