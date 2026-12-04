import logging
import uuid

from app.db.session import SessionLocal
from app.services import integration_service, publishing_service
from app.tasks.celery_app import celery_app

log = logging.getLogger(__name__)


@celery_app.task(bind=True, name="publish_content", max_retries=None)
def publish_content(self, content_id: str):
    """Safe to deliver more than once: publish_one claims the item with a conditional update."""
    outcome = publishing_service.publish_one(SessionLocal, uuid.UUID(content_id))
    log.info("publish_content", extra={"content_id": content_id, "outcome": outcome.status, "code": outcome.code})
    if outcome.status == "retry":
        # Attempts are counted in the database and capped there, so this cannot loop forever.
        raise self.retry(countdown=(outcome.retry_in or 30) + 1)
    return outcome.status


@celery_app.task(name="dispatch_due_publications")
def dispatch_due_publications() -> int:
    with SessionLocal() as db:
        ids = publishing_service.due_content_ids(db)
    for cid in ids:
        publish_content.delay(str(cid))
    return len(ids)


@celery_app.task(name="refresh_oauth_tokens")
def refresh_oauth_tokens() -> dict:
    with SessionLocal() as db:
        return integration_service.refresh_expiring(db)
