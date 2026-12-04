import time

import pytest

from app.core.config import settings
from tests.helpers import I, connect_account, signed_webhook

W = "/api/v1/webhooks/mock"
SECRET = "whsec_test"


@pytest.fixture()
def hook(monkeypatch, mock_provider):
    monkeypatch.setitem(settings.webhook_secrets, "mock", SECRET)
    return mock_provider


def post(client, payload, ts=None, secret=SECRET, headers_override=None):
    body, headers = signed_webhook(secret, payload, ts)
    headers.update(headers_override or {})
    return client.post(W, content=body, headers=headers)


def test_revoked_event_flags_integration(client, workspace_team, hook, db):
    from app.models import AuditLog

    adm = workspace_team["admin"]
    connect_account(client, adm, "acct1")
    r = post(client, {"id": "evt1", "type": "integration.revoked", "account_id": "acct1"})
    assert r.status_code == 200 and r.json() == {"status": "ok", "handled": True}
    item = client.get(I, headers=adm.headers_ws).json()["items"][0]
    assert item["status"] == "action_required" and "revoked" in item["status_reason"]
    assert db.query(AuditLog).filter_by(action="webhook.received").count() == 1


def test_unrelated_event_recorded_not_handled(client, workspace_team, hook):
    r = post(client, {"id": "evt2", "type": "post.liked", "account_id": "x"})
    assert r.status_code == 200 and r.json()["handled"] is False


def test_replay_rejected(client, workspace_team, hook):
    payload = {"id": "evt3", "type": "post.liked"}
    assert post(client, payload).status_code == 200
    r = post(client, payload)
    assert r.status_code == 409 and r.json()["error"]["code"] == "WEBHOOK_REPLAYED"


@pytest.mark.parametrize("case", ["bad_sig", "stale", "no_headers", "wrong_secret", "tampered_body", "bad_ts"])
def test_invalid_signatures_rejected(client, workspace_team, hook, case, db):
    from app.models import WebhookEvent

    payload = {"id": f"evt-{case}", "type": "integration.revoked", "account_id": "acct1"}
    adm = workspace_team["admin"]
    connect_account(client, adm, "acct1")
    if case == "bad_sig":
        r = post(client, payload, headers_override={"X-Signature": "sha256=" + "0" * 64})
    elif case == "stale":
        r = post(client, payload, ts=time.time() - 3600)
    elif case == "no_headers":
        r = client.post(W, json=payload)
    elif case == "wrong_secret":
        r = post(client, payload, secret="other")
    elif case == "bad_ts":
        r = post(client, payload, headers_override={"X-Timestamp": "abc"})
    else:
        body, headers = signed_webhook(SECRET, payload)
        r = client.post(W, content=body.replace(b"acct1", b"acct9"), headers=headers)
    assert r.status_code == 401 and r.json()["error"]["code"] == "WEBHOOK_SIGNATURE_INVALID"
    assert db.query(WebhookEvent).count() == 0  # nothing recorded or applied
    assert client.get(I, headers=adm.headers_ws).json()["items"][0]["status"] == "connected"


def test_unknown_or_unconfigured_provider_is_404(client, hook, monkeypatch):
    body, headers = signed_webhook(SECRET, {"id": "e", "type": "t"})
    assert client.post("/api/v1/webhooks/nope", content=body, headers=headers).status_code == 404
    monkeypatch.setitem(settings.webhook_secrets, "mock", "")
    assert client.post(W, content=body, headers=headers).status_code == 404


def test_webhook_rate_limited(client, hook, monkeypatch):
    from app.core.rate_limit import limiter

    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    limiter.reset()
    codes = [client.post(W, content=b"{}", headers={"X-Timestamp": "1", "X-Signature": "x"}).status_code for _ in range(122)]
    assert codes[:120] == [401] * 120 and codes[120:] == [429, 429]
