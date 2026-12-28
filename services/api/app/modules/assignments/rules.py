"""Assignment rules: visibility, effective version, deadline window, rubric snapshot."""

from typing import Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ...models import (
    Assignment,
    AssignmentQuestion,
    AssignmentQuestionVersion,
    Course,
    QuestionVersion,
    User,
)
from ...shared.time import as_utc, now_utc
from ..courses.service import can_student_access_course


def assignment_visible_to_student(db: Session, user: User, assignment: Assignment) -> bool:
    if assignment.status != "published":
        return False
    course = db.get(Course, assignment.course_id)
    if not course or not can_student_access_course(db, user, course):
        return False
    now = now_utc()
    if assignment.opens_at and now < as_utc(assignment.opens_at):
        return False
    return True


def current_aqv(db: Session, aq: AssignmentQuestion) -> Optional[AssignmentQuestionVersion]:
    if not aq.current_version_id:
        return None
    return db.get(AssignmentQuestionVersion, aq.current_version_id)


def build_rubric_snapshot(
    question_version: Optional[QuestionVersion],
    aqv: AssignmentQuestionVersion,
    max_score: int,
) -> dict:
    """Freeze the scoring contract of a run in one consistent shape.

    Every producer (first submission, manual regrade, auto regrade, batch
    retry) writes the same keys, so the stored evidence can be read without
    knowing which path created the run.
    """
    return {
        "schemaVersion": 1,
        "questionVersionId": str(question_version.id) if question_version else "",
        "rubricVersion": aqv.rubric_version,
        "rubric": (question_version.rubric if question_version else {}) or {},
        "maxScore": int(max_score),
    }


def check_assignment_open(assignment: Assignment, allow_closed: bool = False) -> None:
    now = now_utc()
    if assignment.opens_at and now < as_utc(assignment.opens_at):
        raise HTTPException(status_code=403, detail="assignment not open")
    if not allow_closed and assignment.due_at and now >= as_utc(assignment.due_at):
        raise HTTPException(status_code=403, detail="assignment closed")
