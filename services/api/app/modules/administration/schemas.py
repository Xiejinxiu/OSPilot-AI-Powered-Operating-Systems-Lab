"""Request models for platform administration."""

from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field


class NodeFenceRequest(BaseModel):
    reason: str = Field(default="", max_length=512)


class AdminUserCreateRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    display_name: str = Field(alias="displayName", min_length=1, max_length=128)
    password: Optional[str] = Field(default=None, min_length=8, max_length=128)
    roles: list[str] = Field(default_factory=list)
    model_config = ConfigDict(populate_by_name=True)


class AdminUserUpdateRequest(BaseModel):
    display_name: Optional[str] = Field(default=None, alias="displayName", min_length=1, max_length=128)
    is_active: Optional[bool] = Field(default=None, alias="isActive")
    roles: Optional[list[str]] = None
    model_config = ConfigDict(populate_by_name=True)


class EnvProfileCreateRequest(BaseModel):
    code: str = Field(pattern="^[a-z0-9][a-z0-9_-]{0,63}$")
    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=2000)
    terminal_image: str = Field(alias="terminalImage", max_length=512)
    ide_image: str = Field(alias="ideImage", max_length=512)
    toolchain_image: str = Field(alias="toolchainImage", max_length=512)
    model_config = ConfigDict(populate_by_name=True)


class PlatformSettingsRequest(BaseModel):
    settings: dict[str, Any]
