import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession, resolve_membership
from app.core.rate_limit import rate_limit
from app.models import Membership, Workspace
from app.schemas.auth import (
    ForgotPasswordRequest,
    LoginRequest,
    MembershipOut,
    MeResponse,
    RefreshRequest,
    RegisterRequest,
    RegisterResponse,
    ResetPasswordRequest,
    TokenResponse,
    UserOut,
    VerifyEmailRequest,
)
from app.schemas.workspace import WorkspaceOut
from app.services import auth_service

router = APIRouter(prefix="/auth", tags=["auth"])


def _client(request: Request) -> tuple[str | None, str | None]:
    return request.headers.get("user-agent"), request.client.host if request.client else None


@router.post(
    "/register", status_code=201, response_model=RegisterResponse, dependencies=[Depends(rate_limit("register"))]
)
def register(data: RegisterRequest, db: DbSession):
    user, workspace = auth_service.register(db, data)
    return RegisterResponse(user=UserOut.model_validate(user), workspace=WorkspaceOut.model_validate(workspace))


@router.post("/login", response_model=TokenResponse, dependencies=[Depends(rate_limit("login"))])
def login(data: LoginRequest, request: Request, db: DbSession):
    ua, ip = _client(request)
    return auth_service.login(db, data.email, data.password, ua, ip)


@router.post("/refresh", response_model=TokenResponse, dependencies=[Depends(rate_limit("refresh"))])
def refresh(data: RefreshRequest, request: Request, db: DbSession):
    ua, ip = _client(request)
    return auth_service.refresh(db, data.refresh_token, ua, ip)


@router.post("/logout", status_code=204)
def logout(data: RefreshRequest, db: DbSession):
    auth_service.logout(db, data.refresh_token)
    return Response(status_code=204)


@router.post("/forgot-password", status_code=202, dependencies=[Depends(rate_limit("forgot"))])
def forgot_password(data: ForgotPasswordRequest, db: DbSession):
    auth_service.forgot_password(db, data.email)
    return {"message": "If an account exists for this email, a reset link has been sent."}


@router.post("/reset-password", status_code=204, dependencies=[Depends(rate_limit("reset"))])
def reset_password(data: ResetPasswordRequest, db: DbSession):
    auth_service.reset_password(db, data.token, data.new_password)
    return Response(status_code=204)


@router.post("/verify-email", status_code=204, dependencies=[Depends(rate_limit("verify"))])
def verify_email(data: VerifyEmailRequest, db: DbSession):
    auth_service.verify_email(db, data.token)
    return Response(status_code=204)


@router.get("/me", response_model=MeResponse)
def me(db: DbSession, user: CurrentUser, x_workspace_id: Annotated[uuid.UUID | None, Header()] = None):
    rows = db.execute(
        select(Membership, Workspace)
        .join(Workspace, Workspace.id == Membership.workspace_id)
        .where(Membership.user_id == user.id)
        .order_by(Membership.created_at, Membership.id)
    ).all()
    memberships = [
        MembershipOut(id=m.id, role=m.role, status=m.status, workspace=WorkspaceOut.model_validate(w))
        for m, w in rows
    ]
    if x_workspace_id:
        ctx = resolve_membership(db, user, x_workspace_id)
        active = next(m for m in memberships if m.id == ctx.membership.id)
    else:
        active = next((m for m in memberships if m.status == "active"), None)
    return MeResponse(user=UserOut.model_validate(user), memberships=memberships, active_membership=active)
