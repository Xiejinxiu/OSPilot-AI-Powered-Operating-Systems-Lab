FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential gcc g++ make gdb valgrind binutils \
    python3 python3-yaml ttyd tmux nano \
    ca-certificates zstd tar file \
    && rm -rf /var/lib/apt/lists/*

RUN mkdir -p /workspace /opt/ospilot \
    && chown -R 1000:1000 /workspace

COPY services/grader/grade.py /opt/ospilot/grade.py
RUN chmod 0555 /opt/ospilot/grade.py

WORKDIR /workspace
ENV HOME=/workspace
USER 1000:1000
