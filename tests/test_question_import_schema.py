import shutil
import sys
from pathlib import Path

import pytest
import yaml
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))

from app.question_import import _prepare_package  # noqa: E402

QUESTION = ROOT / "questions" / "os-alloc"
HAS_PRIVATE = (QUESTION / "private").is_dir()


def copy_package(tmp_path: Path) -> Path:
    target = tmp_path / "os-alloc"
    shutil.copytree(QUESTION, target)
    return target


def rewrite_manifest(package: Path, change) -> None:
    path = package / "question.yaml"
    manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(manifest)
    path.write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")


@pytest.mark.skipif(not HAS_PRIVATE, reason="private question assets are server-only")
def test_seed_package_passes_strict_schema():
    prepared = _prepare_package(QUESTION)
    assert prepared["question_id"] == "os-alloc"


def test_unknown_top_level_field_is_rejected(tmp_path):
    package = copy_package(tmp_path)

    def change(manifest):
        manifest["surprise"] = "value"

    rewrite_manifest(package, change)
    with pytest.raises(HTTPException) as exc:
        _prepare_package(package)
    assert exc.value.status_code == 400
    assert "unknown top-level" in str(exc.value.detail)


def test_unknown_case_field_is_rejected(tmp_path):
    package = copy_package(tmp_path)

    def change(manifest):
        manifest["validations"][0]["surprise"] = "value"

    rewrite_manifest(package, change)
    with pytest.raises(HTTPException) as exc:
        _prepare_package(package)
    assert exc.value.status_code == 400
    assert "unknown validations[0]" in str(exc.value.detail)


def test_unapproved_env_profile_is_rejected(tmp_path):
    package = copy_package(tmp_path)

    def change(manifest):
        manifest["env_profile"] = "privileged-toolchain"

    rewrite_manifest(package, change)
    with pytest.raises(HTTPException) as exc:
        _prepare_package(package)
    assert exc.value.status_code == 400
    assert "not an approved profile" in str(exc.value.detail)
