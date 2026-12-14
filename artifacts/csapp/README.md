# 历史单用户 PoC：容器 + gcc + gdb + 单题校验器

> **禁止直接用于多学生、公网或生产。** 本目录属于已作废范围的 fakekernel 示例，不是现行五题之一。
> 已知问题包括：题包和参考答案进入工作区、默认 bridge 可出网/互访、code-server 无平台认证、工作区无磁盘/inode 配额、参数缺少服务端归属校验、脚本不具备生命周期/GC/审计。
> 以下命令只用于隔离的本机或 SSH 隧道单人技术演示；现行平台规范见 [项目总览](../../docs/project-plan/00_项目总览.md)。

## 1. 目录

```text
artifacts/csapp/
├── Dockerfile
├── run-sandbox.sh             # 历史手工脚本，不具备全部生产安全控制
├── labs/fakekernel/
│   ├── fake_kernel.c
│   ├── Makefile
│   └── answers.example.txt    # 演示参考解；会进入工作区，属于已知泄露
└── grader/grade.py            # 单题原型，不是生产评分器
```

不要把“非 root、只读 rootfs、cap drop、端口绑 loopback”等单项参数理解为完整安全保证。该示例也未通过 60 人容量、多租户隔离或生产判分验收。

## 2. 构建与单人启动

```bash
cd artifacts/csapp
docker build -f Dockerfile -t oslab/fakekernel-poc:0.1 .
chmod +x run-sandbox.sh
sudo mkdir -p /data/oslab/ws
sudo ./run-sandbox.sh s-001 fakekernel 18080
```

仅通过本机浏览器或 SSH 隧道访问：

```bash
ssh -L 18080:127.0.0.1:18080 user@your-server
```

然后打开 `http://127.0.0.1:18080/`。不要把端口改绑 `0.0.0.0`，不要直接反向代理到公网；生产必须由认证反代、一次性票据和 sandbox-agent 取代本脚本。

## 3. 编译、运行与 gdb

```bash
cd /workspace
make
./fake_kernel answers.example.txt   # 仅演示参考解，绝不是学生流程
gdb ./fake_kernel
```

`answers.example.txt` 可直接得到演示答案，且源码含秘密常量；这正说明本 PoC 不能用于真实教学评分。正式题包必须 public/private 物理隔离，学生侧不得包含答案、参考源码、generator 或 validation。

Makefile 使用 `-O0 -g` 便于观察变量。若 ptrace 失败，应检查最小 capability 与 seccomp 兼容性；**不要用 privileged 或 `seccomp=unconfined` 作为生产修复**。

## 4. 单人判题演示

旧说明把构建产物放在 noexec 的 `/tmp`，会导致参考解异常低分。下面用独立可执行 `/work`，并显式设置 `TMPDIR`；这仅修复演示路径，不代表完整评分器已具备生产错误语义。

```bash
docker run --rm \
  --network none \
  --read-only \
  --cap-drop ALL \
  --user 1000:1000 \
  --memory 512m \
  --cpus 0.5 \
  --pids-limit 64 \
  --ulimit nofile=256:256 \
  -v /data/oslab/ws/s-001:/sub:ro \
  -v "$PWD/labs/fakekernel:/lab:ro" \
  -v "$PWD/grader:/grader:ro" \
  --tmpfs /tmp:rw,noexec,size=64m \
  --tmpfs /work:rw,exec,size=256m \
  -e TMPDIR=/work \
  oslab/fakekernel-poc:0.1 \
  python3 /grader/grade.py --lab /lab --answers /sub/answers.example.txt
```

参考解预期满分，但旧 grade.py 仍有硬编码、输入/输出边界和平台故障误计分等问题。生产必须区分学生源码错误与工具/镜像/挂载/Worker/DB 故障，后者不得产生正式分；结果必须绑定 user、submission、snapshot、lab_version 和 rubric。

## 5. 不做容量承诺

本目录不再提供循环启动 60 个容器的“验证”。容器数量不能证明 60 人可用，尤其本镜像为高开销 IDE。现行 60 人门槛要求 60 个真实终端会话在编辑、编译、提交和重连负载下通过阶梯压测；20 IDE、50 终端+3 IDE 不能替代。

清理本演示：

```bash
docker rm -f s-001
```

如实际容器名与脚本标签不同，先 `docker ps` 核对，避免通配删除其他会话。

## 6. 与现行设计的关系

- 保留：普通用户态 C 工具链、非 root、只读输入、一次性判题容器等原型经验。
- 重做：public/private 资产、认证授权、网络、配额、路径、生命周期、快照、队列、错误分类、审计和可观测性。
- 不沿用：fakekernel 正式题、直接答案演示、多容器手工端口、无认证 IDE、通用脚本生产部署。
- AI 不读取本目录答案；现行 M4 采用最小只读上下文、无工具执行和完整输出闸门。

---

*本文件只说明历史 PoC 的边界和可复现实验，不构成上线指南。*
