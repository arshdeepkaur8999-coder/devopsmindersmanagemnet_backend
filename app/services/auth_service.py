import re
import secrets
import uuid
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import AppError, unauthorized
from app.core.permissions import MembershipStatus, Role
from app.core.security import (
    as_utc,
    create_access_token,
    hash_password,
    hash_token,
    new_opaque_token,
    verify_password,
)
from app.db.base import utcnow
from app.models import Membership, OneTimeToken, RefreshTokenSession, User, Workspace
from app.providers.email.base import get_email_provider
from app.schemas.auth import RegisterRequest, TokenResponse
from app.services import audit

PASSWORD_RESET = "password_reset"
EMAIL_VERIFICATION = "email_verification"


def normalize_email(email: str) -> str:
    return email.strip().lower()


def _slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "workspace"
    return base


def _unique_slug(db: Session, name: str) -> str:
    base = _slugify(name)
    slug = base
    while db.scalar(select(Workspace.id).where(Workspace.slug == slug)):
        slug = f"{base}-{secrets.token_hex(2)}"
    return slug


def _issue_one_time_token(db: Session, user: User, purpose: str, ttl: timedelta) -> str:
    raw, hashed = new_opaque_token()
    db.add(OneTimeToken(user_id=user.id, purpose=purpose, token_hash=hashed, expires_at=utcnow() + ttl))
    return raw


def send_verification_email(db: Session, user: User) -> None:
    raw = _issue_one_time_token(
        db, user, EMAIL_VERIFICATION, timedelta(hours=settings.email_verification_expire_hours)
    )
    db.commit()
    link = f"{settings.frontend_origin}/verify-email?token={raw}"
    get_email_provider().send(user.email, "Verify your email", f"Verify your email: {link}")


def register(db: Session, data: RegisterRequest) -> tuple[User, Workspace]:
    if not settings.registration_enabled:
        raise AppError("REGISTRATION_DISABLED", "Self-registration is disabled.", 403)
    email = normalize_email(data.email)
    if db.scalar(select(User.id).where(User.email == email)):
        raise AppError("EMAIL_TAKEN", "An account with this email already exists.", 409)

    user = User(name=data.name.strip(), email=email, password_hash=hash_password(data.password))
    ws_name = data.workspace_name or f"{data.name.strip()}'s workspace"
    workspace = Workspace(name=ws_name, slug=_unique_slug(db, ws_name), timezone=data.timezone)
    db.add_all([user, workspace])
    try:
        db.flush()
        db.add(
            Membership(
                workspace_id=workspace.id, user_id=user.id, role=Role.OWNER, status=MembershipStatus.ACTIVE
            )
        )
        audit.record(
            db,
            action="user.registered",
            entity_type="user",
            entity_id=user.id,
            workspace_id=workspace.id,
            actor_user_id=user.id,
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise AppError("EMAIL_TAKEN", "An account with this email already exists.", 409) from None
    send_verification_email(db, user)
    return user, workspace


def _new_session(
    db: Session, user: User, family_id: uuid.UUID, user_agent: str | None, ip: str | None
) -> TokenResponse:
    raw, hashed = new_opaque_token()
    db.add(
        RefreshTokenSession(
            user_id=user.id,
            family_id=family_id,
            token_hash=hashed,
            expires_at=utcnow() + timedelta(days=settings.refresh_token_expire_days),
            user_agent=(user_agent or "")[:300] or None,
            ip_address=ip,
        )
    )
    return TokenResponse(
        access_token=create_access_token(user.id),
        refresh_token=raw,
        expires_in=settings.access_token_expire_minutes * 60,
    )


def login(db: Session, email: str, password: str, user_agent: str | None, ip: str | None) -> TokenResponse:
    user = db.scalar(select(User).where(User.email == normalize_email(email)))
    ok = verify_password(password, user.password_hash if user else None)
    if not user or not ok or not user.is_active:
        raise unauthorized("INVALID_CREDENTIALS", "Email or password is incorrect.")
    tokens = _new_session(db, user, uuid.uuid4(), user_agent, ip)
    db.commit()
    return tokens


def revoke_all_sessions(db: Session, user_id: uuid.UUID) -> None:
    db.execute(
        update(RefreshTokenSession)
        .where(RefreshTokenSession.user_id == user_id, RefreshTokenSession.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )


def refresh(db: Session, raw_token: str, user_agent: str | None, ip: str | None) -> TokenResponse:
    session = db.scalar(select(RefreshTokenSession).where(RefreshTokenSession.token_hash == hash_token(raw_token)))
    if not session:
        raise unauthorized("INVALID_REFRESH_TOKEN", "Refresh token is invalid.")
    if session.rotated_at is not None:
        # A rotated token was presented again: assume theft and kill the whole family.
        db.execute(
            update(RefreshTokenSession)
            .where(RefreshTokenSession.family_id == session.family_id, RefreshTokenSession.revoked_at.is_(None))
            .values(revoked_at=utcnow())
        )
        db.commit()
        raise unauthorized("REFRESH_TOKEN_REUSED", "Refresh token was already used. Please sign in again.")
    if session.revoked_at is not None or as_utc(session.expires_at) <= utcnow():
        raise unauthorized("INVALID_REFRESH_TOKEN", "Refresh token is invalid.")
    user = db.get(User, session.user_id)
    if not user or not user.is_active:
        raise unauthorized("INVALID_REFRESH_TOKEN", "Refresh token is invalid.")
    # Conditional update so two concurrent refreshes cannot both rotate the same token.
    claimed = db.execute(
        update(RefreshTokenSession)
        .where(RefreshTokenSession.id == session.id, RefreshTokenSession.rotated_at.is_(None))
        .values(rotated_at=utcnow(), revoked_at=utcnow())
    )
    if claimed.rowcount != 1:
        db.rollback()
        raise unauthorized("REFRESH_TOKEN_REUSED", "Refresh token was already used. Please sign in again.")
    tokens = _new_session(db, user, session.family_id, user_agent, ip)
    db.commit()
    return tokens


def logout(db: Session, raw_token: str) -> None:
    """Idempotent: unknown or already-revoked tokens are ignored."""
    db.execute(
        update(RefreshTokenSession)
        .where(RefreshTokenSession.token_hash == hash_token(raw_token), RefreshTokenSession.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )
    db.commit()


def forgot_password(db: Session, email: str) -> None:
    """Always behaves the same to the caller, whether or not the account exists."""
    user = db.scalar(select(User).where(User.email == normalize_email(email)))
    if not user or not user.is_active:
        return
    raw = _issue_one_time_token(db, user, PASSWORD_RESET, timedelta(minutes=settings.password_reset_expire_minutes))
    db.commit()
    link = f"{settings.frontend_origin}/reset-password?token={raw}"
    get_email_provider().send(user.email, "Reset your password", f"Reset your password: {link}")


def _consume_token(db: Session, raw: str, purpose: str) -> OneTimeToken:
    tok = db.scalar(select(OneTimeToken).where(OneTimeToken.token_hash == hash_token(raw)))
    if not tok or tok.purpose != purpose or tok.used_at is not None or as_utc(tok.expires_at) <= utcnow():
        raise AppError("INVALID_TOKEN", "The token is invalid or has expired.", 400)
    claimed = db.execute(
        update(OneTimeToken)
        .where(OneTimeToken.id == tok.id, OneTimeToken.used_at.is_(None))
        .values(used_at=utcnow())
    )
    if claimed.rowcount != 1:
        db.rollback()
        raise AppError("INVALID_TOKEN", "The token is invalid or has expired.", 400)
    return tok


def reset_password(db: Session, raw_token: str, new_password: str) -> None:
    tok = _consume_token(db, raw_token, PASSWORD_RESET)
    user = db.get(User, tok.user_id)
    user.password_hash = hash_password(new_password)
    revoke_all_sessions(db, user.id)
    audit.record(db, action="user.password_reset", entity_type="user", entity_id=user.id, actor_user_id=user.id)
    db.commit()


def verify_email(db: Session, raw_token: str) -> None:
    tok = _consume_token(db, raw_token, EMAIL_VERIFICATION)
    user = db.get(User, tok.user_id)
    if user.email_verified_at is None:
        user.email_verified_at = utcnow()
    db.commit()
