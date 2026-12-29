"""Question-version governance: draft copies, case editing and validation.

The grader always reads ``question.yaml``, so every DB mutation in this module
is accompanied by a manifest update.  Drafts may be temporarily inconsistent;
``validate``/``golden-run``/publish enforce the full schema and score totals.
"""
from __future__ import annotations

import hashlib
import math
import re
import shutil
import uuid
from pathlib import Path
from typing import Any

import yaml
from fastapi import HTTPException
from sqlalchemy.orm import Session

from .config import get_settings
from .env_profiles import active_profile_map, latest_active_profile, profile_snapshot
from .models import (
    AssignmentQuestionVersion,
    EnvironmentProfile,
    GradeRun,
    LabSession,
    Question,
    QuestionCase,
    QuestionVersion,
    RegradeBatch,
    Submission,
)
from .question_import import (
    ALLOWED_ENV_PROFILES,
    ALLOWED_LAYERS,
    ALLOWED_VALIDATORS,
    _package_hash,
    _prepare_package,
    _safe_rel,
)

settings = get_settings()
TEST_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


def lab_dir(qv: QuestionVersion) -> Path:
    return Path(qv.package_path) if qv.package_path else Path(settings.labs_root) / str(qv.id)


def read_manifest(qv: QuestionVersion) -> dict:
    path = lab_dir(qv) / "question.yaml"
    if not path.is_file():
        raise HTTPException(status_code=409, detail="question package is missing")
    try:
        manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=409, detail=f"question.yaml is invalid: {exc}") from exc
    if not isinstance(manifest, dict):
        raise HTTPException(status_code=409, detail="question.yaml must be an object")
    return manifest


def write_manifest(qv: QuestionVersion, manifest: dict) -> Path:
    root = lab_dir(qv)
    root.mkdir(parents=True, exist_ok=True)
    path = root / "question.yaml"
    path.write_text(yaml.safe_dump(manifest, sort_keys=False, allow_unicode=True), encoding="utf-8")
    qv.content_hash = _package_hash(root)
    return path


def _case_manifest_entry(case: QuestionCase) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "id": case.test_id,
        "layer": case.layer,
        "points": case.points,
        "validator": case.validator,
        "config": case.config or {},
        "timeout_ms": case.timeout_ms,
        "dependencies": case.dependencies or [],
    }
    if case.input_key:
        entry["input"] = case.input_key
    if case.expected_key:
        entry["expected"] = case.expected_key
    return entry


def sync_manifest_cases(manifest: dict, cases: list[QuestionCase]) -> None:
    manifest["samples"] = [
        _case_manifest_entry(case) for case in cases if case.kind == "sample"
    ]
    manifest["validations"] = [
        _case_manifest_entry(case) for case in cases if case.kind == "validation"
    ]


def _apply_version_metadata(
    manifest: dict,
    qv: QuestionVersion,
    *,
    title: str | None = None,
    max_score: int | None = None,
    rubric_version: str | None = None,
    gdb_required: bool | None = None,
    env_profile: str | None = None,
    partial_credit: bool | None = None,
    reference: Any = None,
) -> None:
    manifest["version"] = qv.version
    if title is not None:
        manifest["title"] = title
        qv.title = title
    if max_score is not None:
        manifest["max_score"] = max_score
        qv.max_score = max_score
    if rubric_version is not None:
        manifest["rubric_version"] = rubric_version
        qv.rubric_version = rubric_version
    if gdb_required is not None:
        manifest["gdb_required"] = bool(gdb_required)
        qv.gdb_required = bool(gdb_required)
    if env_profile is not None:
        manifest["env_profile"] = env_profile
        qv.env_profile = env_profile
    if partial_credit is not None:
        manifest["partial_credit"] = bool(partial_credit)
        qv.rubric = {**(qv.rubric or {}), "partial_credit": bool(partial_credit)}
    if reference is not None:
        manifest["reference"] = reference


def scale_validation_points(validations: list[dict], new_max: int) -> None:
    """Scale manifest validation points to ``new_max`` with largest remainder."""
    total = sum(int(item.get("points", 0)) for item in validations)
    if new_max == total or total <= 0:
        return
    if new_max < 0:
        raise HTTPException(status_code=400, detail="max_score must be positive")
    scaled: list[tuple[int, int, int, str]] = []
    used = 0
    for index, item in enumerate(validations):
        original = int(item.get("points", 0))
        numerator = original * new_max
        floor = numerator // total
        remainder = numerator % total
        used += floor
        scaled.append((index, floor, remainder, str(item.get("id", "")) ))
    left = new_max - used
    for index, floor, remainder, test_id in sorted(scaled, key=lambda row: (-row[2], row[0], row[3]))[: max(0, left)]:
        scaled[index] = (index, floor + 1, remainder, test_id)
    for index, points, _remainder, _test_id in scaled:
        validations[index]["points"] = points


def _case_points_sum(cases: list[QuestionCase]) -> int:
    return sum(int(case.points or 0) for case in cases if case.kind == "validation")


def _allowed_profiles(db: Session) -> set[str]:
    return set(active_profile_map(db))


def _profile_for(db: Session, code: str) -> EnvironmentProfile:
    profile = latest_active_profile(db, code)
    if profile is None:
        raise HTTPException(status_code=400, detail=f"environment profile is not approved: {code}")
    return profile


def _validate_question_version(qv: QuestionVersion, db: Session, manifest: dict | None = None) -> dict:
    root = lab_dir(qv)
    if manifest is not None:
        write_manifest(qv, manifest)
    prepared = _prepare_package(root, allowed_env_profiles=_allowed_profiles(db))
    qv.content_hash = prepared["package_hash"]
    return prepared


def _case_payload(payload: dict, existing: QuestionCase | None = None) -> dict:
    data = {
        "test_id": payload.get("testId", existing.test_id if existing else None),
        "kind": payload.get("kind", existing.kind if existing else None),
        "points": payload.get("points", existing.points if existing else 0),
        "layer": payload.get("layer", existing.layer if existing else "L0"),
        "validator": payload.get("validator", existing.validator if existing else "stdout"),
        "config": payload.get("config", existing.config if existing else {}),
        "input": payload.get("input", existing.input_key if existing else None),
        "expected": payload.get("expected", existing.expected_key if existing else None),
        "timeout_ms": payload.get("timeoutMs", existing.timeout_ms if existing else 5000),
        "dependencies": payload.get("dependencies", existing.dependencies if existing else []),
    }
    test_id = str(data["test_id"] or "").strip()
    if not TEST_ID_RE.fullmatch(test_id):
        raise HTTPException(status_code=400, detail="testId must be a safe identifier")
    kind = str(data["kind"] or "").strip()
    if kind not in {"sample", "validation"}:
        raise HTTPException(status_code=400, detail="kind must be sample or validation")
    validator = str(data["validator"] or "stdout").strip()
    if validator not in ALLOWED_VALIDATORS:
        raise HTTPException(status_code=400, detail=f"unsupported validator: {validator}")
    layer = str(data["layer"] or "L0")
    if layer not in ALLOWED_LAYERS:
        raise HTTPException(status_code=400, detail=f"layer must be one of {sorted(ALLOWED_LAYERS)}")
    try:
        points = int(data["points"])
        timeout_ms = int(data["timeout_ms"])
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="points and timeoutMs must be integers") from exc
    if timeout_ms <= 0:
        raise HTTPException(status_code=400, detail="timeoutMs must be positive")
    if kind == "sample":
        if points != 0:
            raise HTTPException(status_code=400, detail="sample points must be 0")
    elif points < 0:
        raise HTTPException(status_code=400, detail="validation points must be >= 0")
    config = data["config"] or {}
    if not isinstance(config, dict):
        raise HTTPException(status_code=400, detail="config must be an object")
    dependencies = data["dependencies"] or []
    if not isinstance(dependencies, list) or not all(isinstance(dep, str) for dep in dependencies):
        raise HTTPException(status_code=400, detail="dependencies must be a string array")
    return {
        "test_id": test_id,
        "kind": kind,
        "points": points,
        "layer": layer,
        "validator": validator,
        "config": config,
        "input_key": data["input"],
        "expected_key": data["expected"],
        "timeout_ms": timeout_ms,
        "dependencies": dependencies,
    }


def _safe_new_path(base: Path, relative: str, label: str) -> Path:
    if not isinstance(relative, str) or not relative or relative.startswith("/") or "\\" in relative:
        raise HTTPException(status_code=400, detail=f"{label} path is invalid")
    if ".." in Path(relative).parts:
        raise HTTPException(status_code=400, detail=f"{label} path is invalid")
    root = base.resolve()
    path = (root / relative).resolve()
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"{label} path escapes package") from exc
    return path


def _case_content_paths(
    root: Path,
    kind: str,
    payload: dict,
    data: dict,
) -> tuple[str | None, str | None]:
    if kind == "sample":
        base = root / "public"
    else:
        base = root / "private"
    input_key = data["input_key"]
    expected_key = data["expected_key"]
    input_content = payload.get("inputContent")
    expected_content = payload.get("expectedContent")
    if input_content is not None and not input_key:
        input_key = f"{'samples' if kind == 'sample' else 'validations'}/{data['test_id']}.in"
    if expected_content is not None and not expected_key:
        expected_key = f"{'samples' if kind == 'sample' else 'validations'}/{data['test_id']}.out"
    if input_content is not None:
        path = _safe_new_path(base, str(input_key), f"{kind} input")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(input_content), encoding="utf-8")
        data["input_key"] = input_key
    if expected_content is not None:
        path = _safe_new_path(base, str(expected_key), f"{kind} expected")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(expected_content), encoding="utf-8")
        data["expected_key"] = expected_key
    if kind == "sample":
        if not data["input_key"] or not data["expected_key"]:
            raise HTTPException(status_code=400, detail="sample needs input and expected files")
        _safe_rel(base, data["input_key"], "sample input")
        _safe_rel(base, data["expected_key"], "sample expected")
    else:
        if data["input_key"]:
            _safe_rel(base, data["input_key"], "validation input")
        if data["expected_key"]:
            _safe_rel(base, data["expected_key"], "validation expected")
        config = data["config"]
        for probe in config.get("probes", []) or []:
            if not isinstance(probe, dict) or not probe.get("input"):
                raise HTTPException(status_code=400, detail="invariant probe input is missing")
            _safe_rel(base, str(probe["input"]), "invariant probe input")
        if data["validator"] == "semantic":
            if not data["input_key"]:
                raise HTTPException(status_code=400, detail="semantic validation needs input")
            if str(config.get("suite", "")) != "banker_semantic":
                raise HTTPException(status_code=400, detail="unsupported semantic suite")
            mode = str(config.get("mode", "safety"))
            if mode not in {"safety", "request"}:
                raise HTTPException(status_code=400, detail="invalid semantic mode")
            if mode == "request":
                vector = config.get("request")
                if not isinstance(vector, list) or not vector:
                    raise HTTPException(status_code=400, detail="semantic request vector is missing")
    return data["input_key"], data["expected_key"]


def _invalidate_golden(qv: QuestionVersion) -> None:
    qv.golden_result = None
    qv.golden_at = None


def _write_case_payload(qv: QuestionVersion, db: Session, payload: dict, existing: QuestionCase | None = None) -> dict:
    data = _case_payload(payload, existing)
    root = lab_dir(qv)
    _case_content_paths(root, data["kind"], payload, data)
    # Ensure test ids are unique within the version.
    conflict = (
        db.query(QuestionCase)
        .filter(
            QuestionCase.question_version_id == qv.id,
            QuestionCase.test_id == data["test_id"],
        )
        .first()
    )
    if conflict is not None and (existing is None or conflict.id != existing.id):
        raise HTTPException(status_code=409, detail=f"test id already exists: {data['test_id']}")
    return data


def _case_to_model(qv: QuestionVersion, data: dict, ordinal: int, existing: QuestionCase | None = None) -> QuestionCase:
    case = existing or QuestionCase(question_version_id=qv.id, test_id=data["test_id"])
    case.test_id = data["test_id"]
    case.kind = data["kind"]
    case.points = data["points"]
    case.layer = data["layer"]
    case.validator = data["validator"]
    case.config = data["config"]
    case.input_key = data["input_key"]
    case.expected_key = data["expected_key"]
    case.ordinal = ordinal
    case.timeout_ms = data["timeout_ms"]
    case.dependencies = data["dependencies"]
    return case


def create_case(db: Session, qv: QuestionVersion, payload: dict) -> QuestionCase:
    if qv.status != "draft":
        raise HTTPException(status_code=409, detail="published/archived question versions are immutable")
    _invalidate_golden(qv)
    data = _write_case_payload(qv, db, payload)
    manifest = read_manifest(qv)
    cases = db.query(QuestionCase).filter(QuestionCase.question_version_id == qv.id).all()
    # Keep the chart order deterministic within each kind.
    ordinal = 1 + max(
        [c.ordinal for c in cases if c.kind == data["kind"]] or [-1]
    )
    case = _case_to_model(qv, data, ordinal)
    db.add(case)
    manifest.setdefault("samples" if data["kind"] == "sample" else "validations", []).append(
        _case_manifest_entry(case)
    )
    write_manifest(qv, manifest)
    return case


def read_case_content(qv: QuestionVersion, case: QuestionCase) -> tuple[str | None, str | None]:
    root = lab_dir(qv)
    base = root / ("public" if case.kind == "sample" else "private")

    def _read(key: str | None) -> str | None:
        if not key:
            return None
        try:
            path = _safe_rel(base, key, "case content")
        except HTTPException:
            return None
        try:
            return path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None

    return _read(case.input_key), _read(case.expected_key)


def update_case(db: Session, qv: QuestionVersion, test_id: str, payload: dict) -> QuestionCase:
    if qv.status != "draft":
        raise HTTPException(status_code=409, detail="published/archived question versions are immutable")
    _invalidate_golden(qv)
    case = (
        db.query(QuestionCase)
        .filter(QuestionCase.question_version_id == qv.id, QuestionCase.test_id == test_id)
        .first()
    )
    if case is None:
        raise HTTPException(status_code=404, detail="case not found")
    data = _write_case_payload(qv, db, payload, existing=case)
    if data["test_id"] != case.test_id:
        raise HTTPException(status_code=400, detail="testId cannot be changed; create a new case instead")
    _case_to_model(qv, data, case.ordinal, existing=case)
    manifest = read_manifest(qv)
    cases = db.query(QuestionCase).filter(QuestionCase.question_version_id == qv.id).all()
    # include pending changes made above to this ORM object
    cases = [case if c.id == case.id else c for c in cases]
    sync_manifest_cases(manifest, cases)
    write_manifest(qv, manifest)
    return case


def delete_case(db: Session, qv: QuestionVersion, test_id: str) -> None:
    if qv.status != "draft":
        raise HTTPException(status_code=409, detail="published/archived question versions are immutable")
    _invalidate_golden(qv)
    case = (
        db.query(QuestionCase)
        .filter(QuestionCase.question_version_id == qv.id, QuestionCase.test_id == test_id)
        .first()
    )
    if case is None:
        raise HTTPException(status_code=404, detail="case not found")
    remaining = (
        db.query(QuestionCase)
        .filter(QuestionCase.question_version_id == qv.id, QuestionCase.id != case.id)
        .all()
    )
    db.delete(case)
    manifest = read_manifest(qv)
    sync_manifest_cases(manifest, remaining)
    write_manifest(qv, manifest)


def create_version(
    db: Session,
    actor_id: uuid.UUID,
    question: Question,
    payload: dict,
) -> QuestionVersion:
    source_version = payload.get("sourceVersion")
    source = None
    if source_version is not None:
        source = (
            db.query(QuestionVersion)
            .filter(QuestionVersion.question_id == question.id, QuestionVersion.version == int(source_version))
            .first()
        )
    else:
        source = (
            db.query(QuestionVersion)
            .filter(QuestionVersion.question_id == question.id)
            .order_by(QuestionVersion.version.desc())
            .first()
        )
    if source is None:
        raise HTTPException(status_code=404, detail="source question version not found")
    max_version = (
        db.query(QuestionVersion.version)
        .filter(QuestionVersion.question_id == question.id)
        .order_by(QuestionVersion.version.desc())
        .first()
    )
    new_version = int(max_version[0]) + 1 if max_version else 1
    new_id = uuid.uuid4()
    root = Path(settings.labs_root) / str(new_id)
    source_root = lab_dir(source)
    if not (source_root / "question.yaml").is_file():
        raise HTTPException(status_code=409, detail="source question package is missing")
    root.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source_root, root)
    try:
        manifest = yaml.safe_load((root / "question.yaml").read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            raise HTTPException(status_code=409, detail="question.yaml is invalid")
        manifest["version"] = new_version
        title = payload.get("title", manifest.get("title", question.title))
        manifest["title"] = str(title)
        env_profile = payload.get("envProfile", manifest.get("env_profile", source.env_profile))
        if env_profile not in _allowed_profiles(db):
            raise HTTPException(status_code=400, detail=f"environment profile is not approved: {env_profile}")
        manifest["env_profile"] = env_profile
        max_score = int(payload.get("maxScore", manifest.get("max_score", source.max_score)))
        if payload.get("maxScore") is not None:
            scale_validation_points(manifest.get("validations", []) or [], max_score)
        manifest["max_score"] = max_score
        if payload.get("gdbRequired") is not None:
            manifest["gdb_required"] = bool(payload["gdbRequired"])
        if payload.get("partialCredit") is not None:
            manifest["partial_credit"] = bool(payload["partialCredit"])
        if payload.get("rubricVersion") is not None:
            manifest["rubric_version"] = str(payload["rubricVersion"])
        if payload.get("reference") is not None:
            manifest["reference"] = payload["reference"]
        readme = payload.get("readme")
        if readme is not None:
            (root / "public").mkdir(parents=True, exist_ok=True)
            (root / "public" / "README.md").write_text(str(readme), encoding="utf-8")
        # Persist the version/metadata updates before hashing and validation so
        # the draft package on disk always matches the DB row (version number,
        # title, env profile, scores and rubric metadata).
        (root / "question.yaml").write_text(
            yaml.safe_dump(manifest, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )
        # Validate the copied package with the same strict schema as import.
        prepared = _prepare_package(root, allowed_env_profiles=_allowed_profiles(db))
        qv = QuestionVersion(
            id=new_id,
            question_id=question.id,
            version=new_version,
            title=str(title),
            content_hash=prepared["package_hash"],
            max_score=prepared["max_score"],
            rubric=payload.get("rubric", source.rubric or {}),
            rubric_version=prepared["rubric_version"],
            env_profile=env_profile,
            env_profile_snapshot=profile_snapshot(_profile_for(db, env_profile)),
            gdb_required=prepared["gdb_required"],
            status="draft",
            package_path=str(root),
        )
        db.add(qv)
        db.flush()
        for case in [*prepared["samples"], *prepared["validations"]]:
            db.add(
                QuestionCase(
                    question_version_id=qv.id,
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
        return qv
    except Exception:
        shutil.rmtree(root, ignore_errors=True)
        raise


def update_version(
    db: Session,
    qv: QuestionVersion,
    payload: dict,
) -> QuestionVersion:
    if qv.status != "draft":
        raise HTTPException(status_code=409, detail="published/archived question versions are immutable")
    _invalidate_golden(qv)
    manifest = read_manifest(qv)
    cases = db.query(QuestionCase).filter(QuestionCase.question_version_id == qv.id).all()
    sync_manifest_cases(manifest, cases)
    env_profile = payload.get("envProfile")
    if env_profile is not None and env_profile not in _allowed_profiles(db):
        raise HTTPException(status_code=400, detail=f"environment profile is not approved: {env_profile}")
    max_score = payload.get("maxScore")
    if max_score is not None:
        max_score = int(max_score)
        if max_score <= 0:
            raise HTTPException(status_code=400, detail="maxScore must be positive")
        validations = manifest.get("validations") or []
        if _case_points_sum(cases) != max_score:
            scale_validation_points(validations, max_score)
            for item in validations:
                case = next(
                    (c for c in cases if c.kind == "validation" and c.test_id == str(item.get("id"))),
                    None,
                )
                if case is not None:
                    case.points = int(item.get("points", 0))
        manifest["max_score"] = max_score
        qv.max_score = max_score
    _apply_version_metadata(
        manifest,
        qv,
        title=payload.get("title"),
        max_score=None,
        rubric_version=payload.get("rubricVersion"),
        gdb_required=payload.get("gdbRequired"),
        env_profile=env_profile,
        partial_credit=payload.get("partialCredit"),
        reference=payload.get("reference"),
    )
    if payload.get("rubric") is not None:
        qv.rubric = payload["rubric"]
    if env_profile is not None:
        qv.env_profile_snapshot = profile_snapshot(_profile_for(db, env_profile))
    readme = payload.get("readme")
    if readme is not None:
        root = lab_dir(qv)
        (root / "public").mkdir(parents=True, exist_ok=True)
        (root / "public" / "README.md").write_text(str(readme), encoding="utf-8")
    # Update DB points for any scaled validations before writing the manifest.
    for case in cases:
        for item in manifest.get("validations", []) or []:
            if case.kind == "validation" and case.test_id == str(item.get("id")):
                case.points = int(item.get("points", 0))
    write_manifest(qv, manifest)
    return qv


def validate_version(db: Session, qv: QuestionVersion) -> dict:
    manifest = read_manifest(qv)
    cases = db.query(QuestionCase).filter(QuestionCase.question_version_id == qv.id).all()
    sync_manifest_cases(manifest, cases)
    manifest["version"] = qv.version
    manifest["title"] = qv.title or manifest.get("title", "")
    manifest["max_score"] = qv.max_score
    manifest["env_profile"] = qv.env_profile
    manifest["gdb_required"] = qv.gdb_required
    manifest["rubric_version"] = qv.rubric_version
    if (qv.rubric or {}).get("partial_credit") is not None:
        manifest["partial_credit"] = bool(qv.rubric["partial_credit"])
    return _validate_question_version(qv, db, manifest)


def version_is_referenced(db: Session, qv: QuestionVersion) -> bool:
    checks = (
        (AssignmentQuestionVersion, AssignmentQuestionVersion.question_version_id),
        (LabSession, LabSession.question_version_id),
        (Submission, Submission.question_version_id),
        (GradeRun, GradeRun.question_version_id),
    )
    for model, column in checks:
        if db.query(model.id).filter(column == qv.id).first() is not None:
            return True
    # A regrade batch points at an assignment-question version, not at a
    # question version, so it can only reference this question version through
    # that assignment-question version.
    batch = (
        db.query(RegradeBatch.id)
        .join(
            AssignmentQuestionVersion,
            AssignmentQuestionVersion.id == RegradeBatch.to_assignment_question_version_id,
        )
        .filter(AssignmentQuestionVersion.question_version_id == qv.id)
        .first()
    )
    return batch is not None


def delete_version(db: Session, qv: QuestionVersion) -> None:
    if version_is_referenced(db, qv):
        raise HTTPException(status_code=409, detail="question version is referenced; archive it instead")
    root = lab_dir(qv)
    db.delete(qv)
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
