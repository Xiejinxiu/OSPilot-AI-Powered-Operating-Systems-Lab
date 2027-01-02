"""Regrade enqueueing shared by assignment changes, appeals and manual regrades."""

import uuid
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..models import (
    AssignmentQuestion,
    AssignmentQuestionVersion,
    GradeEvent,
    GradeRun,
    QuestionVersion,
    RegradeBatch,
    Submission,
    User,
)
from ..modules.assignments.rules import build_rubric_snapshot, current_aqv
from ..shared.time import iso, now_utc


def enqueue_auto_regrade(
    db: Session,
    user: User,
    aq: AssignmentQuestion,
    from_aqv: AssignmentQuestionVersion,
    to_aqv: AssignmentQuestionVersion,
    question_version: QuestionVersion,
    trigger: str,
    now: datetime,
    dedupe: bool = True,
) -> RegradeBatch:
    if dedupe:
        existing = (
            db.query(RegradeBatch)
            .filter(
                RegradeBatch.assignment_question_id == aq.id,
                RegradeBatch.to_assignment_question_version_id == to_aqv.id,
                RegradeBatch.trigger == trigger,
            )
            .first()
        )
        if existing:
            return existing
    submissions = (
        db.query(Submission)
        .filter(Submission.assignment_question_id == aq.id)
        .order_by(Submission.created_at.asc())
        .all()
    )
    batch = RegradeBatch(
        assignment_question_id=aq.id,
        from_assignment_question_version_id=from_aqv.id,
        to_assignment_question_version_id=to_aqv.id,
        trigger=trigger,
        status="done" if not submissions else "queued",
        total_submissions=len(submissions),
        created_by=user.id,
        finished_at=now if not submissions else None,
    )
    db.add(batch)
    db.flush()
    for submission in submissions:
        current = db.get(GradeRun, submission.current_grade_run_id) if submission.current_grade_run_id else None
        if current is None:
            current = (
                db.query(GradeRun)
                .filter(GradeRun.submission_id == submission.id)
                .order_by(GradeRun.queued_at.desc())
                .first()
            )
        if current is not None and current.question_version_id == question_version.id:
            rubric_snapshot = current.rubric_snapshot or {}
        else:
            rubric_snapshot = build_rubric_snapshot(question_version, to_aqv, to_aqv.max_score)
        db.add(
            GradeRun(
                submission_id=submission.id,
                node_id=submission.node_id,
                kind="auto_regrade",
                status="queued",
                assignment_question_version_id=to_aqv.id,
                question_version_id=question_version.id,
                rubric_version=to_aqv.rubric_version,
                rubric_snapshot=rubric_snapshot,
                regrade_batch_id=batch.id,
                params_seed=(current.params_seed if current else "seed") or "seed",
                image_digest=(current.image_digest if current else "") or "",
                result_schema=(current.result_schema if current else "2.0") or "2.0",
                max_score=to_aqv.max_score,
                queued_at=now,
            )
        )
    return batch


def cancel_unfinished_runs_for_node_fence(
    db: Session, node_id: str, now: datetime
) -> int:
    """Cancel non-terminal grade runs on a fenced node in the caller's transaction.

    GradeRun rows are locked in stable id order after M12 has locked the
    NodeFence row, which preserves the Worker claim/final-commit lock order.
    Nothing is committed here and NodeFence itself is not modified.
    """

    orphaned = (
        db.query(GradeRun)
        .filter(
            GradeRun.node_id == node_id,
            GradeRun.status.in_(("queued", "preparing", "running")),
        )
        .order_by(GradeRun.id.asc())
        .with_for_update()
        .populate_existing()
        .all()
    )
    for run in orphaned:
        run.status = "cancelled"
        run.error_code = "node_fenced"
        run.finished_at = now
        run.lease_token = None
        run.lease_expires_at = None
    return len(orphaned)


def enqueue_manual_regrade(db: Session, submission: Submission, actor_id: uuid.UUID, reason: str) -> GradeRun:
    aq = db.get(AssignmentQuestion, submission.assignment_question_id)
    if not aq:
        raise HTTPException(status_code=404, detail="assignment question not found")
    aqv = current_aqv(db, aq)
    if not aqv:
        raise HTTPException(status_code=409, detail="question version unavailable")
    question_version = db.get(QuestionVersion, aqv.question_version_id)
    if not question_version:
        raise HTTPException(status_code=409, detail="question version unavailable")
    current = db.get(GradeRun, submission.current_grade_run_id) if submission.current_grade_run_id else None
    if current is None:
        current = (
            db.query(GradeRun)
            .filter(GradeRun.submission_id == submission.id)
            .order_by(GradeRun.queued_at.desc())
            .first()
        )
    now = now_utc()
    run = GradeRun(
        submission_id=submission.id,
        node_id=submission.node_id,
        kind="regrade",
        status="queued",
        assignment_question_version_id=aqv.id,
        question_version_id=aqv.question_version_id,
        rubric_version=aqv.rubric_version,
        rubric_snapshot=build_rubric_snapshot(question_version, aqv, aqv.max_score),
        params_seed=(current.params_seed if current else "seed") or "seed",
        image_digest=(current.image_digest if current else "") or "",
        result_schema=(current.result_schema if current else "2.0") or "2.0",
        max_score=aqv.max_score,
        queued_at=now,
    )
    db.add(run)
    db.flush()
    db.add(
        GradeEvent(
            grade_run_id=run.id,
            seq=1,
            type="stage",
            student_payload={"runId": str(run.id), "stage": "queued", "seq": 1, "ts": iso(now)},
            teacher_payload={
                "runId": str(run.id),
                "stage": "queued",
                "seq": 1,
                "ts": iso(now),
                "reason": reason[:500],
                "actorId": str(actor_id),
            },
        )
    )
    return run
