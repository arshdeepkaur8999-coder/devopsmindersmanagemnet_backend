import uuid
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response

from app.api.deps import DbSession, WorkspaceContext, require_permission
from app.core.config import settings
from app.core.permissions import Permission
from app.core.rate_limit import rate_limit
from app.schemas.common import Page
from app.schemas.product import CampaignOut, CampaignRequest, ProductCreate, ProductOut, ProductSummary, ProductUpdate
from app.services import product_service as svc

router = APIRouter(prefix="/products", tags=["products"])
Reader = Annotated[WorkspaceContext, Depends(require_permission(Permission.WORKSPACE_READ))]
Writer = Annotated[WorkspaceContext, Depends(require_permission(Permission.CONTENT_WRITE))]


@router.get("", response_model=Page[ProductOut])
def list_products(
    db: DbSession,
    ctx: Reader,
    q: Annotated[str | None, Query(max_length=100)] = None,
    category: Annotated[str | None, Query(max_length=100)] = None,
    in_stock: bool | None = None,
    min_price: Annotated[Decimal | None, Query(ge=0, max_digits=12, decimal_places=2)] = None,
    max_price: Annotated[Decimal | None, Query(ge=0, max_digits=12, decimal_places=2)] = None,
    sort: Literal["newest", "price_asc", "price_desc", "discount_desc", "name_asc"] = "newest",
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    cursor: str | None = None,
):
    items, nxt = svc.list_products(db, ctx, q=q, category=category, in_stock=in_stock,
                                min_price=min_price, max_price=max_price, sort=sort, limit=limit, cursor=cursor)
    return Page[ProductOut](items=items, next_cursor=nxt)


# Fixed paths must be declared before /{product_id}.
@router.get("/summary", response_model=ProductSummary)
def summary(db: DbSession, ctx: Reader):
    return svc.summary(db, ctx)


@router.post("", status_code=201, response_model=ProductOut)
def create(data: ProductCreate, db: DbSession, ctx: Writer):
    p = svc.create_product(db, ctx, data)
    db.commit()
    return p


@router.get("/{product_id}", response_model=ProductOut)
def get_product(product_id: uuid.UUID, db: DbSession, ctx: Reader):
    return svc.get_product(db, ctx, product_id)


@router.patch("/{product_id}", response_model=ProductOut)
def update(product_id: uuid.UUID, data: ProductUpdate, db: DbSession, ctx: Writer):
    p = svc.update_product(db, ctx, product_id, data)
    db.commit()
    return p


@router.delete("/{product_id}", status_code=204)
def delete(product_id: uuid.UUID, db: DbSession, ctx: Writer):
    svc.delete_product(db, ctx, product_id)
    db.commit()
    return Response(status_code=204)


@router.post(
    "/{product_id}/generate-campaign",
    status_code=201,
    response_model=CampaignOut,
    dependencies=[Depends(rate_limit("ai_generate", settings.ai_generate_rate_limit))],
)
def generate_campaign(product_id: uuid.UUID, data: CampaignRequest, db: DbSession, ctx: Writer):
    out = svc.generate_campaign(db, ctx, product_id, data)
    db.commit()
    return out
