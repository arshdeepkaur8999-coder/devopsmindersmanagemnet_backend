import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import AppError
from app.core.security import as_utc
from app.db.base import utcnow
from app.models import ContentApproval, ContentItem, ContentVersion, Integration
from app.providers.social import registry
from app.providers.social.base import (
    AuthExpiredError, PermanentProviderError, ProviderError, PublishRequest, TransientProviderError,
)
from app.services import audit, integration_service
from app.services import content_state as st

log = logging.getLogger(__name__)

MESSAGES = {
    "APPROVAL_MISSING": "The content no longer has a valid approval.",
    "NO_INTEGRATION": "No connected account is available for this platform.",
    "INTEGRATION_NOT_CONNECTED": "The selected account is not connected.",
    "PROVIDER_NOT_AVAILABLE": "The provider is not available on this server.",
    "INTEGRATION_AUTH": "The account's credentials are no longer valid. Reconnect the account.",
    "RETRIES_EXHAUSTED": "Publishing kept failing temporarily and was stopped.",
    "PROVIDER_REJECTED": "The provider rejected the post.",
    "INTERNAL_ERROR": "An unexpected error stopped publishing.",
}


@dataclass
class Outcome:
    status: str  # published | failed | retry | skipped
    retry_in: int | None = None
    code: str | None = None


def backoff_seconds(attempts: int) -> int:
    return min(30 * 2 ** max(attempts - 1, 0), 3600)


def usable_integrations(db: Session, workspace_id: uuid.UUID, platform: str) -> list[Integration]:
    rows = db.scalars(select(Integration).where(
        Integration.workspace_id == workspace_id, Integration.status == integration_service.CONNECTED)
        .order_by(Integration.created_at, Integration.id)).all()
    out = []
    for i in rows:
        p = registry.get_provider(i.provider)
        if p and platform in p.platforms and "publish" in p.capabilities:
            out.append(i)
    return out


def resolve_integration(db: Session, workspace_id: uuid.UUID, platform: str, integration_id: uuid.UUID | None) -> Integration | None:
    """Explicit id must be valid (422). Otherwise pick the only usable integration, or None if none/ambiguous."""
    candidates = usable_integrations(db, workspace_id, platform)
    if integration_id is not None:
        match = next((c for c in candidates if c.id == integration_id), None)
        if match is None:
            raise AppError("VALIDATION_ERROR", "The request contains invalid fields.", 422,
                           [{"field": "integration_id", "issue": f"Must be a connected account that can publish to {platform}."}])
        return match
    return candidates[0] if len(candidates) == 1 else None


# ---- job body ----

def due_content_ids(db: Session, now: datetime | None = None, limit: int = 100) -> list[uuid.UUID]:
    now = now or utcnow()
    cutoff = now - timedelta(seconds=settings.publish_lease_seconds)
    return list(db.scalars(
        select(ContentItem.id).where(
            ContentItem.status == st.SCHEDULED, ContentItem.scheduled_at <= now,
            or_(ContentItem.publish_claimed_at.is_(None), ContentItem.publish_claimed_at <= cutoff),
        ).order_by(ContentItem.scheduled_at).limit(limit)
    ).all())


def publish_one(factory: Callable[[], Session], content_id: uuid.UUID) -> Outcome:
    """Idempotent: a conditional update claims the item, so a duplicate delivery or a second worker just skips.

    The claim doubles as a lease. After a transient failure the lease is pushed forward so the backoff delay
    is honoured even if the dispatcher sees the item again.
    """
    with factory() as db:
        now = utcnow()
        cutoff = now - timedelta(seconds=settings.publish_lease_seconds)
        claimed = db.execute(
            update(ContentItem).where(
                ContentItem.id == content_id, ContentItem.status == st.SCHEDULED,
                or_(ContentItem.publish_claimed_at.is_(None), ContentItem.publish_claimed_at <= cutoff),
            ).values(publish_claimed_at=now, publish_attempts=ContentItem.publish_attempts + 1)
        )
        db.commit()
        if claimed.rowcount != 1:
            return Outcome("skipped")
        item = db.get(ContentItem, content_id)
        try:
            return _attempt(db, item, now)
        except Exception:
            db.rollback()
            log.exception("publish crashed", extra={"content_id": str(content_id)})
            item = db.get(ContentItem, content_id)
            return _retry_or_fail(db, item, "INTERNAL_ERROR")


def _fail(db: Session, item: ContentItem, code: str) -> Outcome:
    st.ensure_transition(item.status, st.FAILED)
    res = db.execute(update(ContentItem).where(ContentItem.id == item.id, ContentItem.status == st.SCHEDULED)
                     .values(status=st.FAILED, publish_error_code=code, publish_error_message=MESSAGES.get(code, MESSAGES["PROVIDER_REJECTED"]),
                             publish_claimed_at=None, updated_at=utcnow()))
    if res.rowcount == 1:
        audit.record(db, action="content.publish_failed", entity_type="content", entity_id=item.id,
                     workspace_id=item.workspace_id, metadata={"code": code, "attempts": item.publish_attempts})
    db.commit()
    return Outcome("failed", code=code)


def _retry_or_fail(db: Session, item: ContentItem, code: str) -> Outcome:
    if item.publish_attempts >= settings.publish_max_attempts:
        return _fail(db, item, "RETRIES_EXHAUSTED")
    delay = backoff_seconds(item.publish_attempts)
    # Hold the lease until the retry time: lease expires at (claimed_at + lease) == now + delay.
    item.publish_claimed_at = utcnow() + timedelta(seconds=delay - settings.publish_lease_seconds)
    item.publish_error_code = code
    db.commit()
    return Outcome("retry", retry_in=delay, code=code)


def _attempt(db: Session, item: ContentItem, now: datetime) -> Outcome:
    if item.scheduled_at is not None and as_utc(item.scheduled_at) > now:
        # Not due yet: undo the claim.
        item.publish_claimed_at, item.publish_attempts = None, item.publish_attempts - 1
        db.commit()
        return Outcome("skipped")
    # Recheck approval: the latest review must be an approval of the latest version.
    approval = db.scalar(select(ContentApproval).where(ContentApproval.content_id == item.id, ContentApproval.status == "approved")
                         .order_by(ContentApproval.reviewed_at.desc()).limit(1))
    latest_version = db.scalar(select(ContentVersion.version_number).where(ContentVersion.content_id == item.id)
                               .order_by(ContentVersion.version_number.desc()).limit(1))
    if approval is None or approval.version_number != latest_version:
        return _fail(db, item, "APPROVAL_MISSING")

    integ = None
    if item.integration_id:
        integ = db.get(Integration, item.integration_id)
        if integ is None or integ.workspace_id != item.workspace_id or integ.status != integration_service.CONNECTED:
            return _fail(db, item, "INTEGRATION_NOT_CONNECTED")
    else:
        integ = resolve_integration(db, item.workspace_id, item.platform, None)
        if integ is None:
            return _fail(db, item, "NO_INTEGRATION")
    provider = registry.get_provider(integ.provider)
    if provider is None or item.platform not in provider.platforms:
        return _fail(db, item, "PROVIDER_NOT_AVAILABLE")

    try:
        token = integration_service.get_access_token(db, integ)
        result = provider.publish(token, integ.account_id, PublishRequest(
            title=item.title, body=item.body, platform=item.platform, format=item.format, idempotency_key=f"content-{item.id}"))
    except AuthExpiredError:
        integration_service._mark_action_required(db, integ, "Credentials were rejected; reconnect the account.")
        db.commit()
        return _fail(db, item, "INTEGRATION_AUTH")
    except TransientProviderError as e:
        log.warning("publish transient failure", extra={"provider": provider.name, "code": e.code, "attempt": item.publish_attempts})
        return _retry_or_fail(db, item, e.code)
    except PermanentProviderError as e:
        log.warning("publish rejected", extra={"provider": provider.name, "code": e.code})
        return _fail(db, item, e.code if e.code in MESSAGES else "PROVIDER_REJECTED")
    except ProviderError:
        return _retry_or_fail(db, item, "PROVIDER_ERROR")

    res = db.execute(update(ContentItem).where(ContentItem.id == item.id, ContentItem.status == st.SCHEDULED)
                     .values(status=st.PUBLISHED, published_at=utcnow(), provider_post_id=result.post_id, integration_id=integ.id,
                             publish_error_code=None, publish_error_message=None, publish_claimed_at=None, updated_at=utcnow()))
    if res.rowcount == 1:
        audit.record(db, action="content.published", entity_type="content", entity_id=item.id, workspace_id=item.workspace_id,
                     metadata={"provider": provider.name, "integration_id": str(integ.id), "post_id": result.post_id})
    db.commit()
    return Outcome("published")
