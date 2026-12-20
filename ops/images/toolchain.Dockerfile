FROM ubuntu:24.04@sha256:168a88cc61bdd95c8f871e3903d4e0a525e340c2b28a70dadd6d1503ecc7c391

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential gcc g++ make gdb valgrind binutils \
    python3 python3-yaml ttyd tmux nano \
    ca-certificates zstd tar file \
    && rm -rf /var/lib/apt/lists/*

RUN mkdir -p /workspace /opt/ospilot /root/lab \
    && chmod 0700 /root /root/lab \
    && chown -R 1000:1000 /workspace

COPY services/grader/grade.py /opt/ospilot/grade.py
RUN chmod 0555 /opt/ospilot/grade.py

WORKDIR /workspace
ENV HOME=/workspace
USER 1000:1000
