from celery import Celery

from app.core.config import settings

celery_app = Celery("growthos", broker=settings.redis_url, backend=settings.redis_url,
                    include=["app.tasks.publishing_tasks", "app.tasks.research_tasks"])
celery_app.conf.update(
    task_serializer="json", result_serializer="json", accept_content=["json"], timezone="UTC", enable_utc=True,
    task_acks_late=True,  # redelivered if a worker dies mid-task; handlers are idempotent
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    beat_schedule={
        "dispatch-due-publications": {"task": "dispatch_due_publications", "schedule": 60.0},
        "refresh-oauth-tokens": {"task": "refresh_oauth_tokens", "schedule": 3600.0},
    },
)
