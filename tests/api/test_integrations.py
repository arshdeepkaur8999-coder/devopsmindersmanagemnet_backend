import urllib.parse
from datetime import UTC, datetime, timedelta

from app.core.config import settings
from app.providers.social.base import PermanentProviderError, TransientProviderError
from tests.helpers import I, connect_account, first_integration_id, pkce_challenge


def test_no_providers_enabled_by_default(client, workspace_team):
    adm = workspace_team["admin"]
    r = client.get(I, headers=adm.headers_ws).json()
    assert r == {"items": [], "providers": []}
    r = client.post(f"{I}/linkedin/connect", headers=adm.headers_ws)
    assert r.status_code == 404 and r.json()["error"]["code"] == "PROVIDER_NOT_AVAILABLE"
    # enabling a name that has no adapter does nothing
    r = client.post(f"{I}/mock/connect", headers=adm.headers_ws)
    assert r.status_code == 404


def test_mock_provider_needs_explicit_enable(client, workspace_team, monkeypatch):
    monkeypatch.setattr(settings, "enabled_providers", "mock")
    r = client.get(I, headers=workspace_team["admin"].headers_ws).json()
    assert [p["provider"] for p in r["providers"]] == ["mock"]


def test_connect_requires_manage_permission(client, workspace_team, mock_provider):
    for role in ("editor", "viewer"):
        assert client.post(f"{I}/mock/connect", headers=workspace_team[role].headers_ws).status_code == 403
    assert client.get(I, headers=workspace_team["viewer"].headers_ws).status_code == 200


def test_oauth_flow_pkce_state_and_no_secret_leak(client, workspace_team, mock_provider, db):
    from app.models import Integration, SecretRecord

    adm = workspace_team["admin"]
    r = client.post(f"{I}/mock/connect", headers=adm.headers_ws)
    url = urllib.parse.urlparse(r.json()["redirect_url"])
    q = urllib.parse.parse_qs(url.query)
    assert q["redirect_uri"] == [f"{settings.oauth_redirect_base_url}/api/v1/integrations/mock/callback"]
    assert q["code_challenge_method"] == ["S256"] and len(q["state"][0]) >= 32
    cb = client.get(f"{I}/mock/callback", params={"state": q["state"][0], "code": "mock-code-acct1"}, follow_redirects=False)
    assert cb.status_code == 303
    loc = urllib.parse.urlparse(cb.headers["location"])
    assert f"{loc.scheme}://{loc.netloc}" == settings.frontend_origin
    assert urllib.parse.parse_qs(loc.query)["status"] == ["connected"]
    # provider received the verifier matching the challenge it was given
    code, verifier = mock_provider.exchanged[0]
    assert pkce_challenge(verifier) == q["code_challenge"][0]

    items = client.get(I, headers=adm.headers_ws).json()["items"]
    assert len(items) == 1 and items[0]["account_id"] == "acct1" and items[0]["status"] == "connected"
    assert items[0]["capabilities"] == ["analytics", "publish"]
    text = client.get(I, headers=adm.headers_ws).text
    assert "access-acct1" not in text and "refresh-acct1" not in text and "secret" not in text.lower()
    # stored encrypted, referenced by id only
    integ = db.query(Integration).one()
    blob = db.get(SecretRecord, integ.token_secret_ref).ciphertext
    assert b"access-acct1" not in blob and b"refresh-acct1" not in blob


def test_state_is_single_use_and_bound(client, workspace_team, mock_provider):
    adm = workspace_team["admin"]
    r = client.post(f"{I}/mock/connect", headers=adm.headers_ws)
    state = urllib.parse.parse_qs(urllib.parse.urlparse(r.json()["redirect_url"]).query)["state"][0]

    def reason(resp):
        return urllib.parse.parse_qs(urllib.parse.urlparse(resp.headers["location"]).query)["reason"][0]

    assert reason(client.get(f"{I}/mock/callback", params={"state": "garbage", "code": "mock-code-x"}, follow_redirects=False)) == "invalid_state"
    assert reason(client.get(f"{I}/mock/callback", params={"code": "mock-code-x"}, follow_redirects=False)) == "invalid_state"
    assert reason(client.get(f"{I}/mock/callback", params={"state": state, "code": "bad"}, follow_redirects=False)) == "exchange_failed"
    # state was consumed even though the exchange failed
    assert reason(client.get(f"{I}/mock/callback", params={"state": state, "code": "mock-code-x"}, follow_redirects=False)) == "invalid_state"
    assert client.get(I, headers=adm.headers_ws).json()["items"] == []


def test_state_wrong_provider_expired_denied_and_demoted(client, workspace_team, mock_provider, db, monkeypatch):
    from app.providers.social import registry
    from app.providers.social.mock import MockProvider
    from app.models import Membership, OAuthState

    registry.register_override("other", MockProvider("other"))
    try:
        adm, owner = workspace_team["admin"], workspace_team["owner"]

        def start():
            r = client.post(f"{I}/mock/connect", headers=adm.headers_ws)
            return urllib.parse.parse_qs(urllib.parse.urlparse(r.json()["redirect_url"]).query)["state"][0]

        def reason(state, provider="mock", **extra):
            resp = client.get(f"{I}/{provider}/callback", params={"state": state, "code": "mock-code-a", **extra}, follow_redirects=False)
            return urllib.parse.parse_qs(urllib.parse.urlparse(resp.headers["location"]).query)["reason"][0]

        assert reason(start(), provider="other") == "invalid_state"  # state minted for a different provider
        s = start()
        db.query(OAuthState).filter_by(provider="mock").update({"expires_at": datetime.now(UTC) - timedelta(seconds=1)})
        db.commit()
        assert reason(s) == "invalid_state"  # expired
        assert reason(start(), error="access_denied") == "provider_denied"
        s = start()
        m = db.query(Membership).filter_by(user_id=__import__("uuid").UUID(adm.user_id), workspace_id=__import__("uuid").UUID(owner.workspace_id)).one()
        m.role = "viewer"
        db.commit()
        assert reason(s) == "forbidden"  # initiator lost permission before the callback
    finally:
        registry.register_override("other", None)


def test_reconnect_same_account_updates_row(client, workspace_team, mock_provider, db):
    from app.models import Integration, SecretRecord

    adm = workspace_team["admin"]
    connect_account(client, adm, "acct1")
    connect_account(client, adm, "acct1")
    connect_account(client, adm, "acct2")
    assert sorted(i["account_id"] for i in client.get(I, headers=adm.headers_ws).json()["items"]) == ["acct1", "acct2"]
    assert db.query(Integration).count() == 2 and db.query(SecretRecord).count() == 2


def test_tenant_isolation(client, workspace_team, mock_provider):
    adm, out = workspace_team["admin"], workspace_team["outsider"]
    connect_account(client, adm, "acct1")
    iid = first_integration_id(client, adm)
    assert client.get(I, headers=out.headers).json()["items"] == []
    assert client.post(f"{I}/{iid}/refresh", headers=out.headers).status_code == 404
    assert client.delete(f"{I}/{iid}", headers=out.headers).status_code == 404


def test_refresh_success_and_failures(client, workspace_team, mock_provider, db):
    from app.core.secrets import SecretStore
    from app.models import Integration

    adm = workspace_team["admin"]
    connect_account(client, adm, "acct1")
    iid = first_integration_id(client, adm)
    r = client.post(f"{I}/{iid}/refresh", headers=adm.headers_ws)
    assert r.status_code == 200 and r.json()["status"] == "connected"
    assert mock_provider.refreshed == ["refresh-acct1-1"]
    integ = db.query(Integration).one()
    db.refresh(integ)
    assert SecretStore(db).get(integ.token_secret_ref)["access_token"] == "access-acct1-r1"
    assert "access-acct1-r1" not in r.text

    mock_provider.refresh_error = TransientProviderError("timeout")
    r = client.post(f"{I}/{iid}/refresh", headers=adm.headers_ws)
    assert r.status_code == 502
    assert client.get(I, headers=adm.headers_ws).json()["items"][0]["status"] == "connected"  # transient: unchanged

    mock_provider.refresh_error = PermanentProviderError("revoked")
    r = client.post(f"{I}/{iid}/refresh", headers=adm.headers_ws)
    assert r.status_code == 409 and r.json()["error"]["code"] == "INTEGRATION_AUTH"
    item = client.get(I, headers=adm.headers_ws).json()["items"][0]
    assert item["status"] == "action_required" and item["status_reason"]
    assert client.post(f"{I}/{iid}/refresh", headers=workspace_team["editor"].headers_ws).status_code == 403


def test_disconnect_revokes_and_deletes_secret(client, workspace_team, mock_provider, db):
    from app.models import AuditLog, Integration, SecretRecord

    adm = workspace_team["admin"]
    connect_account(client, adm, "acct1")
    iid = first_integration_id(client, adm)
    assert client.delete(f"{I}/{iid}", headers=workspace_team["editor"].headers_ws).status_code == 403
    r = client.delete(f"{I}/{iid}", headers=adm.headers_ws)
    assert r.status_code == 200 and r.json()["status"] == "disconnected"
    assert mock_provider.revoked == ["access-acct1-1"]
    assert db.query(SecretRecord).count() == 0 and db.query(Integration).one().token_secret_ref is None
    assert client.get(I, headers=adm.headers_ws).json()["items"] == []
    assert client.delete(f"{I}/{iid}", headers=adm.headers_ws).status_code == 200  # idempotent
    assert client.post(f"{I}/{iid}/refresh", headers=adm.headers_ws).status_code == 409
    actions = {a.action for a in db.query(AuditLog).all()}
    assert {"integration.connected", "integration.disconnected"} <= actions
    # reconnecting the same account revives the row
    connect_account(client, adm, "acct1")
    assert client.get(I, headers=adm.headers_ws).json()["items"][0]["id"] == iid


def test_disconnect_succeeds_even_if_provider_revoke_fails(client, workspace_team, mock_provider):
    adm = workspace_team["admin"]
    connect_account(client, adm, "acct1")
    iid = first_integration_id(client, adm)
    mock_provider.revoke = lambda token: (_ for _ in ()).throw(RuntimeError("down"))
    assert client.delete(f"{I}/{iid}", headers=adm.headers_ws).json()["status"] == "disconnected"
