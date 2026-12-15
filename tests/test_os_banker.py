import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))
QUESTION = ROOT / "questions" / "os-banker"
PRIVATE = QUESTION / "private"
GRADER = ROOT / "services" / "grader" / "grade.py"
HAS_PRIVATE = PRIVATE.exists()


def run_grader(work: Path, snapshot: Path, max_score: int = 100) -> dict:
    env = {
        **os.environ,
        "WORK_DIR": str(work / "gradework"),
        "LAB_PATH": str(QUESTION),
        "SNAPSHOT_PATH": str(snapshot),
        "MAX_SCORE": str(max_score),
    }
    result = subprocess.run(
        [sys.executable, str(GRADER)],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def snapshot_with(work: Path, files: dict[str, str]) -> Path:
    ws = work / "ws"
    shutil.copytree(QUESTION / "public", ws)
    for name, content in files.items():
        (ws / name).write_text(content, encoding="utf-8")
    snapshot = work / "snapshot.tar.zst"
    subprocess.run(["tar", "--zstd", "-cf", str(snapshot), "-C", str(ws), "."], check=True)
    return snapshot


@pytest.mark.skipif(not HAS_PRIVATE, reason="private question assets are server-only")
def test_banker_package_manifest_is_valid():
    from app.question_import import _prepare_package

    prepared = _prepare_package(QUESTION)
    assert prepared["question_id"] == "os-banker"
    assert prepared["max_score"] == 100
    assert sum(item["points"] for item in prepared["validations"]) == 100
    assert sum(item["points"] for item in prepared["samples"]) == 0
    assert any(item["validator"] == "semantic" for item in prepared["validations"])


@pytest.mark.skipif(shutil.which("gcc") is None, reason="gcc not installed")
@pytest.mark.skipif(not HAS_PRIVATE, reason="private question assets are server-only")
def test_banker_reference_full_score():
    source = (PRIVATE / "reference" / "banker.c").read_text(encoding="utf-8")
    for max_score in (100, 50):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            snapshot = snapshot_with(work, {"main.c": source})
            data = run_grader(work, snapshot, max_score=max_score)
            assert data["status"] == "done"
            assert data["score"] == max_score
            assert sum(t["points"] for t in data["tests"]) == max_score
            assert sum(t["max_points"] for t in data["tests"]) == max_score
            assert all(t["status"] == "pass" for t in data["tests"])


@pytest.mark.skipif(shutil.which("gcc") is None, reason="gcc not installed")
@pytest.mark.skipif(not HAS_PRIVATE, reason="private question assets are server-only")
def test_banker_starter_only_build_points():
    starter = (QUESTION / "public" / "main.c").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        snapshot = snapshot_with(work, {"main.c": starter})
        data = run_grader(work, snapshot, max_score=100)
        assert data["status"] == "done"
        assert data["score"] == 10
