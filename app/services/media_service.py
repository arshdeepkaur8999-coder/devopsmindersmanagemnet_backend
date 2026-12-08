import logging
import uuid

from fastapi import UploadFile
from sqlalchemy.orm import Session

from app.api.deps import WorkspaceContext
from app.core.config import settings
from app.core.exceptions import AppError
from app.models import MediaAsset
from app.providers.storage.base import get_storage

log = logging.getLogger(__name__)

# Type is decided from the file's own bytes, never from the client-supplied content type or file name.
_EXT = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}


def sniff_image(head: bytes) -> str | None:
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return None


def public_url(storage_key: str) -> str | None:
    base = settings.storage_public_base_url.strip().rstrip("/")
    return f"{base}/{storage_key}" if base else None


def read_limited(file: UploadFile, max_bytes: int) -> bytes:
    data = file.file.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise AppError("FILE_TOO_LARGE", f"The image must be at most {max_bytes // 1_000_000} MB.", 413)
    if not data:
        raise AppError("EMPTY_FILE", "The uploaded file is empty.", 422)
    return data


def upload_image(db: Session, ctx: WorkspaceContext, file: UploadFile) -> tuple[MediaAsset, str]:
    """Validates and stores an image in object storage; the database keeps only metadata. Caller commits."""
    storage = get_storage()  # 503 STORAGE_NOT_CONFIGURED when unset
    if not settings.storage_public_base_url.strip():
        raise AppError("STORAGE_NOT_CONFIGURED", "Object storage is not configured.", 503)
    data = read_limited(file, settings.media_max_bytes)
    mime = sniff_image(data[:16])
    if mime is None:
        raise AppError("UNSUPPORTED_MEDIA_TYPE", "Only JPEG, PNG and WebP images are accepted.", 415)
    key = f"{ctx.workspace.id}/{uuid.uuid4()}.{_EXT[mime]}"
    asset = MediaAsset(
        workspace_id=ctx.workspace.id, storage_key=key, mime_type=mime, size_bytes=len(data), status="verified",
        created_by=ctx.user.id,
    )
    db.add(asset)
    db.flush()
    try:
        storage.put(key, data, mime)
    except Exception as e:  # network/credential errors from the storage service; never log keys or content
        log.warning("storage put failed", extra={"reason": type(e).__name__})
        db.rollback()
        raise AppError("STORAGE_ERROR", "Could not store the image. Try again later.", 502) from None
    return asset, public_url(key)
