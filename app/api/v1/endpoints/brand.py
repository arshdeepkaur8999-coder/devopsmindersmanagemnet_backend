from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import DbSession, WorkspaceContext, require_permission
from app.core.permissions import Permission
from app.schemas.brand import BrandProfileIn, BrandProfileOut
from app.services import brand_service

router = APIRouter(prefix="/brand-profile", tags=["brand"])


@router.get("", response_model=BrandProfileOut)
def get_brand_profile(
    db: DbSession, ctx: Annotated[WorkspaceContext, Depends(require_permission(Permission.WORKSPACE_READ))]
):
    return brand_service.get_profile(db, ctx)


@router.put("", response_model=BrandProfileOut)
def put_brand_profile(
    data: BrandProfileIn,
    db: DbSession,
    ctx: Annotated[WorkspaceContext, Depends(require_permission(Permission.WORKSPACE_SETTINGS))],
):
    return brand_service.put_profile(db, ctx, data)
