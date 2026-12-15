import hashlib
import io
import re
import shutil
import tempfile
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .config import get_settings
from .models import AuditLog, Question, QuestionCase, QuestionCategory, QuestionVersion

settings = get_settings()

MAX_IMPORT_BYTES = 30 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 60 * 1024 * 1024
MAX_FILES = 5000
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
ALLOWED_VALIDATORS = {"stdout", "semantic", "invariant"}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _safe_rel(root: Path, rel: Any, label: str) -> Path:
    if not isinstance(rel, str) or not rel:
        raise HTTPException(status_code=400, detail=f"{label} path is missing")
    if rel.startswith("/") or "\\" in rel:
        raise HTTPException(status_code=400, detail=f"{label} path is invalid")
    parts = Path(rel).parts
    if ".." in parts:
        raise HTTPException(status_code=400, detail=f"{label} path traversal is not allowed")
    expanded = (root / rel).resolve()
    try:
        expanded.relative_to(root.resolve())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"{label} path escapes package") from exc
    if not expanded.is_file():
        raise HTTPException(status_code=400, detail=f"{label} file missing: {rel}")
    return expanded


def _package_hash(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        relative = path.relative_to(root).as_posix()
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        with path.open("rb") as handle:
            while True:
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
        digest.update(b"\0")
    return digest.hexdigest()


def _prepare_package(package_root: Path) -> dict:
    yaml_path = package_root / "question.yaml"
    if not yaml_path.is_file():
        raise HTTPException(status_code=400, detail="question.yaml is missing")
    try:
        manifest = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"question.yaml is invalid: {exc}") from exc
    if not isinstance(manifest, dict):
        raise HTTPException(status_code=400, detail="question.yaml must be an object")
    question_id = str(manifest.get("id", "")).strip()
    if not ID_RE.fullmatch(question_id):
        raise HTTPException(status_code=400, detail="question id must use lowercase letters, digits, - or _")
    try:
        version = int(manifest.get("version"))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="question version must be an integer") from exc
    if version <= 0:
        raise HTTPException(status_code=400, detail="question version must be positive")
    title = str(manifest.get("title", "")).strip()
    if not title or len(title) > 256:
        raise HTTPException(status_code=400, detail="question title is required and must be <= 256 chars")
    try:
        max_score = int(manifest.get("max_score"))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="max_score must be an integer") from exc
    if max_score <= 0:
        raise HTTPException(status_code=400, detail="max_score must be positive")
    category_code = str(manifest.get("category", "general") or "general").strip()
    if not ID_RE.fullmatch(category_code):
        raise HTTPException(status_code=400, detail="category must use lowercase letters, digits, - or _")
    category_name = str(manifest.get("category_name") or category_code).strip()[:128]
    samples = manifest.get("samples", []) or []
    validations = manifest.get("validations", []) or []
    if not isinstance(samples, list) or not isinstance(validations, list):
        raise HTTPException(status_code=400, detail="samples and validations must be lists")
    if not validations:
        raise HTTPException(status_code=400, detail="at least one validation is required")
    if not (package_root / "public").is_dir():
        raise HTTPException(status_code=400, detail="public/ directory is required")
    if not (package_root / "private").is_dir():
        raise HTTPException(status_code=400, detail="private/ directory is required")
    build = manifest.get("build") or {}
    if not isinstance(build, dict):
        raise HTTPException(status_code=400, detail="build must be an object")
    hidden_overlay = build.get("hidden_overlay", []) or []
    if not isinstance(hidden_overlay, list):
        raise HTTPException(status_code=400, detail="build.hidden_overlay must be a list")
    for item in hidden_overlay:
        if not isinstance(item, dict) or not item.get("source") or not item.get("target"):
            raise HTTPException(status_code=400, detail="hidden_overlay entries need source and target")
        _safe_rel(package_root / "private", item["source"], "hidden overlay source")
        target = str(item["target"])
        if target.startswith("/") or "\\" in target or ".." in Path(target).parts:
            raise HTTPException(status_code=400, detail="hidden overlay target is invalid")

    prepared_samples = []
    prepared_validations = []
    seen_ids: set[str] = set()

    def prepare_case(item: dict, ordinal: int, kind: str) -> dict:
        if not isinstance(item, dict):
            raise HTTPException(status_code=400, detail=f"{kind} entry must be an object")
        test_id = str(item.get("id", "")).strip()
        if not test_id or test_id in seen_ids:
            raise HTTPException(status_code=400, detail=f"duplicate or empty test id: {test_id!r}")
        seen_ids.add(test_id)
        validator = str(item.get("validator", "stdout")).strip()
        if validator not in ALLOWED_VALIDATORS:
            raise HTTPException(status_code=400, detail=f"unsupported validator: {validator}")
        if kind == "sample":
            points = int(item.get("points", 0) or 0)
            if points != 0:
                raise HTTPException(status_code=400, detail=f"sample {test_id} must have 0 points")
            input_key = item.get("input")
            expected_key = item.get("expected")
            if not input_key or not expected_key:
                raise HTTPException(status_code=400, detail=f"sample {test_id} needs input and expected")
            _safe_rel(package_root / "public", input_key, f"sample {test_id} input")
            _safe_rel(package_root / "public", expected_key, f"sample {test_id} expected")
        else:
            try:
                points = int(item.get("points"))
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=f"validation {test_id} needs integer points") from exc
            if points < 0:
                raise HTTPException(status_code=400, detail=f"validation {test_id} points must be >= 0")
            input_key = item.get("input")
            expected_key = item.get("expected")
            if input_key:
                _safe_rel(package_root / "private", input_key, f"validation {test_id} input")
            if expected_key:
                _safe_rel(package_root / "private", expected_key, f"validation {test_id} expected")
            config = item.get("config") or {}
            if not isinstance(config, dict):
                raise HTTPException(status_code=400, detail=f"validation {test_id} config must be an object")
            probes = config.get("probes") or []
            if not isinstance(probes, list):
                raise HTTPException(status_code=400, detail=f"validation {test_id} probes must be a list")
            for probe in probes:
                if not isinstance(probe, dict) or not probe.get("input"):
                    raise HTTPException(status_code=400, detail=f"validation {test_id} probe input is missing")
                _safe_rel(package_root / "private", probe["input"], f"validation {test_id} probe input")
            if validator == "semantic":
                if not input_key:
                    raise HTTPException(status_code=400, detail=f"semantic validation {test_id} needs input")
                if str(config.get("suite", "")) != "banker_semantic":
                    raise HTTPException(status_code=400, detail=f"unsupported semantic suite: {config.get('suite')!r}")
                semantic_mode = str(config.get("mode", "safety"))
                if semantic_mode not in {"safety", "request"}:
                    raise HTTPException(status_code=400, detail=f"invalid semantic mode: {semantic_mode!r}")
                if semantic_mode == "request":
                    request_vector = config.get("request")
                    if not isinstance(request_vector, list) or not request_vector:
                        raise HTTPException(status_code=400, detail=f"semantic validation {test_id} request is missing")
        return {
            "test_id": test_id,
            "kind": kind,
            "points": points,
            "layer": str(item.get("layer", "L0")),
            "validator": validator,
            "config": item.get("config") or {},
            "input_key": input_key,
            "expected_key": expected_key,
            "ordinal": ordinal,
            "timeout_ms": int(item.get("timeout_ms", 5000)),
            "dependencies": item.get("dependencies") or [],
        }

    for ordinal, item in enumerate(samples):
        prepared_samples.append(prepare_case(item, ordinal, "sample"))
    for ordinal, item in enumerate(validations):
        prepared_validations.append(prepare_case(item, ordinal, "validation"))

    total_points = sum(item["points"] for item in prepared_validations)
    if total_points != max_score:
        raise HTTPException(
            status_code=400,
            detail=f"validation points sum {total_points} does not equal max_score {max_score}",
        )
    return {
        "question_id": question_id,
        "version": version,
        "title": title,
        "max_score": max_score,
        "category_code": category_code,
        "category_name": category_name,
        "env_profile": str(manifest.get("env_profile", "cpp-toolchain")),
        "gdb_required": bool(manifest.get("gdb_required", False)),
        "partial_credit": bool(manifest.get("partial_credit", True)),
        "rubric_version": str(manifest.get("rubric_version", "r1"))[:32],
        "samples": prepared_samples,
        "validations": prepared_validations,
        "package_hash": _package_hash(package_root),
    }


def _extract_zip(content: bytes, staging: Path) -> None:
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile as exc:
        raise HTTPException(status_code=400, detail="file must be a valid .zip") from exc
    try:
        entries = archive.infolist()
        if len(entries) > MAX_FILES:
            raise HTTPException(status_code=413, detail="too many files in package")
        total = sum(entry.file_size for entry in entries if not entry.is_dir())
        if total > MAX_UNCOMPRESSED_BYTES:
            raise HTTPException(status_code=413, detail="uncompressed package is too large")
        seen: set[str] = set()
        for entry in entries:
            if entry.is_dir():
                continue
            name = entry.filename
            if name in seen:
                raise HTTPException(status_code=400, detail=f"duplicate zip entry: {name}")
            seen.add(name)
            if name.startswith("/") or "\\" in name or ".." in Path(name).parts:
                raise HTTPException(status_code=400, detail=f"unsafe zip entry: {name}")
            mode = (entry.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise HTTPException(status_code=400, detail=f"symlink is not allowed: {name}")
            target = (staging / name).resolve()
            try:
                target.relative_to(staging.resolve())
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=f"unsafe zip entry: {name}") from exc
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as source, target.open("wb") as destination:
                shutil.copyfileobj(source, destination)
    finally:
        archive.close()


def _discover_packages(staging: Path) -> list[Path]:
    if (staging / "question.yaml").is_file():
        return [staging]
    packages = []
    for child in sorted(staging.iterdir()):
        if child.is_dir() and (child / "question.yaml").is_file():
            packages.append(child)
    if not packages:
        raise HTTPException(
            status_code=400,
            detail="zip must contain question.yaml at root or package directories at top level",
        )
    return packages


def _existing_version(db: Session, question: Question | None, version: int) -> QuestionVersion | None:
    if question is None:
        return None
    return (
        db.query(QuestionVersion)
        .filter(QuestionVersion.question_id == question.id, QuestionVersion.version == version)
        .first()
    )


def _refresh_question_status(db: Session, question: Question) -> None:
    statuses = {
        row[0]
        for row in db.query(QuestionVersion.status)
        .filter(QuestionVersion.question_id == question.id)
        .all()
    }
    if "published" in statuses:
        question.status = "published"
    elif "draft" in statuses:
        question.status = "draft"
    elif "archived" in statuses:
        question.status = "archived"


def _restore_replaced(replaced_dirs: list[tuple[Path, Path]]) -> None:
    for dst, backup in replaced_dirs:
        shutil.rmtree(dst, ignore_errors=True)
        if backup.exists():
            shutil.move(str(backup), str(dst))


def import_question_batch(
    db: Session, actor_id: uuid.UUID, content: bytes, publish: bool = True, replace_draft: bool = False
) -> list[dict]:
    if not content:
        raise HTTPException(status_code=400, detail="uploaded file is empty")
    if len(content) > MAX_IMPORT_BYTES:
        raise HTTPException(status_code=413, detail="uploaded file is too large")
    data_root = Path(settings.data_root)
    imports_root = data_root / "imports"
    imports_root.mkdir(parents=True, exist_ok=True)
    labs_root = Path(settings.labs_root)
    staging = Path(tempfile.mkdtemp(prefix="import-", dir=str(imports_root)))
    copied_dirs: list[Path] = []
    replaced_dirs: list[tuple[Path, Path]] = []
    try:
        _extract_zip(content, staging)
        package_roots = _discover_packages(staging)
        prepared = []
        seen_packages: set[tuple[str, int]] = set()
        for package_root in package_roots:
            item = _prepare_package(package_root)
            key = (item["question_id"], item["version"])
            if key in seen_packages:
                raise HTTPException(status_code=400, detail=f"duplicate package in batch: {key[0]} v{key[1]}")
            seen_packages.add(key)
            question = db.query(Question).filter(Question.slug == item["question_id"]).first()
            existing = _existing_version(db, question, item["version"])
            if existing is not None:
                existing_lab = Path(existing.package_path) if existing.package_path else labs_root / str(existing.id)
                different = not existing_lab.is_dir() or _package_hash(existing_lab) != item["package_hash"]
                if different and not (replace_draft and existing.status == "draft"):
                    raise HTTPException(
                        status_code=409,
                        detail=(
                            f"question {key[0]} v{key[1]} already exists with different content; "
                            "only a draft can be replaced"
                        ),
                    )
                if existing.status == "archived" and publish:
                    raise HTTPException(
                        status_code=409,
                        detail=f"question {key[0]} v{key[1]} is archived; create a new version to publish",
                    )
            prepared.append((package_root, item, question, existing))

        results = []
        now = utcnow()
        for package_root, item, _prefetched_question, _prefetched_existing in prepared:
            question = db.query(Question).filter(Question.slug == item["question_id"]).first()
            existing = _existing_version(db, question, item["version"])
            if existing is not None:
                existing_lab = Path(existing.package_path) if existing.package_path else labs_root / str(existing.id)
                different = not existing_lab.is_dir() or _package_hash(existing_lab) != item["package_hash"]
                if different:
                    # The validation phase guarantees this is a draft.
                    category = db.query(QuestionCategory).filter(QuestionCategory.code == item["category_code"]).first()
                    if category is None:
                        category = QuestionCategory(code=item["category_code"], name=item["category_name"])
                        db.add(category)
                        db.flush()
                    if question is not None:
                        question.title = item["title"]
                        question.category_id = category.id
                        if publish:
                            question.status = "published"
                        elif question.status != "published":
                            question.status = "draft"
                    existing.content_hash = item["package_hash"]
                    existing.max_score = item["max_score"]
                    existing.rubric = {
                        "partial_credit": item["partial_credit"],
                        "env_profile": item["env_profile"],
                    }
                    existing.rubric_version = item["rubric_version"]
                    existing.env_profile = item["env_profile"]
                    existing.gdb_required = item["gdb_required"]
                    if publish:
                        existing.status = "published"
                        existing.published_at = now
                        if question is not None:
                            _refresh_question_status(db, question)
                    db.query(QuestionCase).filter(QuestionCase.question_version_id == existing.id).delete(
                        synchronize_session=False
                    )
                    db.flush()
                    for case in [*item["samples"], *item["validations"]]:
                        db.add(
                            QuestionCase(
                                question_version_id=existing.id,
                                test_id=case["test_id"],
                                kind=case["kind"],
                                points=case["points"],
                                layer=case["layer"],
                                validator=case["validator"],
                                config=case["config"],
                                input_key=case["input_key"],
                                expected_key=case["expected_key"],
                                ordinal=case["ordinal"],
                                timeout_ms=case["timeout_ms"],
                                dependencies=case["dependencies"],
                            )
                        )
                    backup_dir = existing_lab.with_name(existing_lab.name + ".old")
                    tmp_dir = existing_lab.with_name(existing_lab.name + ".replace")
                    shutil.rmtree(backup_dir, ignore_errors=True)
                    shutil.rmtree(tmp_dir, ignore_errors=True)
                    existing_lab.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copytree(package_root, tmp_dir)
                    if existing_lab.exists():
                        shutil.move(str(existing_lab), str(backup_dir))
                    shutil.move(str(tmp_dir), str(existing_lab))
                    existing.package_path = str(existing_lab)
                    replaced_dirs.append((existing_lab, backup_dir))
                    db.add(
                        AuditLog(
                            actor_id=actor_id,
                            action="question.replace_draft",
                            resource_type="question_version",
                            resource_id=str(existing.id),
                            request_id=str(uuid.uuid4()),
                            after_summary={
                                "question": item["question_id"],
                                "version": item["version"],
                                "title": item["title"],
                                "maxScore": item["max_score"],
                                "contentHash": item["package_hash"],
                                "created": False,
                                "replaced": True,
                                "status": existing.status,
                            },
                            result="ok",
                        )
                    )
                    results.append(
                        {
                            "questionId": str(question.id) if question else None,
                            "questionVersionId": str(existing.id),
                            "question": item["question_id"],
                            "version": item["version"],
                            "title": item["title"],
                            "maxScore": item["max_score"],
                            "created": False,
                            "replaced": True,
                            "status": existing.status,
                        }
                    )
                    continue
                if existing.status == "draft" and publish:
                    existing.status = "published"
                    existing.published_at = now
                    if question is not None:
                        _refresh_question_status(db, question)
                db.add(
                    AuditLog(
                        actor_id=actor_id,
                        action="question.import",
                        resource_type="question_version",
                        resource_id=str(existing.id),
                        request_id=str(uuid.uuid4()),
                        after_summary={
                            "question": item["question_id"],
                            "version": item["version"],
                            "title": item["title"],
                            "maxScore": existing.max_score,
                            "contentHash": item["package_hash"],
                            "created": False,
                            "status": existing.status,
                        },
                        result="ok",
                    )
                )
                results.append(
                    {
                        "questionId": str(question.id) if question else None,
                        "questionVersionId": str(existing.id),
                        "question": item["question_id"],
                        "version": item["version"],
                        "title": item["title"],
                        "maxScore": existing.max_score,
                        "created": False,
                        "status": existing.status,
                    }
                )
                continue
            category = db.query(QuestionCategory).filter(QuestionCategory.code == item["category_code"]).first()
            if category is None:
                category = QuestionCategory(code=item["category_code"], name=item["category_name"])
                db.add(category)
                db.flush()
            if question is None:
                question = Question(
                    slug=item["question_id"],
                    title=item["title"],
                    category_id=category.id,
                    status="published" if publish else "draft",
                )
                db.add(question)
                db.flush()
            else:
                question.title = item["title"]
                question.category_id = category.id
                if publish:
                    question.status = "published"
                elif question.status != "published":
                    question.status = "draft"
            question_version = QuestionVersion(
                question_id=question.id,
                version=item["version"],
                content_hash=item["package_hash"],
                max_score=item["max_score"],
                rubric={
                    "partial_credit": item["partial_credit"],
                    "env_profile": item["env_profile"],
                },
                rubric_version=item["rubric_version"],
                env_profile=item["env_profile"],
                gdb_required=item["gdb_required"],
                status="published" if publish else "draft",
                package_path="",
                published_at=now if publish else None,
            )
            db.add(question_version)
            db.flush()
            for case in [*item["samples"], *item["validations"]]:
                db.add(
                    QuestionCase(
                        question_version_id=question_version.id,
                        test_id=case["test_id"],
                        kind=case["kind"],
                        points=case["points"],
                        layer=case["layer"],
                        validator=case["validator"],
                        config=case["config"],
                        input_key=case["input_key"],
                        expected_key=case["expected_key"],
                        ordinal=case["ordinal"],
                        timeout_ms=case["timeout_ms"],
                        dependencies=case["dependencies"],
                    )
                )
            lab_dir = labs_root / str(question_version.id)
            lab_dir.parent.mkdir(parents=True, exist_ok=True)
            if lab_dir.exists():
                shutil.rmtree(lab_dir)
            copied_dirs.append(lab_dir)
            shutil.copytree(package_root, lab_dir)
            question_version.package_path = str(lab_dir)
            db.add(
                AuditLog(
                    actor_id=actor_id,
                    action="question.import",
                    resource_type="question_version",
                    resource_id=str(question_version.id),
                    request_id=str(uuid.uuid4()),
                    after_summary={
                        "question": item["question_id"],
                        "version": item["version"],
                        "title": item["title"],
                        "maxScore": item["max_score"],
                        "contentHash": item["package_hash"],
                        "created": True,
                        "status": question_version.status,
                    },
                    result="ok",
                )
            )
            results.append(
                {
                    "questionId": str(question.id),
                    "questionVersionId": str(question_version.id),
                    "question": item["question_id"],
                    "version": item["version"],
                    "title": item["title"],
                    "maxScore": item["max_score"],
                    "created": True,
                    "status": question_version.status,
                }
            )
        db.commit()
        for _dst, backup in replaced_dirs:
            shutil.rmtree(backup, ignore_errors=True)
        return results
    except IntegrityError as exc:
        db.rollback()
        _restore_replaced(replaced_dirs)
        for directory in copied_dirs:
            shutil.rmtree(directory, ignore_errors=True)
        raise HTTPException(status_code=409, detail=f"question import conflict: {exc.orig}") from exc
    except Exception:
        db.rollback()
        _restore_replaced(replaced_dirs)
        for directory in copied_dirs:
            shutil.rmtree(directory, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)
