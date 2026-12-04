import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import (
    CurrentUser,
    DbSession,
    WorkspaceContext,
    require_permission_in_path_workspace,
    require_verified_email,
)
from app.core.permissions import Permission
from app.schemas.common import Page
from app.schemas.workspace import (
    MemberInviteRequest,
    MemberOut,
    MemberUpdateRequest,
    WorkspaceOut,
)
from app.services import workspace_service

router = APIRouter(prefix="/workspaces", tags=["workspaces"])

ManageMembers = Annotated[
    WorkspaceContext, Depends(require_permission_in_path_workspace(Permission.MEMBERS_MANAGE))
]
ReadWorkspace = Annotated[
    WorkspaceContext, Depends(require_permission_in_path_workspace(Permission.WORKSPACE_READ))
]


@router.get("", response_model=Page[WorkspaceOut])
def list_workspaces(
    db: DbSession,
    user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
):
    rows, nxt = workspace_service.list_workspaces(db, user, limit, cursor)
    return Page[WorkspaceOut](items=[WorkspaceOut.model_validate(w) for _, w in rows], next_cursor=nxt)


@router.get("/{workspace_id}/members", response_model=Page[MemberOut])
def list_members(
    workspace_id: uuid.UUID,
    db: DbSession,
    ctx: ReadWorkspace,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
):
    items, nxt = workspace_service.list_members(db, ctx, limit, cursor)
    return Page[MemberOut](items=items, next_cursor=nxt)


@router.post(
    "/{workspace_id}/members",
    status_code=201,
    response_model=MemberOut,
    dependencies=[Depends(require_verified_email)],
)
def invite_member(workspace_id: uuid.UUID, data: MemberInviteRequest, db: DbSession, ctx: ManageMembers):
    return workspace_service.invite_member(db, ctx, data)


@router.patch(
    "/{workspace_id}/members/{membership_id}",
    response_model=MemberOut,
    dependencies=[Depends(require_verified_email)],
)
def update_member(
    workspace_id: uuid.UUID,
    membership_id: uuid.UUID,
    data: MemberUpdateRequest,
    db: DbSession,
    ctx: ManageMembers,
):
    return workspace_service.update_member(db, ctx, membership_id, data)
