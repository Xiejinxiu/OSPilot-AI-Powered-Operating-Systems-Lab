"""HTTP routes for submissions."""

import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...config import get_settings
from ...idempotency import fingerprints_match, request_fingerprint
from ...models import (
    Assignment,
    AssignmentQuestion,
    Course,
    GradeRun,
    LabSession,
    SnapshotBlob,
    Submission,
    User,
    Workspace,
    WorkspaceSnapshot,
)
from ...security import (
    current_role_set,
    get_current_user,
    get_db,
    require_roles,
)
from ...services.action_throttle import (
    active_submission_runs,
    check_cooldown,
    latest_submission_at,
    submit_state,
)
from ...services.snapshot_service import capture_snapshot, store_snapshot_blob
from ...shared.audit import audit
from ...shared.time import as_utc, iso, now_utc
from ..assignments.rules import assignment_visible_to_student, current_aqv
from ..courses.service import require_course_activity
from ..grading.service import build_run_view, create_initial_grade_run, get_latest_run, submission_view
from ..sessions.service import record_workspace_snapshot_usage
from .schemas import SubmitRequest

settings = get_settings()

router = APIRouter()


@router.post("/api/v1/submissions", status_code=202)
def submit(
    payload: SubmitRequest,
    user: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
) -> dict:
    aq = db.get(AssignmentQuestion, payload.assignment_question_id)
    if not aq or aq.status != "active":
        raise HTTPException(status_code=404, detail="assignment question not found")
    a = db.get(Assignment, aq.assignment_id)
    if not a or a.status != "published":
        raise HTTPException(status_code=404, detail="assignment not found")
    require_course_activity(db, user, db.get(Course, a.course_id))
    aqv = current_aqv(db, aq)
    if not aqv:
        raise HTTPException(status_code=409, detail="question version unavailable")
    session = db.get(LabSession, payload.lab_session_id)
    if not session or session.user_id != user.id or session.assignment_question_id != aq.id:
        raise HTTPException(status_code=404, detail="session not found")
    fingerprint = request_fingerprint(user.id, aq.id, session.id)
    existing = db.query(Submission).filter(
        Submission.user_id == user.id,
        Submission.assignment_question_id == aq.id,
        Submission.idempotency_key == payload.idempotency_key,
    ).first()
    if existing:
        snapshot = db.get(WorkspaceSnapshot, existing.snapshot_id)
        if not fingerprints_match(
            existing.request_fingerprint,
            user_id=user.id,
            assignment_question_id=aq.id,
            lab_session_id=session.id,
            existing_assignment_question_version_id=existing.assignment_question_version_id,
            existing_question_version_id=existing.question_version_id,
            snapshot_generation=snapshot.generation if snapshot else None,
        ):
            raise HTTPException(status_code=409, detail="idempotency key conflict")
        run = db.query(GradeRun).filter(GradeRun.submission_id == existing.id).order_by(GradeRun.queued_at.asc()).first()
        return {"submissionId": str(existing.id), "gradeRunId": str(run.id) if run else None, "status": "duplicate"}
    if session.status != "ready":
        raise HTTPException(status_code=409, detail="SESSION_NOT_READY")
    if now_utc() < as_utc(a.opens_at) if a.opens_at else False:
        raise HTTPException(status_code=403, detail="assignment not open")
    if a.due_at and now_utc() >= as_utc(a.due_at):
        raise HTTPException(status_code=403, detail="assignment closed")
    # Serialize work for this user/question before checking throttle state so
    # two parallel requests cannot both pass the in-flight/cooldown checks.
    ws = db.get(Workspace, session.workspace_id)
    if ws is not None:
        ws = db.query(Workspace).filter(Workspace.id == ws.id).with_for_update().first() or ws
    staff = bool(current_role_set(db, user.id) & {"teacher", "admin"})
    if not staff:
        active = active_submission_runs(db, user.id, aq.id)
        if active and len(active) >= max(1, settings.student_submit_max_in_flight):
            raise HTTPException(
                status_code=409,
                detail="GRADE_IN_FLIGHT",
                headers={"X-Active-Run-Id": str(active[0].id)},
            )
        check_cooldown(
            latest_submission_at(db, user.id, aq.id),
            settings.student_submit_cooldown_seconds,
            "submit",
        )
    snapshot_payload = capture_snapshot(session)
    # Final transaction rechecks deadline.
    if now_utc() < as_utc(a.opens_at) if a.opens_at else False:
        raise HTTPException(status_code=403, detail="assignment not open")
    if a.due_at and now_utc() >= as_utc(a.due_at):
        raise HTTPException(status_code=403, detail="assignment closed")
    try:
        blob = store_snapshot_blob(db, snapshot_payload)
        record_workspace_snapshot_usage(db, session.workspace_id, blob.size)
        snap = WorkspaceSnapshot(
            workspace_id=session.workspace_id,
            user_id=user.id,
            assignment_question_id=aq.id,
            blob_id=blob.id,
            generation=session.generation,
        )
        db.add(snap)
        db.flush()
        max_attempt = db.query(func.coalesce(func.max(Submission.attempt_no), 0)).filter(
            Submission.assignment_question_id == aq.id, Submission.user_id == user.id
        ).scalar()
        submission = Submission(
            user_id=user.id,
            course_id=a.course_id,
            node_id=session.node_id,
            assignment_id=a.id,
            assignment_question_id=aq.id,
            assignment_question_version_id=aqv.id,
            question_version_id=aqv.question_version_id,
            snapshot_id=snap.id,
            attempt_no=int(max_attempt) + 1,
            idempotency_key=payload.idempotency_key,
            request_fingerprint=fingerprint,
            due_at_snapshot=a.due_at,
        )
        db.add(submission)
        db.flush()
        run = create_initial_grade_run(db, submission, aqv, session)
        audit(db, user.id, "submission.create", "submission", str(submission.id), a.course_id, after={"attempt": submission.attempt_no})
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.query(Submission).filter(
            Submission.user_id == user.id,
            Submission.assignment_question_id == aq.id,
            Submission.idempotency_key == payload.idempotency_key,
        ).first()
        if existing:
            snapshot = db.get(WorkspaceSnapshot, existing.snapshot_id)
            if fingerprints_match(
                existing.request_fingerprint,
                user_id=user.id,
                assignment_question_id=aq.id,
                lab_session_id=session.id,
                existing_assignment_question_version_id=existing.assignment_question_version_id,
                existing_question_version_id=existing.question_version_id,
                snapshot_generation=snapshot.generation if snapshot else None,
            ):
                run = db.query(GradeRun).filter(GradeRun.submission_id == existing.id).order_by(GradeRun.queued_at.asc()).first()
                return {"submissionId": str(existing.id), "gradeRunId": str(run.id) if run else None, "status": "duplicate"}
        raise HTTPException(status_code=409, detail="idempotency conflict")
    return {"submissionId": str(submission.id), "gradeRunId": str(run.id), "status": "queued"}


@router.get("/api/v1/assignment-questions/{aq_id}/submissions")
def list_my_assignment_question_submissions(
    aq_id: uuid.UUID,
    user: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
) -> list[dict]:
    aq = db.get(AssignmentQuestion, aq_id)
    if not aq:
        raise HTTPException(status_code=404, detail="assignment question not found")
    assignment = db.get(Assignment, aq.assignment_id)
    if not assignment or not assignment_visible_to_student(db, user, assignment):
        raise HTTPException(status_code=404, detail="assignment not found")
    rows = (
        db.query(Submission)
        .filter(Submission.user_id == user.id, Submission.assignment_question_id == aq.id)
        .order_by(Submission.attempt_no.desc(), Submission.created_at.desc())
        .all()
    )
    return [submission_view(db, submission, False) for submission in rows]


@router.get("/api/v1/assignment-questions/{aq_id}/submit-state")
def assignment_question_submit_state(
    aq_id: uuid.UUID,
    user: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
) -> dict:
    aq = db.get(AssignmentQuestion, aq_id)
    if not aq:
        raise HTTPException(status_code=404, detail="assignment question not found")
    assignment = db.get(Assignment, aq.assignment_id)
    if not assignment or not assignment_visible_to_student(db, user, assignment):
        raise HTTPException(status_code=404, detail="assignment not found")
    staff = bool(current_role_set(db, user.id) & {"teacher", "admin"})
    return submit_state(db, user.id, aq.id, staff=staff)


@router.get("/api/v1/submissions/{submission_id}")
def submission_detail(
    submission_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    submission = db.get(Submission, submission_id)
    if not submission:
        raise HTTPException(status_code=404, detail="submission not found")
    roles = current_role_set(db, user.id)
    teacher_view = bool(roles & {"teacher", "admin"})
    if not teacher_view and submission.user_id != user.id:
        raise HTTPException(status_code=403, detail="forbidden")
    if teacher_view:
        audit(
            db,
            user.id,
            "submission.view",
            "submission",
            str(submission.id),
            submission.course_id,
            after={"teacherView": True},
        )
        db.commit()
    return submission_view(db, submission, teacher_view)


@router.get("/api/v1/teacher/submissions/{submission_id}/source")
@router.get("/api/v1/teacher/submissions/{submission_id}/snapshot")
def teacher_submission_snapshot(
    submission_id: uuid.UUID,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> FileResponse:
    submission = db.get(Submission, submission_id)
    if not submission:
        raise HTTPException(status_code=404, detail="submission not found")
    snapshot = db.get(WorkspaceSnapshot, submission.snapshot_id)
    blob = db.get(SnapshotBlob, snapshot.blob_id) if snapshot else None
    if not blob:
        raise HTTPException(status_code=404, detail="snapshot not found")
    path = Path(settings.data_root) / "snapshots" / f"{blob.sha256}.tar.zst"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="snapshot artifact not found")
    audit(
        db,
        user.id,
        "submission.snapshot.view",
        "submission",
        str(submission.id),
        submission.course_id,
        after={"teacherView": True, "sha256": blob.sha256},
    )
    db.commit()
    return FileResponse(path, media_type="application/zstd", filename=f"submission-{submission.id}.tar.zst")


@router.get("/api/v1/teacher/submissions")
def teacher_submissions(
    assignmentId: uuid.UUID | None = None,
    assignment_question_id: uuid.UUID | None = None,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> list[dict]:
    q = db.query(Submission, User).join(User, User.id == Submission.user_id)
    if assignmentId:
        q = q.filter(Submission.assignment_id == assignmentId)
    if assignment_question_id:
        q = q.filter(Submission.assignment_question_id == assignment_question_id)
    rows = q.order_by(Submission.created_at.desc()).limit(200).all()
    out = []
    for s, u in rows:
        run = get_latest_run(db, s)
        # This endpoint returns per-validation test results.  Viewing them is
        # a sensitive teaching-data access and must leave an audit record.
        audit(
            db,
            user.id,
            "submission.view",
            "submission",
            str(s.id),
            s.course_id,
            after={"teacherView": True, "source": "submission_list"},
        )
        out.append(
            {
                "submissionId": str(s.id),
                "studentId": str(u.id),
                "username": u.username,
                "displayName": u.display_name,
                "attemptNo": s.attempt_no,
                "assignmentId": str(s.assignment_id),
                "assignmentQuestionId": str(s.assignment_question_id),
                "createdAt": iso(s.created_at),
                "currentGradeRunId": str(s.current_grade_run_id) if s.current_grade_run_id else None,
                "run": build_run_view(db, run, True) if run else None,
            }
        )
    if rows:
        db.commit()
    return out
