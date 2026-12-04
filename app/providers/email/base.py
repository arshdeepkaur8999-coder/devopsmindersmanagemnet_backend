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


_provider: EmailProvider = ConsoleEmailProvider()


def get_email_provider() -> EmailProvider:
    return _provider


def set_email_provider(provider: EmailProvider) -> None:
    global _provider
    _provider = provider
