"""Request models for course invitation links."""

from pydantic import BaseModel, Field


class CreateInviteRequest(BaseModel):
    expires_in_days: int = Field(default=7, alias="expiresInDays", ge=1, le=30)
    max_uses: int = Field(default=100, alias="maxUses", ge=1, le=1000)

    model_config = {"populate_by_name": True}


class InviteTokenRequest(BaseModel):
    token: str = Field(min_length=1, max_length=512)
