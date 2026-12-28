"""Request models for assignments."""

import uuid
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class ScheduleRequest(BaseModel):
    opens_at: Optional[datetime] = Field(default=None, alias="opensAt")
    due_at: Optional[datetime] = Field(default=None, alias="dueAt")
    reason: Optional[str] = None
    model_config = ConfigDict(populate_by_name=True)


class DueUpdateRequest(BaseModel):
    due_at: datetime = Field(alias="dueAt")
    reason: Optional[str] = None
    model_config = ConfigDict(populate_by_name=True)


class AssignmentQuestionUpdateRequest(BaseModel):
    question_version_id: Optional[uuid.UUID] = Field(default=None, alias="questionVersionId")
    max_score: Optional[int] = Field(default=None, alias="maxScore", ge=1, le=100000)
    model_config = ConfigDict(populate_by_name=True)


class AssignmentCreateRequest(BaseModel):
    course_id: uuid.UUID = Field(alias="courseId")
    title: str
    opens_at: Optional[datetime] = Field(default=None, alias="opensAt")
    due_at: Optional[datetime] = Field(default=None, alias="dueAt")
    model_config = ConfigDict(populate_by_name=True)


class AssignmentQuestionAddRequest(BaseModel):
    question_id: Optional[uuid.UUID] = Field(default=None, alias="questionId")
    question_version_id: Optional[uuid.UUID] = Field(default=None, alias="questionVersionId")
    max_score: Optional[int] = Field(default=None, alias="maxScore", ge=1, le=100000)
    model_config = ConfigDict(populate_by_name=True)


class QuestionRegradeRequest(BaseModel):
    reason: str = Field(default="manual question regrade", max_length=4000)


class AssignmentCopyRequest(BaseModel):
    title: Optional[str] = Field(default=None, max_length=256)
    copy_schedule: bool = Field(default=True, alias="copySchedule")
    model_config = ConfigDict(populate_by_name=True)
