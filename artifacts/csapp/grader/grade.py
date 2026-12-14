#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
grade.py — 一次性判题容器里运行的校验器

关键设计（两条，直接决定能不能防作弊）：

1. **用原题的 lab 目录，不用学生的副本**。
   学生能改 /workspace 里的 fake_kernel.c；如果拿他的副本去编译，
   他只要把 `phase_1` 改成 `return 1` 就全过了。所以这里 --lab 必须是
   只读挂载的**原始题包**，学生只提交 answers.txt。

2. **判题容器无网、只读、无特权**。
   只有 /tmp 可写（tmpfs），跑完即毁。

用法（在判题容器内）：
    python3 /grader/grade.py --lab /lab --answers /sub/answers.txt --out /tmp/result.json

退出码：0 = 满分；1 = 未满分；2 = 环境/参数错误。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

PHASE_POINTS = {1: 20.0, 2: 25.0, 3: 35.0}
L0_POINTS = 10.0
L1_POINTS = 10.0
BOOM_PENALTY = 5.0

DEFUSED_RE = re.compile(r"Phase\s+(\d+)\s+defused")
BOOM_RE = re.compile(r"Phase\s+(\d+)\s+BOOM")


def add(tests, test_id, layer, status, points, max_points, message, detail=None):
    tests.append({
        "test_id": test_id,
        "layer": layer,
        "status": status,
        "points": round(points, 2),
        "max_points": round(max_points, 2),
        "message": message,
        "detail": detail or {},
    })


def check_answers(answers_path: str):
    """L0：答案文件存在、非空、格式正确，且三个 phase 都写了。"""
    if not os.path.isfile(answers_path):
        return False, "答案文件不存在", {}

    seen = {}
    try:
        # utf-8-sig：容忍 Windows 记事本保存的 BOM，否则第 1 行 phase 号会解析失败
        with open(answers_path, "r", encoding="utf-8-sig", errors="replace") as f:
            for lineno, raw in enumerate(f, 1):
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if ":" not in line:
                    return False, "第 %d 行缺少冒号（格式应为 phase:答案）" % lineno, {}
                head, body = line.split(":", 1)
                try:
                    ph = int(head.strip())
                except ValueError:
                    return False, "第 %d 行的 phase 号不是整数" % lineno, {}
                if ph not in (1, 2, 3):
                    return False, "第 %d 行的 phase 号只能是 1/2/3" % lineno, {}
                seen[ph] = body.strip()
    except OSError as exc:
        return False, "读取答案文件失败：%s" % exc, {}

    missing = [p for p in (1, 2, 3) if p not in seen]
    if missing:
        return False, "缺少 phase %s 的答案" % ",".join(map(str, missing)), {"seen": sorted(seen)}

    if not seen[1]:
        return False, "phase 1 的答案为空", {}
    if len([x for x in seen[2].split(",") if x.strip()]) != 6:
        return False, "phase 2 需要 6 个用逗号分隔的整数", {"got": seen[2]}

    return True, "答案格式正确", {"phases": sorted(seen)}


def build_lab(lab_dir: str, workdir: str):
    """L1：在临时目录里从**原始题包**编译。"""
    dst = os.path.join(workdir, "lab")
    shutil.copytree(lab_dir, dst)

    # 防止题包里夹带预编译产物
    binary = os.path.join(dst, "fake_kernel")
    if os.path.exists(binary):
        os.unlink(binary)

    started = time.time()
    try:
        proc = subprocess.run(
            ["make"], cwd=dst, capture_output=True, text=True, timeout=120
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return None, "构建失败：%s" % exc, {}

    log = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0:
        return None, "构建失败（make 退出码 %d）" % proc.returncode, {"log_tail": log[-2000:]}
    if not os.path.exists(binary):
        return None, "构建成功但没有生成 fake_kernel", {"log_tail": log[-2000:]}

    return binary, "构建成功（%.1fs）" % (time.time() - started), {"log_tail": log[-1000:]}


def run_quiz(binary: str, answers_path: str, workdir: str, timeout: float):
    """L2：跑题，解析每关结果。"""
    run_dir = os.path.join(workdir, "run")
    os.makedirs(run_dir, exist_ok=True)

    # 把答案复制进可写目录，避免依赖只读挂载点
    local_answers = os.path.join(run_dir, "answers.txt")
    shutil.copyfile(answers_path, local_answers)

    try:
        proc = subprocess.run(
            [binary, local_answers],
            cwd=run_dir,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return None, "评测超时（%.0fs）" % timeout, {"timeout": timeout}
    except OSError as exc:
        return None, "无法运行题目程序：%s" % exc, {}

    out = (proc.stdout or "") + (proc.stderr or "")
    return out, "运行完成（退出码 %d）" % proc.returncode, {"output": out[-4000:]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lab", required=True, help="原始题包目录（只读）")
    ap.add_argument("--answers", required=True, help="学生提交的 answers.txt")
    ap.add_argument("--out", default=None, help="结果 JSON 输出路径")
    ap.add_argument("--timeout", type=float, default=30.0)
    args = ap.parse_args(argv)

    if not os.path.isdir(args.lab):
        print("lab 目录不存在：%s" % args.lab, file=sys.stderr)
        return 2

    started = time.time()
    tests = []

    # ---- L0 答案格式 ----
    ok0, msg0, detail0 = check_answers(args.answers)
    add(tests, "answers_format", "L0", "pass" if ok0 else "fail",
        L0_POINTS if ok0 else 0.0, L0_POINTS, msg0, detail0)

    # ---- L1 构建 ----
    binary = None
    with tempfile.TemporaryDirectory(prefix="grade-") as workdir:
        binary, msg1, detail1 = build_lab(args.lab, workdir)
        add(tests, "build", "L1", "pass" if binary else "fail",
            L1_POINTS if binary else 0.0, L1_POINTS, msg1, detail1)

        # ---- L2 三个 phase ----
        if binary is None:
            for ph in (1, 2, 3):
                add(tests, "phase_%d" % ph, "L2", "blocked", 0.0,
                    PHASE_POINTS[ph], "构建失败，未执行")
            result_tests = tests
            score = L0_POINTS if ok0 else 0.0
        else:
            out, msg2, detail2 = run_quiz(binary, args.answers, workdir, args.timeout)
            if out is None:
                for ph in (1, 2, 3):
                    add(tests, "phase_%d" % ph, "L2", "skip", 0.0,
                        PHASE_POINTS[ph], msg2, detail2)
                score = (L0_POINTS if ok0 else 0.0) + L1_POINTS
            else:
                defused = {int(m.group(1)) for m in DEFUSED_RE.finditer(out)}
                booms = [int(m.group(1)) for m in BOOM_RE.finditer(out)]
                score = (L0_POINTS if ok0 else 0.0) + L1_POINTS

                for ph in (1, 2, 3):
                    n_boom = booms.count(ph)
                    if ph in defused:
                        pts = max(0.0, PHASE_POINTS[ph] - n_boom * BOOM_PENALTY)
                        status = "pass"
                        message = "Phase %d 通过%s" % (
                            ph, "（爆炸 %d 次，扣 %.0f 分）" % (n_boom, n_boom * BOOM_PENALTY)
                            if n_boom else "")
                    else:
                        pts = 0.0
                        status = "fail"
                        message = "Phase %d 未通过（%s）" % (
                            ph, "爆炸" if n_boom else "没有输出该 phase 的结果")
                    score += pts
                    add(tests, "phase_%d" % ph, "L2", status, pts,
                        PHASE_POINTS[ph], message,
                        {"booms": n_boom, "defused": ph in defused})

            result_tests = tests

    score = max(0.0, min(100.0, round(score, 2)))
    payload = {
        "schema_version": "1.0",
        "lab_id": "fakekernel",
        "graded_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "duration_ms": int((time.time() - started) * 1000),
        "score": score,
        "max_score": 100.0,
        "by_layer": {
            "L0": round(sum(t["points"] for t in result_tests if t["layer"] == "L0"), 2),
            "L1": round(sum(t["points"] for t in result_tests if t["layer"] == "L1"), 2),
            "L2": round(sum(t["points"] for t in result_tests if t["layer"] == "L2"), 2),
        },
        "tests": result_tests,
    }

    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
    print(text)
    return 0 if score >= 100.0 else 1


if __name__ == "__main__":
    sys.exit(main())
