from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import WorkspaceContext
from app.core.exceptions import not_found
from app.models import BrandProfile, MediaAsset
from app.schemas.brand import BrandProfileIn, BrandProfileOut
from app.services import audit, media_service


def _out(db: Session, b: BrandProfile | None) -> BrandProfileOut:
    if b is None:
        return BrandProfileOut()
    logo_url = None
    if b.logo_asset_id is not None:
        asset = db.get(MediaAsset, b.logo_asset_id)
        logo_url = media_service.public_url(asset.storage_key) if asset else None
    return BrandProfileOut(
        id=b.id,
        logo_asset_id=b.logo_asset_id,
        logo_url=logo_url,
        website=b.website,
        services=b.services or [],
        audience=b.audience,
        tone=b.tone,
        default_cta=b.default_cta,
        brand_guidelines=b.brand_guidelines,
        updated_at=b.updated_at,
    )


def get_profile(db: Session, ctx: WorkspaceContext) -> BrandProfileOut:
    return _out(db, db.scalar(select(BrandProfile).where(BrandProfile.workspace_id == ctx.workspace.id)))


def put_profile(db: Session, ctx: WorkspaceContext, data: BrandProfileIn) -> BrandProfileOut:
    if data.logo_asset_id is not None:
        asset = db.scalar(
            select(MediaAsset).where(MediaAsset.id == data.logo_asset_id, MediaAsset.workspace_id == ctx.workspace.id)
        )
        if asset is None:
            raise not_found("Logo asset not found.")
    b = db.scalar(select(BrandProfile).where(BrandProfile.workspace_id == ctx.workspace.id))
    if b is None:
        b = BrandProfile(workspace_id=ctx.workspace.id)
        db.add(b)
    b.logo_asset_id = data.logo_asset_id
    b.website = str(data.website) if data.website else None
    b.services = data.services
    b.audience = data.audience
    b.tone = data.tone
    b.default_cta = data.default_cta
    b.brand_guidelines = data.brand_guidelines
    db.flush()
    audit.record(
        db, action="brand_profile.updated", entity_type="brand_profile", entity_id=b.id,
        workspace_id=ctx.workspace.id, actor_user_id=ctx.user.id,
    )
    db.commit()
    return _out(db, b)
