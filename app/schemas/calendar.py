import uuid
from datetime import UTC, datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel

from app.schemas.content import ContentFormat, ContentStatus, Platform


def require_aware(v: datetime) -> datetime:
    if v.tzinfo is None or v.utcoffset() is None:
        raise ValueError("Must include a timezone offset, e.g. 2026-12-01T09:00:00+05:30 or ...Z.")
    return v.astimezone(UTC)


AwareDatetime = Annotated[datetime, AfterValidator(require_aware)]


class ScheduleRequest(BaseModel):
    content_id: uuid.UUID
    scheduled_at: AwareDatetime
    integration_id: uuid.UUID | None = None


class RescheduleRequest(BaseModel):
    scheduled_at: AwareDatetime


class CalendarItem(BaseModel):
    id: uuid.UUID
    title: str
    platform: Platform
    format: ContentFormat
    status: ContentStatus
    scheduled_at: datetime | None
    published_at: datetime | None


class CalendarResponse(BaseModel):
    items: list[CalendarItem]
    timezone: str  # workspace timezone for display; all timestamps are UTC
    start: datetime
    end: datetime
    truncated: bool = False
