import logging
import urllib.parse
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import RedirectResponse

from app.api.deps import DbSession, WorkspaceContext, require_permission
from app.core.config import settings
from app.core.permissions import Permission
from app.core.rate_limit import rate_limit
from app.schemas.integration import ConnectResponse, IntegrationList, IntegrationOut
from app.services import integration_service as svc

router = APIRouter(prefix="/integrations", tags=["integrations"])
Reader = Annotated[WorkspaceContext, Depends(require_permission(Permission.WORKSPACE_READ))]
Manager = Annotated[WorkspaceContext, Depends(require_permission(Permission.INTEGRATIONS_MANAGE))]


@router.get("", response_model=IntegrationList)
def list_integrations(db: DbSession, ctx: Reader):
    return svc.list_integrations(db, ctx)


@router.post("/{provider}/connect", response_model=ConnectResponse, dependencies=[Depends(rate_limit("oauth_connect", 20))])
def connect(provider: str, db: DbSession, ctx: Manager):
    return ConnectResponse(redirect_url=svc.start_connect(db, ctx, provider))


@router.get("/{provider}/callback", include_in_schema=True, dependencies=[Depends(rate_limit("oauth_callback", 30))])
def callback(
    provider: str,
    db: DbSession,
    state: Annotated[str | None, Query(max_length=200)] = None,
    code: Annotated[str | None, Query(max_length=2000)] = None,
    error: Annotated[str | None, Query(max_length=200)] = None,
):
    """Browser redirect target. Carries no bearer token: the single-use `state` identifies workspace and user."""
    ok, reason = svc.complete_connect(db, provider, state, code, error)
    q = urllib.parse.urlencode({"provider": provider.lower()[:32], "status": "connected" if ok else "error", "reason": reason})
    return RedirectResponse(f"{settings.frontend_origin}/settings/integrations?{q}", status_code=303)


@router.post("/{integration_id}/refresh", response_model=IntegrationOut)
def refresh(integration_id: uuid.UUID, db: DbSession, ctx: Manager):
    return svc.to_out(svc.refresh_endpoint(db, ctx, integration_id))


@router.delete("/{integration_id}", response_model=IntegrationOut)
def disconnect(integration_id: uuid.UUID, db: DbSession, ctx: Manager):
    return svc.to_out(svc.disconnect(db, ctx, integration_id))
