import importlib.util
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load_grader():
    spec = importlib.util.spec_from_file_location("ospilot_grader", ROOT / "services" / "grader" / "grade.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_student_credentials_drop_to_student_uid(monkeypatch):
    grader = load_grader()
    monkeypatch.setattr(grader, "DROP_STUDENT_PRIVS", True)
    monkeypatch.setattr(grader, "STUDENT_UID", 1000)
    monkeypatch.setattr(grader, "STUDENT_GID", 1000)
    assert grader._student_credentials() == {"user": 1000, "group": 1000, "extra_groups": []}


def test_prepare_work_dirs_gives_submission_to_student(monkeypatch, tmp_path):
    grader = load_grader()
    submission = tmp_path / "submission"
    build = tmp_path / "build"
    monkeypatch.setattr(grader, "SUBMISSION", submission)
    monkeypatch.setattr(grader, "BUILD", build)
    monkeypatch.setattr(grader, "DROP_STUDENT_PRIVS", True)
    monkeypatch.setattr(grader, "STUDENT_UID", 1234)
    monkeypatch.setattr(grader, "STUDENT_GID", 1234)
    calls = []
    monkeypatch.setattr(
        grader.os,
        "chown",
        lambda path, uid, gid: calls.append((Path(path), uid, gid)),
        raising=False,
    )
    grader.prepare_work_dirs()
    assert submission.is_dir()
    assert build.is_dir()
    assert calls == [(submission, 1234, 1234)]


def test_student_environment_does_not_expose_grader_paths(monkeypatch):
    grader = load_grader()
    monkeypatch.setenv("LAB_PATH", "/root/lab")
    monkeypatch.setenv("SNAPSHOT_PATH", "/input/snapshot.tar.zst")
    env = grader._student_env()
    assert "LAB_PATH" not in env
    assert "SNAPSHOT_PATH" not in env
    assert env["HOME"]
    assert env["PATH"]


@pytest.mark.skipif(os.name == "nt", reason="symlink creation is not generally permitted on Windows")
def test_symlink_in_submission_is_detected(tmp_path):
    grader = load_grader()
    (tmp_path / "real.txt").write_text("x", encoding="utf-8")
    (tmp_path / "link.txt").symlink_to(tmp_path / "real.txt")
    assert grader._contains_symlink(tmp_path)
