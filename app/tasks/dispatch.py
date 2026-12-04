"""Chooses where background work runs. 'inline' = FastAPI background task (dev/tests); 'celery' = worker."""
import uuid

from fastapi import BackgroundTasks

from app.core.config import settings


def enqueue_publish(background: BackgroundTasks, factory, content_id: uuid.UUID) -> None:
    if settings.task_backend == "celery":
        from app.tasks.publishing_tasks import publish_content

        publish_content.delay(str(content_id))
    else:
        from app.services.publishing_service import publish_one

        background.add_task(publish_one, factory, content_id)


def enqueue_research(background: BackgroundTasks, factory, report_id: uuid.UUID) -> None:
    if settings.task_backend == "celery":
        from app.tasks.research_tasks import run_research_job

        run_research_job.delay(str(report_id))
    else:
        from app.services.research_service import run_report

        background.add_task(run_report, factory, report_id)
