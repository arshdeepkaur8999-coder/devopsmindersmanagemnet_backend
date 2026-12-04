import re
from pathlib import Path
from typing import Any, Protocol

from app.core.config import settings
from app.core.exceptions import AppError


class StorageError(Exception):
    pass


class StorageNotConfigured(StorageError):
    pass


class Storage(Protocol):
    def put(self, key: str, data: bytes, content_type: str) -> None: ...
    def get(self, key: str) -> bytes: ...
    def delete(self, key: str) -> None: ...
    def size(self, key: str) -> int | None: ...  # None when the object does not exist
    def read_head(self, key: str, n: int) -> bytes: ...
    def presign_upload(self, key: str, content_type: str, max_bytes: int, expires: int) -> dict[str, Any]: ...


_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9/_.\-]{0,498}$")


def safe_key(key: str) -> str:
    if not _KEY_RE.match(key) or ".." in key.split("/"):
        raise StorageError("invalid storage key")
    return key


class LocalStorage:
    """Development backend: files under STORAGE_LOCAL_DIR. Cannot presign browser uploads."""

    def __init__(self, root: str):
        self.root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        p = (self.root / safe_key(key)).resolve()
        if self.root not in p.parents:
            raise StorageError("invalid storage key")
        return p

    def put(self, key, data, content_type):
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def get(self, key):
        try:
            return self._path(key).read_bytes()
        except FileNotFoundError:
            raise StorageError("not found") from None

    def delete(self, key):
        self._path(key).unlink(missing_ok=True)

    def size(self, key):
        p = self._path(key)
        return p.stat().st_size if p.exists() else None

    def read_head(self, key, n):
        with self._path(key).open("rb") as f:
            return f.read(n)

    def presign_upload(self, key, content_type, max_bytes, expires):
        raise StorageNotConfigured("local storage cannot issue browser upload URLs; configure STORAGE_BACKEND=s3")


class S3Storage:
    """Any S3-compatible service (AWS S3, MinIO, R2, ...). Not exercised against a live bucket in tests."""

    def __init__(self):
        import boto3
        from botocore.config import Config

        self.bucket = settings.storage_bucket
        self.client = boto3.client(
            "s3", endpoint_url=settings.storage_endpoint or None, region_name=settings.storage_region,
            aws_access_key_id=settings.storage_access_key_id or None,
            aws_secret_access_key=settings.storage_secret_access_key or None,
            config=Config(signature_version="s3v4", retries={"max_attempts": 3}),
        )

    def put(self, key, data, content_type):
        self.client.put_object(Bucket=self.bucket, Key=safe_key(key), Body=data, ContentType=content_type)

    def get(self, key):
        return self.client.get_object(Bucket=self.bucket, Key=safe_key(key))["Body"].read()

    def delete(self, key):
        self.client.delete_object(Bucket=self.bucket, Key=safe_key(key))

    def size(self, key):
        from botocore.exceptions import ClientError

        try:
            return self.client.head_object(Bucket=self.bucket, Key=safe_key(key))["ContentLength"]
        except ClientError as e:
            if e.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
                return None
            raise

    def read_head(self, key, n):
        return self.client.get_object(Bucket=self.bucket, Key=safe_key(key), Range=f"bytes=0-{n - 1}")["Body"].read()

    def presign_upload(self, key, content_type, max_bytes, expires):
        """Presigned POST: the storage service itself enforces the size range and content type."""
        return self.client.generate_presigned_post(
            Bucket=self.bucket, Key=safe_key(key), ExpiresIn=expires,
            Fields={"Content-Type": content_type},
            Conditions=[{"Content-Type": content_type}, ["content-length-range", 1, max_bytes]],
        )


_override: Storage | None = None
_cached: Storage | None = None


def set_storage(s: Storage | None) -> None:
    global _override, _cached
    _override, _cached = s, None


def get_storage() -> Storage:
    global _cached
    if _override is not None:
        return _override
    if _cached is None:
        if settings.storage_backend == "s3":
            _cached = S3Storage()
        elif settings.storage_backend == "local":
            if settings.is_production:
                raise AppError("STORAGE_NOT_CONFIGURED", "Object storage is not configured.", 503)
            _cached = LocalStorage(settings.storage_local_dir)
        else:
            raise AppError("STORAGE_NOT_CONFIGURED", "Object storage is not configured.", 503)
    return _cached
