from datetime import UTC, datetime, timedelta

C = "/api/v1/content"
CAL = "/api/v1/calendar"
DRAFT = {"title": "Post", "body": "Body", "platform": "linkedin", "format": "text_post"}


def iso(dt):
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def approved(client, team, title="Post"):
    ed, adm = team["editor"], team["admin"]
    cid = client.post(C, headers=ed.headers_ws, json={**DRAFT, "title": title}).json()["id"]
    client.post(f"{C}/{cid}/submit-for-approval", headers=ed.headers_ws)
    assert client.post(f"{C}/{cid}/approve", headers=adm.headers_ws).status_code == 200
    return cid


def future(days=2):
    return datetime.now(UTC) + timedelta(days=days)


def test_schedule_requires_approval(client, workspace_team):
    ed = workspace_team["editor"]
    cid = client.post(C, headers=ed.headers_ws, json=DRAFT).json()["id"]
    r = client.post(f"{CAL}/schedule", headers=ed.headers_ws, json={"content_id": cid, "scheduled_at": iso(future())})
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE_TRANSITION"
    client.post(f"{C}/{cid}/submit-for-approval", headers=ed.headers_ws)  # awaiting is still not approved
    r = client.post(f"{CAL}/schedule", headers=ed.headers_ws, json={"content_id": cid, "scheduled_at": iso(future())})
    assert r.status_code == 409


def test_schedule_reschedule_cancel_flow_and_audit(client, workspace_team, db):
    from app.models import AuditLog

    ed = workspace_team["editor"]
    cid = approved(client, workspace_team)
    t1, t2 = future(2), future(3)
    r = client.post(f"{CAL}/schedule", headers=ed.headers_ws, json={"content_id": cid, "scheduled_at": iso(t1)})
    assert r.status_code == 201 and r.json()["status"] == "scheduled"
    # cannot schedule twice, cannot edit while scheduled
    assert client.post(f"{CAL}/schedule", headers=ed.headers_ws, json={"content_id": cid, "scheduled_at": iso(t2)}).status_code == 409
    assert client.patch(f"{C}/{cid}", headers=ed.headers_ws, json={"title": "x"}).status_code == 409
    r = client.patch(f"{CAL}/items/{cid}/schedule", headers=ed.headers_ws, json={"scheduled_at": iso(t2)})
    assert r.status_code == 200 and r.json()["status"] == "scheduled"
    r = client.delete(f"{CAL}/items/{cid}/schedule", headers=ed.headers_ws)
    assert r.status_code == 200 and r.json()["status"] == "approved" and r.json()["scheduled_at"] is None
    assert client.get(f"{C}/{cid}", headers=ed.headers_ws).json()["body"] == "Body"  # content preserved
    assert client.delete(f"{CAL}/items/{cid}/schedule", headers=ed.headers_ws).status_code == 409
    assert client.patch(f"{CAL}/items/{cid}/schedule", headers=ed.headers_ws, json={"scheduled_at": iso(t1)}).status_code == 409
    actions = {a.action for a in db.query(AuditLog).all()}
    assert {"content.scheduled", "content.rescheduled", "content.schedule_cancelled"} <= actions


def test_schedule_validation(client, workspace_team):
    ed = workspace_team["editor"]
    cid = approved(client, workspace_team)
    past = client.post(f"{CAL}/schedule", headers=ed.headers_ws, json={"content_id": cid, "scheduled_at": iso(future(-1))})
    assert past.status_code == 422
    assert past.json()["error"]["details"][0] == {"field": "scheduled_at", "issue": "Must be in the future."}
    naive = client.post(f"{CAL}/schedule", headers=ed.headers_ws, json={"content_id": cid, "scheduled_at": "2099-01-01T10:00:00"})
    assert naive.status_code == 422
    # offsets are normalised to UTC
    r = client.post(f"{CAL}/schedule", headers=ed.headers_ws, json={"content_id": cid, "scheduled_at": "2099-01-01T10:00:00+05:30"})
    assert r.status_code == 201 and r.json()["scheduled_at"].startswith("2099-01-01T04:30:00")


def test_schedule_permissions_and_isolation(client, workspace_team):
    cid = approved(client, workspace_team)
    body = {"content_id": cid, "scheduled_at": iso(future())}
    assert client.post(f"{CAL}/schedule", headers=workspace_team["viewer"].headers_ws, json=body).status_code == 403
    assert client.post(f"{CAL}/schedule", headers=workspace_team["outsider"].headers, json=body).status_code == 404
    assert client.post(f"{CAL}/schedule", headers=workspace_team["editor"].headers_ws, json=body).status_code == 201
    out = workspace_team["outsider"].headers
    assert client.delete(f"{CAL}/items/{cid}/schedule", headers=out).status_code == 404
    assert client.patch(f"{CAL}/items/{cid}/schedule", headers=out, json={"scheduled_at": iso(future(5))}).status_code == 404


def test_schedule_idempotent(client, workspace_team):
    ed = workspace_team["editor"]
    cid = approved(client, workspace_team)
    h = {**ed.headers_ws, "Idempotency-Key": "s1"}
    body = {"content_id": cid, "scheduled_at": iso(future())}
    a, b = client.post(f"{CAL}/schedule", headers=h, json=body), client.post(f"{CAL}/schedule", headers=h, json=body)
    assert a.status_code == b.status_code == 201 and b.headers["idempotency-replayed"] == "true"


def test_calendar_list_range(client, workspace_team):
    ed = workspace_team["editor"]
    a, b = approved(client, workspace_team, "A"), approved(client, workspace_team, "B")
    base = future(10)
    client.post(f"{CAL}/schedule", headers=ed.headers_ws, json={"content_id": a, "scheduled_at": iso(base)})
    client.post(f"{CAL}/schedule", headers=ed.headers_ws, json={"content_id": b, "scheduled_at": iso(base + timedelta(days=5))})
    approved(client, workspace_team, "unscheduled")
    r = client.get(f"{CAL}/items", headers=ed.headers_ws,
                   params={"start": iso(base - timedelta(days=1)), "end": iso(base + timedelta(days=6))}).json()
    assert [i["title"] for i in r["items"]] == ["A", "B"] and r["timezone"] == "UTC" and r["truncated"] is False
    r = client.get(f"{CAL}/items", headers=ed.headers_ws,
                   params={"start": iso(base - timedelta(days=1)), "end": iso(base + timedelta(days=1))}).json()
    assert [i["title"] for i in r["items"]] == ["A"]
    assert client.get(f"{CAL}/items", headers=workspace_team["outsider"].headers,
                      params={"start": iso(base - timedelta(days=1)), "end": iso(base + timedelta(days=6))}).json()["items"] == []
    bad = client.get(f"{CAL}/items", headers=ed.headers_ws, params={"start": iso(base), "end": iso(base + timedelta(days=200))})
    assert bad.status_code == 422
    assert client.get(f"{CAL}/items", headers=ed.headers_ws, params={"start": iso(base), "end": iso(base)}).status_code == 422
    naive = client.get(f"{CAL}/items", headers=ed.headers_ws, params={"start": "2030-01-01T00:00:00", "end": "2030-01-02T00:00:00"})
    assert naive.status_code == 422


def test_dashboard_scheduled_count(client, workspace_team):
    ed = workspace_team["editor"]
    cid = approved(client, workspace_team)
    client.post(f"{CAL}/schedule", headers=ed.headers_ws, json={"content_id": cid, "scheduled_at": iso(future())})
    s = client.get("/api/v1/dashboard/summary", headers=ed.headers_ws).json()
    assert s["posts"]["scheduled"] == 1


def test_publish_now_is_not_available_yet(client, workspace_team):
    ed = workspace_team["editor"]
    draft = client.post(C, headers=ed.headers_ws, json=DRAFT).json()["id"]
    assert client.post(f"{CAL}/items/{draft}/publish-now", headers=ed.headers_ws).status_code == 409
    cid = approved(client, workspace_team)
    r = client.post(f"{CAL}/items/{cid}/publish-now", headers=ed.headers_ws)
    assert r.status_code == 503 and r.json()["error"]["code"] == "PUBLISHING_NOT_AVAILABLE"
    assert client.get(f"{C}/{cid}", headers=ed.headers_ws).json()["status"] == "approved"


def test_timezones(client, workspace_team):
    r = client.get(f"{CAL}/timezones", headers=workspace_team["viewer"].headers_ws)
    assert r.status_code == 200 and "Asia/Kolkata" in r.json()["items"]
    assert client.get(f"{CAL}/timezones").status_code == 401
