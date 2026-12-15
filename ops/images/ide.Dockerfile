FROM codercom/code-server:4.146.0@sha256:fc708b18f6c613b5a9d00f1d1801e58376d3df9c5b5de77f5c02d67b711f99c9

USER root
ENV DEBIAN_FRONTEND=noninteractive

RUN sed -i 's|http://deb.debian.org|http://mirrors.cloud.tencent.com|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
    build-essential gcc g++ make gdb valgrind binutils \
    python3 python3-yaml zstd tar file ca-certificates nano tmux \
    && rm -rf /var/lib/apt/lists/*

RUN mkdir -p /workspace \
    && chown -R 1000:1000 /workspace

WORKDIR /workspace
ENV HOME=/workspace
ENTRYPOINT []
USER 1000:1000
