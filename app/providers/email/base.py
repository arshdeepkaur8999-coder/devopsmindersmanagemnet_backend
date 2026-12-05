import logging
from typing import Protocol

from app.core.config import settings

log = logging.getLogger(__name__)


class EmailProvider(Protocol):
    def send(self, to: str, subject: str, body: str) -> None: ...


class ConsoleEmailProvider:
    """Development provider: keeps messages in memory and never sends anything.

    Body is logged only in development, because it contains one-time tokens.
    """

    def __init__(self) -> None:
        self.outbox: list[dict[str, str]] = []

    def send(self, to: str, subject: str, body: str) -> None:
        self.outbox.append({"to": to, "subject": subject, "body": body})
        if settings.app_env == "development":
            log.info("email (console provider) subject=%s body=%s", subject, body)
        else:
            log.info("email (console provider) queued", extra={"subject": subject})


def _build_provider() -> EmailProvider:
    if settings.email_provider == "resend":
        if not settings.email_api_key or not settings.email_from:
            raise RuntimeError("EMAIL_PROVIDER=resend requires EMAIL_API_KEY and EMAIL_FROM")
        from app.providers.email.resend import ResendEmailProvider

        return ResendEmailProvider(settings.email_api_key, settings.email_from)
    return ConsoleEmailProvider()


_provider: EmailProvider = _build_provider()


def get_email_provider() -> EmailProvider:
    return _provider


def set_email_provider(provider: EmailProvider) -> None:
    global _provider
    _provider = provider
