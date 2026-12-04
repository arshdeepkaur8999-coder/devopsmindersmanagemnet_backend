import json
import urllib.parse
from datetime import UTC, datetime, timedelta

from app.providers.social.base import (
    AuthExpiredError,
    PermanentProviderError,
    MetricPoint,
    PublishRequest,
    PublishResult,
    TokenSet,
    TransientProviderError,
    WebhookEventData,
    verify_hmac_webhook,
)


class MockProvider:
    """Offline provider for development and tests. Can be told to fail so retry paths are testable.

    OAuth: any code of the form "mock-code-<account>" yields that account.
    """

    supports_pkce = True
    supports_refresh = True
    supports_revoke = True
    capabilities = {"publish", "analytics"}

    def __init__(self, name: str = "mock", platforms: set[str] | None = None, webhook_tolerance: int = 300):
        self.name = name
        self.display_name = f"Mock ({name})"
        self.scopes = ["post:write"]
        self.platforms = platforms or {"linkedin", "instagram", "facebook"}
        self.published: list[tuple[str, str, PublishRequest]] = []
        self.revoked: list[str] = []
        self.refreshed: list[str] = []
        self.exchanged: list[tuple[str, str | None]] = []
        self.publish_errors: list[Exception] = []  # popped one per publish call
        self.refresh_error: Exception | None = None
        self.metrics: list[MetricPoint] = []
        self.metrics_error: Exception | None = None
        self.metric_calls: list[tuple[str, str]] = []
        self.token_lifetime = timedelta(hours=1)
        self._n = 0

    def authorization_url(self, state, redirect_uri, code_challenge):
        q = {"state": state, "redirect_uri": redirect_uri, "scope": " ".join(self.scopes)}
        if code_challenge:
            q.update(code_challenge=code_challenge, code_challenge_method="S256")
        return f"https://mock-provider.invalid/{self.name}/authorize?" + urllib.parse.urlencode(q)

    def exchange_code(self, code, redirect_uri, code_verifier):
        self.exchanged.append((code, code_verifier))
        if not code.startswith("mock-code-"):
            raise PermanentProviderError("invalid authorization code", "OAUTH_CODE_INVALID")
        account = code.removeprefix("mock-code-")
        return TokenSet(
            access_token=f"access-{account}-1", refresh_token=f"refresh-{account}-1",
            expires_at=datetime.now(UTC) + self.token_lifetime, scopes=list(self.scopes),
            account_id=account, display_name=f"Mock account {account}",
        )

    def refresh(self, refresh_token):
        self.refreshed.append(refresh_token)
        if self.refresh_error:
            raise self.refresh_error
        self._n += 1
        account = refresh_token.split("-")[1]
        return TokenSet(
            access_token=f"access-{account}-r{self._n}", refresh_token=f"refresh-{account}-r{self._n}",
            expires_at=datetime.now(UTC) + self.token_lifetime, scopes=list(self.scopes),
        )

    def revoke(self, token):
        self.revoked.append(token)

    def publish(self, access_token, account_id, request: PublishRequest):
        if self.publish_errors:
            raise self.publish_errors.pop(0)
        if access_token.startswith("expired"):
            raise AuthExpiredError("token rejected")
        self.published.append((access_token, account_id, request))
        return PublishResult(post_id=f"post-{len(self.published)}")

    def fetch_metrics(self, access_token, account_id, start, end):
        self.metric_calls.append((access_token, account_id))
        if self.metrics_error:
            raise self.metrics_error
        return list(self.metrics)

    def verify_webhook(self, secret, headers, body):
        try:
            verify_hmac_webhook(secret, headers, body, self.webhook_tolerance)
            data = json.loads(body)
            return WebhookEventData(str(data["id"]), str(data["type"]), data.get("account_id"), data)
        except (ValueError, KeyError, TypeError):
            raise ValueError("invalid webhook") from None

    webhook_tolerance = 300


__all__ = ["MockProvider", "TransientProviderError"]
