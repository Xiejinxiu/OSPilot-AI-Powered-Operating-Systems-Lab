import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
QUESTION = ROOT / "questions" / "os-sched"
GRADER = ROOT / "services" / "grader" / "grade.py"
PRIVATE = QUESTION / "private"
HAS_PRIVATE = PRIVATE.exists()
sys.path.insert(0, str(ROOT / "services" / "api"))


def load_solver():
    spec = importlib.util.spec_from_file_location("os_sched_solver", QUESTION / "private" / "generator" / "solve.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.skipif(not HAS_PRIVATE, reason="private question assets are server-only")
@pytest.mark.parametrize(
    "name,policy,quantum",
    [("fcfs", "FCFS", None), ("sjf", "SJF", None), ("srtf", "SRTF", None), ("rr", "RR", 2), ("prio", "PRIO", None)],
)
def test_python_solver_matches_committed_expected(name, policy, quantum):
    solver = load_solver()
    inp = (QUESTION / "private" / "validations" / f"{name}.in").read_text(encoding="utf-8")
    expected = (QUESTION / "private" / "validations" / f"{name}.out").read_text(encoding="utf-8")
    assert solver.solve(inp, policy, quantum) == expected


def test_assignment_window_allows_existing_session_after_due():
    from fastapi import HTTPException

    from app.main import check_assignment_open
    from app.models import Assignment

    now = datetime.now(timezone.utc)
    assignment = Assignment(
        opens_at=now - timedelta(hours=1),
        due_at=now - timedelta(seconds=1),
    )
    with pytest.raises(HTTPException) as exc:
        check_assignment_open(assignment)
    assert exc.value.status_code == 403
    check_assignment_open(assignment, allow_closed=True)


def test_assignment_window_still_blocks_before_open():
    from fastapi import HTTPException

    from app.main import check_assignment_open
    from app.models import Assignment

    now = datetime.now(timezone.utc)
    assignment = Assignment(
        opens_at=now + timedelta(minutes=5),
        due_at=now + timedelta(days=1),
    )
    with pytest.raises(HTTPException) as exc:
        check_assignment_open(assignment, allow_closed=True)
    assert exc.value.status_code == 403


def test_schedule_request_supports_partial_fields():
    from app.main import AssignmentQuestionUpdateRequest, ScheduleRequest

    request = ScheduleRequest.model_validate({"dueAt": "2027-01-14T12:33:02+00:00"})
    assert request.opens_at is None
    assert request.due_at is not None
    assert "due_at" in request.model_fields_set
    assert "opens_at" not in request.model_fields_set
    update = AssignmentQuestionUpdateRequest.model_validate({"maxScore": 50})
    assert update.question_version_id is None
    assert update.max_score == 50


def make_minimal_question_package(root: Path, *, check_points: int = 5) -> Path:
    (root / "public").mkdir(parents=True, exist_ok=True)
    (root / "private").mkdir(parents=True, exist_ok=True)
    (root / "public" / "sample.in").write_text("sample in\n", encoding="utf-8")
    (root / "public" / "sample.out").write_text("sample out\n", encoding="utf-8")
    (root / "private" / "check.in").write_text("check in\n", encoding="utf-8")
    (root / "private" / "check.out").write_text("check out\n", encoding="utf-8")
    manifest = {
        "schema_version": "1.0",
        "id": "unit-q",
        "version": 1,
        "title": "Unit question",
        "family": "os-algo",
        "category": "unit",
        "env_profile": "cpp-toolchain",
        "build": {
            "cmd": ["make"],
            "binary": "unit",
            "timeout_s": 30,
            "student_may_change_makefile": False,
        },
        "artifact": {"include": ["*.c", "*.h"], "max_mb": 1},
        "max_score": 10,
        "partial_credit": True,
        "gdb_required": False,
        "samples": [
            {
                "id": "sample",
                "layer": "L2",
                "points": 0,
                "input": "sample.in",
                "expected": "sample.out",
                "validator": "stdout",
            }
        ],
        "validations": [
            {"id": "build", "layer": "L1", "points": 5, "validator": "stdout", "config": {"check": "build"}},
            {
                "id": "check",
                "layer": "L2",
                "points": check_points,
                "input": "check.in",
                "expected": "check.out",
                "validator": "stdout",
            },
        ],
    }
    (root / "question.yaml").write_text(json.dumps(manifest), encoding="utf-8")
    return root


def test_question_import_package_validation():
    from fastapi import HTTPException

    from app.question_import import _prepare_package

    with tempfile.TemporaryDirectory() as tmp:
        root = make_minimal_question_package(Path(tmp) / "unit-q")
        prepared = _prepare_package(root)
        assert prepared["question_id"] == "unit-q"
        assert prepared["max_score"] == 10
        assert sum(item["points"] for item in prepared["validations"]) == 10
    with tempfile.TemporaryDirectory() as tmp:
        root = make_minimal_question_package(Path(tmp) / "bad-q", check_points=4)
        with pytest.raises(HTTPException) as exc:
            _prepare_package(root)
        assert exc.value.status_code == 400
        assert "does not equal max_score" in str(exc.value.detail)


def test_assignment_request_models_accept_camel_case():
    from app.main import AssignmentCreateRequest, AssignmentQuestionAddRequest

    course_id = "00000000-0000-0000-0000-000000000001"
    create = AssignmentCreateRequest.model_validate({"courseId": course_id, "title": "New assignment"})
    assert str(create.course_id) == course_id
    assert create.title == "New assignment"
    add = AssignmentQuestionAddRequest.model_validate({
        "questionVersionId": "00000000-0000-0000-0000-000000000002",
        "maxScore": 80,
    })
    assert add.max_score == 80
    assert add.question_id is None


def test_question_import_rejects_zip_path_traversal():
    from fastapi import HTTPException

    from app.question_import import _extract_zip

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("../escape.txt", "nope")
    with tempfile.TemporaryDirectory() as tmp:
        with pytest.raises(HTTPException) as exc:
            _extract_zip(buffer.getvalue(), Path(tmp))
        assert exc.value.status_code == 400
        assert "unsafe zip entry" in str(exc.value.detail)
        assert not (Path(tmp).parent / "escape.txt").exists()


@pytest.mark.skipif(not HAS_PRIVATE, reason="private question assets are server-only")
def test_sample_expected_is_reproducible():
    solver = load_solver()
    inp = (QUESTION / "public" / "samples" / "fcfs.in").read_text(encoding="utf-8")
    expected = (QUESTION / "public" / "samples" / "fcfs.out").read_text(encoding="utf-8")
    assert solver.solve(inp, "FCFS") == expected


@pytest.mark.skipif(shutil.which("gcc") is None, reason="gcc not installed")
@pytest.mark.skipif(not HAS_PRIVATE, reason="private question assets are server-only")
@pytest.mark.parametrize(
    "name,policy,quantum",
    [("fcfs", "FCFS", None), ("sjf", "SJF", None), ("srtf", "SRTF", None), ("rr", "RR", 2), ("prio", "PRIO", None)],
)
def test_c_reference_matches_expected(name, policy, quantum):
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "sched"
        result = subprocess.run(
            ["gcc", "-std=c11", "-O2", str(QUESTION / "private" / "reference" / "sched.c"), "-o", str(exe)],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr
        inp = (QUESTION / "private" / "validations" / f"{name}.in").read_text(encoding="utf-8")
        argv = [str(exe), policy]
        if quantum is not None:
            argv.append(str(quantum))
        actual = subprocess.run(argv, input=inp, capture_output=True, text=True, timeout=10)
        assert actual.returncode == 0, actual.stderr
        expected = (QUESTION / "private" / "validations" / f"{name}.out").read_text(encoding="utf-8")
        assert actual.stdout.replace("\r\n", "\n") == expected


def make_snapshot(work: Path, source: str) -> Path:
    ws = work / "ws"
    shutil.copytree(QUESTION / "public", ws, dirs_exist_ok=True)
    (ws / "main.c").write_text(source, encoding="utf-8")
    snap = work / "snapshot.tar.zst"
    result = subprocess.run(
        ["tar", "--zstd", "-cf", str(snap), "-C", str(ws), "."],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    return snap


def run_grader(work: Path, snap: Path, max_score: int = 100) -> dict:
    env = {
        **os.environ,
        "WORK_DIR": str(work / "gradework"),
        "LAB_PATH": str(QUESTION),
        "SNAPSHOT_PATH": str(snap),
        "MAX_SCORE": str(max_score),
    }
    result = subprocess.run(
        [sys.executable, str(GRADER)],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.skipif(
    any(shutil.which(tool) is None for tool in ("gcc", "make", "tar", "zstd")),
    reason="toolchain not complete in this environment",
)
@pytest.mark.skipif(not HAS_PRIVATE, reason="private question assets are server-only")
def test_grader_reference_full_score_and_scaling():
    source = (QUESTION / "private" / "reference" / "sched.c").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        snap = make_snapshot(work, source)
        result = run_grader(work, snap, max_score=100)
        assert result["status"] == "done"
        assert result["score"] == 100
        assert sum(t["points"] for t in result["tests"]) == 100
        assert sum(t["max_points"] for t in result["tests"]) == 100
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        snap = make_snapshot(work, source)
        result = run_grader(work, snap, max_score=50)
        assert result["score"] == 50
        assert sum(t["max_points"] for t in result["tests"]) == 50


@pytest.mark.skipif(
    any(shutil.which(tool) is None for tool in ("gcc", "make", "tar", "zstd")),
    reason="toolchain not complete in this environment",
)
def test_grader_compile_error_is_student_done_with_visible_message():
    bad_source = "int main(void) { this is not valid C; }\n"
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        snap = make_snapshot(work, bad_source)
        result = run_grader(work, snap)
        assert result["status"] == "done"
        assert result["score"] == 0
        build = next(t for t in result["tests"] if t["test_id"] == "build")
        assert build["status"] == "fail"
        assert build["message"]
        assert all(t["status"] == "blocked" for t in result["tests"] if t["test_id"] != "build")
