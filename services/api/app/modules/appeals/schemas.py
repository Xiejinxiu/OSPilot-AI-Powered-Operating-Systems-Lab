"""Request models for appeals."""

from pydantic import BaseModel, Field


class AppealCreateRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=4000)
    target: str = Field(default="review", pattern="^(review|regrade)$")


class AppealResolveRequest(BaseModel):
    action: str = Field(pattern="^(uphold|reject|regrade)$")
    note: str = Field(min_length=1, max_length=4000)
