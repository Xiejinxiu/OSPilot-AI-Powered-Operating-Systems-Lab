"""HTTP routes for grade runs, grading events, regrades and the gradebook."""

import asyncio
import json
import uuid

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Header,
    Request,
)
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from ...db import SessionLocal
from ...models import (
    Assignment,
    AssignmentQuestion,
    AssignmentQuestionVersion,
    Course,
    Enrollment,
    GradeAdjustment,
    GradeEvent,
    GradeRun,
    QuestionVersion,
    RegradeBatch,
    Submission,
    User,
)
from ...security import (
    current_role_set,
    get_current_user,
    get_db,
    require_roles,
)
from ...services.regrade_service import enqueue_manual_regrade
from ...shared.audit import audit
from ...shared.time import iso, now_utc
from ...state_rules import run_belongs_to_current_version
from ..assignments.rules import build_rubric_snapshot
from ..courses.service import can_student_access_course
from .schemas import GradeAdjustmentCreateRequest, ManualRegradeRequest
from .service import (
    build_course_gradebook,
    build_run_view,
    clamp_final_total,
    get_latest_run,
    grade_adjustment_view,
    latest_runs_by_submission,
)

router = APIRouter()


RUN_TERMINAL_STATES = {"done", "timeout", "error", "cancelled"}


@router.get("/api/v1/grade-runs/{run_id}")
def grade_run_detail(
    run_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    run = db.get(GradeRun, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="grade run not found")
    submission = db.get(Submission, run.submission_id)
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
            "grade_run.view",
            "grade_run",
            str(run.id),
            submission.course_id,
            after={"teacherView": True},
        )
        db.commit()
    return build_run_view(db, run, teacher_view)


@router.get("/api/v1/submissions/{submission_id}/events")
async def submission_events(
    submission_id: uuid.UUID,
    request: Request,
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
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
            "submission.events.view",
            "submission",
            str(submission.id),
            submission.course_id,
            after={"teacherView": True},
        )
        db.commit()
    run = get_latest_run(db, submission)
    if not run:
        raise HTTPException(status_code=404, detail="no grade run")
    run_id = str(run.id)
    last_seq = 0
    run_changed = False
    if last_event_id and ":" in last_event_id:
        rid, seq_text = last_event_id.rsplit(":", 1)
        if rid == run_id and seq_text.isdigit():
            last_seq = int(seq_text)
        elif rid != run_id:
            # A regrade/auto-regrade created a newer run.  Tell the client to
            # re-anchor instead of silently replaying a new run with an old id.
            run_changed = True

    async def event_stream():
        nonlocal last_seq
        if run_changed:
            reset = {"runId": run_id, "reason": "run_changed", "seq": 0}
            yield f"id: {run_id}:0\nevent: reset\ndata: {json.dumps(reset, ensure_ascii=False)}\n\n"
        saw_terminal_event = False
        last_heartbeat = asyncio.get_event_loop().time()
        while True:
            s = SessionLocal()
            try:
                events = (
                    s.query(GradeEvent)
                    .filter(GradeEvent.grade_run_id == run.id, GradeEvent.seq > last_seq)
                    .order_by(GradeEvent.seq.asc())
                    .limit(100)
                    .all()
                )
                current = s.get(GradeRun, run.id)
                current_status = current.status if current else "error"
                current_score = current.score if current else None
                current_max_score = current.max_score if current else None
                current_error_code = current.error_code if current else "run_missing"
            finally:
                s.close()
            for ev in events:
                if ev.type in {"test", "toolchain_changed"} and not teacher_view:
                    # Validation/test details and toolchain digests are
                    # teacher-only.  Advance the cursor so a student does not
                    # re-query the same row.
                    last_seq = ev.seq
                    continue
                payload = ev.teacher_payload if teacher_view and ev.teacher_payload else ev.student_payload
                data = json.dumps(payload, ensure_ascii=False)
                yield f"id: {run_id}:{ev.seq}\nevent: {ev.type}\ndata: {data}\n\n"
                last_seq = ev.seq
                if ev.type in {"done", "error"}:
                    saw_terminal_event = True
            now_loop = asyncio.get_event_loop().time()
            if current_status in RUN_TERMINAL_STATES and not events:
                if not saw_terminal_event:
                    # Events may have been deleted after the 7-day retention
                    # window.  Send reset when the client supplied an old
                    # cursor, then emit a synthetic final terminal event so a
                    # terminal run cannot cause a reconnect loop.
                    if last_seq > 0 and not run_changed:
                        reset = {"runId": run_id, "reason": "events_expired", "seq": 0}
                        yield f"id: {run_id}:0\nevent: reset\ndata: {json.dumps(reset, ensure_ascii=False)}\n\n"
                    if current_status == "done":
                        event_type = "done"
                        payload = {
                            "runId": run_id,
                            "score": current_score,
                            "maxScore": current_max_score,
                            "seq": last_seq,
                            "synthetic": True,
                        }
                    else:
                        event_type = "error"
                        payload = {
                            "runId": run_id,
                            "errorKind": current_error_code or current_status,
                            "message": "final grade state",
                            "seq": last_seq,
                            "synthetic": True,
                        }
                    yield f"id: {run_id}:{last_seq}\nevent: {event_type}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                break
            if now_loop - last_heartbeat >= 15:
                yield ": heartbeat\n\n"
                last_heartbeat = now_loop
            if await request.is_disconnected():
                break
            await asyncio.sleep(0.5)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@router.post("/api/v1/teacher/submissions/{submission_id}/regrades")
def manual_regrade(
    submission_id: uuid.UUID,
    payload: ManualRegradeRequest | None = None,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    submission = db.get(Submission, submission_id)
    if not submission:
        raise HTTPException(status_code=404, detail="submission not found")
    reason = (payload.reason.strip() if payload and payload.reason else "") or "manual regrade"
    current = db.get(GradeRun, submission.current_grade_run_id) if submission.current_grade_run_id else None
    run = enqueue_manual_regrade(db, submission, user.id, reason)
    audit(
        db,
        user.id,
        "submission.regrade",
        "submission",
        str(submission.id),
        submission.course_id,
        before={
            "currentGradeRunId": str(submission.current_grade_run_id) if submission.current_grade_run_id else None,
            "score": current.score if current else None,
        },
        after={"runId": str(run.id), "kind": run.kind, "reason": reason[:500]},
    )
    db.commit()
    return {"submissionId": str(submission.id), "runId": str(run.id), "status": "queued", "kind": "regrade"}


@router.get("/api/v1/teacher/courses/{course_id}/gradebook")
def teacher_course_gradebook(
    course_id: uuid.UUID,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    return build_course_gradebook(db, course_id)


@router.post("/api/v1/teacher/grade-adjustments", status_code=201)
def create_grade_adjustment(
    payload: GradeAdjustmentCreateRequest,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    reason = payload.reason.strip()
    if not reason:
        raise HTTPException(status_code=422, detail="reason is required")
    if payload.delta == 0:
        raise HTTPException(status_code=422, detail="delta must be non-zero")
    course = db.get(Course, payload.course_id)
    if not course:
        raise HTTPException(status_code=404, detail="course not found")
    student = db.get(User, payload.student_id)
    if not student:
        raise HTTPException(status_code=404, detail="student not found")
    enrollment = (
        db.query(Enrollment)
        .filter(
            Enrollment.course_id == course.id,
            Enrollment.user_id == student.id,
            Enrollment.role == "student",
        )
        .first()
    )
    if not enrollment:
        raise HTTPException(status_code=404, detail="student not enrolled in course")
    book = build_course_gradebook(db, course.id, only_user_id=student.id)
    if not book["students"]:
        raise HTTPException(status_code=404, detail="student not enrolled in course")
    row = book["students"][0]
    new_adjustment_total = row["adjustmentTotal"] + payload.delta
    final_total = clamp_final_total(row["autoTotal"], new_adjustment_total, book["courseMax"])
    adjustment = GradeAdjustment(
        course_id=course.id,
        user_id=student.id,
        actor_id=user.id,
        auto_total=row["autoTotal"],
        adjustment_total=new_adjustment_total,
        course_max=book["courseMax"],
        delta=payload.delta,
        final_total=final_total,
        reason=reason,
    )
    db.add(adjustment)
    db.flush()
    audit(
        db,
        user.id,
        "grade_adjustment.create",
        "grade_adjustment",
        str(adjustment.id),
        course.id,
        before={
            "studentId": str(student.id),
            "autoTotal": row["autoTotal"],
            "adjustmentTotal": row["adjustmentTotal"],
            "finalTotal": row["finalTotal"],
        },
        after={
            "studentId": str(student.id),
            "autoTotal": row["autoTotal"],
            "adjustmentTotal": new_adjustment_total,
            "finalTotal": final_total,
            "delta": payload.delta,
        },
    )
    db.commit()
    return {
        "adjustment": grade_adjustment_view(db, adjustment),
        "student": {
            "studentId": str(student.id),
            "autoTotal": row["autoTotal"],
            "adjustmentTotal": new_adjustment_total,
            "courseMax": book["courseMax"],
            "finalTotal": final_total,
        },
    }


@router.get("/api/v1/courses/{course_id}/my-grade")
def my_course_grade(
    course_id: uuid.UUID,
    user: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
) -> dict:
    course = db.get(Course, course_id)
    if not course:
        raise HTTPException(status_code=404, detail="course not found")
    if not can_student_access_course(db, user, course):
        raise HTTPException(status_code=403, detail="not enrolled")
    book = build_course_gradebook(db, course.id, only_user_id=user.id, student_visible=True)
    if not book["students"]:
        raise HTTPException(status_code=403, detail="not enrolled")
    return {
        "courseId": book["courseId"],
        "courseCode": book["courseCode"],
        "courseTitle": book["courseTitle"],
        "courseMax": book["courseMax"],
        "questions": book["questions"],
        "student": book["students"][0],
    }


@router.get("/api/v1/teacher/regrade-batches/{batch_id}")
def get_regrade_batch(
    batch_id: uuid.UUID,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    batch = db.get(RegradeBatch, batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="regrade batch not found")
    all_runs = (
        db.query(GradeRun)
        .filter(GradeRun.regrade_batch_id == batch.id)
        .order_by(GradeRun.queued_at.asc(), GradeRun.id.asc())
        .all()
    )
    runs = latest_runs_by_submission(all_runs)
    total = len(runs)
    completed = sum(1 for r in runs if r.status == "done")
    failed = sum(1 for r in runs if r.status in {"error", "timeout", "cancelled"})
    active = total - completed - failed
    if total == 0:
        status = "done"
    elif active > 0:
        status = "running" if completed + failed > 0 else "queued"
    elif failed == 0:
        status = "done"
    elif completed == 0:
        status = "failed"
    else:
        status = "partial_failed"
    batch.status = status
    batch.completed = completed
    batch.failed = failed
    batch.total_submissions = total
    if active == 0:
        batch.finished_at = batch.finished_at or now_utc()
    db.commit()
    rows = []
    for run in runs:
        submission = db.get(Submission, run.submission_id)
        student = db.get(User, submission.user_id) if submission else None
        rows.append(
            {
                "runId": str(run.id),
                "submissionId": str(run.submission_id),
                "studentId": str(student.id) if student else None,
                "username": student.username if student else None,
                "displayName": student.display_name if student else None,
                "attemptNo": submission.attempt_no if submission else None,
                "status": run.status,
                "score": run.score,
                "maxScore": run.max_score,
                "errorKind": run.error_code,
                "createdAt": iso(run.queued_at),
                "finishedAt": iso(run.finished_at),
            }
        )
    return {
        "id": str(batch.id),
        "assignmentQuestionId": str(batch.assignment_question_id),
        "fromAssignmentQuestionVersionId": str(batch.from_assignment_question_version_id) if batch.from_assignment_question_version_id else None,
        "toAssignmentQuestionVersionId": str(batch.to_assignment_question_version_id),
        "trigger": batch.trigger,
        "status": status,
        "totalSubmissions": total,
        "completed": completed,
        "failed": failed,
        "active": active,
        "totalRuns": len(all_runs),
        "retryCount": max(0, len(all_runs) - total),
        "createdAt": iso(batch.created_at),
        "startedAt": iso(batch.started_at),
        "finishedAt": iso(batch.finished_at),
        "lastError": batch.last_error,
        "runs": rows,
    }


@router.post("/api/v1/teacher/regrade-batches/{batch_id}/retry")
def retry_regrade_batch(
    batch_id: uuid.UUID,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    batch = (
        db.query(RegradeBatch)
        .filter(RegradeBatch.id == batch_id)
        .with_for_update()
        .first()
    )
    if not batch:
        raise HTTPException(status_code=404, detail="regrade batch not found")
    all_runs = (
        db.query(GradeRun)
        .filter(GradeRun.regrade_batch_id == batch.id)
        .order_by(GradeRun.queued_at.asc(), GradeRun.id.asc())
        .all()
    )
    latest = latest_runs_by_submission(all_runs)
    if any(run.status in {"queued", "running"} for run in latest):
        raise HTTPException(status_code=409, detail="batch has active runs")
    latest_by_submission = {run.submission_id: run for run in latest}
    to_aqv = db.get(AssignmentQuestionVersion, batch.to_assignment_question_version_id)
    if not to_aqv:
        raise HTTPException(status_code=409, detail="target assignment question version unavailable")
    aq = (
        db.query(AssignmentQuestion)
        .filter(AssignmentQuestion.id == batch.assignment_question_id)
        .with_for_update()
        .one_or_none()
    )
    if not aq or not run_belongs_to_current_version(
        batch.to_assignment_question_version_id, aq.current_version_id
    ):
        raise HTTPException(status_code=409, detail="regrade batch target version is no longer current")
    question_version = db.get(QuestionVersion, to_aqv.question_version_id)
    if not question_version:
        raise HTTPException(status_code=409, detail="target question version unavailable")
    submissions = (
        db.query(Submission)
        .filter(
            Submission.assignment_question_id == batch.assignment_question_id,
            Submission.created_at <= batch.created_at,
        )
        .order_by(Submission.created_at.asc())
        .all()
    )
    now = now_utc()
    created: list[GradeRun] = []
    for submission in submissions:
        previous = latest_by_submission.get(submission.id)
        if previous is not None and previous.status == "done":
            continue
        if previous is not None and previous.status not in {"error", "timeout", "cancelled"}:
            continue
        if previous is not None and previous.rubric_snapshot:
            rubric_snapshot = previous.rubric_snapshot
        else:
            rubric_snapshot = build_rubric_snapshot(question_version, to_aqv, to_aqv.max_score)
        run = GradeRun(
            submission_id=submission.id,
            node_id=submission.node_id,
            kind="auto_regrade",
            status="queued",
            assignment_question_version_id=to_aqv.id,
            question_version_id=to_aqv.question_version_id,
            rubric_version=to_aqv.rubric_version,
            rubric_snapshot=rubric_snapshot,
            regrade_batch_id=batch.id,
            params_seed=(previous.params_seed if previous else "seed") or "seed",
            image_digest=(previous.image_digest if previous else "") or "",
            result_schema=(previous.result_schema if previous else "2.0") or "2.0",
            max_score=to_aqv.max_score,
            queued_at=now,
        )
        db.add(run)
        db.flush()
        created.append(run)
    if not created:
        raise HTTPException(status_code=409, detail="no retryable submissions")
    assignment = db.get(Assignment, db.get(AssignmentQuestion, batch.assignment_question_id).assignment_id)
    before = {
        "status": batch.status,
        "completed": batch.completed,
        "failed": batch.failed,
        "totalSubmissions": batch.total_submissions,
    }
    batch.status = "queued"
    batch.finished_at = None
    batch.last_error = None
    batch.started_at = batch.started_at or now
    audit(
        db,
        user.id,
        "regrade.retry",
        "regrade_batch",
        str(batch.id),
        assignment.course_id if assignment else None,
        before=before,
        after={"newRuns": len(created), "runIds": [str(run.id) for run in created]},
    )
    db.commit()
    return get_regrade_batch(batch_id, user, db)
