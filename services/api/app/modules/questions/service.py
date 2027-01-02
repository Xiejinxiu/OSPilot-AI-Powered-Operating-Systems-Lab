"""Question-bank helpers shared by the question routes."""

import os
import uuid

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ...models import Question, QuestionVersion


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
