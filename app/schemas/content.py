import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Platform = Literal["linkedin", "instagram", "facebook", "website"]
ContentFormat = Literal["text_post", "carousel", "short_article", "caption"]
ContentStatus = Literal["draft", "awaiting_approval", "approved", "scheduled", "published", "failed"]

_MAX_METADATA_BYTES = 8192


def _check_metadata(v: dict[str, Any] | None):
    import json

    if v is not None and len(json.dumps(v)) > _MAX_METADATA_BYTES:
        raise ValueError("metadata is too large (max 8 KB).")
    return v


class ContentGenerateRequest(BaseModel):
    topic: str = Field(min_length=5, max_length=300)
    audience: str = Field(min_length=2, max_length=200)
    platform: Platform
    format: ContentFormat
    tone: str = Field(default="professional", max_length=100)
    call_to_action: str | None = Field(default=None, max_length=300)
    brand_profile_id: uuid.UUID | None = None


class ContentCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=20000)
    platform: Platform
    format: ContentFormat
    metadata: dict[str, Any] | None = None

    _meta = field_validator("metadata")(_check_metadata)


class ContentUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    body: str | None = Field(default=None, min_length=1, max_length=20000)
    platform: Platform | None = None
    format: ContentFormat | None = None
    metadata: dict[str, Any] | None = None

    _meta = field_validator("metadata")(_check_metadata)


class RejectRequest(BaseModel):
    comment: str = Field(min_length=1, max_length=2000)


class ApprovalComment(BaseModel):
    comment: str | None = Field(default=None, max_length=2000)


class ContentDraftResponse(BaseModel):
    id: uuid.UUID
    title: str
    body: str
    platform: Platform
    format: ContentFormat
    status: ContentStatus
    ai_generated: bool
    requires_review: bool
    metadata: dict[str, Any] | None = None
    creator_id: uuid.UUID | None = None
    scheduled_at: datetime | None = None
    published_at: datetime | None = None
    integration_id: uuid.UUID | None = None
    publish_error_code: str | None = None
    publish_error_message: str | None = None
    created_at: datetime
    updated_at: datetime


class VersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    version_number: int
    title_snapshot: str
    body_snapshot: str
    editor_id: uuid.UUID | None
    created_at: datetime


class ApprovalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    status: Literal["pending", "approved", "rejected"]
    submitted_by: uuid.UUID | None
    reviewed_by: uuid.UUID | None
    comment: str | None
    version_number: int
    created_at: datetime
    reviewed_at: datetime | None


class ContentDetailResponse(ContentDraftResponse):
    versions: list[VersionOut]
    approvals: list[ApprovalOut]


Order = Annotated[Literal["asc", "desc"], "sort direction"]
