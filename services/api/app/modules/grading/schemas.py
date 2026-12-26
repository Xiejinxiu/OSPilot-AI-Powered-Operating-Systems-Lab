"""Request models for grading, regrades and grade adjustments."""

import uuid

from pydantic import BaseModel, ConfigDict, Field


class ManualRegradeRequest(BaseModel):
    reason: str = Field(default="manual regrade", max_length=4000)


class GradeAdjustmentCreateRequest(BaseModel):
    course_id: uuid.UUID = Field(alias="courseId")
    student_id: uuid.UUID = Field(alias="studentId")
    delta: int = Field(ge=-100000, le=100000)
    reason: str = Field(min_length=1, max_length=4000)
    model_config = ConfigDict(populate_by_name=True)
