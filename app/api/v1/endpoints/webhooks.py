from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool

from app.api.deps import DbSession
from app.core.config import settings
from app.core.rate_limit import rate_limit
from app.services import webhook_service

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post("/{provider}", dependencies=[Depends(rate_limit("webhook", settings.webhook_rate_limit))])
async def receive(provider: str, request: Request, db: DbSession):
    """Provider-to-server events. Authenticated by HMAC signature, not by bearer token."""
    body = await request.body()
    return await run_in_threadpool(webhook_service.process, db, provider, dict(request.headers), body)
