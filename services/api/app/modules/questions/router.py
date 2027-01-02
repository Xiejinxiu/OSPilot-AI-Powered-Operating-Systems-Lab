"""HTTP routes for the question bank and question-version governance."""

import difflib
import os
import tempfile
import uuid
import zipfile
from pathlib import Path

import yaml
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
)
from fastapi.responses import FileResponse
from sqlalchemy import func, or_, text
from sqlalchemy.orm import Session

from ... import question_versions
from ...config import get_settings
from ...deploy_rules import golden_matches_content, publish_gate_satisfied
from ...env_profiles import resolve_profile_snapshot, selected_image
from ...infrastructure.agent_client import golden_run
from ...models import (
    Assignment,
    LabSession,
    Question,
    QuestionCase,
    QuestionCategory,
    QuestionTag,
    QuestionTagLink,
    QuestionVersion,
    Submission,
    User,
)
from ...question_import import _package_hash, import_question_batch, preview_question_batch
from ...security import get_current_user, get_db, require_roles
from ...services.node_scheduler import node_healthy
from ...shared.audit import audit
from ...shared.time import iso, now_utc
from .schemas import (
    QuestionCasePointsRequest,
    QuestionCaseWriteRequest,
    QuestionCategoryCreateRequest,
    QuestionBulkMetadataRequest,
    QuestionCategoryUpdateRequest,
    QuestionMetadataUpdateRequest,
    QuestionPublishRequest,
    QuestionRubricRequest,
    QuestionTagCreateRequest,
    QuestionTagUpdateRequest,
    QuestionVersionCreateRequest,
    QuestionVersionUpdateRequest,
)
from ..assignments.service import (
    apply_question_version_to_published_assignments,
    published_assignment_targets,
)
from .service import (
    _remove_temp_file,
    _require_question_version,
    refresh_question_status,
)

settings = get_settings()

router = APIRouter()

CATEGORY_TREE_LOCK_KEY = "question_categories:tree"


def _lock_category_tree(db: Session) -> None:
    if db.get_bind().dialect.name != "postgresql":
        return
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": CATEGORY_TREE_LOCK_KEY},
    )


def _category_dict(category: QuestionCategory, question_count: int = 0) -> dict:
    return {
        "id": str(category.id),
        "code": category.code,
        "name": category.name,
        "parentId": str(category.parent_id) if category.parent_id else None,
        "sortOrder": category.sort_order,
        "questionCount": question_count,
    }


def _question_tag_map(db: Session, question_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[dict]]:
    if not question_ids:
        return {}
    rows = (
        db.query(QuestionTagLink.question_id, QuestionTag)
        .join(QuestionTag, QuestionTag.id == QuestionTagLink.tag_id)
        .filter(QuestionTagLink.question_id.in_(question_ids))
        .order_by(QuestionTag.name.asc())
        .all()
    )
    result: dict[uuid.UUID, list[dict]] = {qid: [] for qid in question_ids}
    for question_id, tag in rows:
        result[question_id].append({"id": str(tag.id), "code": tag.code, "name": tag.name})
    return result


def _category_descendant_ids(db: Session, root_id: uuid.UUID) -> set[uuid.UUID]:
    children: dict[uuid.UUID | None, list[uuid.UUID]] = {}
    for category in db.query(QuestionCategory).all():
        children.setdefault(category.parent_id, []).append(category.id)
    result: set[uuid.UUID] = set()
    stack = [root_id]
    while stack:
        current = stack.pop()
        if current in result:
            continue
        result.add(current)
        stack.extend(children.get(current, []))
    return result


def _category_subtree_question_counts(
    categories: list[QuestionCategory], direct_counts: dict[uuid.UUID, int]
) -> dict[uuid.UUID, int]:
    children: dict[uuid.UUID | None, list[uuid.UUID]] = {}
    for category in categories:
        children.setdefault(category.parent_id, []).append(category.id)
    result: dict[uuid.UUID, int] = {}
    for category in categories:
        seen: set[uuid.UUID] = set()
        stack = [category.id]
        total = 0
        while stack:
            current = stack.pop()
            if current in seen:
                continue
            seen.add(current)
            total += int(direct_counts.get(current, 0))
            stack.extend(children.get(current, []))
        result[category.id] = total
    return result


def _tag_ids_for_filter(db: Session, key: str) -> list[uuid.UUID]:
    exact = db.query(QuestionTag.id).filter(QuestionTag.code == key).first()
    if exact is not None:
        return [exact[0]]
    return [row[0] for row in db.query(QuestionTag.id).filter(QuestionTag.name == key).all()]


def _tag_for_metadata(db: Session, key: str) -> QuestionTag:
    tag = db.query(QuestionTag).filter(QuestionTag.code == key).first()
    if tag is not None:
        return tag
    matches = db.query(QuestionTag).filter(QuestionTag.name == key).limit(2).all()
    if not matches:
        raise HTTPException(status_code=400, detail=f"unknown tag: {key}")
    if len(matches) > 1:
        raise HTTPException(status_code=400, detail=f"ambiguous tag name, use code: {key}")
    return matches[0]


@router.get("/api/v1/question-categories")
def question_categories(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[dict]:
    counts = dict(
        db.query(Question.category_id, func.count(Question.id)).group_by(Question.category_id).all()
    )
    rows = (
        db.query(QuestionCategory)
        .order_by(QuestionCategory.sort_order.asc(), QuestionCategory.code.asc())
        .all()
    )
    subtree_counts = _category_subtree_question_counts(rows, counts)
    return [_category_dict(category, subtree_counts.get(category.id, 0)) for category in rows]


@router.post("/api/v1/admin/question-categories", status_code=201)
def create_question_category(
    payload: QuestionCategoryCreateRequest,
    user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict:
    if payload.parent_id is not None and db.get(QuestionCategory, payload.parent_id) is None:
        raise HTTPException(status_code=404, detail="parent category not found")
    code = (payload.code or "").strip() or f"cat-{uuid.uuid4().hex[:10]}"
    if db.query(QuestionCategory).filter(QuestionCategory.code == code).first() is not None:
        raise HTTPException(status_code=409, detail="category code already exists")
    category = QuestionCategory(
        code=code,
        name=payload.name.strip(),
        parent_id=payload.parent_id,
        sort_order=payload.sort_order,
    )
    db.add(category)
    db.flush()
    audit(db, user.id, "question_category.create", "question_category", str(category.id), after={"code": code, "name": category.name, "parentId": str(category.parent_id) if category.parent_id else None})
    db.commit()
    return _category_dict(category)


@router.patch("/api/v1/admin/question-categories/{category_id}")
def update_question_category(
    category_id: uuid.UUID,
    payload: QuestionCategoryUpdateRequest,
    user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict:
    _lock_category_tree(db)
    category = db.get(QuestionCategory, category_id)
    if category is None:
        raise HTTPException(status_code=404, detail="category not found")
    provided = payload.model_fields_set
    if "parent_id" in provided and payload.parent_id is not None:
        if payload.parent_id == category.id:
            raise HTTPException(status_code=400, detail="category cannot be its own parent")
        parent = db.get(QuestionCategory, payload.parent_id)
        if parent is None:
            raise HTTPException(status_code=404, detail="parent category not found")
        if payload.parent_id in _category_descendant_ids(db, category.id):
            raise HTTPException(status_code=400, detail="category hierarchy would form a cycle")
    before = {"name": category.name, "parentId": str(category.parent_id) if category.parent_id else None, "sortOrder": category.sort_order}
    if payload.name is not None:
        category.name = payload.name.strip()
    if "parent_id" in provided:
        category.parent_id = payload.parent_id
    if payload.sort_order is not None:
        category.sort_order = payload.sort_order
    audit(db, user.id, "question_category.update", "question_category", str(category.id), before=before, after={"name": category.name, "parentId": str(category.parent_id) if category.parent_id else None, "sortOrder": category.sort_order})
    db.commit()
    return _category_dict(category)


@router.delete("/api/v1/admin/question-categories/{category_id}")
def delete_question_category(
    category_id: uuid.UUID,
    user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict:
    category = db.get(QuestionCategory, category_id)
    if category is None:
        raise HTTPException(status_code=404, detail="category not found")
    if db.query(QuestionCategory).filter(QuestionCategory.parent_id == category.id).first() is not None:
        raise HTTPException(status_code=409, detail="category has child categories")
    if db.query(Question).filter(Question.category_id == category.id).first() is not None:
        raise HTTPException(status_code=409, detail="category is in use by questions")
    audit(db, user.id, "question_category.delete", "question_category", str(category.id), after={"code": category.code, "name": category.name})
    db.delete(category)
    db.commit()
    return {"ok": True, "id": str(category_id)}


@router.get("/api/v1/question-tags")
def list_question_tags(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[dict]:
    counts = dict(
        db.query(QuestionTagLink.tag_id, func.count(QuestionTagLink.question_id))
        .group_by(QuestionTagLink.tag_id)
        .all()
    )
    tags = db.query(QuestionTag).order_by(QuestionTag.name.asc()).all()
    return [
        {"id": str(tag.id), "code": tag.code, "name": tag.name, "questionCount": int(counts.get(tag.id, 0))}
        for tag in tags
    ]


@router.post("/api/v1/admin/question-tags", status_code=201)
def create_question_tag(
    payload: QuestionTagCreateRequest,
    user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict:
    from ...question_import import normalize_tag

    normalized_code, normalized_name = normalize_tag(payload.name)
    code = (payload.code or "").strip() or normalized_code
    if db.query(QuestionTag).filter(QuestionTag.code == code).first() is not None:
        raise HTTPException(status_code=409, detail="tag code already exists")
    tag = QuestionTag(code=code, name=payload.name.strip() or normalized_name)
    db.add(tag)
    db.flush()
    audit(db, user.id, "question_tag.create", "question_tag", str(tag.id), after={"code": tag.code, "name": tag.name})
    db.commit()
    return {"id": str(tag.id), "code": tag.code, "name": tag.name, "questionCount": 0}


@router.patch("/api/v1/admin/question-tags/{tag_id}")
def update_question_tag(
    tag_id: uuid.UUID,
    payload: QuestionTagUpdateRequest,
    user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict:
    tag = db.get(QuestionTag, tag_id)
    if tag is None:
        raise HTTPException(status_code=404, detail="tag not found")
    before = {"name": tag.name}
    tag.name = payload.name.strip()
    audit(db, user.id, "question_tag.update", "question_tag", str(tag.id), before=before, after={"name": tag.name})
    db.commit()
    return {"id": str(tag.id), "code": tag.code, "name": tag.name}


@router.delete("/api/v1/admin/question-tags/{tag_id}")
def delete_question_tag(
    tag_id: uuid.UUID,
    user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict:
    tag = db.get(QuestionTag, tag_id)
    if tag is None:
        raise HTTPException(status_code=404, detail="tag not found")
    audit(db, user.id, "question_tag.delete", "question_tag", str(tag.id), after={"code": tag.code, "name": tag.name})
    db.query(QuestionTagLink).filter(QuestionTagLink.tag_id == tag.id).delete(synchronize_session=False)
    db.delete(tag)
    db.commit()
    return {"ok": True, "id": str(tag_id)}


@router.get("/api/v1/questions")
def list_questions(
    category: str | None = None,
    tag: list[str] | None = Query(default=None),
    q: str | None = None,
    include_descendants: bool = False,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> list[dict]:
    query = db.query(Question)
    if category:
        category_row = db.query(QuestionCategory).filter(QuestionCategory.code == category).first()
        if category_row is None:
            return []
        if include_descendants:
            query = query.filter(Question.category_id.in_(_category_descendant_ids(db, category_row.id)))
        else:
            query = query.filter(Question.category_id == category_row.id)
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        query = query.filter(or_(Question.title.ilike(pattern), Question.slug.ilike(pattern)))
    tag_codes = [item.strip() for item in (tag or []) if item and item.strip()]
    if tag_codes:
        for tag_code in tag_codes:
            tag_ids = _tag_ids_for_filter(db, tag_code)
            if not tag_ids:
                return []
            tagged_ids = db.query(QuestionTagLink.question_id).filter(QuestionTagLink.tag_id.in_(tag_ids))
            query = query.filter(Question.id.in_(tagged_ids))
    rows = query.order_by(Question.slug.asc()).all()
    tag_map = _question_tag_map(db, [row.id for row in rows])
    out = []
    for question in rows:
        qcategory = db.get(QuestionCategory, question.category_id)
        versions = (
            db.query(QuestionVersion)
            .filter(QuestionVersion.question_id == question.id)
            .order_by(QuestionVersion.version.desc())
            .all()
        )
        out.append(
            {
                "id": str(question.id),
                "slug": question.slug,
                "title": question.title,
                "status": question.status,
                "category": {"code": qcategory.code, "name": qcategory.name, "id": str(qcategory.id), "parentId": str(qcategory.parent_id) if qcategory.parent_id else None} if qcategory else None,
                "tags": tag_map.get(question.id, []),
                "versions": [
                    {
                        "id": str(v.id),
                        "version": v.version,
                        "title": v.title or question.title,
                        "maxScore": v.max_score,
                        "status": v.status,
                        "gdbRequired": v.gdb_required,
                        "envProfile": v.env_profile,
                        "rubricVersion": v.rubric_version,
                        "contentHash": v.content_hash,
                        "goldenStatus": (
                            "passed"
                            if (v.golden_result or {}).get("status") == "done"
                            and (v.golden_result or {}).get("score") == v.max_score
                            else "failed"
                            if v.golden_result
                            else "not_run"
                        ),
                        "publishedAt": iso(v.published_at),
                    }
                    for v in versions
                ],
            }
        )
    return out


@router.post("/api/v1/teacher/questions/bulk-metadata")
def bulk_update_question_metadata(
    payload: QuestionBulkMetadataRequest,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    question_ids = list(dict.fromkeys(payload.question_ids))
    questions = db.query(Question).filter(Question.id.in_(question_ids)).all()
    found_ids = {question.id for question in questions}
    missing = [str(qid) for qid in question_ids if qid not in found_ids]
    if missing:
        raise HTTPException(status_code=404, detail=f"questions not found: {', '.join(missing[:10])}")
    provided = payload.model_fields_set
    if "category_id" in provided and payload.category_id is None:
        raise HTTPException(status_code=400, detail="categoryId cannot be null")
    category = None
    if "category_id" in provided and payload.category_id is not None:
        category = db.get(QuestionCategory, payload.category_id)
        if category is None:
            raise HTTPException(status_code=404, detail="category not found")
    requested_tag_ids: list[uuid.UUID] = []
    tag_ids: list[uuid.UUID] | None = None
    if "tags" in provided and payload.tags is not None:
        for raw in payload.tags:
            key = str(raw).strip()
            if not key:
                continue
            tag = _tag_for_metadata(db, key)
            if tag.id not in requested_tag_ids:
                requested_tag_ids.append(tag.id)
        tag_ids = [] if payload.tag_mode == "remove" else requested_tag_ids
    if category is None and ("tags" not in provided or tag_ids is None):
        raise HTTPException(status_code=400, detail="categoryId or tags is required")
    if "tags" in provided and payload.tags is not None:
        for question in questions:
            current_ids = {
                row[0]
                for row in db.query(QuestionTagLink.tag_id)
                .filter(QuestionTagLink.question_id == question.id)
                .all()
            }
            if payload.tag_mode == "add":
                final_ids = current_ids | set(tag_ids or [])
            elif payload.tag_mode == "replace":
                final_ids = set(tag_ids or [])
            else:
                final_ids = current_ids - set(requested_tag_ids)
            for tag_id in current_ids - final_ids:
                db.query(QuestionTagLink).filter(
                    QuestionTagLink.question_id == question.id, QuestionTagLink.tag_id == tag_id
                ).delete(synchronize_session=False)
            for tag_id in final_ids - current_ids:
                db.add(QuestionTagLink(question_id=question.id, tag_id=tag_id))
    for question in questions:
        if category is not None:
            question.category_id = category.id
    audit(
        db,
        user.id,
        "question.bulk_metadata",
        "question",
        "bulk",
        before={"questionCount": len(questions)},
        after={
            "questionIds": [str(qid) for qid in question_ids],
            "categoryId": str(category.id) if category is not None else None,
            "tags": payload.tags if "tags" in provided else None,
            "tagMode": payload.tag_mode if "tags" in provided else None,
        },
    )
    db.commit()
    return {
        "updated": len(questions),
        "questionIds": [str(q.id) for q in questions],
        "categoryId": str(category.id) if category is not None else None,
        "tags": payload.tags if "tags" in provided else None,
        "tagMode": payload.tag_mode if "tags" in provided else None,
    }


@router.patch("/api/v1/teacher/questions/{question_id}")
def update_question_metadata(
    question_id: uuid.UUID,
    payload: QuestionMetadataUpdateRequest,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    question = db.get(Question, question_id)
    if question is None:
        raise HTTPException(status_code=404, detail="question not found")
    provided = payload.model_fields_set
    if "category_id" in provided and payload.category_id is None:
        raise HTTPException(status_code=400, detail="categoryId cannot be null")
    before = {"title": question.title, "categoryId": str(question.category_id)}
    if payload.title is not None:
        question.title = payload.title.strip()
    if "category_id" in provided and payload.category_id is not None:
        category = db.get(QuestionCategory, payload.category_id)
        if category is None:
            raise HTTPException(status_code=404, detail="category not found")
        question.category_id = category.id
    if "tags" in provided and payload.tags is not None:
        tag_ids: list[uuid.UUID] = []
        for raw in payload.tags:
            key = str(raw).strip()
            if not key:
                continue
            tag = _tag_for_metadata(db, key)
            if tag.id not in tag_ids:
                tag_ids.append(tag.id)
        db.query(QuestionTagLink).filter(QuestionTagLink.question_id == question.id).delete(synchronize_session=False)
        db.flush()
        for tag_id in tag_ids:
            db.add(QuestionTagLink(question_id=question.id, tag_id=tag_id))
    audit(
        db,
        user.id,
        "question.metadata.update",
        "question",
        str(question.id),
        before=before,
        after={"title": question.title, "categoryId": str(question.category_id), "tags": payload.tags if "tags" in provided else None},
    )
    db.commit()
    return {"id": str(question.id), "slug": question.slug, "title": question.title, "categoryId": str(question.category_id)}


def _asset_text(base: Path, key: str | None) -> str | None:
    if not key:
        return None
    try:
        path = (base / key).resolve()
        root = base.resolve()
        path.relative_to(root)
    except (ValueError, OSError):
        return None
    if not path.is_file():
        return None
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _case_diff_fields(case: QuestionCase) -> dict:
    return {
        "kind": case.kind,
        "points": case.points,
        "layer": case.layer,
        "validator": case.validator,
        "config": case.config or {},
        "inputKey": case.input_key,
        "expectedKey": case.expected_key,
        "timeoutMs": case.timeout_ms,
        "dependencies": case.dependencies or [],
    }


@router.get("/api/v1/teacher/questions/{question_id}/version-diff")
def question_version_diff(
    question_id: uuid.UUID,
    from_version: int = Query(alias="fromVersion"),
    to_version: int = Query(alias="toVersion"),
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    question = db.get(Question, question_id)
    if question is None:
        raise HTTPException(status_code=404, detail="question not found")
    from_qv = (
        db.query(QuestionVersion)
        .filter(QuestionVersion.question_id == question.id, QuestionVersion.version == from_version)
        .first()
    )
    to_qv = (
        db.query(QuestionVersion)
        .filter(QuestionVersion.question_id == question.id, QuestionVersion.version == to_version)
        .first()
    )
    if from_qv is None or to_qv is None:
        raise HTTPException(status_code=404, detail="question version not found")
    fields = []
    base_fields = [
        ("title", from_qv.title, to_qv.title),
        ("maxScore", from_qv.max_score, to_qv.max_score),
        ("envProfile", from_qv.env_profile, to_qv.env_profile),
        ("gdbRequired", from_qv.gdb_required, to_qv.gdb_required),
        ("partialCredit", bool((from_qv.rubric or {}).get("partial_credit", True)), bool((to_qv.rubric or {}).get("partial_credit", True))),
        ("rubricVersion", from_qv.rubric_version, to_qv.rubric_version),
        ("rubric", from_qv.rubric or {}, to_qv.rubric or {}),
    ]
    for name, before, after in base_fields:
        fields.append({"field": name, "before": before, "after": after, "changed": before != after})
    from_root = question_versions.lab_dir(from_qv)
    to_root = question_versions.lab_dir(to_qv)
    from_readme = _asset_text(from_root, "public/README.md") or ""
    to_readme = _asset_text(to_root, "public/README.md") or ""
    readme_changed = from_readme != to_readme
    readme_diff = ""
    if readme_changed:
        readme_diff = "\n".join(
            difflib.unified_diff(
                from_readme.splitlines(),
                to_readme.splitlines(),
                fromfile=f"v{from_version}/public/README.md",
                tofile=f"v{to_version}/public/README.md",
                lineterm="",
            )
        )[:50000]
    from_cases = {
        case.test_id: case
        for case in db.query(QuestionCase).filter(QuestionCase.question_version_id == from_qv.id).all()
    }
    to_cases = {
        case.test_id: case
        for case in db.query(QuestionCase).filter(QuestionCase.question_version_id == to_qv.id).all()
    }
    added = [_case_diff_fields(case) | {"testId": case.test_id} for tid, case in to_cases.items() if tid not in from_cases]
    removed = [_case_diff_fields(case) | {"testId": case.test_id} for tid, case in from_cases.items() if tid not in to_cases]
    changed_cases = []
    unchanged_count = 0
    for test_id, from_case in from_cases.items():
        to_case = to_cases.get(test_id)
        if to_case is None:
            continue
        before_fields = _case_diff_fields(from_case)
        after_fields = _case_diff_fields(to_case)
        changes = [
            {"field": key, "before": before_fields[key], "after": after_fields[key]}
            for key in before_fields
            if before_fields[key] != after_fields[key]
        ]
        from_base = from_root / ("public" if from_case.kind == "sample" else "private")
        to_base = to_root / ("public" if to_case.kind == "sample" else "private")
        content_diffs = []
        for label, before_key, after_key in (
            ("input", from_case.input_key, to_case.input_key),
            ("expected", from_case.expected_key, to_case.expected_key),
        ):
            before_text = _asset_text(from_base, before_key)
            after_text = _asset_text(to_base, after_key)
            if before_text != after_text:
                diff_text = ""
                if before_text is not None or after_text is not None:
                    diff_text = "\n".join(
                        difflib.unified_diff(
                            (before_text or "").splitlines(),
                            (after_text or "").splitlines(),
                            fromfile=f"v{from_version}:{before_key or label}",
                            tofile=f"v{to_version}:{after_key or label}",
                            lineterm="",
                        )
                    )[:20000]
                content_diffs.append({"file": label, "diff": diff_text})
        if changes or content_diffs:
            changed_cases.append({"testId": test_id, "changes": changes, "contentDiffs": content_diffs})
        else:
            unchanged_count += 1
    changed = (
        any(item["changed"] for item in fields)
        or readme_changed
        or bool(added)
        or bool(removed)
        or bool(changed_cases)
    )
    audit(
        db,
        user.id,
        "question.version_diff",
        "question",
        str(question.id),
        after={"question": question.slug, "fromVersion": from_version, "toVersion": to_version},
    )
    db.commit()
    return {
        "questionId": str(question.id),
        "slug": question.slug,
        "fromVersion": from_version,
        "toVersion": to_version,
        "changed": changed,
        "fields": fields,
        "readme": {"changed": readme_changed, "diff": readme_diff},
        "cases": {
            "added": added,
            "removed": removed,
            "changed": changed_cases,
            "unchanged": unchanged_count,
        },
    }


@router.get("/api/v1/questions/{question_id}/versions/{version}/cases/{test_id}/content")
@router.get("/api/v1/teacher/questions/{question_id}/versions/{version}/cases/{test_id}/content")
def get_question_case_content(
    question_id: uuid.UUID,
    version: int,
    test_id: str,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    question, qv = _require_question_version(db, question_id, version)
    case = (
        db.query(QuestionCase)
        .filter(QuestionCase.question_version_id == qv.id, QuestionCase.test_id == test_id)
        .first()
    )
    if case is None:
        raise HTTPException(status_code=404, detail="case not found")
    input_content, expected_content = question_versions.read_case_content(qv, case)
    audit(
        db,
        user.id,
        "question.case_content.view",
        "question_version",
        str(qv.id),
        after={"question": question.slug, "version": qv.version, "testId": test_id, "teacherView": True},
    )
    db.commit()
    return {
        "testId": case.test_id,
        "kind": case.kind,
        "inputKey": case.input_key,
        "expectedKey": case.expected_key,
        "inputContent": input_content,
        "expectedContent": expected_content,
        "readOnly": qv.status != "draft",
    }


@router.get("/api/v1/questions/{question_id}/versions/{version}")
@router.get("/api/v1/teacher/questions/{question_id}/versions/{version}")
def question_version_detail(
    question_id: uuid.UUID,
    version: int,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    question = db.get(Question, question_id)
    if not question:
        raise HTTPException(status_code=404, detail="question not found")
    qv = (
        db.query(QuestionVersion)
        .filter(QuestionVersion.question_id == question.id, QuestionVersion.version == version)
        .first()
    )
    if not qv:
        raise HTTPException(status_code=404, detail="question version not found")
    audit(
        db,
        user.id,
        "question_version.view",
        "question_version",
        str(qv.id),
        after={"teacherView": True, "version": qv.version},
    )
    db.commit()
    cases = (
        db.query(QuestionCase)
        .filter(QuestionCase.question_version_id == qv.id)
        .order_by(QuestionCase.kind.asc(), QuestionCase.ordinal.asc())
        .all()
    )
    readme = None
    lab_dir = Path(qv.package_path) if qv.package_path else Path(settings.labs_root) / str(qv.id)
    readme_path = lab_dir / "public" / "README.md"
    try:
        if readme_path.is_file():
            readme = readme_path.read_text(encoding="utf-8")[:200000]
    except Exception:
        readme = None
    return {
        "id": str(qv.id),
        "questionId": str(question.id),
        "slug": question.slug,
        "title": qv.title or question.title,
        "version": qv.version,
        "maxScore": qv.max_score,
        "status": qv.status,
        "gdbRequired": qv.gdb_required,
        "envProfile": qv.env_profile,
        "envProfileSnapshot": qv.env_profile_snapshot,
        "rubric": qv.rubric,
        "rubricVersion": qv.rubric_version,
        "contentHash": qv.content_hash,
        "goldenResult": qv.golden_result,
        "goldenAt": iso(qv.golden_at),
        "publishedAt": iso(qv.published_at),
        "readme": readme,
        "cases": [
            {
                "id": str(c.id),
                "testId": c.test_id,
                "kind": c.kind,
                "points": c.points,
                "layer": c.layer,
                "validator": c.validator,
                "config": c.config,
                "inputKey": c.input_key,
                "expectedKey": c.expected_key,
                "ordinal": c.ordinal,
                "timeoutMs": c.timeout_ms,
                "dependencies": c.dependencies,
            }
            for c in cases
        ],
    }


@router.patch("/api/v1/questions/{question_id}/versions/{version}/cases")
@router.patch("/api/v1/teacher/questions/{question_id}/versions/{version}/cases")
def update_question_case_points(
    question_id: uuid.UUID,
    version: int,
    payload: QuestionCasePointsRequest,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    question = db.get(Question, question_id)
    if not question:
        raise HTTPException(status_code=404, detail="question not found")
    qv = (
        db.query(QuestionVersion)
        .filter(QuestionVersion.question_id == question.id, QuestionVersion.version == version)
        .first()
    )
    if not qv:
        raise HTTPException(status_code=404, detail="question version not found")
    if qv.status != "draft":
        raise HTTPException(status_code=409, detail="published/archived question versions are immutable")
    cases = (
        db.query(QuestionCase)
        .filter(QuestionCase.question_version_id == qv.id, QuestionCase.kind == "validation")
        .all()
    )
    by_id = {case.test_id: case for case in cases}
    submitted = {item.test_id: item.points for item in payload.cases}
    if len(submitted) != len(payload.cases) or set(submitted) != set(by_id):
        raise HTTPException(status_code=400, detail="all validation cases must be supplied exactly once")
    if sum(submitted.values()) != qv.max_score:
        raise HTTPException(status_code=409, detail="validation points must sum to max_score")
    lab_dir = Path(qv.package_path) if qv.package_path else Path(settings.labs_root) / str(qv.id)
    yaml_path = lab_dir / "question.yaml"
    if not yaml_path.is_file():
        raise HTTPException(status_code=409, detail="question package is missing")
    manifest = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise HTTPException(status_code=409, detail="question.yaml is invalid")
    validations = manifest.get("validations") or []
    manifest_ids = {str(item.get("id")) for item in validations if isinstance(item, dict)}
    if manifest_ids != set(by_id):
        raise HTTPException(status_code=409, detail="question package cases do not match database")
    before = {case.test_id: case.points for case in cases}
    for item in validations:
        if isinstance(item, dict) and str(item.get("id")) in submitted:
            item["points"] = submitted[str(item.get("id"))]
    for test_id, points in submitted.items():
        by_id[test_id].points = points
    qv.golden_result = None
    qv.golden_at = None
    yaml_path.write_text(yaml.safe_dump(manifest, sort_keys=False, allow_unicode=True), encoding="utf-8")
    qv.content_hash = _package_hash(lab_dir)
    audit(
        db,
        user.id,
        "question.case_points",
        "question_version",
        str(qv.id),
        after={"version": qv.version, "before": before, "after": submitted, "contentHash": qv.content_hash},
    )
    db.commit()
    return question_version_detail(question_id, version, user, db)


@router.get("/api/v1/teacher/questions/{question_id}/versions/{version}/publish-preview")
def preview_publish_question_version(
    question_id: uuid.UUID,
    version: int,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    question, qv = _require_question_version(db, question_id, version)
    golden = qv.golden_result or {}
    golden_passed = bool(
        publish_gate_satisfied(golden.get("status"), golden.get("score"), qv.max_score)
        and golden_matches_content(golden, qv.content_hash)
    )
    targets = published_assignment_targets(db, question, qv)
    out_targets = []
    total_submissions = 0
    all_students: set[uuid.UUID] = set()
    total_active_sessions = 0
    for aq, assignment, current, current_qv in targets:
        submissions = db.query(Submission).filter(Submission.assignment_question_id == aq.id).all()
        student_ids = {submission.user_id for submission in submissions}
        active_sessions = (
            db.query(func.count(LabSession.id))
            .filter(
                LabSession.assignment_question_id == aq.id,
                LabSession.status.in_(["creating", "ready", "idle"]),
            )
            .scalar()
            or 0
        )
        total_submissions += len(submissions)
        all_students.update(student_ids)
        total_active_sessions += int(active_sessions)
        out_targets.append(
            {
                "assignmentId": str(assignment.id),
                "assignmentTitle": assignment.title,
                "assignmentQuestionId": str(aq.id),
                "currentAssignmentQuestionVersionId": str(current.id),
                "currentQuestionVersionId": str(current_qv.id),
                "currentQuestionVersion": current_qv.version,
                "maxScore": current.max_score,
                "totalSubmissions": len(submissions),
                "studentCount": len(student_ids),
                "activeSessions": int(active_sessions),
            }
        )
    return {
        "questionId": str(question.id),
        "slug": question.slug,
        "title": qv.title or question.title,
        "versionId": str(qv.id),
        "version": qv.version,
        "status": qv.status,
        "maxScore": qv.max_score,
        "contentHash": qv.content_hash,
        "goldenPassed": golden_passed,
        "goldenScore": golden.get("score"),
        "targets": out_targets,
        "totalAssignments": len(out_targets),
        "totalSubmissions": total_submissions,
        "totalStudents": len(all_students),
        "totalActiveSessions": total_active_sessions,
        "willAutoRegrade": len(out_targets) > 0,
    }


@router.post("/api/v1/questions/{question_id}/versions/{version}/publish")
@router.post("/api/v1/teacher/questions/{question_id}/versions/{version}/publish")
def publish_question_version(
    question_id: uuid.UUID,
    version: int,
    payload: QuestionPublishRequest | None = None,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    question = db.get(Question, question_id)
    if not question:
        raise HTTPException(status_code=404, detail="question not found")
    qv = (
        db.query(QuestionVersion)
        .filter(QuestionVersion.question_id == question.id, QuestionVersion.version == version)
        .first()
    )
    if not qv:
        raise HTTPException(status_code=404, detail="question version not found")
    if qv.status == "published":
        return {"questionId": str(question.id), "questionVersionId": str(qv.id), "version": qv.version, "status": qv.status}
    if qv.status == "archived":
        raise HTTPException(status_code=409, detail="archived question version cannot be published")
    # Validate the complete package (manifest, files, points, environment
    # profile) and require a successful golden run for the current content.
    question_versions.validate_version(db, qv)
    golden = qv.golden_result or {}
    if not publish_gate_satisfied(golden.get("status"), golden.get("score"), qv.max_score):
        raise HTTPException(
            status_code=409,
            detail="golden run must pass with full max_score before publishing",
        )
    if not golden_matches_content(golden, qv.content_hash):
        raise HTTPException(
            status_code=409,
            detail="golden run was made on different content; run golden-run again before publishing",
        )
    now = now_utc()
    qv.status = "published"
    qv.published_at = now
    if qv.title:
        question.title = qv.title
    refresh_question_status(db, question)
    apply_to_assignments = payload.apply_to_published_assignments if payload is not None else True
    applied = (
        apply_question_version_to_published_assignments(db, user, question, qv, now)
        if apply_to_assignments
        else []
    )
    audit(
        db,
        user.id,
        "question.publish",
        "question_version",
        str(qv.id),
        after={
            "question": question.slug,
            "version": qv.version,
            "applyToPublishedAssignments": apply_to_assignments,
            "appliedAssignments": [
                {
                    "assignmentId": str(item["assignmentId"]),
                    "assignmentQuestionId": str(item["assignmentQuestionId"]),
                    "regradeBatchId": str(item["regradeBatchId"]) if item["regradeBatchId"] else None,
                }
                for item in applied
            ],
        },
    )
    db.commit()
    return {
        "questionId": str(question.id),
        "questionVersionId": str(qv.id),
        "version": qv.version,
        "status": qv.status,
        "appliedAssignments": applied,
        "regradeBatchIds": [item["regradeBatchId"] for item in applied if item["regradeBatchId"]],
    }


@router.post("/api/v1/questions/{question_id}/versions/{version}/archive")
@router.post("/api/v1/teacher/questions/{question_id}/versions/{version}/archive")
def archive_question_version(
    question_id: uuid.UUID,
    version: int,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    question = db.get(Question, question_id)
    if not question:
        raise HTTPException(status_code=404, detail="question not found")
    qv = (
        db.query(QuestionVersion)
        .filter(QuestionVersion.question_id == question.id, QuestionVersion.version == version)
        .first()
    )
    if not qv:
        raise HTTPException(status_code=404, detail="question version not found")
    if qv.status != "archived":
        qv.status = "archived"
        refresh_question_status(db, question)
        audit(db, user.id, "question.archive", "question_version", str(qv.id), after={"question": question.slug, "version": qv.version})
        db.commit()
    return {"questionId": str(question.id), "questionVersionId": str(qv.id), "version": qv.version, "status": qv.status}


@router.post("/api/v1/questions/import")
async def import_questions(
    file: UploadFile = File(...),
    publish: bool = Form(False),
    replace_draft: bool = Form(False, alias="replaceDraft"),
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    if publish:
        raise HTTPException(
            status_code=400,
            detail="question import always creates drafts; validate, run golden-run, then publish",
        )
    content = await file.read()
    imported = import_question_batch(db, user.id, content, publish=False, replace_draft=replace_draft)
    return {"imported": imported}


@router.post("/api/v1/questions/import/preview")
async def preview_questions_import(
    file: UploadFile = File(...),
    replace_draft: bool = Form(False, alias="replaceDraft"),
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    content = await file.read()
    return preview_question_batch(db, content, replace_draft=replace_draft)


@router.get("/api/v1/teacher/questions/{question_id}/versions/{version}/export")
def export_question_version_package(
    question_id: uuid.UUID,
    version: int,
    background_tasks: BackgroundTasks,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
):
    question, qv = _require_question_version(db, question_id, version)
    lab_dir = (
        Path(qv.package_path) if qv.package_path else Path(settings.labs_root) / str(qv.id)
    ).resolve()
    labs_root = Path(settings.labs_root).resolve()
    try:
        lab_dir.relative_to(labs_root)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail="question package path is invalid") from exc
    if not lab_dir.is_dir():
        raise HTTPException(status_code=404, detail="question package not found")

    fd, temp_name = tempfile.mkstemp(prefix="ospilot-question-", suffix=".zip")
    os.close(fd)
    try:
        with zipfile.ZipFile(temp_name, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(lab_dir.rglob("*")):
                if not path.is_file() or path.is_symlink():
                    continue
                relative = path.relative_to(lab_dir)
                if "__pycache__" in relative.parts or path.suffix == ".pyc":
                    continue
                archive.write(path, Path(question.slug) / relative)
    except Exception:
        _remove_temp_file(temp_name)
        raise
    audit(
        db,
        user.id,
        "question.export",
        "question_version",
        str(qv.id),
        after={"question": question.slug, "version": qv.version},
    )
    db.commit()
    background_tasks.add_task(_remove_temp_file, temp_name)
    return FileResponse(
        temp_name,
        media_type="application/zip",
        filename=f"{question.slug}-v{qv.version}.zip",
    )


@router.post("/api/v1/questions/{question_id}/versions")
@router.post("/api/v1/teacher/questions/{question_id}/versions")
def create_question_version(
    question_id: uuid.UUID,
    payload: QuestionVersionCreateRequest,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    question = db.get(Question, question_id)
    if question is None:
        raise HTTPException(status_code=404, detail="question not found")
    qv = question_versions.create_version(
        db, user.id, question, payload.model_dump(by_alias=True, exclude_none=True)
    )
    audit(
        db,
        user.id,
        "question.version.create",
        "question_version",
        str(qv.id),
        after={"question": question.slug, "version": qv.version, "source": payload.source_version},
    )
    db.commit()
    return question_version_detail(question_id, qv.version, user, db)


@router.put("/api/v1/questions/{question_id}/versions/{version}")
@router.put("/api/v1/teacher/questions/{question_id}/versions/{version}")
def update_question_version(
    question_id: uuid.UUID,
    version: int,
    payload: QuestionVersionUpdateRequest,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    question, qv = _require_question_version(db, question_id, version)
    question_versions.update_version(db, qv, payload.model_dump(by_alias=True, exclude_none=True))
    audit(
        db,
        user.id,
        "question.version.update",
        "question_version",
        str(qv.id),
        after={"question": question.slug, "version": qv.version},
    )
    db.commit()
    return question_version_detail(question_id, version, user, db)


@router.delete("/api/v1/teacher/questions/{question_id}/versions/{version}")
@router.delete("/api/v1/questions/{question_id}/versions/{version}")
def delete_question_version(
    question_id: uuid.UUID,
    version: int,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    question, qv = _require_question_version(db, question_id, version)
    question_versions.delete_version(db, qv)
    audit(
        db,
        user.id,
        "question.version.delete",
        "question_version",
        str(qv.id),
        after={"question": question.slug, "version": qv.version},
    )
    db.flush()
    refresh_question_status(db, question)
    db.commit()
    return {"ok": True, "questionId": str(question.id), "version": version}


@router.post("/api/v1/teacher/questions/{question_id}/versions/{version}/cases")
@router.post("/api/v1/questions/{question_id}/versions/{version}/cases")
def create_question_case(
    question_id: uuid.UUID,
    version: int,
    payload: QuestionCaseWriteRequest,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    question, qv = _require_question_version(db, question_id, version)
    data = payload.model_dump(by_alias=True, exclude_none=True)
    if not data.get("kind"):
        data["kind"] = "validation"
    case = question_versions.create_case(db, qv, data)
    audit(
        db,
        user.id,
        "question.case.create",
        "question_version",
        str(qv.id),
        after={"question": question.slug, "version": qv.version, "testId": case.test_id, "kind": case.kind},
    )
    db.commit()
    return question_version_detail(question_id, version, user, db)


@router.put("/api/v1/teacher/questions/{question_id}/versions/{version}/cases")
@router.put("/api/v1/questions/{question_id}/versions/{version}/cases")
def update_question_case_by_body(
    question_id: uuid.UUID,
    version: int,
    payload: QuestionCaseWriteRequest,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    if not payload.test_id:
        raise HTTPException(status_code=400, detail="testId is required")
    return _update_question_case_impl(question_id, version, payload.test_id, payload, user, db)


@router.put("/api/v1/teacher/questions/{question_id}/versions/{version}/cases/{test_id}")
@router.put("/api/v1/questions/{question_id}/versions/{version}/cases/{test_id}")
def update_question_case(
    question_id: uuid.UUID,
    version: int,
    test_id: str,
    payload: QuestionCaseWriteRequest,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    return _update_question_case_impl(question_id, version, test_id, payload, user, db)


def _update_question_case_impl(
    question_id: uuid.UUID,
    version: int,
    test_id: str,
    payload: QuestionCaseWriteRequest,
    user: User,
    db: Session,
) -> dict:
    question, qv = _require_question_version(db, question_id, version)
    case = question_versions.update_case(
        db, qv, test_id, payload.model_dump(by_alias=True, exclude_none=True)
    )
    audit(
        db,
        user.id,
        "question.case.update",
        "question_version",
        str(qv.id),
        after={"question": question.slug, "version": qv.version, "testId": case.test_id},
    )
    db.commit()
    return question_version_detail(question_id, version, user, db)


@router.delete("/api/v1/teacher/questions/{question_id}/versions/{version}/cases/{test_id}")
@router.delete("/api/v1/questions/{question_id}/versions/{version}/cases/{test_id}")
def delete_question_case(
    question_id: uuid.UUID,
    version: int,
    test_id: str,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    question, qv = _require_question_version(db, question_id, version)
    question_versions.delete_case(db, qv, test_id)
    audit(
        db,
        user.id,
        "question.case.delete",
        "question_version",
        str(qv.id),
        after={"question": question.slug, "version": qv.version, "testId": test_id},
    )
    db.commit()
    return question_version_detail(question_id, version, user, db)


@router.delete("/api/v1/teacher/questions/{question_id}/versions/{version}/cases")
@router.delete("/api/v1/questions/{question_id}/versions/{version}/cases")
def delete_question_case_by_query(
    question_id: uuid.UUID,
    version: int,
    testId: str,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    return _delete_question_case_impl(question_id, version, testId, user, db)


def _delete_question_case_impl(
    question_id: uuid.UUID,
    version: int,
    test_id: str,
    user: User,
    db: Session,
) -> dict:
    question, qv = _require_question_version(db, question_id, version)
    question_versions.delete_case(db, qv, test_id)
    audit(
        db,
        user.id,
        "question.case.delete",
        "question_version",
        str(qv.id),
        after={"question": question.slug, "version": qv.version, "testId": test_id},
    )
    db.commit()
    return question_version_detail(question_id, version, user, db)


@router.put("/api/v1/teacher/questions/{question_id}/versions/{version}/rubric")
@router.put("/api/v1/questions/{question_id}/versions/{version}/rubric")
def update_question_rubric(
    question_id: uuid.UUID,
    version: int,
    payload: QuestionRubricRequest,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    question, qv = _require_question_version(db, question_id, version)
    question_versions.update_version(
        db,
        qv,
        {
            "rubric": payload.rubric,
            "rubricVersion": payload.rubric_version,
        },
    )
    audit(
        db,
        user.id,
        "question.rubric.update",
        "question_version",
        str(qv.id),
        after={"question": question.slug, "version": qv.version, "rubricVersion": qv.rubric_version},
    )
    db.commit()
    return question_version_detail(question_id, version, user, db)


@router.post("/api/v1/teacher/questions/{question_id}/versions/{version}/validate")
@router.post("/api/v1/questions/{question_id}/versions/{version}/validate")
def validate_question_version(
    question_id: uuid.UUID,
    version: int,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    question, qv = _require_question_version(db, question_id, version)
    if qv.status != "draft":
        raise HTTPException(status_code=409, detail="only draft question versions can be validated")
    prepared = question_versions.validate_version(db, qv)
    audit(
        db,
        user.id,
        "question.validate",
        "question_version",
        str(qv.id),
        after={"question": question.slug, "version": qv.version, "contentHash": qv.content_hash},
    )
    db.commit()
    return {
        "valid": True,
        "questionId": str(question.id),
        "questionVersionId": str(qv.id),
        "version": qv.version,
        "maxScore": prepared["max_score"],
        "sampleCount": len(prepared["samples"]),
        "validationCount": len(prepared["validations"]),
        "contentHash": qv.content_hash,
    }


@router.post("/api/v1/teacher/questions/{question_id}/versions/{version}/golden-run")
@router.post("/api/v1/questions/{question_id}/versions/{version}/golden-run")
def golden_run_question_version(
    question_id: uuid.UUID,
    version: int,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    question, qv = _require_question_version(db, question_id, version)
    if qv.status != "draft":
        raise HTTPException(status_code=409, detail="golden run is only available for draft versions")
    prepared = question_versions.validate_version(db, qv)
    db.commit()
    profile = resolve_profile_snapshot(db, qv.env_profile, qv.env_profile_snapshot)
    toolchain_image = selected_image(profile, "toolchainImage", "")
    node = "A"
    if settings.agent_url_b and not node_healthy("A") and node_healthy("B"):
        node = "B"
    agent_result = golden_run(
        {
            "question_version_id": str(qv.id),
            "max_score": prepared["max_score"],
            "params_seed": "golden",
            "toolchain_image": toolchain_image,
        },
        node_id=node,
    )
    result = agent_result.get("result") or {}
    if not isinstance(result, dict):
        result = {}
    status_value = str(result.get("status") or ("timeout" if agent_result.get("timed_out") else "error"))
    score_value = result.get("score")
    try:
        score_number = int(score_value) if score_value is not None else None
    except (TypeError, ValueError):
        score_number = None
    golden = {
        "status": status_value,
        "score": score_number,
        "maxScore": qv.max_score,
        "errorKind": result.get("error_kind"),
        "tests": result.get("tests") or [],
        "imageDigest": agent_result.get("image_digest", ""),
        # Bind the golden result to the exact content it graded, so a later
        # publish cannot certify different files with an older golden run.
        "contentHash": qv.content_hash,
        "generatedAt": now_utc().isoformat(),
    }
    qv.golden_result = golden
    qv.golden_at = now_utc()
    audit(
        db,
        user.id,
        "question.golden_run",
        "question_version",
        str(qv.id),
        after={
            "question": question.slug,
            "version": qv.version,
            "status": status_value,
            "score": score_number,
            "maxScore": qv.max_score,
        },
    )
    db.commit()
    return {
        "questionId": str(question.id),
        "questionVersionId": str(qv.id),
        "version": qv.version,
        "goldenPassed": status_value == "done" and score_number == qv.max_score,
        "result": golden,
    }
