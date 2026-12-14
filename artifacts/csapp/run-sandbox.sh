#!/usr/bin/env bash
# 启动一个学生实验容器（最小可用版）
#
# 用法：  ./run-sandbox.sh <session_id> <lab_name> [port]
# 例：    ./run-sandbox.sh s-001 fakekernel 18080
#
# 设计要点（对应文档"容器方案"）：
#   1. 非 root、根文件系统只读、只挂一个可写卷
#   2. 只放宽 SYS_PTRACE —— gdb 必需，别的一律不给
#   3. 限额：1 核 / 1.5G / 256 进程
#   4. 题包只读挂载到 /opt/lab，学生改不了
#
# ⚠️ 网络说明：
#   为了能把 code-server 端口发布到宿主机，这里用的是默认 bridge 网络。
#   默认 bridge 容器**可以出网**。生产环境必须再加一条 egress 阻断规则：
#       iptables -I DOCKER-USER -s 172.17.0.0/16 -o eth0 -j DROP
#   （或者用"内网 network + 宿主机 Nginx 反代"的方式，见文档 §17）

set -euo pipefail

SID="${1:?usage: $0 <session_id> <lab_name> [port]}"
LAB="${2:?usage: $0 <session_id> <lab_name> [port]}"
PORT="${3:-18080}"

IMAGE="${OSLAB_IMAGE:-oslab/csapp-base:0.1}"
DATA_ROOT="${OSLAB_DATA:-/data/oslab}"
WS="${DATA_ROOT}/ws/${SID}"
LAB_DIR="$(cd "$(dirname "$0")" && pwd)/labs/${LAB}"

[[ -d "${LAB_DIR}" ]] || { echo "lab not found: ${LAB_DIR}" >&2; exit 1; }

# 工作区：首次创建时把题包解一份进去（学生可改），题包本身只读挂载
mkdir -p "${WS}"
if [[ -z "$(ls -A "${WS}")" ]]; then
  cp -a "${LAB_DIR}/." "${WS}/"
  echo "[init] workspace seeded from ${LAB_DIR}"
fi
chown -R 1000:1000 "${WS}"

NAME="oslab-${SID}"

# 如果已存在，先删（MVP 阶段够用；生产用 suspend/resume）
docker rm -f "${NAME}" >/dev/null 2>&1 || true

docker run -d \
  --name "${NAME}" \
  --hostname "${SID}" \
  --user 1000:1000 \
  --read-only \
  --tmpfs /tmp:rw,noexec,nosuid,size=256m \
  --tmpfs /run:rw,size=64m \
  --volume "${WS}:/workspace:rw" \
  --volume "${LAB_DIR}:/opt/lab:ro" \
  --cap-drop ALL \
  --cap-add SYS_PTRACE \
  --security-opt no-new-privileges:true \
  --pids-limit 256 \
  --memory 1500m \
  --memory-swap 1500m \
  --cpus 1.0 \
  --ulimit nofile=4096:4096 \
  --publish "127.0.0.1:${PORT}:8080" \
  --restart no \
  --label "oslab.session=${SID}" \
  --label "oslab.lab=${LAB}" \
  "${IMAGE}" >/dev/null

echo "sandbox started: ${NAME}"
echo "  workspace : ${WS}"
echo "  lab       : ${LAB_DIR} (read-only at /opt/lab)"
echo "  ide       : http://127.0.0.1:${PORT}/"
echo
echo "验证 gdb 是否可用（关键一步）："
echo "  docker exec -it ${NAME} bash -lc 'cd /workspace && make && gdb -batch -ex \"break main\" -ex run ./fake_kernel'"
echo
echo "停止： docker rm -f ${NAME}"
