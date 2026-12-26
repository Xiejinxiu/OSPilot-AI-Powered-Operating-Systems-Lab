"""Request models for courses."""

from pydantic import BaseModel


class CreateCourseRequest(BaseModel):
    code: str
    title: str
    term: str = "2026-2027-1"
