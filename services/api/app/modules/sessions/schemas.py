"""Request models for lab sessions and the workspace."""

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class SessionRequest(BaseModel):
    mode: str = "terminal"
    gdb: bool = False


class WorkspaceFileWriteRequest(BaseModel):
    path: str = Field(min_length=1, max_length=512)
    content: str = Field(max_length=2_000_000)


class WorkspaceRunRequest(BaseModel):
    sample_id: Optional[str] = Field(default=None, alias="sampleId", max_length=128)
    model_config = ConfigDict(populate_by_name=True)
