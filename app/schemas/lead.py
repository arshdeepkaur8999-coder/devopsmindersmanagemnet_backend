import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, HttpUrl

from app.schemas.calendar import AwareDatetime

LeadStatus = Literal[
    "new", "researched", "contact_drafted", "contacted", "replied", "qualified", "proposal", "won", "lost"
]
ActivityType = Literal["call", "email", "meeting", "note", "task"]


class LeadCreateRequest(BaseModel):
    company: str = Field(min_length=2, max_length=200)
    website: HttpUrl | None = None
    contact_name: str | None = Field(default=None, max_length=200)
    email: EmailStr | None = None
    industry: str | None = Field(default=None, max_length=100)
    source: str | None = Field(default=None, max_length=200)
    owner_id: uuid.UUID | None = None
    next_follow_up_at: AwareDatetime | None = None


class LeadUpdateRequest(BaseModel):
    company: str | None = Field(default=None, min_length=2, max_length=200)
    website: HttpUrl | None = None
    contact_name: str | None = Field(default=None, max_length=200)
    email: EmailStr | None = None
    industry: str | None = Field(default=None, max_length=100)
    source: str | None = Field(default=None, max_length=200)
    owner_id: uuid.UUID | None = None
    next_follow_up_at: AwareDatetime | None = None
    status: LeadStatus | None = None


class ActivityCreateRequest(BaseModel):
    activity_type: ActivityType
    notes: str | None = Field(default=None, max_length=5000)
    occurred_at: AwareDatetime | None = None


class FollowUpCompleteRequest(BaseModel):
    notes: str | None = Field(default=None, max_length=5000)
    next_action: str | None = Field(default=None, max_length=500)
    next_follow_up_at: AwareDatetime | None = None


class LeadOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    company: str
    website: str | None
    contact_name: str | None
    email: str | None
    industry: str | None
    source: str | None
    status: LeadStatus
    owner_id: uuid.UUID | None
    research_report_id: uuid.UUID | None
    next_follow_up_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ActivityOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    activity_type: str
    notes: str | None
    data: dict[str, Any] | None
    actor_id: uuid.UUID | None
    occurred_at: datetime


class LeadDetail(LeadOut):
    activities: list[ActivityOut]


class OutreachDraftOut(BaseModel):
    activity: ActivityOut
    subject: str
    body: str
    status: Literal["draft"] = "draft"
    ai_generated: bool = True
    requires_review: bool = True
    lead: LeadOut
