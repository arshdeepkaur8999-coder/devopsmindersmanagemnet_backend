import uuid
from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Index, LargeBinary, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDMixin, utcnow


class Integration(UUIDMixin, TimestampMixin, Base):
    """A connected provider account. Holds a reference to the credentials, never the credentials."""

    __tablename__ = "integrations"
    __table_args__ = (
        UniqueConstraint("workspace_id", "provider", "account_id", name="uq_integration_account"),
        Index("ix_integrations_workspace_status", "workspace_id", "status"),
        Index("ix_integrations_expires", "status", "expires_at"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="RESTRICT"))
    provider: Mapped[str] = mapped_column(String(32))
    account_id: Mapped[str] = mapped_column(String(200))
    display_name: Mapped[str] = mapped_column(String(300))
    scopes: Mapped[list | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(24), default="connected")  # connected|action_required|disconnected
    status_reason: Mapped[str | None] = mapped_column(String(300))
    token_secret_ref: Mapped[uuid.UUID | None] = mapped_column()  # id in `secrets`; null once disconnected
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    connected_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class SecretRecord(UUIDMixin, Base):
    """Encrypted credential blobs (Fernet). Swap the SecretStore for a cloud secrets manager without schema changes."""

    __tablename__ = "secrets"

    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class OAuthState(UUIDMixin, Base):
    __tablename__ = "oauth_states"

    state_hash: Mapped[str] = mapped_column(String(64), unique=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    provider: Mapped[str] = mapped_column(String(32))
    code_verifier_enc: Mapped[bytes | None] = mapped_column(LargeBinary)  # PKCE verifier, encrypted
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class WebhookEvent(UUIDMixin, Base):
    """Seen webhook event ids, to reject replays."""

    __tablename__ = "webhook_events"
    __table_args__ = (UniqueConstraint("provider", "event_id", name="uq_webhook_event"),)

    provider: Mapped[str] = mapped_column(String(32))
    event_id: Mapped[str] = mapped_column(String(200))
    event_type: Mapped[str] = mapped_column(String(100))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
