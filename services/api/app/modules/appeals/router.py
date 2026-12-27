"""HTTP routes for appeals."""

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ...models import Appeal, Submission, User
from ...security import (
    current_role_set,
    get_current_user,
    get_db,
    require_roles,
)
from ...services.regrade_service import enqueue_manual_regrade
from ...shared.audit import audit
from ...shared.time import now_utc
from .schemas import AppealCreateRequest, AppealResolveRequest
from .service import appeal_view

router = APIRouter()


@router.post("/api/v1/submissions/{submission_id}/appeals", status_code=201)
def create_appeal(
    submission_id: uuid.UUID,
    payload: AppealCreateRequest,
    user: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
) -> dict:
    submission = db.get(Submission, submission_id)
    if not submission:
        raise HTTPException(status_code=404, detail="submission not found")
    if submission.user_id != user.id:
        raise HTTPException(status_code=403, detail="forbidden")
    reason = payload.reason.strip()
    if not reason:
        raise HTTPException(status_code=422, detail="reason is required")
    appeal = Appeal(
        submission_id=submission.id,
        course_id=submission.course_id,
        assignment_question_id=submission.assignment_question_id,
        student_id=user.id,
        reason=reason,
        target=payload.target,
        status="open",
    )
    db.add(appeal)
    db.flush()
    audit(
        db,
        user.id,
        "appeal.create",
        "appeal",
        str(appeal.id),
        submission.course_id,
        after={"submissionId": str(submission.id), "target": payload.target},
    )
    db.commit()
    return appeal_view(db, appeal)


@router.get("/api/v1/submissions/{submission_id}/appeals")
def list_submission_appeals(
    submission_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    submission = db.get(Submission, submission_id)
    if not submission:
        raise HTTPException(status_code=404, detail="submission not found")
    roles = current_role_set(db, user.id)
    teacher_view = bool(roles & {"teacher", "admin"})
    if not teacher_view and submission.user_id != user.id:
        raise HTTPException(status_code=403, detail="forbidden")
    appeals = (
        db.query(Appeal)
        .filter(Appeal.submission_id == submission.id)
        .order_by(Appeal.created_at.desc())
        .all()
    )
    return [appeal_view(db, appeal) for appeal in appeals]


@router.get("/api/v1/teacher/appeals")
def teacher_appeals(
    status: str | None = None,
    courseId: uuid.UUID | None = None,
    studentId: uuid.UUID | None = None,
    limit: int = 200,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> list[dict]:
    if status and status not in {"open", "upheld", "rejected", "regraded"}:
        raise HTTPException(status_code=422, detail="invalid appeal status")
    q = db.query(Appeal)
    if status:
        q = q.filter(Appeal.status == status)
    if courseId:
        q = q.filter(Appeal.course_id == courseId)
    if studentId:
        q = q.filter(Appeal.student_id == studentId)
    rows = q.order_by(Appeal.created_at.desc()).limit(max(1, min(limit, 200))).all()
    return [appeal_view(db, appeal) for appeal in rows]


@router.get("/api/v1/teacher/appeals/{appeal_id}")
def teacher_appeal_detail(
    appeal_id: uuid.UUID,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    appeal = db.get(Appeal, appeal_id)
    if not appeal:
        raise HTTPException(status_code=404, detail="appeal not found")
    return appeal_view(db, appeal)


@router.post("/api/v1/teacher/appeals/{appeal_id}")
def resolve_appeal(
    appeal_id: uuid.UUID,
    payload: AppealResolveRequest,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    appeal = db.get(Appeal, appeal_id)
    if not appeal:
        raise HTTPException(status_code=404, detail="appeal not found")
    if appeal.status != "open":
        raise HTTPException(status_code=409, detail="appeal already resolved")
    note = payload.note.strip()
    if not note:
        raise HTTPException(status_code=422, detail="note is required")
    now = now_utc()
    before = {"status": appeal.status}
    run = None
    if payload.action == "regrade":
        submission = db.get(Submission, appeal.submission_id)
        if not submission:
            raise HTTPException(status_code=409, detail="submission unavailable")
        run = enqueue_manual_regrade(db, submission, user.id, note)
        appeal.regrade_run_id = run.id
    status_map = {"uphold": "upheld", "reject": "rejected", "regrade": "regraded"}
    appeal.status = status_map[payload.action]
    appeal.handler_id = user.id
    appeal.resolution_note = note
    appeal.resolved_at = now
    appeal.updated_at = now
    audit(
        db,
        user.id,
        "appeal.resolve",
        "appeal",
        str(appeal.id),
        appeal.course_id,
        before=before,
        after={
            "status": appeal.status,
            "action": payload.action,
            "regradeRunId": str(run.id) if run else None,
        },
    )
    db.commit()
    return appeal_view(db, appeal)
