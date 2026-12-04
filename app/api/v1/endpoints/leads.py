import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Query

from app.api.deps import DbSession, WorkspaceContext, require_permission
from app.core.config import settings
from app.core.permissions import Permission
from app.core.rate_limit import rate_limit
from app.db.base import utcnow
from app.schemas.calendar import require_aware
from app.schemas.common import Page
from app.schemas.lead import (
    ActivityCreateRequest, ActivityOut, FollowUpCompleteRequest, LeadCreateRequest, LeadDetail, LeadOut,
    LeadStatus, LeadUpdateRequest, OutreachDraftOut,
)
from app.services import idempotency, lead_service as svc

router = APIRouter(prefix="/leads", tags=["leads"])
Reader = Annotated[WorkspaceContext, Depends(require_permission(Permission.WORKSPACE_READ))]
Manager = Annotated[WorkspaceContext, Depends(require_permission(Permission.LEADS_MANAGE))]
IdemKey = Annotated[str | None, Header(alias="Idempotency-Key")]


def _aware(v: datetime | None) -> datetime | None:
    from app.api.v1.endpoints.calendar import _aware_param

    return None if v is None else _aware_param("datetime", v)


@router.post("", status_code=201, response_model=LeadOut)
def create(data: LeadCreateRequest, db: DbSession, ctx: Manager, idempotency_key: IdemKey = None):
    key = idempotency.validate_key(idempotency_key)
    if replay := idempotency.lookup(db, ctx, "POST /leads", key, data):
        return replay
    lead = svc.create_lead(db, ctx, data)
    return idempotency.finish(db, ctx, "POST /leads", key, data, 201, LeadOut.model_validate(lead))


# Fixed paths must be declared before /{lead_id}.
@router.get("/follow-ups/due", response_model=Page[LeadOut])
def follow_ups_due(
    db: DbSession,
    ctx: Reader,
    due_from: datetime | None = None,
    due_to: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
):
    items, nxt = svc.follow_ups_due(db, ctx, _aware(due_from), _aware(due_to) or utcnow(), limit, cursor)
    return Page[LeadOut](items=items, next_cursor=nxt)


@router.get("", response_model=Page[LeadOut])
def list_leads(
    db: DbSession,
    ctx: Reader,
    status: LeadStatus | None = None,
    owner_id: uuid.UUID | None = None,
    industry: Annotated[str | None, Query(max_length=100)] = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    follow_up_from: datetime | None = None,
    follow_up_to: datetime | None = None,
    order: Literal["asc", "desc"] = "desc",
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    cursor: str | None = None,
):
    items, nxt = svc.list_leads(
        db, ctx, status=status, owner_id=owner_id, industry=industry, q=q, follow_up_from=_aware(follow_up_from),
        follow_up_to=_aware(follow_up_to), order=order, limit=limit, cursor=cursor,
    )
    return Page[LeadOut](items=items, next_cursor=nxt)


@router.get("/{lead_id}", response_model=LeadDetail)
def get_lead(lead_id: uuid.UUID, db: DbSession, ctx: Reader):
    return svc.detail(db, ctx, svc.get_lead(db, ctx, lead_id))


@router.patch("/{lead_id}", response_model=LeadOut)
def update_lead(lead_id: uuid.UUID, data: LeadUpdateRequest, db: DbSession, ctx: Manager):
    lead = svc.update_lead(db, ctx, lead_id, data)
    db.commit()
    return lead


@router.post("/{lead_id}/activities", status_code=201, response_model=ActivityOut)
def add_activity(lead_id: uuid.UUID, data: ActivityCreateRequest, db: DbSession, ctx: Manager):
    act = svc.add_activity(db, ctx, lead_id, data)
    db.commit()
    return act


@router.post(
    "/{lead_id}/draft-outreach",
    status_code=201,
    response_model=OutreachDraftOut,
    dependencies=[Depends(rate_limit("ai_generate", settings.ai_generate_rate_limit))],
)
def draft_outreach(lead_id: uuid.UUID, db: DbSession, ctx: Manager):
    out = svc.draft_outreach(db, ctx, lead_id)
    db.commit()
    return out


@router.post("/{lead_id}/mark-follow-up-complete", response_model=LeadOut)
def mark_follow_up_complete(lead_id: uuid.UUID, data: FollowUpCompleteRequest, db: DbSession, ctx: Manager):
    lead = svc.complete_follow_up(db, ctx, lead_id, data)
    db.commit()
    return lead
