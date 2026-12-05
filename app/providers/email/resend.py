import logging

import httpx

log = logging.getLogger(__name__)


class ResendEmailProvider:
    """Sends plain-text email through the Resend HTTP API.

    Failures are logged and swallowed so that endpoints such as forgot-password
    keep returning the same response whether or not delivery worked.
    """

    def __init__(self, api_key: str, sender: str) -> None:
        self._api_key = api_key
        self._sender = sender

    def send(self, to: str, subject: str, body: str) -> None:
        try:
            r = httpx.post(
                "https://api.resend.com/emails",
                headers={"Authorization": f"Bearer {self._api_key}"},
                json={"from": self._sender, "to": [to], "subject": subject, "text": body},
                timeout=10,
            )
            if r.status_code >= 400:
                log.error("email send failed status=%s body=%s", r.status_code, r.text[:300])
        except httpx.HTTPError:
            log.exception("email send failed")
