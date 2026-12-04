import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import WorkspaceContext
from app.core.exceptions import AppError, conflict, forbidden, not_found
from app.core.permissions import MembershipStatus, Role
from app.models import Membership, User, Workspace
from app.schemas.workspace import MemberInviteRequest, MemberOut, MemberUpdateRequest
from app.services import audit
from app.services.pagination import paginate
from app.services.auth_service import normalize_email


def _member_out(m: Membership, u: User) -> MemberOut:
    return MemberOut(
        id=m.id, user_id=u.id, name=u.name, email=u.email, role=m.role, status=m.status, created_at=m.created_at
    )


def list_workspaces(db: Session, user: User, limit: int, cursor: str | None):
    q = (
        select(Membership, Workspace)
        .join(Workspace, Workspace.id == Membership.workspace_id)
        .where(Membership.user_id == user.id, Membership.status == MembershipStatus.ACTIVE)
    )
    return paginate(db, q, Membership, limit, cursor)


def list_members(db: Session, ctx: WorkspaceContext, limit: int, cursor: str | None):
    q = (
        select(Membership, User)
        .join(User, User.id == Membership.user_id)
        .where(Membership.workspace_id == ctx.workspace.id)
    )
    rows, nxt = paginate(db, q, Membership, limit, cursor)
    return [_member_out(m, u) for m, u in rows], nxt


def _count_active_owners(db: Session, workspace_id: uuid.UUID) -> int:
    return len(
        db.scalars(
            select(Membership.id).where(
                Membership.workspace_id == workspace_id,
                Membership.role == Role.OWNER,
                Membership.status == MembershipStatus.ACTIVE,
            )
        ).all()
    )


def _check_can_assign(actor_role: Role, target_role: Role) -> None:
    # Only owners can grant or hold the owner role (no ownership transfer by admins).
    if target_role == Role.OWNER and actor_role != Role.OWNER:
        raise forbidden("Only an owner can assign the owner role.")


def invite_member(db: Session, ctx: WorkspaceContext, data: MemberInviteRequest) -> MemberOut:
    _check_can_assign(Role(ctx.membership.role), data.role)
    user = db.scalar(select(User).where(User.email == normalize_email(data.email)))
    if user is None or not user.is_active:
        # Invitations for people without an account need an email invite flow, which is not built yet.
        raise AppError("USER_NOT_FOUND", "No registered user has this email address.", 404)
    existing = db.scalar(
        select(Membership).where(Membership.workspace_id == ctx.workspace.id, Membership.user_id == user.id)
    )
    if existing:
        raise conflict("This user is already a member of the workspace.", "ALREADY_MEMBER")
    m = Membership(
        workspace_id=ctx.workspace.id, user_id=user.id, role=data.role, status=MembershipStatus.ACTIVE
    )
    db.add(m)
    db.flush()
    audit.record(
        db,
        action="member.invited",
        entity_type="membership",
        entity_id=m.id,
        workspace_id=ctx.workspace.id,
        actor_user_id=ctx.user.id,
        metadata={"user_id": str(user.id), "role": data.role.value},
    )
    db.commit()
    return _member_out(m, user)


def update_member(
    db: Session, ctx: WorkspaceContext, membership_id: uuid.UUID, data: MemberUpdateRequest
) -> MemberOut:
    # Scoped by workspace_id: a membership id from another workspace is simply "not found".
    m = db.scalar(
        select(Membership).where(Membership.id == membership_id, Membership.workspace_id == ctx.workspace.id)
    )
    if m is None:
        raise not_found("Member not found.")
    actor_role = Role(ctx.membership.role)
    if Role(m.role) == Role.OWNER and actor_role != Role.OWNER:
        raise forbidden("Only an owner can change an owner.")
    if data.role is not None:
        _check_can_assign(actor_role, data.role)

    new_role = data.role or Role(m.role)
    new_status = data.status or MembershipStatus(m.status)
    loses_owner = Role(m.role) == Role.OWNER and MembershipStatus(m.status) == MembershipStatus.ACTIVE and (
        new_role != Role.OWNER or new_status != MembershipStatus.ACTIVE
    )
    if loses_owner and _count_active_owners(db, ctx.workspace.id) <= 1:
        raise conflict("A workspace must keep at least one active owner.", "LAST_OWNER")

    changes = {}
    if new_role != m.role:
        changes["role"] = {"from": m.role, "to": new_role.value}
        m.role = new_role
    if new_status != m.status:
        changes["status"] = {"from": m.status, "to": new_status.value}
        m.status = new_status
    if changes:
        audit.record(
            db,
            action="member.updated",
            entity_type="membership",
            entity_id=m.id,
            workspace_id=ctx.workspace.id,
            actor_user_id=ctx.user.id,
            metadata=changes,
        )
    db.commit()
    return _member_out(m, db.get(User, m.user_id))
