from datetime import UTC, datetime, timedelta

import pytest

from app.core.config import settings
from app.providers.social.base import AuthExpiredError, PermanentProviderError, TransientProviderError
from app.services import publishing_service as ps
from tests.helpers import CAL, C, I, approved_content, connect_account, first_integration_id, iso


def future(days=1):
    return datetime.now(UTC) + timedelta(days=days)


@pytest.fixture()
def setup(client, workspace_team, mock_provider):
    connect_account(client, workspace_team["admin"], "acct1")
    return workspace_team


def schedule(client, team, cid, when=None, **extra):
    r = client.post(f"{CAL}/schedule", headers=team["editor"].headers_ws,
                    json={"content_id": cid, "scheduled_at": iso(when or future()), **extra})
    assert r.status_code == 201, r.text
    return r.json()


def make_due(db, cid):
    from app.models import ContentItem
    import uuid

    db.query(ContentItem).filter_by(id=uuid.UUID(cid)).update({"scheduled_at": datetime.now(UTC) - timedelta(minutes=1)})
    db.commit()


def row(db, cid):
    from app.models import ContentItem
    import uuid

    db.expire_all()
    return db.get(ContentItem, uuid.UUID(cid))


def get(client, team, cid):
    return client.get(f"{C}/{cid}", headers=team["editor"].headers_ws).json()


def test_scheduled_publish_success_and_audit(client, setup, mock_provider, factory, db):
    from app.models import AuditLog

    cid = approved_content(client, setup)
    s = schedule(client, setup, cid)
    assert s["integration_id"] == first_integration_id(client, setup["admin"])  # single account auto-selected
    make_due(db, cid)
    out = ps.publish_one(factory, __import__("uuid").UUID(cid))
    assert out.status == "published"
    item = get(client, setup, cid)
    assert item["status"] == "published" and item["published_at"] and item["publish_error_code"] is None
    token, account, req = mock_provider.published[0]
    assert (token, account, req.body, req.platform) == ("access-acct1-1", "acct1", "Body text", "linkedin")
    assert req.idempotency_key == f"content-{cid}"
    assert row(db, cid).provider_post_id == "post-1"
    assert db.query(AuditLog).filter_by(action="content.published").count() == 1


def test_duplicate_delivery_publishes_once(client, setup, mock_provider, factory, db):
    import uuid

    cid = approved_content(client, setup)
    schedule(client, setup, cid)
    make_due(db, cid)
    outcomes = [ps.publish_one(factory, uuid.UUID(cid)).status for _ in range(3)]
    assert outcomes == ["published", "skipped", "skipped"] and len(mock_provider.published) == 1


def test_not_due_is_skipped_and_claim_undone(client, setup, mock_provider, factory, db):
    import uuid

    cid = approved_content(client, setup)
    schedule(client, setup, cid)  # a day away
    assert ps.publish_one(factory, uuid.UUID(cid)).status == "skipped"
    r = row(db, cid)
    assert r.status == "scheduled" and r.publish_attempts == 0 and r.publish_claimed_at is None and not mock_provider.published


def test_publish_now_inline_and_cancel_guard(client, setup, mock_provider):
    cid = approved_content(client, setup)
    r = client.post(f"{CAL}/items/{cid}/publish-now", headers=setup["editor"].headers_ws)
    assert r.status_code == 202 and r.json()["status"] == "scheduled"  # accepted; worker finishes after the response
    assert get(client, setup, cid)["status"] == "published" and len(mock_provider.published) == 1
    assert client.delete(f"{CAL}/items/{cid}/schedule", headers=setup["editor"].headers_ws).status_code == 409


def test_publish_now_needs_a_usable_account(client, workspace_team, mock_provider):
    cid = approved_content(client, workspace_team)
    r = client.post(f"{CAL}/items/{cid}/publish-now", headers=workspace_team["editor"].headers_ws)
    assert r.status_code == 503 and r.json()["error"]["code"] == "PUBLISHING_NOT_AVAILABLE"
    assert get(client, workspace_team, cid)["status"] == "approved"
    # an account that cannot publish to this platform does not count
    connect_account(client, workspace_team["admin"], "acct1")
    cid2 = approved_content(client, workspace_team, platform="instagram")
    assert client.post(f"{CAL}/items/{cid2}/publish-now", headers=workspace_team["editor"].headers_ws).status_code == 503


def test_two_accounts_need_explicit_choice(client, setup, mock_provider):
    connect_account(client, setup["admin"], "acct2")
    ids = {i["account_id"]: i["id"] for i in client.get(I, headers=setup["admin"].headers_ws).json()["items"]}
    cid = approved_content(client, setup)
    assert client.post(f"{CAL}/items/{cid}/publish-now", headers=setup["editor"].headers_ws).status_code == 503  # ambiguous
    bad = client.post(f"{CAL}/schedule", headers=setup["editor"].headers_ws,
                      json={"content_id": cid, "scheduled_at": iso(future()), "integration_id": "00000000-0000-0000-0000-000000000000"})
    assert bad.status_code == 422 and bad.json()["error"]["details"][0]["field"] == "integration_id"
    s = schedule(client, setup, cid, integration_id=ids["acct2"])
    assert s["integration_id"] == ids["acct2"]
    # publish-now respects the chosen account
    client.post(f"{CAL}/items/{cid}/publish-now", headers=setup["editor"].headers_ws)
    assert mock_provider.published[0][1] == "acct2"


def test_cannot_use_another_workspaces_integration(client, setup, mock_provider):
    out = setup["outsider"]
    foreign = first_integration_id(client, setup["admin"])
    cid = client.post(C, headers=out.headers, json={"title": "t", "body": "b", "platform": "linkedin", "format": "text_post"}).json()["id"]
    client.post(f"{C}/{cid}/submit-for-approval", headers=out.headers)
    client.post(f"{C}/{cid}/approve", headers=out.headers)
    r = client.post(f"{CAL}/schedule", headers=out.headers, json={"content_id": cid, "scheduled_at": iso(future()), "integration_id": foreign})
    assert r.status_code == 422


def test_transient_failure_backoff_then_success(client, setup, mock_provider, factory, db):
    import uuid

    cid = approved_content(client, setup)
    schedule(client, setup, cid)
    make_due(db, cid)
    mock_provider.publish_errors = [TransientProviderError("timeout"), TransientProviderError("503")]
    o1 = ps.publish_one(factory, uuid.UUID(cid))
    assert (o1.status, o1.retry_in) == ("retry", 30)
    assert get(client, setup, cid)["status"] == "scheduled"
    # retry delay is enforced: neither a duplicate task nor the dispatcher can jump the queue
    assert ps.publish_one(factory, uuid.UUID(cid)).status == "skipped"
    assert ps.due_content_ids(db) == []
    # time passes: the lease expires at the backoff time
    db.query(__import__("app.models", fromlist=["ContentItem"]).ContentItem).update({"publish_claimed_at": datetime.now(UTC) - timedelta(seconds=settings.publish_lease_seconds + 1)})
    db.commit()
    assert ps.due_content_ids(db) == [uuid.UUID(cid)]
    o2 = ps.publish_one(factory, uuid.UUID(cid))
    assert (o2.status, o2.retry_in) == ("retry", 60)  # exponential
    db.query(__import__("app.models", fromlist=["ContentItem"]).ContentItem).update({"publish_claimed_at": None})
    db.commit()
    assert ps.publish_one(factory, uuid.UUID(cid)).status == "published"
    assert row(db, cid).publish_attempts == 3 and row(db, cid).publish_error_code is None


def test_retries_exhausted_marks_failed_and_keeps_content(client, setup, mock_provider, factory, db, monkeypatch):
    import uuid

    from app.models import ContentItem

    monkeypatch.setattr(settings, "publish_max_attempts", 2)
    cid = approved_content(client, setup)
    schedule(client, setup, cid)
    make_due(db, cid)
    mock_provider.publish_errors = [TransientProviderError("x")] * 5
    assert ps.publish_one(factory, uuid.UUID(cid)).status == "retry"
    db.query(ContentItem).update({"publish_claimed_at": None})
    db.commit()
    out = ps.publish_one(factory, uuid.UUID(cid))
    assert (out.status, out.code) == ("failed", "RETRIES_EXHAUSTED")
    item = get(client, setup, cid)
    assert item["status"] == "failed" and item["body"] == "Body text" and item["publish_error_code"] == "RETRIES_EXHAUSTED"


def test_permanent_failure_no_retry_then_manual_recovery(client, setup, mock_provider, factory, db):
    import uuid

    cid = approved_content(client, setup)
    schedule(client, setup, cid)
    make_due(db, cid)
    mock_provider.publish_errors = [PermanentProviderError("bad media")]
    out = ps.publish_one(factory, uuid.UUID(cid))
    assert (out.status, out.code) == ("failed", "PROVIDER_REJECTED") and len(mock_provider.published) == 0
    assert ps.publish_one(factory, uuid.UUID(cid)).status == "skipped"  # failed items are not retried automatically
    pr = client.get("/api/v1/dashboard/priorities", headers=setup["editor"].headers_ws).json()["items"]
    assert [(i["type"], i["priority"]) for i in pr] == [("publish_failed", "high")]
    # the user retries explicitly; content is unchanged so approval still stands
    r = client.post(f"{CAL}/items/{cid}/publish-now", headers=setup["editor"].headers_ws)
    assert r.status_code == 202
    item = get(client, setup, cid)
    assert item["status"] == "published" and item["publish_error_code"] is None


def test_auth_failure_flags_integration(client, setup, mock_provider, factory, db):
    import uuid

    cid = approved_content(client, setup)
    schedule(client, setup, cid)
    make_due(db, cid)
    mock_provider.publish_errors = [AuthExpiredError("401")]
    out = ps.publish_one(factory, uuid.UUID(cid))
    assert out.code == "INTEGRATION_AUTH"
    assert client.get(I, headers=setup["admin"].headers_ws).json()["items"][0]["status"] == "action_required"
    # later items fail fast without calling the provider
    cid2 = approved_content(client, setup, title="Two")
    r = client.post(f"{CAL}/items/{cid2}/publish-now", headers=setup["editor"].headers_ws)
    assert r.status_code == 503


def test_integration_disconnected_after_scheduling(client, setup, mock_provider, factory, db):
    import uuid

    cid = approved_content(client, setup)
    schedule(client, setup, cid)
    client.delete(f"{I}/{first_integration_id(client, setup['admin'])}", headers=setup["admin"].headers_ws)
    make_due(db, cid)
    out = ps.publish_one(factory, uuid.UUID(cid))
    assert (out.status, out.code) == ("failed", "INTEGRATION_NOT_CONNECTED") and not mock_provider.published


def test_no_integration_at_publish_time(client, workspace_team, mock_provider, factory, db):
    import uuid

    cid = approved_content(client, workspace_team)
    schedule(client, workspace_team, cid)  # scheduling without an account is allowed (planning)
    make_due(db, cid)
    assert ps.publish_one(factory, uuid.UUID(cid)).code == "NO_INTEGRATION"


def test_approval_rechecked_at_publish_time(client, setup, mock_provider, factory, db):
    import uuid

    from app.models import ContentVersion

    cid = approved_content(client, setup)
    schedule(client, setup, cid)
    make_due(db, cid)
    # simulate content changing after approval without going back through review
    db.add(ContentVersion(content_id=uuid.UUID(cid), version_number=2, title_snapshot="t", body_snapshot="sneaky"))
    db.commit()
    out = ps.publish_one(factory, uuid.UUID(cid))
    assert (out.status, out.code) == ("failed", "APPROVAL_MISSING") and not mock_provider.published


def test_expiring_token_refreshed_before_publish(client, setup, mock_provider, factory, db):
    import uuid

    from app.models import Integration

    cid = approved_content(client, setup)
    schedule(client, setup, cid)
    make_due(db, cid)
    db.query(Integration).update({"expires_at": datetime.now(UTC) - timedelta(minutes=1)})
    db.commit()
    assert ps.publish_one(factory, uuid.UUID(cid)).status == "published"
    assert mock_provider.published[0][0] == "access-acct1-r1" and mock_provider.refreshed == ["refresh-acct1-1"]


def test_expired_token_without_refresh_support(client, setup, mock_provider, factory, db):
    import uuid

    from app.models import Integration

    mock_provider.supports_refresh = False
    cid = approved_content(client, setup)
    schedule(client, setup, cid)
    make_due(db, cid)
    db.query(Integration).update({"expires_at": datetime.now(UTC) - timedelta(minutes=1)})
    db.commit()
    assert ps.publish_one(factory, uuid.UUID(cid)).code == "INTEGRATION_AUTH"
    assert not mock_provider.published


def test_refresh_expiring_job(client, setup, mock_provider, db):
    from app.models import Integration
    from app.services import integration_service as svc

    connect_account(client, setup["admin"], "acct2")
    soon = datetime.now(UTC) + timedelta(hours=2)
    db.query(Integration).filter_by(account_id="acct1").update({"expires_at": soon})
    db.query(Integration).filter_by(account_id="acct2").update({"expires_at": datetime.now(UTC) + timedelta(days=30)})
    db.commit()
    assert svc.refresh_expiring(db) == {"refreshed": 1, "failed": 0, "skipped": 0}
    assert mock_provider.refreshed == ["refresh-acct1-1"]
    db.query(Integration).filter_by(account_id="acct1").update({"expires_at": soon})
    db.commit()
    mock_provider.refresh_error = PermanentProviderError("revoked")
    assert svc.refresh_expiring(db)["failed"] == 1
    assert db.query(Integration).filter_by(account_id="acct1").one().status == "action_required"


def test_due_selection_only_scheduled_and_due(client, setup, mock_provider, db):
    import uuid

    a, b, c = (approved_content(client, setup, title=t) for t in "abc")
    for cid in (a, b):
        schedule(client, setup, cid)
    make_due(db, a)
    assert ps.due_content_ids(db) == [uuid.UUID(a)]


def test_editing_failed_content_requires_new_approval(client, setup, mock_provider, factory, db):
    import uuid

    cid = approved_content(client, setup)
    schedule(client, setup, cid)
    make_due(db, cid)
    mock_provider.publish_errors = [PermanentProviderError("x")]
    ps.publish_one(factory, uuid.UUID(cid))
    r = client.patch(f"{C}/{cid}", headers=setup["editor"].headers_ws, json={"body": "fixed text"})
    assert r.json()["status"] == "draft"
    assert client.post(f"{CAL}/items/{cid}/publish-now", headers=setup["editor"].headers_ws).status_code == 409
