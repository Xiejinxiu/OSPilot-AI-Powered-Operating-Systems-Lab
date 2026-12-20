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
QUESTION = ROOT / "questions" / "os-alloc"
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
def test_alloc_package_manifest_is_valid():
    from app.question_import import _prepare_package

    prepared = _prepare_package(QUESTION)
    assert prepared["question_id"] == "os-alloc"
    assert prepared["max_score"] == 100
    assert sum(item["points"] for item in prepared["validations"]) == 100


@pytest.mark.skipif(shutil.which("gcc") is None, reason="gcc not installed")
@pytest.mark.skipif(not HAS_PRIVATE, reason="private question assets are server-only")
def test_alloc_reference_with_public_harness():
    source = (PRIVATE / "reference" / "main.c").read_text(encoding="utf-8")
    trace = (PRIVATE / "validations" / "basic.in").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "main.c").write_text(source, encoding="utf-8")
        exe = work / "alloc"
        compiled = subprocess.run(
            [
                "gcc",
                "-std=c11",
                "-O2",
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
        result = subprocess.run([str(exe)], input=trace, capture_output=True, text=True, timeout=20)
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "PASS"


@pytest.mark.skipif(
    any(shutil.which(tool) is None for tool in TOOLCHAIN),
    reason="toolchain not complete in this environment",
)
@pytest.mark.skipif(not HAS_PRIVATE, reason="private question assets are server-only")
def test_alloc_grader_reference_full_score_and_scaling():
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
def test_alloc_hidden_harness_overrides_tampered_harness():
    starter = (QUESTION / "public" / "main.c").read_text(encoding="utf-8")
    tampered = """#include <stdio.h>
int main(void) { printf("PASS\\n"); return 0; }
"""
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        snapshot = snapshot_with(work, {"main.c": starter, "harness.c": tampered})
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
@pytest.mark.parametrize("makefile_name", ["GNUmakefile", "makefile"])
def test_alloc_ignores_student_makefile_variants(makefile_name):
    source = (PRIVATE / "reference" / "main.c").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        snapshot = snapshot_with(work, {"main.c": source, makefile_name: "all:\n\ttouch gnumake_was_used\n"})
        data = run_grader(work, snapshot)
        assert data["status"] == "done"
        assert data["score"] == 100
        assert not (work / "gradework" / "build" / "gnumake_was_used").exists()


@pytest.mark.skipif(
    any(shutil.which(tool) is None for tool in TOOLCHAIN),
    reason="toolchain not complete in this environment",
)
@pytest.mark.skipif(not HAS_PRIVATE, reason="private question assets are server-only")
def test_alloc_rejects_fake_pass_early_exit():
    source = """#include "alloc.h"
#include <stdio.h>
#include <stdlib.h>

void heap_init(void *base, size_t size) {
    (void)base;
    (void)size;
    printf("PASS\\n");
    fflush(stdout);
    exit(0);
}
void *my_malloc(size_t size) { (void)size; return NULL; }
void my_free(void *ptr) { (void)ptr; }
void *my_realloc(void *ptr, size_t size) { (void)ptr; (void)size; return NULL; }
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
def test_alloc_build_case_marks_its_detail():
    source = (PRIVATE / "reference" / "main.c").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        snapshot = snapshot_with(work, {"main.c": source})
        data = run_grader(work, snapshot)
        build = next(t for t in data["tests"] if t["test_id"] == "build")
        assert build["detail"] == {"kind": "build"}


@pytest.mark.skipif(
    any(shutil.which(tool) is None for tool in TOOLCHAIN),
    reason="toolchain not complete in this environment",
)
@pytest.mark.skipif(not HAS_PRIVATE, reason="private question assets are server-only")
def test_alloc_artifact_include_ignores_large_non_source_files():
    source = (PRIVATE / "reference" / "main.c").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        snapshot = snapshot_with(work, {"main.c": source, "notes.bin": "0" * (6 * 1024 * 1024)})
        data = run_grader(work, snapshot, max_score=100)
    assert data["status"] == "done"
    assert data["score"] == 100


@pytest.mark.skipif(
    any(shutil.which(tool) is None for tool in TOOLCHAIN),
    reason="toolchain not complete in this environment",
)
@pytest.mark.skipif(not HAS_PRIVATE, reason="private question assets are server-only")
def test_alloc_artifact_size_limit_rejects_large_included_files():
    source = (PRIVATE / "reference" / "main.c").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        snapshot = snapshot_with(work, {"main.c": source, "extra.c": "0" * (6 * 1024 * 1024)})
        data = run_grader(work, snapshot, max_score=100)
    assert data["status"] == "done"
    build = next(test for test in data["tests"] if test["test_id"] == "build")
    assert build["status"] == "fail"
    assert "artifact.max_mb" in build["message"]


@pytest.mark.skipif(
    any(shutil.which(tool) is None for tool in TOOLCHAIN),
    reason="toolchain not complete in this environment",
)
@pytest.mark.skipif(not HAS_PRIVATE, reason="private question assets are server-only")
def test_alloc_rejects_system_malloc_pointer():
    source = """#include "alloc.h"
#include <stdlib.h>

void heap_init(void *base, size_t size) { (void)base; (void)size; }
void *my_malloc(size_t size) { return malloc(size); }
void my_free(void *ptr) { free(ptr); }
void *my_realloc(void *ptr, size_t size) { return realloc(ptr, size); }
"""
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        snapshot = snapshot_with(work, {"main.c": source})
        data = run_grader(work, snapshot)
        assert data["status"] == "done"
        assert data["score"] == 10
        assert all(t["status"] == "fail" for t in data["tests"] if t["test_id"] != "build")
