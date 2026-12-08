from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import DbSession, WorkspaceContext, require_permission
from app.core.config import settings
from app.core.permissions import Permission
from app.core.rate_limit import rate_limit
from app.schemas.assistant import ChatRequest, ChatResponse
from app.services import assistant_service as svc

router = APIRouter(prefix="/assistant", tags=["assistant"])
Reader = Annotated[WorkspaceContext, Depends(require_permission(Permission.WORKSPACE_READ))]


@router.post(
    "/chat",
    response_model=ChatResponse,
    dependencies=[Depends(rate_limit("ai_generate", settings.ai_generate_rate_limit))],
)
def chat(data: ChatRequest, db: DbSession, ctx: Reader):
    out = svc.chat(db, ctx, data)
    db.commit()
    return out
