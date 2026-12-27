"""Request models for exports."""

import uuid
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class ExportCreateRequest(BaseModel):
    type: str = Field(pattern="^(gradebook|question|submissions|cases)$")
    format: str = Field(default="xlsx", pattern="^(xlsx|csv|both)$")
    course_id: uuid.UUID = Field(alias="courseId")
    assignment_id: Optional[uuid.UUID] = Field(default=None, alias="assignmentId")
    assignment_question_id: Optional[uuid.UUID] = Field(default=None, alias="assignmentQuestionId")
    student_id: Optional[uuid.UUID] = Field(default=None, alias="studentId")
    model_config = ConfigDict(populate_by_name=True)
