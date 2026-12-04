import json
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.content import ContentFormat, Platform
from app.schemas.lead import LeadCreateRequest

ReportStatus = Literal["queued", "running", "completed", "failed"]
EvidenceType = Literal["article", "report", "statistic", "news", "company_site", "other"]


class ResearchCreateRequest(BaseModel):
    topic: str = Field(min_length=5, max_length=300)
    market: str | None = Field(default=None, max_length=200)
    time_window_days: int = Field(default=90, ge=1, le=365)
    constraints: dict[str, Any] | None = None

    @field_validator("constraints")
    @classmethod
    def _size(cls, v):
        if v is not None and len(json.dumps(v)) > 4096:
            raise ValueError("constraints is too large (max 4 KB).")
        return v


class Finding(BaseModel):
    claim: str
    source_ids: list[uuid.UUID]


class Analysis(BaseModel):
    """AI-generated interpretation. Facts live in the sources; every finding points at them."""

    ai_generated: Literal[True] = True
    status: Literal["completed", "unavailable", "no_sources"]
    summary: str | None
    findings: list[Finding]
    model: str | None


class ReportOut(BaseModel):
    id: uuid.UUID
    query: str
    market: str | None
    time_window_days: int
    status: ReportStatus
    error_code: str | None
    source_count: int
    analysis: Analysis | None
    reviewed_at: datetime | None
    reviewed_by: uuid.UUID | None
    created_at: datetime
    completed_at: datetime | None


class ReportAccepted(BaseModel):
    id: uuid.UUID
    status: ReportStatus


class SourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    source_url: str
    title: str
    publisher: str | None
    retrieved_at: datetime
    excerpt: str | None
    evidence_type: EvidenceType


class ContentBriefRequest(BaseModel):
    platform: Platform
    format: ContentFormat
    title: str | None = Field(default=None, min_length=1, max_length=200)


class ResearchLeadRequest(LeadCreateRequest):
    pass
