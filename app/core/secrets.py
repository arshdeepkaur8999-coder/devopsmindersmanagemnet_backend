import base64
import hashlib
import json
import uuid
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy.orm import Session

from app.core.config import settings


def _fernet() -> Fernet:
    key = settings.token_encryption_key
    if not key:
        if settings.is_production:
            raise RuntimeError("TOKEN_ENCRYPTION_KEY is required in production")
        # Development/test fallback derived from SECRET_KEY. Never used in production.
        key = base64.urlsafe_b64encode(hashlib.sha256(("dev-enc:" + settings.secret_key).encode()).digest()).decode()
    return Fernet(key.encode())


def encrypt_bytes(data: bytes) -> bytes:
    return _fernet().encrypt(data)


def decrypt_bytes(blob: bytes) -> bytes:
    try:
        return _fernet().decrypt(blob)
    except InvalidToken:
        raise RuntimeError("Stored secret could not be decrypted (wrong TOKEN_ENCRYPTION_KEY?)") from None


class SecretStore:
    """Credentials live here, referenced by id from ordinary tables. Only the service layer calls this."""

    def __init__(self, db: Session):
        self.db = db

    def put(self, payload: dict[str, Any]) -> uuid.UUID:
        from app.models import SecretRecord

        rec = SecretRecord(ciphertext=encrypt_bytes(json.dumps(payload).encode()))
        self.db.add(rec)
        self.db.flush()
        return rec.id

    def get(self, ref: uuid.UUID) -> dict[str, Any]:
        from app.models import SecretRecord

        rec = self.db.get(SecretRecord, ref)
        if rec is None:
            raise KeyError("secret not found")
        return json.loads(decrypt_bytes(rec.ciphertext))

    def replace(self, ref: uuid.UUID, payload: dict[str, Any]) -> None:
        from app.models import SecretRecord

        rec = self.db.get(SecretRecord, ref)
        rec.ciphertext = encrypt_bytes(json.dumps(payload).encode())

    def delete(self, ref: uuid.UUID) -> None:
        from app.models import SecretRecord

        rec = self.db.get(SecretRecord, ref)
        if rec is not None:
            self.db.delete(rec)
