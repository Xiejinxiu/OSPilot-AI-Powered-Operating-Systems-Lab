"""Request models for submissions."""

import uuid

from pydantic import BaseModel, ConfigDict, Field


class SubmitRequest(BaseModel):
    assignment_question_id: uuid.UUID = Field(alias="assignmentQuestionId")
    lab_session_id: uuid.UUID = Field(alias="labSessionId")
    idempotency_key: str = Field(alias="idempotencyKey", min_length=1, max_length=128)
    model_config = ConfigDict(populate_by_name=True)
