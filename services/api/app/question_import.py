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
from .env_profiles import active_profile_map, profile_snapshot
from .models import (
    AuditLog,
    Question,
    QuestionCase,
    QuestionCategory,
    QuestionTag,
    QuestionTagLink,
    QuestionVersion,
)

settings = get_settings()

MAX_IMPORT_BYTES = 30 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 60 * 1024 * 1024
MAX_FILES = 5000
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
ALLOWED_VALIDATORS = {"stdout", "semantic", "invariant"}
ALLOWED_LAYERS = {"L0", "L1", "L2", "L3", "L4"}
# The deployment currently has only this administrator-approved profile.
# New profiles must be added explicitly rather than accepted from a package.
ALLOWED_ENV_PROFILES = {"cpp-toolchain"}
TOP_LEVEL_FIELDS = {
    "schema_version",
    "id",
    "version",
    "title",
    "family",
    "category",
    "category_name",
    "env_profile",
    "build",
    "artifact",
    "max_score",
    "partial_credit",
    "gdb_required",
    "rubric_version",
    "samples",
    "validations",
    "reference",
    "tags",
}
BUILD_FIELDS = {"cmd", "binary", "timeout_s", "student_may_change_makefile", "hidden_overlay"}
ARTIFACT_FIELDS = {"include", "max_mb"}
CASE_FIELDS = {
    "id",
    "layer",
    "points",
    "validator",
    "config",
    "input",
    "expected",
    "timeout_ms",
    "dependencies",
}


def _schema_error(detail: str) -> None:
    raise HTTPException(status_code=400, detail=f"question.yaml schema: {detail}")


def _reject_unknown_fields(obj: dict, allowed: set[str], label: str) -> None:
    unknown = set(obj) - allowed
    if unknown:
        _schema_error(f"unknown {label} field(s): {', '.join(sorted(map(str, unknown)))}")


def _require_positive_int(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        _schema_error(f"{label} must be a positive integer")
    return value


def validate_manifest_schema(manifest: dict, allowed_env_profiles: set[str] | None = None) -> None:
    """Strictly reject unsafe or typos-prone manifest fields before import."""
    if not isinstance(manifest, dict):
        _schema_error("root must be an object")
    _reject_unknown_fields(manifest, TOP_LEVEL_FIELDS, "top-level")
    profiles = ALLOWED_ENV_PROFILES if allowed_env_profiles is None else allowed_env_profiles
    required = {
        "schema_version",
        "id",
        "version",
        "title",
        "family",
        "category",
        "env_profile",
        "build",
        "artifact",
        "max_score",
        "validations",
    }
    missing = sorted(required - set(manifest))
    if missing:
        _schema_error(f"missing field(s): {', '.join(missing)}")
    if manifest.get("schema_version") != "1.0":
        _schema_error('schema_version must be "1.0"')
    if manifest.get("family") != "os-algo":
        _schema_error("family must be os-algo")
    if manifest.get("env_profile") not in profiles:
        _schema_error(f"env_profile is not an approved profile: {manifest.get('env_profile')!r}")
    for key in ("partial_credit", "gdb_required"):
        if key in manifest and not isinstance(manifest[key], bool):
            _schema_error(f"{key} must be a boolean")
    for key in ("category_name", "rubric_version"):
        if key in manifest and not isinstance(manifest[key], str):
            _schema_error(f"{key} must be a string")
    if "tags" in manifest:
        tags = manifest.get("tags")
        if not isinstance(tags, list) or not all(isinstance(tag, str) and tag.strip() for tag in tags):
            _schema_error("tags must be a string array")
        if len(tags) > 32:
            _schema_error("tags must contain at most 32 entries")
    _require_positive_int(manifest.get("max_score"), "max_score")

    build = manifest.get("build")
    if not isinstance(build, dict):
        _schema_error("build must be an object")
    _reject_unknown_fields(build, BUILD_FIELDS, "build")
    for key in ("cmd", "binary", "timeout_s", "student_may_change_makefile"):
        if key not in build:
            _schema_error(f"build.{key} is required")
    cmd = build.get("cmd")
    if not isinstance(cmd, list) or not cmd or not all(isinstance(part, str) and part for part in cmd):
        _schema_error("build.cmd must be a non-empty string array")
    if not isinstance(build.get("binary"), str) or not build["binary"]:
        _schema_error("build.binary must be a non-empty string")
    _require_positive_int(build.get("timeout_s"), "build.timeout_s")
    if not isinstance(build.get("student_may_change_makefile"), bool):
        _schema_error("build.student_may_change_makefile must be a boolean")
    overlay = build.get("hidden_overlay", [])
    if not isinstance(overlay, list):
        _schema_error("build.hidden_overlay must be a list")
    for item in overlay:
        if not isinstance(item, dict):
            _schema_error("hidden_overlay entries must be objects")
        _reject_unknown_fields(item, {"source", "target"}, "hidden_overlay")
        if not isinstance(item.get("source"), str) or not isinstance(item.get("target"), str):
            _schema_error("hidden_overlay entries need string source and target")

    artifact = manifest.get("artifact")
    if not isinstance(artifact, dict):
        _schema_error("artifact must be an object")
    _reject_unknown_fields(artifact, ARTIFACT_FIELDS, "artifact")
    include = artifact.get("include")
    if not isinstance(include, list) or not include or not all(isinstance(part, str) and part for part in include):
        _schema_error("artifact.include must be a non-empty string array")
    _require_positive_int(artifact.get("max_mb"), "artifact.max_mb")

    reference = manifest.get("reference")
    if reference is not None:
        entries = reference if isinstance(reference, list) else [reference]
        if not entries:
            _schema_error("reference must not be empty")
        for index, entry in enumerate(entries):
            label = f"reference[{index}]"
            if not isinstance(entry, dict):
                _schema_error(f"{label} must be an object")
            _reject_unknown_fields(entry, {"source", "target"}, label)
            if not isinstance(entry.get("source"), str) or not entry["source"]:
                _schema_error(f"{label}.source is required")
            target = entry.get("target", "main.c")
            if not isinstance(target, str) or not target or target.startswith("/") or "\\" in target:
                _schema_error(f"{label}.target is invalid")
            if ".." in Path(target).parts:
                _schema_error(f"{label}.target is invalid")

    for kind in ("samples", "validations"):
        entries = manifest.get(kind, [])
        if not isinstance(entries, list):
            _schema_error(f"{kind} must be a list")
        for index, entry in enumerate(entries):
            label = f"{kind}[{index}]"
            if not isinstance(entry, dict):
                _schema_error(f"{label} must be an object")
            _reject_unknown_fields(entry, CASE_FIELDS, label)
            if "id" not in entry or "validator" not in entry or "points" not in entry:
                _schema_error(f"{label} needs id, validator and points")
            if entry.get("layer") is not None and entry.get("layer") not in ALLOWED_LAYERS:
                _schema_error(f"{label}.layer must be one of {sorted(ALLOWED_LAYERS)}")
            if "timeout_ms" in entry:
                _require_positive_int(entry["timeout_ms"], f"{label}.timeout_ms")
            if "dependencies" in entry and (
                not isinstance(entry["dependencies"], list)
                or not all(isinstance(dep, str) for dep in entry["dependencies"])
            ):
                _schema_error(f"{label}.dependencies must be a string array")
            if entry.get("config") is not None and not isinstance(entry.get("config"), dict):
                _schema_error(f"{label}.config must be an object")
            for key in ("input", "expected"):
                if key in entry and entry[key] is not None and not isinstance(entry[key], str):
                    _schema_error(f"{label}.{key} must be a string")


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
    for path in sorted(
        p
        for p in root.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"
    ):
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


def normalize_tag(value: str) -> tuple[str, str]:
    name = " ".join(str(value).strip().split())[:128]
    code = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-_")
    if not code:
        code = "tag-" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:12]
    code = code[:64]
    return code, name or code


def _prepare_package(package_root: Path, allowed_env_profiles: set[str] | None = None) -> dict:
    yaml_path = package_root / "question.yaml"
    if not yaml_path.is_file():
        raise HTTPException(status_code=400, detail="question.yaml is missing")
    try:
        manifest = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"question.yaml is invalid: {exc}") from exc
    if not isinstance(manifest, dict):
        raise HTTPException(status_code=400, detail="question.yaml must be an object")
    validate_manifest_schema(manifest, allowed_env_profiles)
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
    reference = manifest.get("reference")
    if reference is not None:
        entries = reference if isinstance(reference, list) else [reference]
        for entry in entries:
            _safe_rel(package_root / "private", entry["source"], "golden reference source")
            target = str(entry.get("target", "main.c"))
            if target.startswith("/") or "\\" in target or ".." in Path(target).parts:
                raise HTTPException(status_code=400, detail="golden reference target is invalid")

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
    tag_entries: list[tuple[str, str]] = []
    seen_tag_codes: set[str] = set()
    for raw_tag in manifest.get("tags", []) or []:
        code, name = normalize_tag(raw_tag)
        if code not in seen_tag_codes:
            seen_tag_codes.add(code)
            tag_entries.append((code, name))
    return {
        "question_id": question_id,
        "version": version,
        "title": title,
        "max_score": max_score,
        "tags": tag_entries,
        "tags_specified": "tags" in manifest,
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
    # Sessions disable autoflush; make pending version status changes visible
    # before deriving the question-level status.
    db.flush()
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


def _set_question_tags(db: Session, question: Question, tags: list[tuple[str, str]]) -> None:
    db.query(QuestionTagLink).filter(QuestionTagLink.question_id == question.id).delete(synchronize_session=False)
    for code, name in tags:
        tag = db.query(QuestionTag).filter(QuestionTag.code == code).first()
        if tag is None:
            tag = QuestionTag(code=code, name=name)
            db.add(tag)
            db.flush()
        elif tag.name != name:
            tag.name = name
        existing = (
            db.query(QuestionTagLink)
            .filter(QuestionTagLink.question_id == question.id, QuestionTagLink.tag_id == tag.id)
            .first()
        )
        if existing is None:
            db.add(QuestionTagLink(question_id=question.id, tag_id=tag.id))


def preview_question_batch(db: Session, content: bytes, replace_draft: bool = False) -> dict:
    """Validate an uploaded zip and report what importing it would do.

    Performs the same zip/schema/conflict checks as ``import_question_batch``
    without writing to the database or copying any files.
    """
    if not content:
        raise HTTPException(status_code=400, detail="uploaded file is empty")
    if len(content) > MAX_IMPORT_BYTES:
        raise HTTPException(status_code=413, detail="uploaded file is too large")
    data_root = Path(settings.data_root)
    imports_root = data_root / "imports"
    imports_root.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix="preview-", dir=str(imports_root)))
    labs_root = Path(settings.labs_root)
    try:
        _extract_zip(content, staging)
        package_roots = _discover_packages(staging)
        profile_map = active_profile_map(db)
        allowed_profiles = set(profile_map)
        seen_packages: set[tuple[str, int]] = set()
        packages: list[dict] = []
        summary = {"total": 0, "create": 0, "replaceDraft": 0, "exists": 0, "conflict": 0, "error": 0}
        for package_root in package_roots:
            rel = package_root.relative_to(staging).as_posix() or "."
            summary["total"] += 1
            try:
                item = _prepare_package(package_root, allowed_env_profiles=allowed_profiles)
            except HTTPException as exc:
                summary["error"] += 1
                packages.append({"package": rel, "action": "error", "error": str(exc.detail)})
                continue
            key = (item["question_id"], item["version"])
            base = {
                "package": rel,
                "question": item["question_id"],
                "version": item["version"],
                "title": item["title"],
                "maxScore": item["max_score"],
                "category": item["category_code"],
                "categoryName": item["category_name"],
                "tags": [name for _code, name in item.get("tags", [])],
                "sampleCount": len(item["samples"]),
                "validationCount": len(item["validations"]),
                "contentHash": item["package_hash"],
            }
            if key in seen_packages:
                summary["error"] += 1
                packages.append({**base, "action": "error", "error": f"duplicate package in batch: {key[0]} v{key[1]}"})
                continue
            seen_packages.add(key)
            question = db.query(Question).filter(Question.slug == item["question_id"]).first()
            existing = _existing_version(db, question, item["version"])
            if existing is None:
                summary["create"] += 1
                packages.append({**base, "action": "create", "status": "draft", "message": "将新建草稿版本"})
                continue
            existing_lab = Path(existing.package_path) if existing.package_path else labs_root / str(existing.id)
            different = not existing_lab.is_dir() or _package_hash(existing_lab) != item["package_hash"]
            if not different:
                summary["exists"] += 1
                packages.append({**base, "action": "exists", "status": existing.status, "questionId": str(question.id) if question else None, "questionVersionId": str(existing.id), "message": "相同版本已存在，将幂等跳过"})
            elif replace_draft and existing.status == "draft":
                summary["replaceDraft"] += 1
                packages.append({**base, "action": "replace_draft", "status": existing.status, "questionId": str(question.id) if question else None, "questionVersionId": str(existing.id), "message": "将覆盖同名草稿版本"})
            else:
                summary["conflict"] += 1
                packages.append({**base, "action": "conflict", "status": existing.status, "questionId": str(question.id) if question else None, "questionVersionId": str(existing.id), "error": f"题目 {key[0]} v{key[1]} 已存在且内容不同；只有草稿可在勾选“覆盖同版本草稿”时替换"})
        valid = summary["conflict"] == 0 and summary["error"] == 0
        return {"valid": valid, "packages": packages, "summary": summary}
    finally:
        shutil.rmtree(staging, ignore_errors=True)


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
        profile_map = active_profile_map(db)
        allowed_profiles = set(profile_map)
        prepared = []
        seen_packages: set[tuple[str, int]] = set()
        for package_root in package_roots:
            item = _prepare_package(package_root, allowed_env_profiles=allowed_profiles)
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
                        if item.get("tags_specified"):
                            _set_question_tags(db, question, item.get("tags", []))
                    existing.title = item["title"]
                    existing.content_hash = item["package_hash"]
                    existing.max_score = item["max_score"]
                    existing.rubric = {
                        "partial_credit": item["partial_credit"],
                        "env_profile": item["env_profile"],
                    }
                    existing.rubric_version = item["rubric_version"]
                    existing.env_profile = item["env_profile"]
                    existing.env_profile_snapshot = profile_snapshot(profile_map[item["env_profile"]])
                    existing.gdb_required = item["gdb_required"]
                    existing.golden_result = None
                    existing.golden_at = None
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
            if item.get("tags_specified"):
                _set_question_tags(db, question, item.get("tags", []))
            question_version = QuestionVersion(
                question_id=question.id,
                version=item["version"],
                title=item["title"],
                content_hash=item["package_hash"],
                max_score=item["max_score"],
                rubric={
                    "partial_credit": item["partial_credit"],
                    "env_profile": item["env_profile"],
                },
                rubric_version=item["rubric_version"],
                env_profile=item["env_profile"],
                env_profile_snapshot=profile_snapshot(profile_map[item["env_profile"]]),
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
