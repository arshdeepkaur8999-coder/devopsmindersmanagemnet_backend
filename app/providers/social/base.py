import hashlib
import hmac
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol


class ProviderError(Exception):
    """Base class. Messages must be safe to store and show: no tokens, no raw provider payloads."""

    code = "PROVIDER_ERROR"

    def __init__(self, message: str = "", code: str | None = None):
        super().__init__(message)
        if code:
            self.code = code


class TransientProviderError(ProviderError):
    """Timeouts, 5xx, rate limits: safe to retry with backoff."""

    code = "PROVIDER_TRANSIENT"


class PermanentProviderError(ProviderError):
    """Validation or permission problems that retrying will not fix."""

    code = "PROVIDER_REJECTED"


class AuthExpiredError(PermanentProviderError):
    """Credentials are no longer valid. The integration needs the user to reconnect."""

    code = "INTEGRATION_AUTH"


@dataclass
class TokenSet:
    access_token: str
    refresh_token: str | None
    expires_at: datetime | None
    scopes: list[str]
    account_id: str | None = None
    display_name: str | None = None


@dataclass
class PublishRequest:
    title: str
    body: str
    platform: str
    format: str
    idempotency_key: str  # stable per content item; adapters should pass it on where the API supports it


@dataclass
class PublishResult:
    post_id: str


@dataclass
class MetricPoint:
    """One measured value. Providers omit metrics they cannot supply; they must never invent zeros."""

    metric_name: str
    value: float
    unit: str
    period_start: datetime
    period_end: datetime
    provider_post_id: str | None = None  # None = account-level


@dataclass
class WebhookEventData:
    event_id: str
    event_type: str
    account_id: str | None = None
    data: dict = field(default_factory=dict)


class SocialProvider(Protocol):
    name: str
    display_name: str
    scopes: list[str]
    platforms: set[str]  # content platforms this provider can publish to
    capabilities: set[str]  # subset of {"publish", "analytics"}
    supports_pkce: bool
    supports_refresh: bool
    supports_revoke: bool

    def authorization_url(self, state: str, redirect_uri: str, code_challenge: str | None) -> str: ...
    def exchange_code(self, code: str, redirect_uri: str, code_verifier: str | None) -> TokenSet: ...
    def refresh(self, refresh_token: str) -> TokenSet: ...
    def revoke(self, token: str) -> None: ...
    def publish(self, access_token: str, account_id: str, request: PublishRequest) -> PublishResult: ...
    def fetch_metrics(self, access_token: str, account_id: str, start: datetime, end: datetime) -> list[MetricPoint]: ...
    def verify_webhook(self, secret: str, headers: dict[str, str], body: bytes) -> WebhookEventData: ...


def sign_webhook(secret: str, timestamp: str, body: bytes) -> str:
    return hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()


def verify_hmac_webhook(secret: str, headers: dict[str, str], body: bytes, tolerance: int) -> None:
    """Shared HMAC-SHA256 scheme: X-Timestamp + X-Signature over '<timestamp>.<body>'. Raises ValueError on failure."""
    h = {k.lower(): v for k, v in headers.items()}
    ts, sig = h.get("x-timestamp", ""), h.get("x-signature", "")
    if not secret or not ts or not sig:
        raise ValueError("missing signature")
    try:
        age = abs(time.time() - int(ts))
    except ValueError:
        raise ValueError("bad timestamp") from None
    if age > tolerance:
        raise ValueError("stale")
    if not hmac.compare_digest(sign_webhook(secret, ts, body), sig.removeprefix("sha256=")):
        raise ValueError("bad signature")
