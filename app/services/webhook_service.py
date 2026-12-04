import logging

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import AppError
from app.models import Integration, WebhookEvent
from app.providers.social import registry
from app.services import audit, integration_service

log = logging.getLogger(__name__)
MAX_BODY_BYTES = 1_000_000


def process(db: Session, provider_name: str, headers: dict[str, str], body: bytes) -> dict:
    provider = registry.get_provider(provider_name)
    secret = settings.webhook_secrets.get(provider_name.lower()) if provider else None
    if provider is None or not secret:
        # Same answer for "unknown provider" and "no secret configured": nothing to probe.
        raise AppError("NOT_FOUND", "Not found.", 404)
    if len(body) > MAX_BODY_BYTES:
        raise AppError("PAYLOAD_TOO_LARGE", "Webhook body is too large.", 413)
    try:
        event = provider.verify_webhook(secret, headers, body)  # checks signature and timestamp freshness
    except ValueError:
        raise AppError("WEBHOOK_SIGNATURE_INVALID", "Webhook signature is invalid or stale.", 401) from None
    db.add(WebhookEvent(provider=provider.name, event_id=event.event_id, event_type=event.event_type))
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise AppError("WEBHOOK_REPLAYED", "This webhook event was already received.", 409) from None

    handled = False
    if event.event_type == "integration.revoked" and event.account_id:
        rows = db.scalars(select(Integration).where(
            Integration.provider == provider.name, Integration.account_id == event.account_id,
            Integration.status == integration_service.CONNECTED)).all()
        for integ in rows:
            integration_service._mark_action_required(db, integ, "The provider reported that access was revoked; reconnect the account.")
            handled = True
    audit.record(db, action="webhook.received", entity_type="webhook", entity_id=event.event_id,
                 metadata={"provider": provider.name, "type": event.event_type, "handled": handled})
    db.commit()
    return {"status": "ok", "handled": handled}
