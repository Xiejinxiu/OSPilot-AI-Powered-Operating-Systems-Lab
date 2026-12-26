#!/usr/bin/env python3
"""Isolated grader entrypoint for the M1 os-sched question.

It runs inside a throw-away, network-less container. The submission snapshot is
read-only input; all build output goes into /work.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

WORK = Path(os.environ.get("WORK_DIR", "/work"))
BUILD = WORK / "build"
SUBMISSION = WORK / "submission"
LAB = Path(os.environ.get("LAB_PATH", "/lab"))
PRIVATE = LAB / "private"
PUBLIC = LAB / "public"
SNAPSHOT = Path(os.environ.get("SNAPSHOT_PATH", "/input/snapshot.tar.zst"))
MAX_SCORE = int(os.environ.get("MAX_SCORE", "100"))
RUN_ID = os.environ.get("RUN_ID", "")
ASSIGNMENT_QUESTION_ID = os.environ.get("ASSIGNMENT_QUESTION_ID", "")
ASSIGNMENT_QUESTION_VERSION_ID = os.environ.get("ASSIGNMENT_QUESTION_VERSION_ID", "")
QUESTION_VERSION_ID = os.environ.get("QUESTION_VERSION_ID", "")
RUBRIC_VERSION = os.environ.get("RUBRIC_VERSION", "")
PARAMS_SEED_VALUE = os.environ.get("PARAMS_SEED", "")
RUN_STARTED = time.monotonic()

# The isolated grader container starts as root only so that it can read the
# private question assets.  Every command that runs submitted code, a student
# build rule, or a student binary is switched to this UID/GID first.
IS_ROOT = hasattr(os, "geteuid") and os.geteuid() == 0
DROP_STUDENT_PRIVS = IS_ROOT and os.environ.get("GRADER_DROP_PRIVS", "1").lower() not in {"0", "false", "no"}
STUDENT_UID = int(os.environ.get("GRADER_STUDENT_UID", "1000"))
STUDENT_GID = int(os.environ.get("GRADER_STUDENT_GID", "1000"))
MAKEFILE_VARIANTS = {"GNUmakefile", "makefile", "Makefile"}

HEADER = "PID ARRIVAL BURST PRIORITY START FINISH WAITING TURNAROUND RESPONSE"
PAGE_REF_RE = re.compile(r"^REF (-?\d+) (FAULT|HIT) evict=(-|\d+) frames=\[([^\]]*)\]$")
PAGE_FAULTS_RE = re.compile(r"^FAULTS (\d+)$")
PAGE_HITS_RE = re.compile(r"^HITS (\d+)$")


def _result_identity() -> dict:
    return {
        "run_id": RUN_ID,
        "assignment_question_id": ASSIGNMENT_QUESTION_ID,
        "assignment_question_version_id": ASSIGNMENT_QUESTION_VERSION_ID,
        "question_version_id": QUESTION_VERSION_ID,
        "rubric_version": RUBRIC_VERSION,
        "params_seed": PARAMS_SEED_VALUE,
        "graded_at": datetime.now(timezone.utc).isoformat(),
        "duration_ms": int((time.monotonic() - RUN_STARTED) * 1000),
    }


def emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False))
    sys.stdout.write("\n")
    sys.stdout.flush()


def fail_platform(kind: str) -> None:
    emit(
        {
            "schema_version": "2.0",
            "status": "error",
            "error_kind": kind,
            "tests": [],
            **_result_identity(),
        }
    )
    raise SystemExit(0)


def safe_path(base: Path, relative: str) -> Path:
    base_resolved = base.resolve()
    path = (base_resolved / relative).resolve()
    if base_resolved != path and base_resolved not in path.parents:
        fail_platform("invalid_question_path")
    return path


def normalize(text: str) -> str:
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    while lines and lines[-1] == "":
        lines.pop()
    while lines and lines[0] == "":
        lines.pop(0)
    return "\n".join(lines) + "\n"


def _student_credentials() -> dict:
    """subprocess.run() keyword arguments that drop to the student UID/GID."""
    if not DROP_STUDENT_PRIVS:
        return {}
    return {"user": STUDENT_UID, "group": STUDENT_GID, "extra_groups": []}


def _student_env() -> dict[str, str]:
    """Do not expose the grader's private paths to student-controlled commands."""
    env = {
        key: os.environ[key]
        for key in ("PATH", "LANG", "LC_ALL", "TERM", "TZ", "PARAMS_SEED")
        if key in os.environ
    }
    env.setdefault("PATH", "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin")
    env["HOME"] = str(WORK)
    env["TMPDIR"] = "/tmp"
    return env


def _allow_student_writes(path: Path) -> None:
    """The root grader creates build directories; the student process needs to write them."""
    if not DROP_STUDENT_PRIVS:
        return
    for root, _dirs, _files in os.walk(path):
        os.chmod(root, 0o777)


def _contains_symlink(root: Path) -> bool:
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            if (Path(dirpath) / name).is_symlink():
                return True
    return False


def _student_can_execute(path: Path) -> bool:
    try:
        st = path.stat()
    except OSError:
        return False
    if not DROP_STUDENT_PRIVS:
        return path.exists() and os.access(path, os.X_OK)
    if st.st_uid == STUDENT_UID:
        return bool(st.st_mode & stat.S_IXUSR)
    if st.st_gid == STUDENT_GID:
        return bool(st.st_mode & stat.S_IXGRP)
    return bool(st.st_mode & stat.S_IXOTH)


def parse_segment(token: str) -> tuple[str, int, int]:
    if ":" not in token:
        raise ValueError("bad gantt token")
    label, span = token.split(":", 1)
    if "-" not in span:
        raise ValueError("bad gantt span")
    start_text, end_text = span.split("-", 1)
    start, end = int(start_text), int(end_text)
    if not label or start < 0 or end <= start:
        raise ValueError("invalid gantt segment")
    return label, start, end


def parse_output(text: str) -> dict:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    while lines and lines[-1] == "":
        lines.pop()
    if not lines or lines[0].strip() != HEADER:
        raise ValueError("missing header")
    rows: list[dict] = []
    index = 1
    while index < len(lines) and not lines[index].startswith("AVG_WAITING"):
        parts = lines[index].split()
        if len(parts) != 9:
            raise ValueError("bad process row")
        pid = parts[0]
        if pid == "IDLE" or ":" in pid or "-" in pid:
            raise ValueError("bad pid")
        rows.append(
            {
                "pid": pid,
                "arrival": int(parts[1]),
                "burst": int(parts[2]),
                "priority": int(parts[3]),
                "start": int(parts[4]),
                "finish": int(parts[5]),
                "waiting": int(parts[6]),
                "turnaround": int(parts[7]),
                "response": int(parts[8]),
            }
        )
        index += 1
    if not rows:
        raise ValueError("no process rows")
    if len({r["pid"] for r in rows}) != len(rows):
        raise ValueError("duplicate pids")
    averages: dict[str, float] = {}
    for key in ("AVG_WAITING", "AVG_TURNAROUND", "AVG_RESPONSE"):
        if index >= len(lines) or not lines[index].startswith(key + " "):
            raise ValueError("missing average")
        averages[key] = float(lines[index].split()[1])
        index += 1
    if index >= len(lines) or not lines[index].startswith("GANTT"):
        raise ValueError("missing gantt")
    gantt_text = lines[index][len("GANTT") :].strip()
    segments = [parse_segment(token) for token in gantt_text.split()] if gantt_text else []
    if index != len(lines) - 1:
        raise ValueError("extra output")
    return {"rows": rows, "averages": averages, "segments": segments}


def case_argv(binary: Path, config: dict) -> list[str]:
    argv = config.get("argv")
    if isinstance(argv, list) and argv:
        return [str(binary)] + [str(item) for item in argv]
    policy = str(config.get("policy", "FCFS"))
    quantum = config.get("quantum")
    return [str(binary), policy] + ([str(quantum)] if quantum is not None else [])


def parse_page_input(text: str) -> tuple[int, int, list[int]]:
    tokens = text.split()
    if len(tokens) < 2:
        raise ValueError("missing page input header")
    frames = int(tokens[0])
    n = int(tokens[1])
    if frames <= 0 or n < 0:
        raise ValueError("invalid page input header")
    if len(tokens) < 2 + n:
        raise ValueError("missing pages")
    pages = [int(item) for item in tokens[2 : 2 + n]]
    if any(page < 0 for page in pages):
        raise ValueError("negative page")
    return frames, n, pages


def parse_page_output(text: str) -> dict:
    lines = [line.strip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n") if line.strip()]
    if len(lines) < 2:
        raise ValueError("missing page summary")
    faults_match = PAGE_FAULTS_RE.match(lines[-2])
    hits_match = PAGE_HITS_RE.match(lines[-1])
    if not faults_match or not hits_match:
        raise ValueError("bad page summary")
    rows = []
    for line in lines[:-2]:
        match = PAGE_REF_RE.match(line)
        if not match:
            raise ValueError("bad REF line")
        frames_text = match.group(4)
        frames = [None if item == "-" else int(item) for item in frames_text.split(",")] if frames_text else []
        rows.append(
            {
                "page": int(match.group(1)),
                "status": match.group(2),
                "evict": None if match.group(3) == "-" else int(match.group(3)),
                "frames": frames,
            }
        )
    return {"rows": rows, "faults": int(faults_match.group(1)), "hits": int(hits_match.group(1))}


def check_page_invariants(parsed: dict, n: int, frames_count: int) -> tuple[bool, str]:
    rows = parsed["rows"]
    if len(rows) != n:
        return False, "invalid page row count"
    previous: list[int | None] = [None] * frames_count
    for row in rows:
        frames = row["frames"]
        if len(frames) != frames_count:
            return False, "frame count mismatch"
        if any(page is not None and page < 0 for page in frames):
            return False, "negative frame page"
        present = [page for page in frames if page is not None]
        if len(set(present)) != len(present):
            return False, "duplicate frame page"
        if row["status"] == "HIT":
            if row["evict"] is not None:
                return False, "hit must not evict"
            if row["page"] not in present or frames != previous:
                return False, "invalid hit transition"
        else:
            if row["page"] in [page for page in previous if page is not None]:
                return False, "fault page already present"
            empty = [index for index, page in enumerate(previous) if page is None]
            if empty:
                if row["evict"] is not None:
                    return False, "empty frame must not evict"
                expected = list(previous)
                expected[empty[0]] = row["page"]
                if frames != expected:
                    return False, "invalid empty-frame fill"
            else:
                evict = row["evict"]
                if evict is None or evict not in previous:
                    return False, "invalid eviction"
                expected = [row["page"] if page == evict else page for page in previous]
                if frames != expected:
                    return False, "invalid replacement transition"
        previous = list(frames)
    faults = sum(1 for row in rows if row["status"] == "FAULT")
    hits = sum(1 for row in rows if row["status"] == "HIT")
    if faults + hits != n:
        return False, "hits+faults mismatch"
    if parsed["faults"] != faults or parsed["hits"] != hits:
        return False, "summary mismatch"
    return True, ""


def check_format(parsed: dict) -> bool:
    return bool(parsed["rows"]) and len(parsed["segments"]) > 0


def check_invariants(parsed: dict) -> tuple[bool, str]:
    rows = parsed["rows"]
    by_pid = {r["pid"]: r for r in rows}
    for r in rows:
        if r["arrival"] < 0 or r["burst"] <= 0:
            return False, "invalid input row"
        expected_turn = r["finish"] - r["arrival"]
        expected_wait = expected_turn - r["burst"]
        expected_resp = r["start"] - r["arrival"]
        if r["finish"] <= r["start"]:
            return False, "finish <= start"
        if r["turnaround"] != expected_turn:
            return False, "turnaround mismatch"
        if r["waiting"] != expected_wait:
            return False, "waiting mismatch"
        if r["response"] != expected_resp:
            return False, "response mismatch"
        if r["response"] < 0:
            return False, "negative response"
    n = len(rows)
    for key, field in (
        ("AVG_WAITING", "waiting"),
        ("AVG_TURNAROUND", "turnaround"),
        ("AVG_RESPONSE", "response"),
    ):
        expected = sum(r[field] for r in rows) / n
        if abs(parsed["averages"][key] - expected) > 0.011:
            return False, f"{key} mismatch"
    segments = sorted(parsed["segments"], key=lambda item: (item[1], item[2]))
    if not segments or segments[0][1] != 0:
        return False, "gantt does not start at 0"
    cursor = 0
    merged: list[tuple[str, int, int]] = []
    for label, start, end in segments:
        if start != cursor:
            return False, "gantt gap or overlap"
        if merged and merged[-1][0] == label:
            merged[-1] = (label, merged[-1][1], end)
        else:
            merged.append((label, start, end))
        cursor = end
    if cursor != max(r["finish"] for r in rows):
        return False, "gantt does not end at max finish"
    durations: dict[str, int] = {}
    first_start: dict[str, int] = {}
    last_end: dict[str, int] = {}
    known = set(by_pid)
    for label, start, end in merged:
        if label == "IDLE":
            continue
        if label not in known:
            return False, "gantt unknown pid"
        durations[label] = durations.get(label, 0) + (end - start)
        first_start[label] = min(first_start.get(label, start), start)
        last_end[label] = max(last_end.get(label, end), end)
    for r in rows:
        if durations.get(r["pid"]) != r["burst"]:
            return False, "gantt duration mismatch"
        if first_start.get(r["pid"]) != r["start"]:
            return False, "gantt first start mismatch"
        if last_end.get(r["pid"]) != r["finish"]:
            return False, "gantt last finish mismatch"
    return True, ""


def parse_banker_state(text: str) -> tuple[int, int, list[int], list[list[int]], list[list[int]]]:
    tokens = text.split()
    if len(tokens) < 2:
        raise ValueError("missing banker header")
    n = int(tokens[0])
    m = int(tokens[1])
    if n <= 0 or m <= 0 or n > 1000 or m > 64:
        raise ValueError("invalid banker dimensions")
    expected = 2 + m + 2 * n * m
    if len(tokens) != expected:
        raise ValueError("invalid banker input size")
    pos = 2
    available = [int(item) for item in tokens[pos : pos + m]]
    pos += m
    allocation: list[list[int]] = []
    for _ in range(n):
        allocation.append([int(item) for item in tokens[pos : pos + m]])
        pos += m
    maximum: list[list[int]] = []
    for _ in range(n):
        maximum.append([int(item) for item in tokens[pos : pos + m]])
        pos += m
    need: list[list[int]] = []
    for i in range(n):
        row = []
        for j in range(m):
            value = maximum[i][j] - allocation[i][j]
            if value < 0:
                raise ValueError("max is smaller than allocation")
            row.append(value)
        need.append(row)
    if any(value < 0 for value in available):
        raise ValueError("negative available resources")
    if any(value < 0 for row in allocation for value in row):
        raise ValueError("negative allocation")
    return n, m, available, allocation, need


def find_banker_sequence(
    n: int,
    m: int,
    available: list[int],
    allocation: list[list[int]],
    need: list[list[int]],
) -> list[int] | None:
    work = list(available)
    finished = [False] * n
    sequence: list[int] = []
    for _ in range(n):
        found = False
        for i in range(n):
            if finished[i]:
                continue
            if all(need[i][j] <= work[j] for j in range(m)):
                finished[i] = True
                sequence.append(i)
                for j in range(m):
                    work[j] += allocation[i][j]
                found = True
        if not found:
            break
    return sequence if len(sequence) == n else None


def verify_banker_sequence(
    n: int,
    m: int,
    available: list[int],
    allocation: list[list[int]],
    need: list[list[int]],
    sequence: list[int],
) -> bool:
    if len(sequence) != n or sorted(sequence) != list(range(n)):
        return False
    work = list(available)
    for pid in sequence:
        if pid < 0 or pid >= n:
            return False
        if not all(need[pid][j] <= work[j] for j in range(m)):
            return False
        for j in range(m):
            work[j] += allocation[pid][j]
    return True


def banker_request_decision(
    n: int,
    m: int,
    available: list[int],
    allocation: list[list[int]],
    need: list[list[int]],
    pid: int,
    request: list[int],
) -> str:
    if pid < 0 or pid >= n:
        return "INVALID_PID"
    if len(request) != m or any(value < 0 for value in request):
        return "INVALID_VECTOR"
    if any(request[j] > need[pid][j] for j in range(m)):
        return "NEED_EXCEEDED"
    if any(request[j] > available[j] for j in range(m)):
        return "AVAILABLE_EXCEEDED"
    new_available = [available[j] - request[j] for j in range(m)]
    new_allocation = [row[:] for row in allocation]
    new_need = [row[:] for row in need]
    for j in range(m):
        new_allocation[pid][j] += request[j]
        new_need[pid][j] -= request[j]
    if find_banker_sequence(n, m, new_available, new_allocation, new_need) is None:
        return "UNSAFE"
    return "GRANTED"


def check_banker_semantic(
    binary: Path,
    input_text: str,
    config: dict,
    timeout: int,
    cwd: Path,
) -> tuple[bool, str]:
    n, m, available, allocation, need = parse_banker_state(input_text)
    mode = str(config.get("mode", "safety"))
    if mode == "safety":
        rc, stdout, _stderr, timed_out = run_command([str(binary)], input_text, timeout, cwd)
        if timed_out or rc != 0:
            return False, "program timeout" if timed_out else "program exited non-zero"
        lines = [line.strip() for line in stdout.replace("\r\n", "\n").replace("\r", "\n").split("\n") if line.strip()]
        if not lines:
            return False, "empty banker output"
        expected = find_banker_sequence(n, m, available, allocation, need)
        if lines[0] == "UNSAFE":
            return (expected is None), "" if expected is None else "expected SAFE"
        if lines[0] != "SAFE":
            return False, "bad safety status"
        if expected is None:
            return False, "expected UNSAFE"
        if len(lines) < 2:
            return False, "missing safety sequence"
        try:
            sequence = [int(item) for item in lines[1].split()]
        except ValueError:
            return False, "invalid safety sequence"
        if not verify_banker_sequence(n, m, available, allocation, need, sequence):
            return False, "unsafe or invalid sequence"
        return True, ""
    if mode == "request":
        raw_request = config.get("request")
        if not isinstance(raw_request, list) or not raw_request:
            raise ValueError("request config missing")
        try:
            pid = int(raw_request[0])
            request = [int(item) for item in raw_request[1:]]
        except (TypeError, ValueError):
            raise ValueError("invalid request config")
        decision = banker_request_decision(n, m, available, allocation, need, pid, request)
        argv = [str(binary), "request", str(pid)] + [str(item) for item in request]
        rc, stdout, _stderr, timed_out = run_command(argv, input_text, timeout, cwd)
        if timed_out or rc != 0:
            return False, "program timeout" if timed_out else "program exited non-zero"
        lines = [line.strip() for line in stdout.replace("\r\n", "\n").replace("\r", "\n").split("\n") if line.strip()]
        if not lines:
            return False, "empty banker output"
        tokens = lines[0].split()
        if decision == "GRANTED":
            if tokens != ["GRANTED"]:
                return False, "expected GRANTED"
            return True, ""
        if tokens != ["DENIED", decision]:
            return False, f"expected DENIED {decision}"
        return True, ""
    raise ValueError("unknown semantic mode")


def scale_points(cases: list[dict], version_max: int, effective_max: int) -> list[int]:
    points = [int(c.get("points", 0)) for c in cases]
    if sum(points) != version_max:
        fail_platform("version_points_mismatch")
    if effective_max == version_max:
        return points
    base = [(p * effective_max) // version_max for p in points]
    remainders = [(p * effective_max) % version_max for p in points]
    remaining = effective_max - sum(base)
    order = sorted(
        range(len(cases)),
        key=lambda i: (-remainders[i], int(cases[i].get("ordinal", i)), str(cases[i].get("test_id", ""))),
    )
    for i in order[:remaining]:
        base[i] += 1
    return base


def run_command(argv: list[str], input_text: str, timeout: int, cwd: Path) -> tuple[int, str, str, bool]:
    try:
        result = subprocess.run(
            argv,
            input=input_text,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=_student_env(),
            **_student_credentials(),
        )
        return result.returncode, result.stdout, result.stderr, False
    except subprocess.TimeoutExpired:
        return 124, "", "timeout", True
    except FileNotFoundError:
        return 127, "", "command not found", False


def sanitize_build_output(text: str) -> str:
    text = text.replace(str(BUILD) + "/", "").replace(str(BUILD) + "\\", "")
    text = text.replace(str(WORK) + "/", "").replace(str(LAB) + "/", "")
    return text[:4096]


def prepare_work_dirs() -> None:
    """Create extraction/build directories with the extraction owner correct.

    The archive contains a ``./`` entry targeting the extraction directory
    itself.  When tar runs as the student UID, that entry requires chmod/utime
    on the directory; a root-owned /work/submission therefore made extraction
    fail with ``snapshot_extract_failed``.  Give that directory to the student
    before extracting.  The grader container needs CAP_CHOWN for this step.
    """
    SUBMISSION.mkdir(parents=True, exist_ok=True)
    BUILD.mkdir(parents=True, exist_ok=True)
    if DROP_STUDENT_PRIVS:
        # Root owns the freshly-created directory, so chmod first (CAP_FOWNER
        # is deliberately not granted), then hand it to the student UID.
        os.chmod(SUBMISSION, 0o777)
        os.chown(SUBMISSION, STUDENT_UID, STUDENT_GID)


def prepare_build(manifest: dict) -> tuple[bool, str, Path]:
    if not SNAPSHOT.exists():
        fail_platform("snapshot_missing")
    if not LAB.exists():
        fail_platform("question_package_missing")
    for required in ("gcc", "make", "tar", "zstd"):
        if not shutil.which(required):
            fail_platform("toolchain_missing_" + required)
    prepare_work_dirs()
    # Extract as the unprivileged student UID so a malicious archive cannot
    # write as root. The agent already normalises the snapshot, but this is a
    # second line of defence for the grader container itself.
    extract = subprocess.run(
        [
            "tar",
            "--zstd",
            "--no-same-owner",
            "--no-same-permissions",
            "--mode=u+rwX,go+rX",
            "-xf",
            str(SNAPSHOT),
            "-C",
            str(SUBMISSION),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        env=_student_env(),
        **_student_credentials(),
    )
    if extract.returncode != 0:
        fail_platform("snapshot_extract_failed")
    if _contains_symlink(SUBMISSION):
        return False, "symlinks are not allowed in submission", BUILD
    if PUBLIC.exists():
        shutil.copytree(PUBLIC, BUILD, dirs_exist_ok=True)
    student_may_change_makefile = bool(manifest.get("build", {}).get("student_may_change_makefile", False))
    binary_name = str(manifest.get("build", {}).get("binary", "sched"))
    artifact = manifest.get("artifact") or {}
    include_patterns = [str(pattern) for pattern in artifact.get("include", []) if pattern]
    max_artifact_bytes = int(artifact.get("max_mb", 5) or 5) * 1024 * 1024
    artifact_bytes = 0
    for root, dirs, files in os.walk(SUBMISSION):
        dirs[:] = [d for d in dirs if d not in {".git"}]
        for filename in files:
            source = Path(root) / filename
            rel = source.relative_to(SUBMISSION)
            # GNU make gives GNUmakefile/makefile priority over Makefile.
            # Skipping only "Makefile" would let a student replace the trusted
            # build rules with a file named GNUmakefile or makefile.
            if source.name in MAKEFILE_VARIANTS and not student_may_change_makefile:
                continue
            if rel.as_posix() in {binary_name, binary_name + ".exe"}:
                continue
            if include_patterns and source.name not in MAKEFILE_VARIANTS:
                if not any(rel.match(pattern) for pattern in include_patterns):
                    continue
            artifact_bytes += source.stat().st_size
            if artifact_bytes > max_artifact_bytes:
                return False, "submission artifact exceeds artifact.max_mb", BUILD
            destination = BUILD / rel
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
    for stale in (BUILD / binary_name, BUILD / (binary_name + ".exe")):
        stale.unlink(missing_ok=True)
    hidden_overlay = manifest.get("build", {}).get("hidden_overlay", []) or []
    if not isinstance(hidden_overlay, list):
        fail_platform("invalid_hidden_overlay")
    for item in hidden_overlay:
        if not isinstance(item, dict) or not item.get("source") or not item.get("target"):
            fail_platform("invalid_hidden_overlay")
        source = safe_path(PRIVATE, str(item["source"]))
        if not source.is_file():
            fail_platform("hidden_overlay_missing")
        target_text = str(item["target"])
        if target_text.startswith("/") or ".." in Path(target_text).parts:
            fail_platform("invalid_hidden_overlay")
        target = (BUILD / target_text).resolve()
        try:
            target.relative_to(BUILD.resolve())
        except ValueError:
            fail_platform("invalid_hidden_overlay")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    _allow_student_writes(BUILD)
    cmd = manifest.get("build", {}).get("cmd", ["make"])
    if not isinstance(cmd, list) or not cmd:
        fail_platform("invalid_build_command")
    timeout = int(manifest.get("build", {}).get("timeout_s", 120))
    try:
        result = subprocess.run(
            cmd,
            cwd=str(BUILD),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=_student_env(),
            **_student_credentials(),
        )
    except subprocess.TimeoutExpired:
        return False, "build timeout", BUILD
    except FileNotFoundError:
        fail_platform("toolchain_missing_build_tool")
    binary = BUILD / binary_name
    if not binary.exists() and (BUILD / (binary_name + ".exe")).exists():
        binary = BUILD / (binary_name + ".exe")
    if result.returncode != 0:
        message = sanitize_build_output((result.stdout or "") + "\n" + (result.stderr or ""))
        return False, message or "build failed", BUILD
    if not binary.exists() or not _student_can_execute(binary):
        return False, f"build succeeded but binary '{binary_name}' is missing", BUILD
    return True, "", BUILD


def main() -> None:
    try:
        manifest = yaml.safe_load((LAB / "question.yaml").read_text(encoding="utf-8"))
    except Exception:
        fail_platform("manifest_invalid")
    version_max = int(manifest.get("max_score", 0))
    if version_max <= 0 or MAX_SCORE <= 0:
        fail_platform("invalid_max_score")
    validations = manifest.get("validations", [])
    if not isinstance(validations, list) or not validations:
        fail_platform("no_validations")
    for index, case in enumerate(validations):
        case.setdefault("ordinal", index)
        case.setdefault("test_id", case.get("id", f"case_{index}"))
    effective_points = scale_points(validations, version_max, MAX_SCORE)
    partial_credit = bool(manifest.get("partial_credit", True))
    build_ok, build_message, build_dir = prepare_build(manifest)
    binary_name = str(manifest.get("build", {}).get("binary", "sched"))
    binary = BUILD / binary_name
    if not binary.exists() and (BUILD / (binary_name + ".exe")).exists():
        binary = BUILD / (binary_name + ".exe")
    tests: list[dict] = []
    status_by_id: dict[str, str] = {}
    for index, case in enumerate(validations):
        test_id = str(case.get("test_id"))
        layer = str(case.get("layer", "L0"))
        max_points = effective_points[index]
        config = case.get("config") or {}
        dependencies = [str(item) for item in (case.get("dependencies") or [])]
        if any(status_by_id.get(dependency) != "pass" for dependency in dependencies):
            tests.append(
                {
                    "test_id": test_id,
                    "kind": "validation",
                    "layer": layer,
                    "status": "blocked",
                    "points": 0,
                    "max_points": max_points,
                    "message": "dependency failed",
                    "detail": {},
                }
            )
            status_by_id[test_id] = "blocked"
            continue
        if config.get("check") == "build" or test_id == "build":
            tests.append(
                {
                    "test_id": test_id,
                    "kind": "validation",
                    "layer": layer,
                    "status": "pass" if build_ok else "fail",
                    "points": max_points if build_ok else 0,
                    "max_points": max_points,
                    "message": "" if build_ok else build_message,
                    "detail": {"kind": "build"},
                }
            )
            status_by_id[test_id] = "pass" if build_ok else "fail"
            continue
        if not build_ok:
            tests.append(
                {
                    "test_id": test_id,
                    "kind": "validation",
                    "layer": layer,
                    "status": "blocked",
                    "points": 0,
                    "max_points": max_points,
                    "message": "dependency failed",
                    "detail": {},
                }
            )
            status_by_id[test_id] = "blocked"
            continue
        timeout_ms = int(case.get("timeout_ms", 5000))
        timeout = max(1, timeout_ms // 1000)
        try:
            if config.get("check") == "format":
                input_file = case.get("input")
                if not input_file:
                    fail_platform("format_input_missing")
                input_text = safe_path(PRIVATE, input_file).read_text(encoding="utf-8")
                argv = case_argv(binary, config)
                rc, stdout, stderr, timed_out = run_command(argv, input_text, timeout, BUILD)
                if timed_out or rc != 0:
                    raise ValueError("format command failed")
                parsed = parse_output(stdout)
                ok = check_format(parsed)
                message = "" if ok else "format check failed"
            elif str(case.get("validator", "stdout")) == "semantic":
                if config.get("suite") != "banker_semantic":
                    fail_platform("unsupported_semantic_suite")
                input_file = case.get("input")
                if not input_file:
                    fail_platform("semantic_input_missing")
                input_text = safe_path(PRIVATE, input_file).read_text(encoding="utf-8")
                ok, message = check_banker_semantic(binary, input_text, config, timeout, BUILD)
            elif str(case.get("validator", "stdout")) == "invariant":
                suite = str(config.get("suite") or "")
                if suite not in {"page_invariants", "sched_invariants"}:
                    fail_platform("unsupported_invariant_suite")
                probes = config.get("probes", []) or []
                if not probes:
                    # An invariant case without probes would otherwise pass
                    # silently and award its points without checking anything.
                    fail_platform("invariant_probe_missing")
                if suite == "page_invariants":
                    ok = True
                    message = ""
                    for probe in probes:
                        input_file = probe.get("input")
                        if not input_file:
                            ok = False
                            message = "invariant input missing"
                            break
                        input_text = safe_path(PRIVATE, input_file).read_text(encoding="utf-8")
                        argv = case_argv(binary, probe)
                        rc, stdout, stderr, timed_out = run_command(argv, input_text, timeout, BUILD)
                        if timed_out or rc != 0:
                            ok = False
                            message = "page invariant probe failed"
                            break
                        try:
                            frames_count, n, _pages = parse_page_input(input_text)
                            parsed = parse_page_output(stdout)
                            ok, message = check_page_invariants(parsed, n, frames_count)
                        except (ValueError, KeyError, IndexError) as exc:
                            ok = False
                            message = f"page invariant parse failed: {exc}"
                        if not ok:
                            break
                else:
                    ok = True
                    message = ""
                    for probe in probes:
                        policy = str(probe.get("policy", "FCFS"))
                        input_file = probe.get("input")
                        if not input_file:
                            ok = False
                            message = "invariant input missing"
                            break
                        input_text = safe_path(PRIVATE, input_file).read_text(encoding="utf-8")
                        argv = case_argv(binary, probe)
                        rc, stdout, stderr, timed_out = run_command(argv, input_text, timeout, BUILD)
                        if timed_out or rc != 0:
                            ok = False
                            message = f"invariant probe failed ({policy})"
                            break
                        parsed = parse_output(stdout)
                        ok, message = check_invariants(parsed)
                        if not ok:
                            message = f"{policy}: {message}"
                            break
            else:
                input_file = case.get("input")
                expected_file = case.get("expected")
                nonce_enabled = bool(config.get("nonce", False))
                if not nonce_enabled and not expected_file:
                    fail_platform("validation_asset_missing")
                input_text = safe_path(PRIVATE, input_file).read_text(encoding="utf-8") if input_file else ""
                if nonce_enabled:
                    # The harness reads this per-run marker from stdin before
                    # calling student code and prints it only after its checks.
                    # A submission that prints PASS and exits early cannot know
                    # the marker, so stdout comparison no longer accepts it.
                    marker = secrets.token_urlsafe(24)
                    input_text = marker + "\n" + input_text
                    expected = f"PASS {marker}\n"
                else:
                    expected = safe_path(PRIVATE, expected_file).read_text(encoding="utf-8")
                argv = case_argv(binary, config)
                rc, stdout, stderr, timed_out = run_command(argv, input_text, timeout, BUILD)
                if timed_out or rc != 0:
                    ok = False
                    message = "program timeout" if timed_out else "program exited non-zero"
                else:
                    ok = normalize(stdout) == normalize(expected)
                    message = "" if ok else "output mismatch"
            tests.append(
                {
                    "test_id": test_id,
                    "kind": "validation",
                    "layer": layer,
                    "status": "pass" if ok else "fail",
                    "points": max_points if ok else 0,
                    "max_points": max_points,
                    "message": message,
                    "detail": {},
                }
            )
            status_by_id[test_id] = "pass" if ok else "fail"
        except (ValueError, OSError) as exc:
            tests.append(
                {
                    "test_id": test_id,
                    "kind": "validation",
                    "layer": layer,
                    "status": "fail",
                    "points": 0,
                    "max_points": max_points,
                    "message": str(exc)[:300],
                    "detail": {},
                }
            )
            status_by_id[test_id] = "fail"
    if not partial_credit and not all(t["status"] == "pass" for t in tests):
        for t in tests:
            t["points"] = 0
    score = sum(t["points"] for t in tests)
    by_layer: dict[str, int] = {}
    for t in tests:
        by_layer[t["layer"]] = by_layer.get(t["layer"], 0) + t["points"]
    emit(
        {
            "schema_version": "2.0",
            "status": "done",
            "error_kind": None,
            "max_score": MAX_SCORE,
            "score": score,
            "by_layer": by_layer,
            "tests": tests,
            **_result_identity(),
        }
    )


if __name__ == "__main__":
    main()
