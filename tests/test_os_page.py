import importlib.util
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
QUESTION = ROOT / "questions" / "os-page"
PRIVATE = QUESTION / "private"
GRADER = ROOT / "services" / "grader" / "grade.py"
HAS_PRIVATE = PRIVATE.exists()

CASES = {
    "fifo": "FIFO",
    "lru": "LRU",
    "opt": "OPT",
    "clock": "CLOCK",
    "all_hit": "FIFO",
    "all_fault": "FIFO",
    "frames_gt_n": "FIFO",
    "opt_tie": "OPT",
    "clock_wrap": "CLOCK",
}


def load_solver():
    spec = importlib.util.spec_from_file_location("os_page_solver", QUESTION / "private" / "generator" / "solve.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.skipif(not HAS_PRIVATE, reason="private question assets are server-only")
def test_page_package_manifest_is_valid():
    from app.question_import import _prepare_package

    prepared = _prepare_package(QUESTION)
    assert prepared["question_id"] == "os-page"
    assert prepared["max_score"] == 100
    assert sum(item["points"] for item in prepared["validations"]) == 100


@pytest.mark.skipif(not HAS_PRIVATE, reason="private question assets are server-only")
@pytest.mark.parametrize("name,policy", sorted(CASES.items()))
def test_page_python_solver_matches_expected(name, policy):
    solver = load_solver()
    inp = (PRIVATE / "validations" / f"{name}.in").read_text(encoding="utf-8")
    expected = (PRIVATE / "validations" / f"{name}.out").read_text(encoding="utf-8")
    frames, pages = solver._parse(inp)
    assert solver.simulate(frames, pages, policy) == expected


@pytest.mark.skipif(shutil.which("gcc") is None, reason="gcc not installed")
@pytest.mark.skipif(not HAS_PRIVATE, reason="private question assets are server-only")
@pytest.mark.parametrize("name,policy", sorted(CASES.items()))
def test_page_c_reference_matches_expected(name, policy):
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "pager"
        result = subprocess.run(
            ["gcc", "-std=c11", "-O2", str(PRIVATE / "reference" / "pager.c"), "-o", str(exe)],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr
        inp = (PRIVATE / "validations" / f"{name}.in").read_text(encoding="utf-8")
        actual = subprocess.run([str(exe), policy], input=inp, capture_output=True, text=True, timeout=10)
        assert actual.returncode == 0, actual.stderr
        expected = (PRIVATE / "validations" / f"{name}.out").read_text(encoding="utf-8")
        assert actual.stdout.replace("\r\n", "\n") == expected


@pytest.mark.skipif(
    any(shutil.which(tool) is None for tool in ("gcc", "make", "tar", "zstd")),
    reason="toolchain not complete in this environment",
)
@pytest.mark.skipif(not HAS_PRIVATE, reason="private question assets are server-only")
def test_page_grader_reference_full_score_and_scaling():
    source = (PRIVATE / "reference" / "pager.c").read_text(encoding="utf-8")
    for max_score in (100, 50):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            ws = work / "ws"
            shutil.copytree(QUESTION / "public", ws)
            (ws / "main.c").write_text(source, encoding="utf-8")
            snap = work / "snapshot.tar.zst"
            subprocess.run(["tar", "--zstd", "-cf", str(snap), "-C", str(ws), "."], check=True)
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
            data = json.loads(result.stdout)
            assert data["status"] == "done"
            assert data["score"] == max_score
            assert sum(t["points"] for t in data["tests"]) == max_score
            assert sum(t["max_points"] for t in data["tests"]) == max_score
