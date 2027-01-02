"""Request models for the question bank."""

import uuid
from typing import Annotated, Any, Optional

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


TaxonomyName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=128),
]


class QuestionCasePoints(BaseModel):
    test_id: str = Field(alias="testId")
    points: int = Field(ge=0)
    model_config = ConfigDict(populate_by_name=True)


class QuestionCasePointsRequest(BaseModel):
    cases: list[QuestionCasePoints]


class QuestionVersionCreateRequest(BaseModel):
    source_version: Optional[int] = Field(default=None, alias="sourceVersion", ge=1)
    title: Optional[str] = Field(default=None, max_length=256)
    max_score: Optional[int] = Field(default=None, alias="maxScore", ge=1, le=100000)
    rubric: Optional[dict[str, Any]] = None
    rubric_version: Optional[str] = Field(default=None, alias="rubricVersion", max_length=32)
    gdb_required: Optional[bool] = Field(default=None, alias="gdbRequired")
    env_profile: Optional[str] = Field(default=None, alias="envProfile", max_length=64)
    partial_credit: Optional[bool] = Field(default=None, alias="partialCredit")
    readme: Optional[str] = Field(default=None, max_length=200000)
    reference: Optional[Any] = None
    model_config = ConfigDict(populate_by_name=True)


class QuestionVersionUpdateRequest(BaseModel):
    title: Optional[str] = Field(default=None, max_length=256)
    max_score: Optional[int] = Field(default=None, alias="maxScore", ge=1, le=100000)
    rubric: Optional[dict[str, Any]] = None
    rubric_version: Optional[str] = Field(default=None, alias="rubricVersion", max_length=32)
    gdb_required: Optional[bool] = Field(default=None, alias="gdbRequired")
    env_profile: Optional[str] = Field(default=None, alias="envProfile", max_length=64)
    partial_credit: Optional[bool] = Field(default=None, alias="partialCredit")
    readme: Optional[str] = Field(default=None, max_length=200000)
    reference: Optional[Any] = None
    model_config = ConfigDict(populate_by_name=True)


class QuestionCaseWriteRequest(BaseModel):
    test_id: Optional[str] = Field(default=None, alias="testId")
    kind: Optional[str] = None
    points: Optional[int] = None
    layer: Optional[str] = None
    validator: Optional[str] = None
    config: Optional[dict[str, Any]] = None
    input: Optional[str] = None
    expected: Optional[str] = None
    timeout_ms: Optional[int] = Field(default=None, alias="timeoutMs")
    dependencies: Optional[list[str]] = None
    input_content: Optional[str] = Field(default=None, alias="inputContent", max_length=5000000)
    expected_content: Optional[str] = Field(default=None, alias="expectedContent", max_length=5000000)
    model_config = ConfigDict(populate_by_name=True)


class QuestionPublishRequest(BaseModel):
    apply_to_published_assignments: bool = Field(default=True, alias="applyToPublishedAssignments")
    model_config = ConfigDict(populate_by_name=True)


class QuestionRubricRequest(BaseModel):
    rubric: dict[str, Any]
    rubric_version: Optional[str] = Field(default=None, alias="rubricVersion", max_length=32)
    model_config = ConfigDict(populate_by_name=True)


class QuestionMetadataUpdateRequest(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=256)
    category_id: Optional[uuid.UUID] = Field(default=None, alias="categoryId")
    tags: Optional[list[str]] = None
    model_config = ConfigDict(populate_by_name=True)


class QuestionBulkMetadataRequest(BaseModel):
    question_ids: list[uuid.UUID] = Field(alias="questionIds", min_length=1, max_length=500)
    category_id: Optional[uuid.UUID] = Field(default=None, alias="categoryId")
    tags: Optional[list[str]] = None
    tag_mode: str = Field(default="add", alias="tagMode", pattern="^(add|remove|replace)$")
    model_config = ConfigDict(populate_by_name=True)


class QuestionCategoryCreateRequest(BaseModel):
    code: Optional[str] = Field(default=None, pattern="^[a-z0-9][a-z0-9_-]{0,63}$")
    name: TaxonomyName
    parent_id: Optional[uuid.UUID] = Field(default=None, alias="parentId")
    sort_order: int = Field(default=0, alias="sortOrder")
    model_config = ConfigDict(populate_by_name=True)


class QuestionCategoryUpdateRequest(BaseModel):
    name: Optional[TaxonomyName] = None
    parent_id: Optional[uuid.UUID] = Field(default=None, alias="parentId")
    sort_order: Optional[int] = Field(default=None, alias="sortOrder")
    model_config = ConfigDict(populate_by_name=True)


class QuestionTagCreateRequest(BaseModel):
    code: Optional[str] = Field(default=None, pattern="^[a-z0-9][a-z0-9_-]{0,63}$")
    name: TaxonomyName
    model_config = ConfigDict(populate_by_name=True)


class QuestionTagUpdateRequest(BaseModel):
    name: TaxonomyName
