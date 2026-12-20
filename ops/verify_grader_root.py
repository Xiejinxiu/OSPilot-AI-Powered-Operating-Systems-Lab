#!/usr/bin/env python3
"""Run the real root grader container against a synthetic reference solution.

This guards the production-only path that normal non-root pytest runs miss:
the grader starts as root, extracts the snapshot as UID 1000, builds, and
grades.  It uses no repository private assets.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IMAGE = "ospilot-toolchain:dev"
GRADER = ROOT / "services" / "grader" / "grade.py"

MAIN_C = textwrap.dedent(
    """\
    #include <stdio.h>
    int main(void) {
        int value;
        if (scanf("%d", &value) != 1) return 1;
        printf("%d\\n", value + 1);
        return 0;
    }
    """
)

MAKEFILE = "all: demo\n\ndemo: main.c\n\tgcc -std=c11 -O2 -o demo main.c\n\nclean:\n\trm -f demo\n"

MANIFEST = """\
schema_version: "1.0"
id: e2e-demo
version: 1
title: E2E demo
family: os-algo
category: cpu_scheduling
env_profile: cpp-toolchain
build:
  cmd: ["make"]
  binary: demo
  timeout_s: 30
  student_may_change_makefile: false
artifact:
  include: ["*.c", "*.h"]
  max_mb: 1
max_score: 100
partial_credit: true
gdb_required: false
validations:
  - id: build
    layer: L1
    points: 10
    validator: stdout
    config: {check: build}
  - id: add_one
    layer: L2
    points: 90
    validator: stdout
    input: in.txt
    expected: out.txt
"""


def run() -> int:
    for tool in ("docker", "tar", "zstd"):
        if shutil.which(tool) is None:
            print(f"missing required host tool: {tool}", file=sys.stderr)
            return 2
    with tempfile.TemporaryDirectory(prefix="ospilot-grader-e2e-") as tmp_text:
        tmp = Path(tmp_text)
        lab = tmp / "lab"
        public = lab / "public"
        private = lab / "private"
        public.mkdir(parents=True)
        private.mkdir(parents=True)
        (public / "main.c").write_text(MAIN_C, encoding="utf-8")
        (public / "Makefile").write_text(MAKEFILE, encoding="utf-8")
        (private / "in.txt").write_text("41\n", encoding="utf-8")
        (private / "out.txt").write_text("42\n", encoding="utf-8")
        (lab / "question.yaml").write_text(MANIFEST, encoding="utf-8")
        workspace = tmp / "workspace"
        shutil.copytree(public, workspace)
        snapshot = tmp / "snapshot.tar.zst"
        subprocess.run(
            [
                "tar",
                "--zstd",
                "--owner=0",
                "--group=0",
                "--numeric-owner",
                "-cf",
                str(snapshot),
                "-C",
                str(workspace),
                ".",
            ],
            check=True,
            timeout=60,
        )
        command = [
            "docker",
            "run",
            "--rm",
            "--network",
            "none",
            "--read-only",
            "--user",
            "0:0",
            "--cap-drop",
            "ALL",
            "--cap-add",
            "SETUID",
            "--cap-add",
            "SETGID",
            "--cap-add",
            "CHOWN",
            "--security-opt",
            "no-new-privileges:true",
            "-e",
            "SNAPSHOT_PATH=/input/snapshot.tar.zst",
            "-e",
            "LAB_PATH=/root/lab",
            "-e",
            "MAX_SCORE=100",
            "-e",
            "HOME=/work",
            "-e",
            "GRADER_DROP_PRIVS=1",
            "-e",
            "GRADER_STUDENT_UID=1000",
            "-e",
            "GRADER_STUDENT_GID=1000",
            "-v",
            f"{lab}:/root/lab:ro",
            "-v",
            f"{snapshot}:/input/snapshot.tar.zst:ro",
            "-v",
            f"{GRADER}:/opt/ospilot/grade.py:ro",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=64m,mode=1777",
            "--tmpfs",
            "/work:rw,exec,nosuid,size=512m,mode=1777",
            "--entrypoint",
            "python3",
            IMAGE,
            "/opt/ospilot/grade.py",
        ]
        result = subprocess.run(command, capture_output=True, text=True, timeout=180)
        if result.returncode != 0:
            print(result.stdout, file=sys.stderr)
            print(result.stderr, file=sys.stderr)
            print(f"grader container exit code: {result.returncode}", file=sys.stderr)
            return 1
        lines = [line for line in result.stdout.splitlines() if line.strip()]
        if not lines:
            print("grader produced no JSON", file=sys.stderr)
            return 1
        try:
            data = json.loads(lines[-1])
        except json.JSONDecodeError as exc:
            print(f"grader returned invalid JSON: {exc}", file=sys.stderr)
            print(result.stdout, file=sys.stderr)
            return 1
        if data.get("status") != "done" or data.get("score") != 100:
            print(json.dumps(data, ensure_ascii=False, indent=2), file=sys.stderr)
            return 1
        required_result_fields = {
            "schema_version",
            "status",
            "max_score",
            "score",
            "by_layer",
            "tests",
            "run_id",
            "assignment_question_id",
            "assignment_question_version_id",
            "question_version_id",
            "rubric_version",
            "params_seed",
            "graded_at",
            "duration_ms",
        }
        missing = sorted(required_result_fields - set(data))
        if missing:
            print(f"grader result is missing contract fields: {', '.join(missing)}", file=sys.stderr)
            return 1
        print(f"grader-container-e2e: status={data['status']} score={data['score']}")
        return 0


if __name__ == "__main__":
    raise SystemExit(run())
