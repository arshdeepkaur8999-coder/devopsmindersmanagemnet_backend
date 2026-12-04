import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel


class PostCounts(BaseModel):
    drafts: int
    awaiting_approval: int
    scheduled: int
    source: str = "database"
    as_of: datetime


class LeadCounts(BaseModel):
    status: Literal["available", "not_available"]
    new: int | None = None
    qualified: int | None = None
    follow_ups_due: int | None = None
    source: str | None = None
    as_of: datetime | None = None


class SocialMetrics(BaseModel):
    status: Literal["not_connected", "available"]
    reach: int | None = None
    source: str | None = None
    as_of: datetime | None = None


class DashboardSummary(BaseModel):
    posts: PostCounts
    leads: LeadCounts
    social_metrics: SocialMetrics


class PriorityItem(BaseModel):
    type: Literal["approval_pending", "publish_failed", "follow_up_due"]
    priority: Literal["high", "medium", "low"]
    entity_type: str
    entity_id: uuid.UUID
    title: str
    due_at: datetime | None
    created_at: datetime


class PriorityList(BaseModel):
    items: list[PriorityItem]
    as_of: datetime


class ActivityItem(BaseModel):
    id: uuid.UUID
    action: str
    entity_type: str
    entity_id: str | None
    actor_user_id: uuid.UUID | None
    actor_name: str | None
    created_at: datetime
    metadata: dict[str, Any] | None = None
