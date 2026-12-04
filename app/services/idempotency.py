import hashlib
import json

from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import WorkspaceContext
from app.core.exceptions import AppError
from app.models import IdempotencyKey


def request_hash(payload) -> str:
    return hashlib.sha256(json.dumps(jsonable_encoder(payload), sort_keys=True).encode()).hexdigest()


def validate_key(key: str | None) -> str | None:
    if key is None:
        return None
    if not (1 <= len(key) <= 200):
        raise AppError("INVALID_IDEMPOTENCY_KEY", "Idempotency-Key must be 1-200 characters.", 422)
    return key


def lookup(db: Session, ctx: WorkspaceContext, endpoint: str, key: str | None, payload) -> JSONResponse | None:
    """Return the stored response if this key was already used with the same request."""
    if key is None:
        return None
    row = db.scalar(
        select(IdempotencyKey).where(
            IdempotencyKey.workspace_id == ctx.workspace.id,
            IdempotencyKey.user_id == ctx.user.id,
            IdempotencyKey.endpoint == endpoint,
            IdempotencyKey.key == key,
        )
    )
    if row is None:
        return None
    if row.request_hash != request_hash(payload):
        raise AppError(
            "IDEMPOTENCY_KEY_REUSED", "This Idempotency-Key was already used with a different request.", 422
        )
    return JSONResponse(row.response_body, status_code=row.response_status, headers={"Idempotency-Replayed": "true"})


def store(db: Session, ctx: WorkspaceContext, endpoint: str, key: str | None, payload, status: int, body) -> None:
    """Add the key to the current transaction so it commits atomically with the resource it protects."""
    if key is None:
        return
    db.add(
        IdempotencyKey(
            workspace_id=ctx.workspace.id,
            user_id=ctx.user.id,
            endpoint=endpoint,
            key=key,
            request_hash=request_hash(payload),
            response_status=status,
            response_body=jsonable_encoder(body),
        )
    )


def finish(db: Session, ctx: WorkspaceContext, endpoint: str, key: str | None, payload, status: int, out):
    """Store the key and commit together with the work done so far.

    If a concurrent request with the same key won the race, return its stored response instead.
    """
    from sqlalchemy.exc import IntegrityError

    store(db, ctx, endpoint, key, payload, status, out)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        replay = lookup(db, ctx, endpoint, key, payload)
        if replay is not None:
            return replay
        raise
    return out
