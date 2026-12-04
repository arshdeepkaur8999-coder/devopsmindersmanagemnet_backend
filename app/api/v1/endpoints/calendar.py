import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query

from app.api.deps import CurrentUser, DbSession, WorkspaceContext, require_permission
from app.core.exceptions import AppError
from app.core.permissions import Permission
from app.schemas.calendar import CalendarResponse, RescheduleRequest, ScheduleRequest, require_aware
from app.schemas.content import ContentDraftResponse
from app.services import calendar_service as svc
from app.services import content_service, idempotency
from app.db.session import get_session_factory
from app.services.timezones import list_timezones
from app.tasks.dispatch import enqueue_publish

router = APIRouter(prefix="/calendar", tags=["calendar"])
Reader = Annotated[WorkspaceContext, Depends(require_permission(Permission.WORKSPACE_READ))]
Writer = Annotated[WorkspaceContext, Depends(require_permission(Permission.CONTENT_WRITE))]
IdemKey = Annotated[str | None, Header(alias="Idempotency-Key")]


def _aware_param(name: str, value: datetime) -> datetime:
    try:
        return require_aware(value)
    except ValueError as e:
        raise AppError("VALIDATION_ERROR", "The request contains invalid fields.", 422,
                       [{"field": name, "issue": str(e)}]) from None


@router.get("/items", response_model=CalendarResponse)
def list_items(
    db: DbSession,
    ctx: Reader,
    start: datetime,
    end: datetime,
    limit: Annotated[int, Query(ge=1, le=svc.MAX_ITEMS)] = 200,
):
    return svc.list_items(db, ctx, _aware_param("start", start), _aware_param("end", end), limit)


@router.post("/schedule", status_code=201, response_model=ContentDraftResponse)
def schedule(data: ScheduleRequest, db: DbSession, ctx: Writer, idempotency_key: IdemKey = None):
    key = idempotency.validate_key(idempotency_key)
    if replay := idempotency.lookup(db, ctx, "POST /calendar/schedule", key, data):
        return replay
    item = svc.schedule(db, ctx, data.content_id, data.scheduled_at, data.integration_id)
    return idempotency.finish(db, ctx, "POST /calendar/schedule", key, data, 201, content_service.to_out(item))


@router.patch("/items/{content_id}/schedule", response_model=ContentDraftResponse)
def reschedule(content_id: uuid.UUID, data: RescheduleRequest, db: DbSession, ctx: Writer):
    item = svc.reschedule(db, ctx, content_id, data.scheduled_at)
    db.commit()
    return content_service.to_out(item)


@router.delete("/items/{content_id}/schedule", response_model=ContentDraftResponse)
def cancel(content_id: uuid.UUID, db: DbSession, ctx: Writer):
    item = svc.cancel(db, ctx, content_id)
    db.commit()
    return content_service.to_out(item)


@router.post("/items/{content_id}/publish-now", status_code=202, response_model=ContentDraftResponse)
def publish_now(content_id: uuid.UUID, db: DbSession, ctx: Writer, background: BackgroundTasks,
                factory=Depends(get_session_factory)):
    """Queues publishing. The content is 'scheduled' (due now) until the worker reports success or failure."""
    item = svc.publish_now(db, ctx, content_id)
    out = content_service.to_out(item)
    db.commit()
    enqueue_publish(background, factory, item.id)
    return out


@router.get("/timezones")
def timezones(user: CurrentUser) -> dict[str, list[str]]:
    return {"items": list_timezones()}
