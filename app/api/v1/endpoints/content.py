import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Query

from app.api.deps import DbSession, WorkspaceContext, require_permission
from app.core.config import settings
from app.core.permissions import Permission
from app.core.rate_limit import rate_limit
from app.schemas.common import Page
from app.schemas.content import (
    ApprovalComment,
    ContentCreateRequest,
    ContentDetailResponse,
    ContentDraftResponse,
    ContentGenerateRequest,
    ContentStatus,
    ContentUpdateRequest,
    Platform,
    RejectRequest,
)
from app.services import ai_service, content_service as svc, idempotency

router = APIRouter(prefix="/content", tags=["content"])

Reader = Annotated[WorkspaceContext, Depends(require_permission(Permission.WORKSPACE_READ))]
Writer = Annotated[WorkspaceContext, Depends(require_permission(Permission.CONTENT_WRITE))]
Approver = Annotated[WorkspaceContext, Depends(require_permission(Permission.CONTENT_APPROVE))]
IdemKey = Annotated[str | None, Header(alias="Idempotency-Key")]


@router.post(
    "/generate",
    status_code=201,
    response_model=ContentDraftResponse,
    dependencies=[Depends(rate_limit("ai_generate", settings.ai_generate_rate_limit))],
)
def generate(data: ContentGenerateRequest, db: DbSession, ctx: Writer, idempotency_key: IdemKey = None):
    key = idempotency.validate_key(idempotency_key)
    if replay := idempotency.lookup(db, ctx, "POST /content/generate", key, data):
        return replay
    item = ai_service.generate_draft(db, ctx, data)
    return idempotency.finish(db, ctx, "POST /content/generate", key, data, 201, svc.to_out(item))


@router.post("", status_code=201, response_model=ContentDraftResponse)
def create(data: ContentCreateRequest, db: DbSession, ctx: Writer, idempotency_key: IdemKey = None):
    key = idempotency.validate_key(idempotency_key)
    if replay := idempotency.lookup(db, ctx, "POST /content", key, data):
        return replay
    item = svc.create_manual(db, ctx, data)
    return idempotency.finish(db, ctx, "POST /content", key, data, 201, svc.to_out(item))


@router.get("", response_model=Page[ContentDraftResponse])
def list_content(
    db: DbSession,
    ctx: Reader,
    status: ContentStatus | None = None,
    platform: Platform | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    order: Literal["asc", "desc"] = "desc",
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    cursor: str | None = None,
):
    items, nxt = svc.list_items(
        db, ctx, status=status, platform=platform, created_from=created_from, created_to=created_to,
        order=order, limit=limit, cursor=cursor,
    )
    return Page[ContentDraftResponse](items=items, next_cursor=nxt)


@router.get("/{content_id}", response_model=ContentDetailResponse)
def get_content(content_id: uuid.UUID, db: DbSession, ctx: Reader):
    return svc.detail(db, ctx, svc.get_item(db, ctx, content_id))


@router.patch("/{content_id}", response_model=ContentDraftResponse)
def update_content(content_id: uuid.UUID, data: ContentUpdateRequest, db: DbSession, ctx: Writer):
    item = svc.update_item(db, ctx, content_id, data)
    db.commit()
    return svc.to_out(item)


@router.post("/{content_id}/submit-for-approval", response_model=ContentDraftResponse)
def submit(content_id: uuid.UUID, db: DbSession, ctx: Writer):
    item = svc.submit_for_approval(db, ctx, content_id)
    db.commit()
    return svc.to_out(item)


@router.post("/{content_id}/approve", response_model=ContentDraftResponse)
def approve(content_id: uuid.UUID, db: DbSession, ctx: Approver, data: ApprovalComment | None = None):
    item = svc.review(db, ctx, content_id, approve=True, comment=data.comment if data else None)
    db.commit()
    return svc.to_out(item)


@router.post("/{content_id}/reject", response_model=ContentDraftResponse)
def reject(content_id: uuid.UUID, data: RejectRequest, db: DbSession, ctx: Approver):
    item = svc.review(db, ctx, content_id, approve=False, comment=data.comment)
    db.commit()
    return svc.to_out(item)


@router.post("/{content_id}/duplicate", status_code=201, response_model=ContentDraftResponse)
def duplicate(content_id: uuid.UUID, db: DbSession, ctx: Writer, idempotency_key: IdemKey = None):
    key = idempotency.validate_key(idempotency_key)
    endpoint, payload = f"POST /content/{content_id}/duplicate", {"content_id": str(content_id)}
    if replay := idempotency.lookup(db, ctx, endpoint, key, payload):
        return replay
    item = svc.duplicate(db, ctx, content_id)
    return idempotency.finish(db, ctx, endpoint, key, payload, 201, svc.to_out(item))
