import uuid
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDMixin, utcnow


class ContentItem(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "content_items"
    __table_args__ = (
        Index("ix_content_items_workspace_status", "workspace_id", "status"),
        Index("ix_content_items_workspace_scheduled", "workspace_id", "scheduled_at"),
        Index("ix_content_items_workspace_created", "workspace_id", "created_at"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="RESTRICT"))
    creator_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    platform: Mapped[str] = mapped_column(String(32))
    format: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32), default="draft")
    ai_generated: Mapped[bool] = mapped_column(Boolean, default=False)
    meta: Mapped[dict | None] = mapped_column("metadata", JSON)
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    provider_post_id: Mapped[str | None] = mapped_column(String(255))
    integration_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("integrations.id", ondelete="SET NULL", name="fk_content_items_integration_id"))
    publish_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    publish_claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    publish_error_code: Mapped[str | None] = mapped_column(String(64))
    publish_error_message: Mapped[str | None] = mapped_column(String(300))


class ContentVersion(UUIDMixin, Base):
    __tablename__ = "content_versions"
    __table_args__ = (UniqueConstraint("content_id", "version_number", name="uq_content_version"),)

    content_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("content_items.id", ondelete="CASCADE"))
    version_number: Mapped[int] = mapped_column(Integer)
    title_snapshot: Mapped[str] = mapped_column(String(200))
    body_snapshot: Mapped[str] = mapped_column(Text)
    editor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ContentApproval(UUIDMixin, Base):
    __tablename__ = "content_approvals"
    __table_args__ = (Index("ix_content_approvals_content", "content_id"),)

    content_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("content_items.id", ondelete="CASCADE"))
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | approved | rejected
    comment: Mapped[str | None] = mapped_column(Text)
    version_number: Mapped[int] = mapped_column(Integer)  # the version that was submitted/reviewed
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AIGeneration(UUIDMixin, Base):
    """One row per successful AI call: usage accounting and per-workspace limits."""

    __tablename__ = "ai_generations"
    __table_args__ = (Index("ix_ai_generations_workspace_created", "workspace_id", "created_at"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="RESTRICT"))
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    content_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("content_items.id", ondelete="SET NULL"))
    purpose: Mapped[str] = mapped_column(String(32), default="content", server_default="content")
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(100))
    prompt_tokens: Mapped[int | None] = mapped_column(Integer)
    completion_tokens: Mapped[int | None] = mapped_column(Integer)
    cost_usd: Mapped[float | None] = mapped_column(Numeric(12, 6))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
