"""Question-bank helpers shared by the question routes."""

import os
import uuid
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from ...models import (
    Assignment,
    AssignmentQuestion,
    AssignmentQuestionVersion,
    Question,
    QuestionVersion,
    User,
)
from ...services.regrade_service import enqueue_auto_regrade
from ..sessions.service import invalidate_question_sessions


def refresh_question_status(db: Session, question: Question) -> None:
    # Sessions disable autoflush, so pending version status changes must be
    # flushed before deriving the question-level status from the versions.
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


def _require_question_version(
    db: Session, question_id: uuid.UUID, version: int
) -> tuple[Question, QuestionVersion]:
    question = db.get(Question, question_id)
    if question is None:
        raise HTTPException(status_code=404, detail="question not found")
    qv = (
        db.query(QuestionVersion)
        .filter(QuestionVersion.question_id == question.id, QuestionVersion.version == version)
        .first()
    )
    if qv is None:
        raise HTTPException(status_code=404, detail="question version not found")
    return question, qv


def _remove_temp_file(path: str) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def published_assignment_targets(
    db: Session,
    question: Question,
    new_qv: QuestionVersion,
) -> list[tuple[AssignmentQuestion, Assignment, AssignmentQuestionVersion, QuestionVersion]]:
    rows = (
        db.query(AssignmentQuestion, Assignment, AssignmentQuestionVersion)
        .join(Assignment, Assignment.id == AssignmentQuestion.assignment_id)
        .join(
            AssignmentQuestionVersion,
            AssignmentQuestionVersion.id == AssignmentQuestion.current_version_id,
        )
        .join(QuestionVersion, QuestionVersion.id == AssignmentQuestionVersion.question_version_id)
        .filter(
            Assignment.status == "published",
            AssignmentQuestion.status == "active",
            QuestionVersion.question_id == question.id,
            AssignmentQuestionVersion.question_version_id != new_qv.id,
        )
        .order_by(AssignmentQuestion.created_at.asc())
        .all()
    )
    targets = []
    for aq, assignment, current in rows:
        current_qv = db.get(QuestionVersion, current.question_version_id)
        if current_qv is None or current_qv.version >= new_qv.version:
            continue
        targets.append((aq, assignment, current, current_qv))
    return targets


def apply_question_version_to_published_assignments(
    db: Session,
    user: User,
    question: Question,
    new_qv: QuestionVersion,
    now: datetime,
) -> list[dict]:
    """Apply a newly published question version to published assignments using it.

    Each affected assignment question gets a new assignment_question_version
    (preserving the max_score override), active sessions are invalidated and an
    automatic regrade batch is enqueued for every accepted submission.
    """
    applied: list[dict] = []
    for aq, assignment, current, current_qv in published_assignment_targets(db, question, new_qv):
        max_version = (
            db.query(func.max(AssignmentQuestionVersion.version))
            .filter(AssignmentQuestionVersion.assignment_question_id == aq.id)
            .scalar()
            or 0
        )
        new_aqv = AssignmentQuestionVersion(
            assignment_question_id=aq.id,
            version=int(max_version) + 1,
            question_version_id=new_qv.id,
            max_score=current.max_score,
            rubric_version=new_qv.rubric_version,
            status="published",
            created_by=user.id,
            published_at=now,
        )
        db.add(new_aqv)
        db.flush()
        aq.current_version_id = new_aqv.id
        invalidated = invalidate_question_sessions(db, aq.id, now)
        batch = enqueue_auto_regrade(
            db, user, aq, current, new_aqv, new_qv, "question_change", now
        )
        applied.append(
            {
                "assignmentId": assignment.id,
                "assignmentQuestionId": aq.id,
                "assignmentQuestionVersionId": new_aqv.id,
                "fromQuestionVersionId": current_qv.id,
                "questionVersionId": new_qv.id,
                "invalidatedSessions": invalidated,
                "regradeBatchId": batch.id,
                "regradeStatus": batch.status,
                "totalSubmissions": batch.total_submissions,
            }
        )
    return applied
