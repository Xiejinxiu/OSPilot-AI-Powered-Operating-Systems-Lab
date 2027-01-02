"""Published assignment-question version cascade owned by M05."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func
from sqlalchemy.orm import Session

from ...models import (
    Assignment,
    AssignmentQuestion,
    AssignmentQuestionVersion,
    Question,
    QuestionVersion,
    RegradeBatch,
    User,
)
from ...services.regrade_service import enqueue_auto_regrade
from ..sessions.service import invalidate_question_sessions


def published_assignment_targets(
    db: Session,
    question: Question,
    new_qv: QuestionVersion,
) -> list[tuple[AssignmentQuestion, Assignment, AssignmentQuestionVersion, QuestionVersion]]:
    """Return published assignment questions that still use an older version."""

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


def create_assignment_question_version(
    db: Session,
    *,
    user: User,
    aq: AssignmentQuestion,
    current: AssignmentQuestionVersion,
    new_qv: QuestionVersion,
    max_score: int,
    now: datetime,
    trigger: str,
) -> tuple[AssignmentQuestionVersion, int, RegradeBatch]:
    """Create the next published AQV and run the M06/M09 cascade.

    The caller owns the transaction and its locks; this command only adds and
    flushes the new version, switches the current pointer, invalidates active
    sessions and enqueues automatic regrading.
    """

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
        max_score=max_score,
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
        db, user, aq, current, new_aqv, new_qv, trigger, now
    )
    return new_aqv, invalidated, batch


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
    for aq, assignment, current, current_qv in published_assignment_targets(
        db, question, new_qv
    ):
        new_aqv, invalidated, batch = create_assignment_question_version(
            db,
            user=user,
            aq=aq,
            current=current,
            new_qv=new_qv,
            max_score=current.max_score,
            now=now,
            trigger="question_change",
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
