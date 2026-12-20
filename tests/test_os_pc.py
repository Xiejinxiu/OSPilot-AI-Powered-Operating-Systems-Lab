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
QUESTION = ROOT / "questions" / "os-pc"
PRIVATE = QUESTION / "private"
GRADER = ROOT / "services" / "grader" / "grade.py"
HAS_PRIVATE = PRIVATE.exists()

TOOLCHAIN = ("gcc", "make", "tar", "zstd")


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
def test_pc_package_manifest_is_valid():
    from app.question_import import _prepare_package

    prepared = _prepare_package(QUESTION)
    assert prepared["question_id"] == "os-pc"
    assert prepared["max_score"] == 100
    assert sum(item["points"] for item in prepared["validations"]) == 100


@pytest.mark.skipif(shutil.which("gcc") is None, reason="gcc not installed")
@pytest.mark.skipif(not HAS_PRIVATE, reason="private question assets are server-only")
def test_pc_reference_with_public_harness():
    source = (PRIVATE / "reference" / "main.c").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "main.c").write_text(source, encoding="utf-8")
        exe = work / "pc"
        compiled = subprocess.run(
            [
                "gcc",
                "-std=c11",
                "-O2",
                "-pthread",
                "-D_POSIX_C_SOURCE=200809L",
                "-I",
                str(QUESTION / "public"),
                str(work / "main.c"),
                str(QUESTION / "public" / "harness.c"),
                "-o",
                str(exe),
            ],
            capture_output=True,
            text=True,
        )
        assert compiled.returncode == 0, compiled.stderr
        for args in (("4", "1", "1", "50"), ("1", "2", "2", "100"), ("8", "3", "2", "200")):
            result = subprocess.run([str(exe), *args], capture_output=True, text=True, timeout=20)
            assert result.returncode == 0, result.stderr
            assert result.stdout.strip() == "PASS"


@pytest.mark.skipif(
    any(shutil.which(tool) is None for tool in TOOLCHAIN),
    reason="toolchain not complete in this environment",
)
@pytest.mark.skipif(not HAS_PRIVATE, reason="private question assets are server-only")
def test_pc_grader_reference_full_score_and_scaling():
    source = (PRIVATE / "reference" / "main.c").read_text(encoding="utf-8")
    for max_score in (100, 50):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            snapshot = snapshot_with(work, {"main.c": source})
            data = run_grader(work, snapshot, max_score)
            assert data["status"] == "done"
            assert data["score"] == max_score
            assert sum(t["points"] for t in data["tests"]) == max_score
            assert sum(t["max_points"] for t in data["tests"]) == max_score


@pytest.mark.skipif(
    any(shutil.which(tool) is None for tool in TOOLCHAIN),
    reason="toolchain not complete in this environment",
)
@pytest.mark.skipif(not HAS_PRIVATE, reason="private question assets are server-only")
def test_pc_rejects_fake_pass_early_exit():
    source = """#include "pc.h"
#include <stdio.h>
#include <stdlib.h>

int pc_put(const pc_item *item) {
    (void)item;
    printf("PASS\\n");
    fflush(stdout);
    exit(0);
}
int pc_get(pc_item *item) {
    (void)item;
    return -1;
}
"""
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        snapshot = snapshot_with(work, {"main.c": source})
        data = run_grader(work, snapshot)
        assert data["status"] == "done"
        assert data["score"] == 10
        assert next(t for t in data["tests"] if t["test_id"] == "build")["status"] == "pass"
        assert all(t["status"] == "fail" for t in data["tests"] if t["test_id"] != "build")


@pytest.mark.skipif(
    any(shutil.which(tool) is None for tool in TOOLCHAIN),
    reason="toolchain not complete in this environment",
)
@pytest.mark.skipif(not HAS_PRIVATE, reason="private question assets are server-only")
def test_pc_hidden_harness_overrides_tampered_harness():
    starter = (QUESTION / "public" / "main.c").read_text(encoding="utf-8")
    tampered = """#include "pc.h"
#include <stdio.h>
int pc_buffer_capacity(void) { return 1; }
void pc_storage_write(int index, const pc_item *item) { (void)index; (void)item; }
void pc_storage_read(int index, pc_item *item) { (void)index; (void)item; }
int main(int argc, char **argv) { (void)argc; (void)argv; printf("PASS\\n"); return 0; }
"""
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        snapshot = snapshot_with(work, {"main.c": starter, "harness.c": tampered})
        data = run_grader(work, snapshot)
        assert data["status"] == "done"
        assert data["score"] == 10
        assert next(t for t in data["tests"] if t["test_id"] == "build")["status"] == "pass"
        assert all(t["status"] == "fail" for t in data["tests"] if t["test_id"] != "build")
