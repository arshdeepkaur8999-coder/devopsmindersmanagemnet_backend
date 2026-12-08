from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import DbSession, WorkspaceContext, require_permission
from app.core.config import settings
from app.core.permissions import Permission
from app.core.rate_limit import rate_limit
from app.schemas.product import EventOut, EventSummary, EventTrack
from app.services import intent_service as svc

router = APIRouter(prefix="/events", tags=["events"])
Reader = Annotated[WorkspaceContext, Depends(require_permission(Permission.WORKSPACE_READ))]


@router.post(
    "/track",
    status_code=201,
    response_model=EventOut,
    dependencies=[Depends(rate_limit("events_track", settings.events_track_rate_limit))],
)
def track(data: EventTrack, db: DbSession, ctx: Reader):
    ev = svc.track(db, ctx, data)
    db.commit()
    return EventOut(id=ev.id, created_at=ev.created_at)


@router.get("/summary", response_model=EventSummary)
def summary(
    db: DbSession,
    ctx: Reader,
    days: Annotated[int, Query(ge=1, le=90)] = 30,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
):
    return svc.summary(db, ctx, days, limit)
