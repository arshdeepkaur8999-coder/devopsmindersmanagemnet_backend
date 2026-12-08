import secrets
import uuid
from datetime import timedelta

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.api.deps import WorkspaceContext
from app.core.exceptions import conflict, not_found, unauthorized
from app.db.base import utcnow
from app.models import IntentEvent, Product, Workspace
from app.schemas.product import EventSummary, EventTrack, TopProduct
from app.services import audit

# Weights used to rank products by buying intent.
WEIGHTS = {"view": 1, "click": 2, "cart": 5}


def track(db: Session, workspace_id: uuid.UUID, data: EventTrack) -> IntentEvent:
    if data.product_id is not None and not db.scalar(
        select(Product.id).where(Product.id == data.product_id, Product.workspace_id == workspace_id)
    ):
        raise not_found("Product not found.")
    if data.event_type in ("view", "click", "cart") and data.product_id is None:
        raise conflict("This event type needs a product_id.", "PRODUCT_REQUIRED")
    ev = IntentEvent(
        workspace_id=workspace_id, visitor_id=data.visitor_id.strip(), product_id=data.product_id,
        event_type=data.event_type, source_platform=data.source_platform, meta=data.metadata,
    )
    db.add(ev)
    db.flush()
    return ev


def get_pixel_key(db: Session, ctx: WorkspaceContext) -> str | None:
    return ctx.workspace.pixel_key


def rotate_pixel_key(db: Session, ctx: WorkspaceContext) -> str:
    """Creates or replaces the key. The old key stops working immediately. Caller commits."""
    ctx.workspace.pixel_key = "pk_" + secrets.token_urlsafe(24)
    audit.record(db, action="workspace.pixel_key_rotated", entity_type="workspace", entity_id=ctx.workspace.id,
                 workspace_id=ctx.workspace.id, actor_user_id=ctx.user.id)
    db.flush()
    return ctx.workspace.pixel_key


def workspace_id_for_pixel_key(db: Session, key: str) -> uuid.UUID:
    ws = db.scalar(select(Workspace.id).where(Workspace.pixel_key == key))
    if ws is None:
        raise unauthorized("INVALID_PIXEL_KEY", "Pixel key is not valid.")
    return ws


def _since(days: int):
    return utcnow() - timedelta(days=days)


def summary(db: Session, ctx: WorkspaceContext, days: int, limit: int) -> EventSummary:
    ws, since = ctx.workspace.id, _since(days)
    base = (IntentEvent.workspace_id == ws, IntentEvent.created_at >= since)
    total, visitors = db.execute(
        select(func.count(), func.count(func.distinct(IntentEvent.visitor_id))).where(*base)
    ).one()
    by_platform = dict(db.execute(
        select(IntentEvent.source_platform, func.count()).where(*base).group_by(IntentEvent.source_platform)
    ).all())
    by_type = dict(db.execute(
        select(IntentEvent.event_type, func.count()).where(*base).group_by(IntentEvent.event_type)
    ).all())

    def n(kind: str):
        return func.coalesce(func.sum(case((IntentEvent.event_type == kind, 1), else_=0)), 0)

    views, clicks, carts = n("view"), n("click"), n("cart")
    score = views * WEIGHTS["view"] + clicks * WEIGHTS["click"] + carts * WEIGHTS["cart"]
    rows = db.execute(
        select(Product.id, Product.title, views, clicks, carts, func.count(func.distinct(IntentEvent.visitor_id)), score)
        .join(Product, Product.id == IntentEvent.product_id)
        .where(*base, IntentEvent.event_type.in_(list(WEIGHTS)))
        .group_by(Product.id, Product.title)
        .order_by(score.desc(), Product.title)
        .limit(limit)
    ).all()
    return EventSummary(
        period_days=days, total_events=total, unique_visitors=visitors, by_platform=by_platform, by_event_type=by_type,
        top_products=[
            TopProduct(product_id=r[0], title=r[1], views=r[2], clicks=r[3], carts=r[4], unique_visitors=r[5],
                       intent_score=r[6])
            for r in rows
        ],
    )


def product_stats(db: Session, workspace_id: uuid.UUID, product_id: uuid.UUID, days: int = 30) -> dict:
    """Counts of one product's events by type and platform, for AI prompts."""
    where = (
        IntentEvent.workspace_id == workspace_id, IntentEvent.product_id == product_id,
        IntentEvent.created_at >= _since(days),
    )
    return {
        "by_event_type": dict(db.execute(
            select(IntentEvent.event_type, func.count()).where(*where).group_by(IntentEvent.event_type)).all()),
        "by_platform": dict(db.execute(
            select(IntentEvent.source_platform, func.count()).where(*where).group_by(IntentEvent.source_platform)
        ).all()),
    }
