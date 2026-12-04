import uuid

from app.db.session import SessionLocal
from app.services import research_service
from app.tasks.celery_app import celery_app


@celery_app.task(name="run_research_job")
def run_research_job(report_id: str) -> None:
    research_service.run_report(SessionLocal, uuid.UUID(report_id))
