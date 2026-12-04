import hashlib
import json
import time
import urllib.parse
from datetime import UTC, datetime, timedelta

from app.providers.social.base import sign_webhook

I = "/api/v1/integrations"
C = "/api/v1/content"
CAL = "/api/v1/calendar"


def iso(dt):
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def connect_account(client, who, account="acct1", provider="mock", code=None):
    """Runs the OAuth flow end to end against the mock provider. Returns the callback response."""
    r = client.post(f"{I}/{provider}/connect", headers=who.headers_ws)
    assert r.status_code == 200, r.text
    q = urllib.parse.parse_qs(urllib.parse.urlparse(r.json()["redirect_url"]).query)
    state = q["state"][0]
    return client.get(f"{I}/{provider}/callback", params={"state": state, "code": code or f"mock-code-{account}"},
                      follow_redirects=False)


def first_integration_id(client, who):
    return client.get(I, headers=who.headers_ws).json()["items"][0]["id"]


def approved_content(client, team, platform="linkedin", title="Post"):
    ed, adm = team["editor"], team["admin"]
    cid = client.post(C, headers=ed.headers_ws, json={"title": title, "body": "Body text", "platform": platform,
                                                      "format": "text_post"}).json()["id"]
    client.post(f"{C}/{cid}/submit-for-approval", headers=ed.headers_ws)
    assert client.post(f"{C}/{cid}/approve", headers=adm.headers_ws).status_code == 200
    return cid


def signed_webhook(secret, payload: dict, ts=None):
    body = json.dumps(payload).encode()
    ts = str(int(ts if ts is not None else time.time()))
    return body, {"X-Timestamp": ts, "X-Signature": "sha256=" + sign_webhook(secret, ts, body), "Content-Type": "application/json"}


def pkce_challenge(verifier: str) -> str:
    import base64

    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
