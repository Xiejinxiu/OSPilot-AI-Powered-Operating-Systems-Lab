# syntax=docker/dockerfile:1.7
#
# 最小实验镜像：容器 + gcc + gdb + code-server
# 一道题一个题包（挂载到 /opt/lab），不重新构建镜像
#
# 构建：
#   docker build -f Dockerfile -t oslab/csapp-base:0.1 .
#
# 交互运行：见 run-sandbox.sh（关键是 --cap-add SYS_PTRACE）

FROM ubuntu:24.04

ARG DEBIAN_FRONTEND=noninteractive
ARG CODE_SERVER_VERSION=4.96.4

LABEL org.opencontainers.image.title="oslab/csapp-base" \
      org.opencontainers.image.description="Browser lab env: gcc + gdb + valgrind + code-server" \
      org.opencontainers.image.version="0.1"

RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential gcc g++ make \
        gdb \
        binutils file \
        valgrind \
        python3 \
        curl ca-certificates \
        less vim nano tree procps psmisc strace \
        tini tzdata locales \
    && rm -rf /var/lib/apt/lists/*

RUN sed -i '/en_US.UTF-8/s/^# //g' /etc/locale.gen && locale-gen
ENV LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8 TZ=Asia/Shanghai

# code-server（Web IDE）
RUN curl -fsSL "https://github.com/coder/code-server/releases/download/v${CODE_SERVER_VERSION}/code-server-${CODE_SERVER_VERSION}-linux-amd64.tar.gz" \
      -o /tmp/cs.tgz \
    && tar -xzf /tmp/cs.tgz -C /usr/local/lib \
    && ln -s "/usr/local/lib/code-server-${CODE_SERVER_VERSION}-linux-amd64/bin/code-server" /usr/local/bin/code-server \
    && rm /tmp/cs.tgz

# 非 root 用户
RUN groupadd -g 1000 student \
    && useradd -m -u 1000 -g 1000 -s /bin/bash student \
    && mkdir -p /workspace /opt/lab /home/student/.config/code-server \
    && chown -R 1000:1000 /workspace /opt/lab /home/student

# code-server 配置：只监听容器内，关闭认证（认证在 Nginx 层做）
RUN printf 'bind-addr: 0.0.0.0:8080\nauth: none\ncert: false\ndisable-telemetry: true\n' \
      > /home/student/.config/code-server/config.yaml \
    && chown 1000:1000 /home/student/.config/code-server/config.yaml

# 让 gdb 的源码路径能对上
RUN echo 'set auto-load safe-path /' > /home/student/.gdbinit \
    && chown 1000:1000 /home/student/.gdbinit

USER 1000:1000
WORKDIR /workspace
ENV HOME=/home/student SHELL=/bin/bash OSLAB_ENV=csapp

EXPOSE 8080

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["code-server", "--bind-addr", "0.0.0.0:8080", "--auth", "none", "/workspace"]

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8080/healthz || exit 1
