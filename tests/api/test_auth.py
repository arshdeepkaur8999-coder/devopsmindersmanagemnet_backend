import re

from app.core.config import settings
from app.core.rate_limit import limiter
from tests.conftest import PASSWORD

A = "/api/v1/auth"


def test_register_login_me(client, make_account):
    acc = make_account("a@example.com", workspace_name="Acme Co")
    r = client.get(f"{A}/me", headers=acc.headers)
    assert r.status_code == 200
    body = r.json()
    assert body["user"]["email"] == "a@example.com"
    assert body["user"]["email_verified"] is False
    assert "password_hash" not in r.text
    assert body["active_membership"]["role"] == "owner"
    assert body["active_membership"]["workspace"]["slug"] == "acme-co"


def test_duplicate_email_case_insensitive(client, make_account):
    make_account("a@example.com")
    r = client.post(f"{A}/register", json={"name": "x", "email": "A@Example.com", "password": PASSWORD})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "EMAIL_TAKEN"


def test_validation_error_envelope(client):
    r = client.post(f"{A}/register", json={"name": "x", "email": "bad", "password": "short"})
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "VALIDATION_ERROR"
    assert {d["field"] for d in err["details"]} >= {"email", "password"}
    assert err["request_id"].startswith("req_")
    assert r.headers["x-request-id"] == err["request_id"]


def test_login_failures_are_generic(client, make_account):
    make_account("a@example.com")
    bad_pw = client.post(f"{A}/login", json={"email": "a@example.com", "password": "nope-nope-nope"})
    no_user = client.post(f"{A}/login", json={"email": "zz@example.com", "password": "nope-nope-nope"})
    assert bad_pw.status_code == no_user.status_code == 401
    assert bad_pw.json()["error"]["code"] == no_user.json()["error"]["code"] == "INVALID_CREDENTIALS"


def test_requires_auth(client):
    r = client.get(f"{A}/me")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "UNAUTHORIZED"
    r = client.get(f"{A}/me", headers={"Authorization": "Bearer garbage"})
    assert r.json()["error"]["code"] == "INVALID_TOKEN"


def test_refresh_rotation_and_reuse_detection(client, make_account):
    acc = make_account("a@example.com")
    old = acc.tokens["refresh_token"]
    r = client.post(f"{A}/refresh", json={"refresh_token": old})
    assert r.status_code == 200
    new = r.json()["refresh_token"]
    assert new != old
    # reusing the rotated token fails and revokes the whole family
    r = client.post(f"{A}/refresh", json={"refresh_token": old})
    assert r.status_code == 401 and r.json()["error"]["code"] == "REFRESH_TOKEN_REUSED"
    r = client.post(f"{A}/refresh", json={"refresh_token": new})
    assert r.status_code == 401


def test_logout_revokes_refresh_token(client, make_account):
    acc = make_account("a@example.com")
    tok = acc.tokens["refresh_token"]
    assert client.post(f"{A}/logout", json={"refresh_token": tok}).status_code == 204
    assert client.post(f"{A}/refresh", json={"refresh_token": tok}).status_code == 401
    # idempotent
    assert client.post(f"{A}/logout", json={"refresh_token": tok}).status_code == 204


def test_refresh_tokens_stored_hashed(client, make_account, db):
    from app.models import RefreshTokenSession

    acc = make_account("a@example.com")
    stored = [s.token_hash for s in db.query(RefreshTokenSession).all()]
    assert acc.tokens["refresh_token"] not in stored
    assert all(len(h) == 64 for h in stored)


def test_password_reset_flow_revokes_sessions(client, make_account, outbox):
    acc = make_account("a@example.com")
    r = client.post(f"{A}/forgot-password", json={"email": "a@example.com"})
    assert r.status_code == 202
    # unknown email gets the same response and sends nothing
    n = len(outbox)
    r2 = client.post(f"{A}/forgot-password", json={"email": "nobody@example.com"})
    assert r2.status_code == 202 and r2.json() == r.json()
    assert len(outbox) == n
    token = re.search(r"token=(\S+)", outbox[-1]["body"]).group(1)
    new_pw = "a-brand-new-password"
    assert client.post(f"{A}/reset-password", json={"token": token, "new_password": new_pw}).status_code == 204
    # token is single-use
    assert client.post(f"{A}/reset-password", json={"token": token, "new_password": new_pw}).status_code == 400
    # old sessions revoked, old password dead, new password works
    assert client.post(f"{A}/refresh", json={"refresh_token": acc.tokens["refresh_token"]}).status_code == 401
    assert client.post(f"{A}/login", json={"email": "a@example.com", "password": PASSWORD}).status_code == 401
    assert client.post(f"{A}/login", json={"email": "a@example.com", "password": new_pw}).status_code == 200


def test_verify_email_token_cannot_reset_password(client, make_account, outbox):
    make_account("a@example.com")
    token = re.search(r"token=(\S+)", outbox[-1]["body"]).group(1)
    r = client.post(f"{A}/reset-password", json={"token": token, "new_password": "another-long-password"})
    assert r.status_code == 400


def test_registration_can_be_disabled(client, monkeypatch):
    monkeypatch.setattr(settings, "registration_enabled", False)
    r = client.post(f"{A}/register", json={"name": "x", "email": "a@example.com", "password": PASSWORD})
    assert r.status_code == 403 and r.json()["error"]["code"] == "REGISTRATION_DISABLED"


def test_login_rate_limited(client, monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "login_rate_limit", 3)
    limiter.reset()
    codes = [
        client.post(f"{A}/login", json={"email": "a@example.com", "password": "wrong-wrong"}).status_code
        for _ in range(5)
    ]
    assert codes == [401, 401, 401, 429, 429]
    r = client.post(f"{A}/login", json={"email": "a@example.com", "password": "wrong-wrong"})
    assert r.json()["error"]["code"] == "RATE_LIMITED" and "retry-after" in r.headers
