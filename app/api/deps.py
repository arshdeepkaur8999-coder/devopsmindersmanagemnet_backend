import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import AppError, forbidden, unauthorized
from app.core.permissions import MembershipStatus, Permission, has_permission
from app.core.security import decode_access_token
from app.db.session import get_db
from app.models import Membership, User, Workspace

DbSession = Annotated[Session, Depends(get_db)]
_bearer = HTTPBearer(auto_error=False)


def get_current_user(
    db: DbSession, creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
) -> User:
    if creds is None:
        raise unauthorized()
    user = db.get(User, decode_access_token(creds.credentials))
    if user is None or not user.is_active:
        raise unauthorized("INVALID_TOKEN", "Access token is invalid or expired.")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


@dataclass
class WorkspaceContext:
    user: User
    workspace: Workspace
    membership: Membership


def resolve_membership(db: Session, user: User, workspace_id: uuid.UUID) -> WorkspaceContext:
    """Never trust a workspace id from the client: it must match an active membership of this user.

    Non-members get 404, so workspace ids cannot be probed.
    """
    row = db.execute(
        select(Membership, Workspace)
        .join(Workspace, Workspace.id == Membership.workspace_id)
        .where(Membership.user_id == user.id, Membership.workspace_id == workspace_id)
    ).first()
    if row is None:
        raise AppError("NOT_FOUND", "Workspace not found.", 404)
    membership, workspace = row
    if membership.status != MembershipStatus.ACTIVE:
        raise forbidden("Your membership in this workspace is not active.", "MEMBERSHIP_INACTIVE")
    return WorkspaceContext(user, workspace, membership)


def get_workspace_context(
    db: DbSession,
    user: CurrentUser,
    x_workspace_id: Annotated[uuid.UUID | None, Header()] = None,
) -> WorkspaceContext:
    """Active workspace comes from the X-Workspace-Id header, defaulting to the user's only/oldest active one."""
    if x_workspace_id is not None:
        return resolve_membership(db, user, x_workspace_id)
    membership = db.scalar(
        select(Membership)
        .where(Membership.user_id == user.id, Membership.status == MembershipStatus.ACTIVE)
        .order_by(Membership.created_at, Membership.id)
    )
    if membership is None:
        raise forbidden("You do not belong to any active workspace.", "NO_WORKSPACE")
    return resolve_membership(db, user, membership.workspace_id)


def require_permission(permission: Permission):
    def dependency(ctx: Annotated[WorkspaceContext, Depends(get_workspace_context)]) -> WorkspaceContext:
        if not has_permission(ctx.membership.role, permission):
            raise forbidden()
        return ctx

    return dependency


def require_permission_in_path_workspace(permission: Permission):
    """For routes with /workspaces/{workspace_id}/...: authorise against the path workspace."""

    def dependency(workspace_id: uuid.UUID, db: DbSession, user: CurrentUser) -> WorkspaceContext:
        ctx = resolve_membership(db, user, workspace_id)
        if not has_permission(ctx.membership.role, permission):
            raise forbidden()
        return ctx

    return dependency


def require_verified_email(user: CurrentUser) -> User:
    if not user.email_verified:
        raise forbidden("Verify your email address before doing this.", "EMAIL_NOT_VERIFIED")
    return user
