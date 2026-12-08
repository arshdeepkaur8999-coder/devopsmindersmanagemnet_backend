import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Header, UploadFile
from pydantic import BaseModel

from app.api.deps import DbSession, WorkspaceContext, require_permission
from app.core.config import settings
from app.core.exceptions import AppError
from app.core.permissions import Permission
from app.core.rate_limit import rate_limit
from app.services import audit, media_service

router = APIRouter(prefix="/uploads", tags=["uploads"])
Writer = Annotated[WorkspaceContext, Depends(require_permission(Permission.CONTENT_WRITE))]


class UploadOut(BaseModel):
    id: uuid.UUID
    url: str
    mime_type: str
    size_bytes: int


def _limit_declared_size(content_length: Annotated[int | None, Header()] = None) -> None:
    # Cheap early rejection; the real limit is enforced while reading the file. 64 KB allows for form overhead.
    if content_length is not None and content_length > settings.media_max_bytes + 65_536:
        raise AppError("FILE_TOO_LARGE", f"The image must be at most {settings.media_max_bytes // 1_000_000} MB.", 413)


@router.post(
    "",
    status_code=201,
    response_model=UploadOut,
    dependencies=[Depends(rate_limit("upload", settings.upload_rate_limit)), Depends(_limit_declared_size)],
)
def upload(db: DbSession, ctx: Writer, file: Annotated[UploadFile, File()]):
    """multipart/form-data with one `file` field (JPEG, PNG or WebP). Returns the public URL and the asset id."""
    asset, url = media_service.upload_image(db, ctx, file)
    audit.record(db, action="media.uploaded", entity_type="media_asset", entity_id=asset.id,
                 workspace_id=ctx.workspace.id, actor_user_id=ctx.user.id,
                 metadata={"mime_type": asset.mime_type, "size_bytes": asset.size_bytes})
    db.commit()
    return UploadOut(id=asset.id, url=url, mime_type=asset.mime_type, size_bytes=asset.size_bytes)
