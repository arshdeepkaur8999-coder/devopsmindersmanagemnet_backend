from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import DbSession, WorkspaceContext, require_permission
from app.core.config import settings
from app.core.exceptions import AppError
from app.core.permissions import Permission
from app.core.rate_limit import limiter, rate_limit
from app.schemas.product import EventOut, EventSummary, EventTrack, PixelEventTrack, PixelKeyOut
from app.services import intent_service as svc

router = APIRouter(prefix="/events", tags=["events"])
Reader = Annotated[WorkspaceContext, Depends(require_permission(Permission.WORKSPACE_READ))]
Admin = Annotated[WorkspaceContext, Depends(require_permission(Permission.WORKSPACE_SETTINGS))]


@router.post(
    "/track",
    status_code=201,
    response_model=EventOut,
    dependencies=[Depends(rate_limit("events_track", settings.events_track_rate_limit))],
)
def track(data: EventTrack, db: DbSession, ctx: Reader):
    ev = svc.track(db, ctx.workspace.id, data)
    db.commit()
    return EventOut(id=ev.id, created_at=ev.created_at)


@router.post(
    "/pixel",
    status_code=202,
    include_in_schema=True,
    dependencies=[Depends(rate_limit("pixel_ip", settings.pixel_ip_rate_limit))],
)
def pixel(data: PixelEventTrack, db: DbSession):
    """Public, no login. CORS is open for this path only (see PublicCORSMiddleware)."""
    workspace_id = svc.workspace_id_for_pixel_key(db, data.pixel_key)
    if settings.rate_limit_enabled:
        retry = limiter.hit(f"pixel_key:{workspace_id}", settings.pixel_key_rate_limit, settings.rate_limit_window_seconds)
        if retry is not None:
            raise AppError("RATE_LIMITED", "Too many requests. Try again later.", 429, headers={"Retry-After": str(retry)})
    svc.track(db, workspace_id, data)
    db.commit()
    return {"status": "accepted"}


@router.get("/pixel-key", response_model=PixelKeyOut)
def get_pixel_key(db: DbSession, ctx: Admin):
    return PixelKeyOut(pixel_key=svc.get_pixel_key(db, ctx))


@router.post("/pixel-key/rotate", response_model=PixelKeyOut)
def rotate_pixel_key(db: DbSession, ctx: Admin):
    """Creates the key on first use. Rotating invalidates the old key immediately."""
    key = svc.rotate_pixel_key(db, ctx)
    db.commit()
    return PixelKeyOut(pixel_key=key)


@router.get("/summary", response_model=EventSummary)
def summary(
    db: DbSession,
    ctx: Reader,
    days: Annotated[int, Query(ge=1, le=90)] = 30,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
):
    return svc.summary(db, ctx, days, limit)
