import sys
import uuid
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))

from fastapi import BackgroundTasks, HTTPException  # noqa: E402

import app.modules.questions.router as questions_router  # noqa: E402


def _package(base: Path, slug: str) -> Path:
    package = base / "pkg"
    (package / "public").mkdir(parents=True)
    (package / "private" / "reference").mkdir(parents=True)
    (package / "question.yaml").write_text(f"id: {slug}\nversion: 2\n", encoding="utf-8")
    (package / "public" / "main.c").write_text("int main(){return 0;}\n", encoding="utf-8")
    (package / "private" / "reference" / "sched.c").write_text("reference\n", encoding="utf-8")
    (package / "__pycache__").mkdir()
    (package / "__pycache__" / "x.pyc").write_text("x", encoding="utf-8")
    return package


class _DB:
    def commit(self) -> None:
        pass


def _export(monkeypatch, labs_root: Path, package: Path, slug: str):
    question = SimpleNamespace(id=uuid.uuid4(), slug=slug)
    version = SimpleNamespace(id=uuid.uuid4(), package_path=str(package), version=2)
    monkeypatch.setattr(questions_router, "_require_question_version", lambda db, qid, v: (question, version))
    monkeypatch.setattr(questions_router.settings, "labs_root", str(labs_root))
    calls: list[str] = []
    monkeypatch.setattr(questions_router, "audit", lambda *args, **kwargs: calls.append(args[2]))
    response = questions_router.export_question_version_package(
        question_id=question.id,
        version=2,
        background_tasks=BackgroundTasks(),
        user=SimpleNamespace(id=uuid.uuid4()),
        db=_DB(),
    )
    return response, calls


def test_question_export_zip_contains_package_and_is_audited(tmp_path, monkeypatch):
    labs_root = tmp_path / "labs"
    package = _package(labs_root, "os-sched")
    response, calls = _export(monkeypatch, labs_root, package, "os-sched")
    try:
        with zipfile.ZipFile(response.path) as archive:
            names = sorted(archive.namelist())
        assert names == [
            "os-sched/private/reference/sched.c",
            "os-sched/public/main.c",
            "os-sched/question.yaml",
        ]
        assert response.filename == "os-sched-v2.zip"
        assert calls == ["question.export"]
    finally:
        Path(response.path).unlink(missing_ok=True)


def test_question_export_rejects_package_outside_labs_root(tmp_path, monkeypatch):
    labs_root = tmp_path / "labs"
    labs_root.mkdir()
    package = _package(tmp_path / "outside", "os-sched")
    with pytest.raises(HTTPException) as exc:
        _export(monkeypatch, labs_root, package, "os-sched")
    assert exc.value.status_code == 409
