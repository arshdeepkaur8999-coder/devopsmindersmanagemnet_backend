from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import WorkspaceContext
from app.db.base import utcnow
from app.models import AuditLog, ContentItem, Lead, User
from app.schemas.dashboard import (
    ActivityItem,
    DashboardSummary,
    LeadCounts,
    PostCounts,
    PriorityItem,
    PriorityList,
    SocialMetrics,
)
from app.services import content_state as st
from app.services import lead_state as ls
from app.services.pagination import paginate


def summary(db: Session, ctx: WorkspaceContext) -> DashboardSummary:
    rows = dict(
        db.execute(
            select(ContentItem.status, func.count())
            .where(ContentItem.workspace_id == ctx.workspace.id)
            .group_by(ContentItem.status)
        ).all()
    )
    now = utcnow()
    return DashboardSummary(
        posts=PostCounts(
            drafts=rows.get(st.DRAFT, 0),
            awaiting_approval=rows.get(st.AWAITING, 0),
            scheduled=rows.get(st.SCHEDULED, 0),
            as_of=now,
        ),
        leads=_lead_counts(db, ctx, now),
        # Provider metrics arrive with integrations (Phase 4): report unavailable, not zero.
        social_metrics=SocialMetrics(status="not_connected"),
    )


def _lead_counts(db: Session, ctx: WorkspaceContext, now) -> LeadCounts:
    by_status = dict(
        db.execute(select(Lead.status, func.count()).where(Lead.workspace_id == ctx.workspace.id).group_by(Lead.status)).all()
    )
    due = db.scalar(
        select(func.count()).select_from(Lead).where(
            Lead.workspace_id == ctx.workspace.id,
            Lead.next_follow_up_at.is_not(None),
            Lead.next_follow_up_at <= now,
            Lead.status.not_in(list(ls.TERMINAL)),
        )
    )
    return LeadCounts(
        status="available", new=by_status.get(ls.NEW, 0), qualified=by_status.get(ls.QUALIFIED, 0),
        follow_ups_due=due, source="database", as_of=now,
    )


_PRIORITY_RANK = {"high": 0, "medium": 1, "low": 2}


def priorities(db: Session, ctx: WorkspaceContext, limit: int) -> PriorityList:
    items = db.scalars(
        select(ContentItem).where(
            ContentItem.workspace_id == ctx.workspace.id, ContentItem.status.in_([st.AWAITING, st.FAILED])
        )
    ).all()
    out = [
        PriorityItem(
            type="publish_failed" if i.status == st.FAILED else "approval_pending",
            priority="high" if i.status == st.FAILED else "medium",
            entity_type="content",
            entity_id=i.id,
            title=i.title,
            due_at=i.scheduled_at,
            created_at=i.created_at,
        )
        for i in items
    ]
    leads = db.scalars(
        select(Lead).where(
            Lead.workspace_id == ctx.workspace.id, Lead.next_follow_up_at.is_not(None),
            Lead.next_follow_up_at <= utcnow(), Lead.status.not_in(list(ls.TERMINAL)),
        )
    ).all()
    out += [
        PriorityItem(type="follow_up_due", priority="medium", entity_type="lead", entity_id=l.id,
                     title=l.company, due_at=l.next_follow_up_at, created_at=l.created_at)
        for l in leads
    ]
    far = "9999"
    out.sort(key=lambda p: (_PRIORITY_RANK[p.priority], p.due_at is None, p.due_at.isoformat() if p.due_at else far, p.created_at.isoformat()))
    return PriorityList(items=out[:limit], as_of=utcnow())


def activity(db: Session, ctx: WorkspaceContext, limit: int, cursor: str | None):
    q = (
        select(AuditLog, User.name)
        .outerjoin(User, User.id == AuditLog.actor_user_id)
        .where(AuditLog.workspace_id == ctx.workspace.id)
    )
    rows, nxt = paginate(db, q, AuditLog, limit, cursor, descending=True)
    items = [
        ActivityItem(
            id=a.id,
            action=a.action,
            entity_type=a.entity_type,
            entity_id=a.entity_id,
            actor_user_id=a.actor_user_id,
            actor_name=name,
            created_at=a.created_at,
        )
        for a, name in rows
    ]
    return items, nxt
