import uuid
from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDMixin, utcnow


class MediaAsset(UUIDMixin, Base):
    """Table only in Phase 2 (needed for brand logo reference). Upload endpoints arrive with storage."""

    __tablename__ = "media_assets"

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="RESTRICT"), index=True)
    storage_key: Mapped[str] = mapped_column(String(500))
    mime_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(Integer)
    alt_text: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending")  # pending|verified|rejected
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BrandProfile(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "brand_profiles"

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="RESTRICT"), unique=True)
    logo_asset_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("media_assets.id", ondelete="SET NULL"))
    website: Mapped[str | None] = mapped_column(String(500))
    services: Mapped[list | None] = mapped_column(JSON)
    audience: Mapped[str | None] = mapped_column(String(500))
    tone: Mapped[str | None] = mapped_column(String(200))
    default_cta: Mapped[str | None] = mapped_column(String(300))
    brand_guidelines: Mapped[str | None] = mapped_column(Text)
