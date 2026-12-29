"""Request models for courses."""

import uuid

from pydantic import BaseModel, ConfigDict, Field


class CreateCourseRequest(BaseModel):
    code: str
    title: str
    term: str = "2026-2027-1"


class CourseTeacherRequest(BaseModel):
    user_id: uuid.UUID = Field(alias="userId")
    model_config = ConfigDict(populate_by_name=True)


class RosterStudentAddRequest(BaseModel):
    student_no: str = Field(default="", alias="studentNo")
    name: str = ""
    model_config = ConfigDict(populate_by_name=True)
