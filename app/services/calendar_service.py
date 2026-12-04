import uuid
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import WorkspaceContext
from app.core.exceptions import AppError
from app.db.base import utcnow
from app.models import ContentItem
from app.schemas.calendar import CalendarItem, CalendarResponse
from app.services import audit, publishing_service
from app.services import content_service as cs
from app.services import content_state as st

MAX_RANGE = timedelta(days=92)
MAX_ITEMS = 500
CALENDAR_STATUSES = (st.SCHEDULED, st.PUBLISHED, st.FAILED)


def _require_future(dt: datetime) -> None:
    if dt <= utcnow():
        raise AppError(
            "VALIDATION_ERROR", "The request contains invalid fields.", 422,
            [{"field": "scheduled_at", "issue": "Must be in the future."}],
        )


def list_items(db: Session, ctx: WorkspaceContext, start: datetime, end: datetime, limit: int) -> CalendarResponse:
    if end <= start:
        raise AppError("VALIDATION_ERROR", "The request contains invalid fields.", 422,
                       [{"field": "end", "issue": "Must be after start."}])
    if end - start > MAX_RANGE:
        raise AppError("VALIDATION_ERROR", "The request contains invalid fields.", 422,
                       [{"field": "end", "issue": "Range may not exceed 92 days."}])
    when = func.coalesce(ContentItem.published_at, ContentItem.scheduled_at)
    rows = db.scalars(
        select(ContentItem)
        .where(
            ContentItem.workspace_id == ctx.workspace.id,
            ContentItem.status.in_(CALENDAR_STATUSES),
            when >= start,
            when < end,
        )
        .order_by(when, ContentItem.id)
        .limit(limit + 1)
    ).all()
    truncated = len(rows) > limit
    return CalendarResponse(
        items=[CalendarItem.model_validate(r, from_attributes=True) for r in rows[:limit]],
        timezone=ctx.workspace.timezone,
        start=start,
        end=end,
        truncated=truncated,
    )


def _reset_publish_state(item: ContentItem) -> None:
    item.publish_attempts, item.publish_claimed_at = 0, None
    item.publish_error_code = item.publish_error_message = None


def _to_scheduled(db: Session, item: ContentItem) -> None:
    """approved -> scheduled; failed items go back through approved (their content is unchanged since approval)."""
    if item.status == st.FAILED:
        cs.claim_transition(db, item, st.FAILED, st.APPROVED)
    cs.claim_transition(db, item, item.status, st.SCHEDULED)


def schedule(db: Session, ctx: WorkspaceContext, content_id: uuid.UUID, when: datetime, integration_id: uuid.UUID | None = None) -> ContentItem:
    item = cs.get_item(db, ctx, content_id)
    _require_future(when)
    # Only approved (or failed-after-approval) content can be scheduled; the state machine rejects the rest.
    integ = publishing_service.resolve_integration(db, ctx.workspace.id, item.platform, integration_id)
    _to_scheduled(db, item)
    _reset_publish_state(item)
    item.integration_id = integ.id if integ else None
    item.scheduled_at = when
    audit.record(
        db, action="content.scheduled", entity_type="content", entity_id=item.id,
        workspace_id=ctx.workspace.id, actor_user_id=ctx.user.id, metadata={"scheduled_at": when.isoformat()},
    )
    db.flush()
    return item


def reschedule(db: Session, ctx: WorkspaceContext, content_id: uuid.UUID, when: datetime) -> ContentItem:
    item = cs.get_item(db, ctx, content_id)
    if item.status != st.SCHEDULED:
        raise AppError("INVALID_STATE_TRANSITION", f"Content in status '{item.status}' is not scheduled.", 409)
    _require_future(when)
    old = item.scheduled_at
    item.scheduled_at = when
    audit.record(
        db, action="content.rescheduled", entity_type="content", entity_id=item.id,
        workspace_id=ctx.workspace.id, actor_user_id=ctx.user.id,
        metadata={"from": old.isoformat() if old else None, "to": when.isoformat()},
    )
    db.flush()
    return item


def cancel(db: Session, ctx: WorkspaceContext, content_id: uuid.UUID) -> ContentItem:
    """Back to 'approved'; the content itself is untouched."""
    item = cs.get_item(db, ctx, content_id)
    if item.status != st.SCHEDULED:
        raise AppError("INVALID_STATE_TRANSITION", f"Content in status '{item.status}' is not scheduled.", 409)
    old = item.scheduled_at
    cs.claim_transition(db, item, st.SCHEDULED, st.APPROVED)
    item.scheduled_at = None
    audit.record(
        db, action="content.schedule_cancelled", entity_type="content", entity_id=item.id,
        workspace_id=ctx.workspace.id, actor_user_id=ctx.user.id,
        metadata={"was": old.isoformat() if old else None},
    )
    db.flush()
    return item


def publish_now(db: Session, ctx: WorkspaceContext, content_id: uuid.UUID) -> ContentItem:
    """Marks the item due now. The worker (or inline runner) does the actual publishing after commit."""
    item = cs.get_item(db, ctx, content_id)
    if item.status not in (st.APPROVED, st.SCHEDULED, st.FAILED):
        raise AppError("INVALID_STATE_TRANSITION", "Only approved content can be published.", 409)
    integ = None
    if item.integration_id:
        integ = next((i for i in publishing_service.usable_integrations(db, ctx.workspace.id, item.platform) if i.id == item.integration_id), None)
    integ = integ or publishing_service.resolve_integration(db, ctx.workspace.id, item.platform, None)
    if integ is None:
        raise AppError("PUBLISHING_NOT_AVAILABLE",
                       f"No connected account can publish to {item.platform}. Connect exactly one account, or schedule with an explicit integration_id.", 503)
    if item.status != st.SCHEDULED:
        _to_scheduled(db, item)
    _reset_publish_state(item)
    item.integration_id = integ.id
    item.scheduled_at = utcnow()
    audit.record(
        db, action="content.publish_requested", entity_type="content", entity_id=item.id,
        workspace_id=ctx.workspace.id, actor_user_id=ctx.user.id, metadata={"integration_id": str(integ.id)},
    )
    db.flush()
    return item
