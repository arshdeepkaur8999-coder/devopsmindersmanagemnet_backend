import uuid
from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.api.deps import WorkspaceContext
from app.core.config import settings
from app.core.exceptions import AppError, forbidden, not_found
from app.db.base import utcnow
from app.models import ContentApproval, ContentItem, ContentVersion
from app.schemas.content import (
    ContentCreateRequest,
    ContentDetailResponse,
    ContentDraftResponse,
    ContentUpdateRequest,
)
from app.services import audit
from app.services import content_state as st
from app.services.pagination import paginate


def to_out(item: ContentItem) -> ContentDraftResponse:
    return ContentDraftResponse(
        id=item.id,
        title=item.title,
        body=item.body,
        platform=item.platform,
        format=item.format,
        status=item.status,
        ai_generated=item.ai_generated,
        requires_review=item.status in st.REVIEW_PENDING,
        metadata=item.meta,
        creator_id=item.creator_id,
        scheduled_at=item.scheduled_at,
        published_at=item.published_at,
        integration_id=item.integration_id,
        publish_error_code=item.publish_error_code,
        publish_error_message=item.publish_error_message,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


def get_item(db: Session, ctx: WorkspaceContext, content_id: uuid.UUID) -> ContentItem:
    """Every lookup is scoped to the active workspace."""
    item = db.scalar(
        select(ContentItem).where(ContentItem.id == content_id, ContentItem.workspace_id == ctx.workspace.id)
    )
    if item is None:
        raise not_found("Content not found.")
    return item


def _next_version(db: Session, item: ContentItem, editor_id: uuid.UUID) -> int:
    n = (db.scalar(select(func.max(ContentVersion.version_number)).where(ContentVersion.content_id == item.id)) or 0) + 1
    db.add(
        ContentVersion(
            content_id=item.id,
            version_number=n,
            title_snapshot=item.title,
            body_snapshot=item.body,
            editor_id=editor_id,
        )
    )
    return n


def create_item(
    db: Session,
    ctx: WorkspaceContext,
    *,
    title: str,
    body: str,
    platform: str,
    format: str,
    metadata: dict | None = None,
    ai_generated: bool = False,
    audit_action: str = "content.created",
) -> ContentItem:
    """Adds the item, first version and audit row. Caller commits."""
    item = ContentItem(
        workspace_id=ctx.workspace.id,
        creator_id=ctx.user.id,
        title=title,
        body=body,
        platform=platform,
        format=format,
        status=st.DRAFT,
        ai_generated=ai_generated,
        meta=metadata,
    )
    db.add(item)
    db.flush()
    _next_version(db, item, ctx.user.id)
    audit.record(
        db,
        action=audit_action,
        entity_type="content",
        entity_id=item.id,
        workspace_id=ctx.workspace.id,
        actor_user_id=ctx.user.id,
        metadata={"platform": platform, "ai_generated": ai_generated},
    )
    db.flush()
    return item


def create_manual(db: Session, ctx: WorkspaceContext, data: ContentCreateRequest) -> ContentItem:
    return create_item(
        db,
        ctx,
        title=data.title.strip(),
        body=data.body.strip(),
        platform=data.platform,
        format=data.format,
        metadata=data.metadata,
    )


def list_items(
    db: Session,
    ctx: WorkspaceContext,
    *,
    status: str | None,
    platform: str | None,
    created_from: datetime | None,
    created_to: datetime | None,
    order: str,
    limit: int,
    cursor: str | None,
):
    q = select(ContentItem).where(ContentItem.workspace_id == ctx.workspace.id)
    if status:
        q = q.where(ContentItem.status == status)
    if platform:
        q = q.where(ContentItem.platform == platform)
    if created_from:
        q = q.where(ContentItem.created_at >= created_from)
    if created_to:
        q = q.where(ContentItem.created_at <= created_to)
    rows, nxt = paginate(db, q, ContentItem, limit, cursor, descending=(order == "desc"))
    return [to_out(r[0]) for r in rows], nxt


def detail(db: Session, ctx: WorkspaceContext, item: ContentItem) -> ContentDetailResponse:
    versions = db.scalars(
        select(ContentVersion).where(ContentVersion.content_id == item.id).order_by(ContentVersion.version_number.desc())
    ).all()
    approvals = db.scalars(
        select(ContentApproval).where(ContentApproval.content_id == item.id).order_by(ContentApproval.created_at.desc())
    ).all()
    return ContentDetailResponse(**to_out(item).model_dump(), versions=versions, approvals=approvals)


def update_item(db: Session, ctx: WorkspaceContext, content_id: uuid.UUID, data: ContentUpdateRequest) -> ContentItem:
    item = get_item(db, ctx, content_id)
    if item.status not in st.EDITABLE:
        raise AppError(
            "CONTENT_NOT_EDITABLE", f"Content in status '{item.status}' cannot be edited.", 409
        )
    changes = data.model_dump(exclude_unset=True)
    if not changes:
        return item
    text_changed = False
    for field in ("title", "body"):
        if field in changes:
            if changes[field] is None:
                raise AppError("VALIDATION_ERROR", f"{field} cannot be null.", 422)
            new = changes[field].strip()
            if new != getattr(item, field):
                setattr(item, field, new)
                text_changed = True
    for field in ("platform", "format"):
        if field in changes and changes[field] is not None:
            setattr(item, field, changes[field])
    if "metadata" in changes:
        item.meta = changes["metadata"]
    reverted = False
    if item.status != st.DRAFT:
        # Editing approved/failed content invalidates the earlier approval.
        item.status = st.DRAFT
        item.scheduled_at = None
        reverted = True
    if text_changed:
        _next_version(db, item, ctx.user.id)
    audit.record(
        db,
        action="content.updated",
        entity_type="content",
        entity_id=item.id,
        workspace_id=ctx.workspace.id,
        actor_user_id=ctx.user.id,
        metadata={"fields": sorted(changes), "reset_to_draft": reverted},
    )
    db.flush()
    return item


def claim_transition(db: Session, item: ContentItem, current: str, target: str) -> None:
    """Atomic compare-and-set so two concurrent requests cannot both apply a transition."""
    st.ensure_transition(current, target)
    ts = utcnow()
    res = db.execute(
        update(ContentItem).where(ContentItem.id == item.id, ContentItem.status == current).values(status=target, updated_at=ts)
    )
    if res.rowcount != 1:
        db.rollback()
        raise AppError("INVALID_STATE_TRANSITION", "Content status changed. Reload and try again.", 409)
    item.status = target
    item.updated_at = ts


def submit_for_approval(db: Session, ctx: WorkspaceContext, content_id: uuid.UUID) -> ContentItem:
    item = get_item(db, ctx, content_id)
    claim_transition(db, item, item.status, st.AWAITING)
    version = db.scalar(select(func.max(ContentVersion.version_number)).where(ContentVersion.content_id == item.id)) or 1
    db.add(ContentApproval(content_id=item.id, submitted_by=ctx.user.id, status="pending", version_number=version))
    audit.record(
        db, action="content.submitted", entity_type="content", entity_id=item.id,
        workspace_id=ctx.workspace.id, actor_user_id=ctx.user.id,
    )
    db.flush()
    return item


def _pending_approval(db: Session, item: ContentItem) -> ContentApproval:
    approval = db.scalar(
        select(ContentApproval)
        .where(ContentApproval.content_id == item.id, ContentApproval.status == "pending")
        .order_by(ContentApproval.created_at.desc())
    )
    if approval is None:
        raise AppError("INVALID_STATE_TRANSITION", "There is no pending approval request.", 409)
    return approval


def review(
    db: Session, ctx: WorkspaceContext, content_id: uuid.UUID, *, approve: bool, comment: str | None
) -> ContentItem:
    item = get_item(db, ctx, content_id)
    if item.status != st.AWAITING:
        raise AppError("INVALID_STATE_TRANSITION", f"Content in status '{item.status}' is not awaiting approval.", 409)
    approval = _pending_approval(db, item)
    if approval.submitted_by == ctx.user.id and not settings.allow_self_approval:
        raise forbidden("You cannot review content you submitted.", "SELF_APPROVAL_NOT_ALLOWED")
    claim_transition(db, item, st.AWAITING, st.APPROVED if approve else st.DRAFT)
    approval.status = "approved" if approve else "rejected"
    approval.reviewed_by = ctx.user.id
    approval.reviewed_at = utcnow()
    approval.comment = comment.strip() if comment else None
    audit.record(
        db,
        action="content.approved" if approve else "content.rejected",
        entity_type="content",
        entity_id=item.id,
        workspace_id=ctx.workspace.id,
        actor_user_id=ctx.user.id,
        metadata={"version_number": approval.version_number},
    )
    db.flush()
    return item


def duplicate(db: Session, ctx: WorkspaceContext, content_id: uuid.UUID) -> ContentItem:
    src = get_item(db, ctx, content_id)
    suffix = " (copy)"
    title = src.title if len(src.title) + len(suffix) > 200 else src.title + suffix
    new = create_item(
        db,
        ctx,
        title=title,
        body=src.body,
        platform=src.platform,
        format=src.format,
        metadata=src.meta,
        ai_generated=src.ai_generated,
        audit_action="content.duplicated",
    )
    return new
