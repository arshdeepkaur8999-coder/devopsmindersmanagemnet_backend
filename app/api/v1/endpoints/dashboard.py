from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import DbSession, WorkspaceContext, require_permission
from app.core.permissions import Permission
from app.schemas.common import Page
from app.schemas.dashboard import ActivityItem, DashboardSummary, PriorityList
from app.services import dashboard_service

router = APIRouter(prefix="/dashboard", tags=["dashboard"])
Reader = Annotated[WorkspaceContext, Depends(require_permission(Permission.WORKSPACE_READ))]


@router.get("/summary", response_model=DashboardSummary)
def summary(db: DbSession, ctx: Reader):
    return dashboard_service.summary(db, ctx)


@router.get("/priorities", response_model=PriorityList)
def priorities(db: DbSession, ctx: Reader, limit: Annotated[int, Query(ge=1, le=50)] = 20):
    return dashboard_service.priorities(db, ctx, limit)


@router.get("/activity", response_model=Page[ActivityItem])
def activity(
    db: DbSession, ctx: Reader, limit: Annotated[int, Query(ge=1, le=100)] = 25, cursor: str | None = None
):
    items, nxt = dashboard_service.activity(db, ctx, limit, cursor)
    return Page[ActivityItem](items=items, next_cursor=nxt)
