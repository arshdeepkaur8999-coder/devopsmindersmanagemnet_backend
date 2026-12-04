import base64
import hashlib
import logging
import secrets
import uuid
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api.deps import WorkspaceContext
from app.core.config import settings
from app.core.exceptions import AppError, not_found
from app.core.permissions import MembershipStatus, Permission, has_permission
from app.core.secrets import SecretStore, decrypt_bytes, encrypt_bytes
from app.core.security import as_utc, hash_token
from app.db.base import utcnow
from app.models import Integration, Membership, OAuthState
from app.providers.social import registry
from app.providers.social.base import AuthExpiredError, PermanentProviderError, ProviderError, TokenSet
from app.schemas.integration import IntegrationList, IntegrationOut, ProviderInfo
from app.services import audit

log = logging.getLogger(__name__)

CONNECTED, ACTION_REQUIRED, DISCONNECTED = "connected", "action_required", "disconnected"
REFRESH_SKEW = timedelta(seconds=60)


def to_out(i: Integration) -> IntegrationOut:
    p = registry.get_provider(i.provider)
    return IntegrationOut(
        id=i.id, provider=i.provider, account_id=i.account_id, display_name=i.display_name, scopes=i.scopes or [],
        status=i.status, status_reason=i.status_reason, expires_at=i.expires_at,
        capabilities=sorted(p.capabilities) if p else [], created_at=i.created_at,
    )


def list_integrations(db: Session, ctx: WorkspaceContext) -> IntegrationList:
    rows = db.scalars(
        select(Integration).where(Integration.workspace_id == ctx.workspace.id, Integration.status != DISCONNECTED)
        .order_by(Integration.created_at, Integration.id)
    ).all()
    providers = [
        ProviderInfo(provider=p.name, display_name=p.display_name, capabilities=sorted(p.capabilities), platforms=sorted(p.platforms))
        for n in registry.enabled_names() if (p := registry.get_provider(n))
    ]
    return IntegrationList(items=[to_out(r) for r in rows], providers=providers)


def get_integration(db: Session, ctx: WorkspaceContext, integration_id: uuid.UUID) -> Integration:
    i = db.scalar(select(Integration).where(Integration.id == integration_id, Integration.workspace_id == ctx.workspace.id))
    if i is None:
        raise not_found("Integration not found.")
    return i


def _provider_or_404(name: str):
    p = registry.get_provider(name)
    if p is None:
        raise AppError("PROVIDER_NOT_AVAILABLE", "This provider is not available.", 404)
    return p


def redirect_uri(provider: str) -> str:
    """Fixed, server-built redirect URI. The client can never supply one."""
    return f"{settings.oauth_redirect_base_url.rstrip('/')}{settings.api_v1_prefix}/integrations/{provider}/callback"


# ---- OAuth ----

def start_connect(db: Session, ctx: WorkspaceContext, provider_name: str) -> str:
    provider = _provider_or_404(provider_name)
    state = secrets.token_urlsafe(32)
    verifier = challenge = None
    if provider.supports_pkce:
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    db.add(OAuthState(
        state_hash=hash_token(state), workspace_id=ctx.workspace.id, user_id=ctx.user.id, provider=provider.name,
        code_verifier_enc=encrypt_bytes(verifier.encode()) if verifier else None,
        expires_at=utcnow() + timedelta(seconds=settings.oauth_state_ttl_seconds),
    ))
    db.commit()
    return provider.authorization_url(state, redirect_uri(provider.name), challenge)


def complete_connect(db: Session, provider_name: str, state: str | None, code: str | None, error: str | None) -> tuple[bool, str]:
    """Handles the browser callback. Returns (ok, reason_code) for the frontend redirect; never raises for user-facing failures."""
    if not state:
        return False, "invalid_state"
    row = db.scalar(select(OAuthState).where(OAuthState.state_hash == hash_token(state)))
    if row is None or row.provider != provider_name.lower() or row.used_at is not None or as_utc(row.expires_at) <= utcnow():
        return False, "invalid_state"
    # Single use: consume before doing anything else.
    claimed = db.execute(update(OAuthState).where(OAuthState.id == row.id, OAuthState.used_at.is_(None)).values(used_at=utcnow()))
    db.commit()
    if claimed.rowcount != 1:
        return False, "invalid_state"
    provider = registry.get_provider(row.provider)
    if provider is None:
        return False, "provider_unavailable"
    # The person who started the flow must still be allowed to connect integrations here.
    m = db.scalar(select(Membership).where(Membership.workspace_id == row.workspace_id, Membership.user_id == row.user_id))
    if m is None or m.status != MembershipStatus.ACTIVE or not has_permission(m.role, Permission.INTEGRATIONS_MANAGE):
        return False, "forbidden"
    if error or not code:
        return False, "provider_denied"
    verifier = decrypt_bytes(row.code_verifier_enc).decode() if row.code_verifier_enc else None
    try:
        tokens = provider.exchange_code(code, redirect_uri(provider.name), verifier)
    except ProviderError as e:
        log.warning("oauth exchange failed", extra={"provider": provider.name, "code": e.code})
        return False, "exchange_failed"
    if not tokens.account_id:
        return False, "exchange_failed"
    integ = _upsert(db, row.workspace_id, row.user_id, provider.name, tokens)
    audit.record(db, action="integration.connected", entity_type="integration", entity_id=integ.id,
                 workspace_id=row.workspace_id, actor_user_id=row.user_id,
                 metadata={"provider": provider.name, "scopes": tokens.scopes})
    db.commit()
    return True, "connected"


def _upsert(db: Session, workspace_id, user_id, provider: str, t: TokenSet) -> Integration:
    store = SecretStore(db)
    payload = {"access_token": t.access_token, "refresh_token": t.refresh_token}
    integ = db.scalar(select(Integration).where(
        Integration.workspace_id == workspace_id, Integration.provider == provider, Integration.account_id == t.account_id))
    if integ is None:
        integ = Integration(workspace_id=workspace_id, provider=provider, account_id=t.account_id, display_name="", scopes=[])
        db.add(integ)
    if integ.token_secret_ref:
        store.replace(integ.token_secret_ref, payload)
    else:
        integ.token_secret_ref = store.put(payload)
    integ.display_name = (t.display_name or t.account_id)[:300]
    integ.scopes = t.scopes
    integ.expires_at = t.expires_at
    integ.status, integ.status_reason, integ.connected_by = CONNECTED, None, user_id
    db.flush()
    return integ


# ---- token lifecycle ----

def _mark_action_required(db: Session, integ: Integration, reason: str, actor_id=None) -> None:
    if integ.status != ACTION_REQUIRED:
        audit.record(db, action="integration.action_required", entity_type="integration", entity_id=integ.id,
                     workspace_id=integ.workspace_id, actor_user_id=actor_id, metadata={"reason": reason})
    integ.status, integ.status_reason = ACTION_REQUIRED, reason[:300]


def refresh_integration(db: Session, integ: Integration, actor_id=None) -> None:
    """Refresh credentials. Auth failures flip the integration to action_required; transient ones raise ProviderError."""
    provider = registry.get_provider(integ.provider)
    if provider is None:
        raise AppError("PROVIDER_NOT_AVAILABLE", "This provider is not available.", 409)
    if not provider.supports_refresh:
        raise AppError("REFRESH_NOT_SUPPORTED", "This provider does not support credential refresh.", 409)
    if integ.status == DISCONNECTED or not integ.token_secret_ref:
        raise AppError("INTEGRATION_DISCONNECTED", "This integration is disconnected.", 409)
    store = SecretStore(db)
    creds = store.get(integ.token_secret_ref)
    if not creds.get("refresh_token"):
        _mark_action_required(db, integ, "No refresh token; reconnect the account.", actor_id)
        db.commit()
        raise AppError("REFRESH_NOT_POSSIBLE", "No refresh token is stored. Reconnect the account.", 409)
    try:
        t = provider.refresh(creds["refresh_token"])
    except PermanentProviderError as e:  # includes AuthExpiredError
        _mark_action_required(db, integ, "Credentials were rejected by the provider; reconnect the account.", actor_id)
        db.commit()
        log.warning("refresh rejected", extra={"provider": provider.name, "code": e.code})
        raise AppError("INTEGRATION_AUTH", "The provider rejected the credentials. Reconnect the account.", 409) from None
    store.replace(integ.token_secret_ref, {"access_token": t.access_token, "refresh_token": t.refresh_token or creds["refresh_token"]})
    integ.expires_at = t.expires_at
    if t.scopes:
        integ.scopes = t.scopes
    integ.status, integ.status_reason = CONNECTED, None
    audit.record(db, action="integration.refreshed", entity_type="integration", entity_id=integ.id,
                 workspace_id=integ.workspace_id, actor_user_id=actor_id)
    db.commit()


def refresh_endpoint(db: Session, ctx: WorkspaceContext, integration_id: uuid.UUID) -> Integration:
    integ = get_integration(db, ctx, integration_id)
    try:
        refresh_integration(db, integ, ctx.user.id)
    except ProviderError as e:
        raise AppError("PROVIDER_ERROR", "The provider could not be reached. Try again later.", 502) from None
    return integ


def disconnect(db: Session, ctx: WorkspaceContext, integration_id: uuid.UUID) -> Integration:
    integ = get_integration(db, ctx, integration_id)
    if integ.status == DISCONNECTED:
        return integ
    provider = registry.get_provider(integ.provider)
    store = SecretStore(db)
    revoked = False
    if integ.token_secret_ref:
        if provider is not None and provider.supports_revoke:
            try:
                provider.revoke(store.get(integ.token_secret_ref)["access_token"])
                revoked = True
            except Exception as e:  # best effort: local disconnect must always succeed
                log.warning("revoke failed", extra={"provider": integ.provider, "error_type": type(e).__name__})
        store.delete(integ.token_secret_ref)
    integ.token_secret_ref, integ.status, integ.status_reason, integ.expires_at = None, DISCONNECTED, None, None
    audit.record(db, action="integration.disconnected", entity_type="integration", entity_id=integ.id,
                 workspace_id=ctx.workspace.id, actor_user_id=ctx.user.id, metadata={"provider": integ.provider, "revoked_at_provider": revoked})
    db.commit()
    return integ


def get_access_token(db: Session, integ: Integration) -> str:
    """For the publishing service only. Refreshes first when the token is (about to be) expired."""
    if integ.status != CONNECTED or not integ.token_secret_ref:
        raise AuthExpiredError("integration is not connected")
    if integ.expires_at is not None and as_utc(integ.expires_at) <= utcnow() + REFRESH_SKEW:
        provider = registry.get_provider(integ.provider)
        if provider is None or not provider.supports_refresh:
            _mark_action_required(db, integ, "Access token expired; reconnect the account.")
            db.commit()
            raise AuthExpiredError("token expired")
        try:
            refresh_integration(db, integ)
        except AppError:
            raise AuthExpiredError("refresh rejected") from None
    return SecretStore(db).get(integ.token_secret_ref)["access_token"]


def refresh_expiring(db: Session) -> dict[str, int]:
    """Job body for refresh_oauth_token: refresh tokens expiring soon; failures flip the integration to action_required."""
    horizon = utcnow() + timedelta(seconds=settings.token_refresh_ahead_seconds)
    rows = db.scalars(select(Integration).where(
        Integration.status == CONNECTED, Integration.expires_at.is_not(None), Integration.expires_at <= horizon)).all()
    result = {"refreshed": 0, "failed": 0, "skipped": 0}
    for integ in rows:
        p = registry.get_provider(integ.provider)
        if p is None or not p.supports_refresh:
            result["skipped"] += 1
            continue
        try:
            refresh_integration(db, integ)
            result["refreshed"] += 1
        except (AppError, ProviderError):
            db.rollback()
            result["failed"] += 1
    return result
