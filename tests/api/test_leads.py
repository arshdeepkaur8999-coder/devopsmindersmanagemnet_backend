from datetime import UTC, datetime, timedelta

L = "/api/v1/leads"


def iso(dt):
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def mk(client, who, **kw):
    r = client.post(L, headers=who.headers_ws, json={"company": "Acme Accounting", **kw})
    assert r.status_code == 201, r.text
    return r.json()


def test_create_and_permissions(client, workspace_team):
    adm, ed, v, out = (workspace_team[k] for k in ("admin", "editor", "viewer", "outsider"))
    lead = mk(client, adm, website="https://acme.example", email="Boss@Acme.Example", industry="Accounting")
    assert lead["status"] == "new" and lead["email"] == "boss@acme.example"
    # per the role table editors and viewers cannot manage leads, but can read
    assert client.post(L, headers=ed.headers_ws, json={"company": "Zed Co"}).status_code == 403
    assert client.post(L, headers=v.headers_ws, json={"company": "Zed Co"}).status_code == 403
    assert client.get(L, headers=v.headers_ws).status_code == 200
    # tenant isolation
    assert client.get(f"{L}/{lead['id']}", headers=out.headers).status_code == 404
    assert client.patch(f"{L}/{lead['id']}", headers=out.headers, json={"company": "Hijack"}).status_code == 404
    assert client.post(f"{L}/{lead['id']}/activities", headers=out.headers, json={"activity_type": "note"}).status_code == 404
    assert client.get(L, headers=out.headers).json()["items"] == []


def test_create_validation(client, workspace_team):
    adm, out = workspace_team["admin"], workspace_team["outsider"]
    h = adm.headers_ws
    assert client.post(L, headers=h, json={"company": "A"}).status_code == 422
    assert client.post(L, headers=h, json={"company": "Acme", "website": "nope"}).status_code == 422
    assert client.post(L, headers=h, json={"company": "Acme", "next_follow_up_at": "2030-01-01T10:00:00"}).status_code == 422
    # owner must be an active member of THIS workspace
    r = client.post(L, headers=h, json={"company": "Acme", "owner_id": out.user_id})
    assert r.status_code == 422 and r.json()["error"]["details"][0]["field"] == "owner_id"
    assert client.post(L, headers=h, json={"company": "Acme", "owner_id": workspace_team["editor"].user_id}).status_code == 201


def test_pipeline_transitions_and_timeline(client, workspace_team, db):
    from app.models import AuditLog

    adm = workspace_team["admin"]
    lead = mk(client, adm)
    url = f"{L}/{lead['id']}"
    bad = client.patch(url, headers=adm.headers_ws, json={"status": "won"})
    assert bad.status_code == 409 and bad.json()["error"]["code"] == "INVALID_STATE_TRANSITION"
    for s in ("researched", "contacted", "replied", "qualified", "proposal", "won"):
        assert client.patch(url, headers=adm.headers_ws, json={"status": s}).json()["status"] == s
    assert client.patch(url, headers=adm.headers_ws, json={"status": "lost"}).status_code == 409  # won is terminal
    assert client.patch(url, headers=adm.headers_ws, json={"status": "bogus"}).status_code == 422
    d = client.get(url, headers=adm.headers_ws).json()
    changes = [a["data"] for a in d["activities"] if a["activity_type"] == "stage_change"]
    assert len(changes) == 6 and {"from": "proposal", "to": "won"} in changes
    assert db.query(AuditLog).filter_by(action="lead.stage_changed").count() == 6


def test_patch_fields_and_null_rules(client, workspace_team):
    adm = workspace_team["admin"]
    lead = mk(client, adm, industry="Law", contact_name="Sam")
    url = f"{L}/{lead['id']}"
    r = client.patch(url, headers=adm.headers_ws, json={"industry": None, "contact_name": "Samira"})
    assert r.json()["industry"] is None and r.json()["contact_name"] == "Samira"
    assert client.patch(url, headers=adm.headers_ws, json={"company": None}).status_code == 422
    assert client.patch(url, headers=adm.headers_ws, json={"status": None}).status_code == 422


def test_activities(client, workspace_team):
    adm = workspace_team["admin"]
    lead = mk(client, adm)
    r = client.post(f"{L}/{lead['id']}/activities", headers=adm.headers_ws,
                    json={"activity_type": "call", "notes": "Intro call"})
    assert r.status_code == 201 and r.json()["activity_type"] == "call"
    assert client.post(f"{L}/{lead['id']}/activities", headers=adm.headers_ws, json={"activity_type": "fax"}).status_code == 422
    # system-only types cannot be forged through this endpoint
    assert client.post(f"{L}/{lead['id']}/activities", headers=adm.headers_ws, json={"activity_type": "stage_change"}).status_code == 422
    assert [a["notes"] for a in client.get(f"{L}/{lead['id']}", headers=adm.headers_ws).json()["activities"]] == ["Intro call"]


def test_list_filters_search_pagination(client, workspace_team):
    adm = workspace_team["admin"]
    ids = [mk(client, adm, company=c, industry=i)["id"] for c, i in
           [("Alpha Accounting", "Accounting"), ("Beta Legal", "Law"), ("Gamma 100% Co", "Accounting"), ("Delta_Co", "Law")]]
    client.patch(f"{L}/{ids[0]}", headers=adm.headers_ws, json={"status": "contacted", "owner_id": adm.user_id})
    h = adm.headers_ws
    names = lambda q: sorted(i["company"] for i in client.get(L + q, headers=h).json()["items"])
    assert names("?industry=accounting") == ["Alpha Accounting", "Gamma 100% Co"]
    assert names("?status=contacted") == ["Alpha Accounting"]
    assert names(f"?owner_id={adm.user_id}") == ["Alpha Accounting"]
    assert names("?q=beta") == ["Beta Legal"]
    assert names("?q=%25") == ["Gamma 100% Co"]  # wildcard characters are escaped
    assert names("?q=_") == ["Delta_Co"]
    assert client.get(L + "?status=nope", headers=h).status_code == 422
    seen, cursor = [], None
    while True:
        r = client.get(f"{L}?limit=3&order=asc" + (f"&cursor={cursor}" if cursor else ""), headers=h).json()
        seen += [i["id"] for i in r["items"]]
        cursor = r["next_cursor"]
        if not cursor:
            break
    assert seen == ids


def test_follow_ups_due_and_complete(client, workspace_team):
    adm = workspace_team["admin"]
    now = datetime.now(UTC)
    overdue = mk(client, adm, company="Overdue Co", next_follow_up_at=iso(now - timedelta(days=2)))
    soon = mk(client, adm, company="Soon Co", next_follow_up_at=iso(now - timedelta(hours=1)))
    mk(client, adm, company="Later Co", next_follow_up_at=iso(now + timedelta(days=5)))
    mk(client, adm, company="None Co")
    done = mk(client, adm, company="Won Co", next_follow_up_at=iso(now - timedelta(days=1)))
    for s in ("researched", "contacted", "replied", "qualified", "proposal", "won"):
        client.patch(f"{L}/{done['id']}", headers=adm.headers_ws, json={"status": s})
    r = client.get(f"{L}/follow-ups/due", headers=adm.headers_ws).json()
    assert [i["company"] for i in r["items"]] == ["Overdue Co", "Soon Co"]  # soonest first; terminal + future excluded
    window = client.get(f"{L}/follow-ups/due", headers=adm.headers_ws,
                        params={"due_from": iso(now - timedelta(days=1)), "due_to": iso(now + timedelta(days=10))}).json()
    assert [i["company"] for i in window["items"]] == ["Soon Co", "Later Co"]
    page1 = client.get(f"{L}/follow-ups/due?limit=1", headers=adm.headers_ws).json()
    page2 = client.get(f"{L}/follow-ups/due?limit=1&cursor={page1['next_cursor']}", headers=adm.headers_ws).json()
    assert [page1["items"][0]["company"], page2["items"][0]["company"]] == ["Overdue Co", "Soon Co"] and page2["next_cursor"] is None

    nxt = now + timedelta(days=7)
    r = client.post(f"{L}/{overdue['id']}/mark-follow-up-complete", headers=adm.headers_ws,
                    json={"notes": "Called", "next_action": "Send proposal", "next_follow_up_at": iso(nxt)})
    assert r.status_code == 200 and r.json()["next_follow_up_at"].startswith(nxt.strftime("%Y-%m-%dT%H:%M"))
    r = client.post(f"{L}/{soon['id']}/mark-follow-up-complete", headers=adm.headers_ws, json={})
    assert r.json()["next_follow_up_at"] is None
    again = client.post(f"{L}/{soon['id']}/mark-follow-up-complete", headers=adm.headers_ws, json={})
    assert again.status_code == 409 and again.json()["error"]["code"] == "NO_FOLLOW_UP_PENDING"
    acts = client.get(f"{L}/{overdue['id']}", headers=adm.headers_ws).json()["activities"]
    assert acts[0]["activity_type"] == "follow_up_completed" and acts[0]["data"]["next_action"] == "Send proposal"
    assert client.get(f"{L}/follow-ups/due", headers=adm.headers_ws).json()["items"] == []
    # viewers can read the queue but not complete items
    assert client.post(f"{L}/{overdue['id']}/mark-follow-up-complete", headers=workspace_team["viewer"].headers_ws, json={}).status_code == 403
    assert client.get(f"{L}/follow-ups/due", headers=workspace_team["viewer"].headers_ws).status_code == 200


def test_dashboard_lead_metrics_and_priorities(client, workspace_team):
    adm = workspace_team["admin"]
    mk(client, adm, company="Fresh Co")
    q = mk(client, adm, company="Qualified Co", next_follow_up_at=iso(datetime.now(UTC) - timedelta(hours=1)))
    for s in ("researched", "contacted", "replied", "qualified"):
        client.patch(f"{L}/{q['id']}", headers=adm.headers_ws, json={"status": s})
    s = client.get("/api/v1/dashboard/summary", headers=adm.headers_ws).json()["leads"]
    assert (s["status"], s["new"], s["qualified"], s["follow_ups_due"]) == ("available", 1, 1, 1)
    p = client.get("/api/v1/dashboard/priorities", headers=adm.headers_ws).json()["items"]
    assert [(i["type"], i["title"]) for i in p] == [("follow_up_due", "Qualified Co")]


def test_draft_outreach(client, workspace_team):
    from app.providers.ai.base import AIResult, set_ai_provider

    seen = {}

    class P:
        name = "p"

        def complete_json(self, system, user):
            seen["user"] = user
            return AIResult('{"subject": "Quick idea for Acme", "body": "Hello Sam, ..."}', "m-1", 5, 6)

    adm = workspace_team["admin"]
    lead = mk(client, adm, contact_name="Sam", email="sam@acme.example", industry="Accounting")
    r = client.post(f"{L}/{lead['id']}/draft-outreach", headers=adm.headers_ws)
    assert r.status_code == 503  # AI not configured
    set_ai_provider(P())
    try:
        r = client.post(f"{L}/{lead['id']}/draft-outreach", headers=adm.headers_ws)
        assert r.status_code == 201, r.text
        b = r.json()
        assert b["status"] == "draft" and b["requires_review"] is True and b["subject"] == "Quick idea for Acme"
        assert b["lead"]["status"] == "contact_drafted"
        assert "sam@acme.example" not in seen["user"] and "Acme Accounting" in seen["user"]
        acts = client.get(f"{L}/{lead['id']}", headers=adm.headers_ws).json()["activities"]
        draft = next(a for a in acts if a["activity_type"] == "outreach_draft")
        assert draft["data"]["status"] == "draft" and draft["notes"].startswith("Hello Sam")
        assert client.post(f"{L}/{lead['id']}/draft-outreach", headers=workspace_team["editor"].headers_ws).status_code == 403
        assert client.post(f"{L}/{lead['id']}/draft-outreach", headers=workspace_team["outsider"].headers).status_code == 404
    finally:
        set_ai_provider(None)


def test_draft_outreach_bad_output_changes_nothing(client, workspace_team):
    from app.providers.ai.base import AIResult, set_ai_provider

    class Bad:
        name = "b"

        def complete_json(self, s, u):
            return AIResult('{"subject": "", "body": "x"}', "m")

    adm = workspace_team["admin"]
    lead = mk(client, adm)
    set_ai_provider(Bad())
    try:
        assert client.post(f"{L}/{lead['id']}/draft-outreach", headers=adm.headers_ws).status_code == 502
    finally:
        set_ai_provider(None)
    d = client.get(f"{L}/{lead['id']}", headers=adm.headers_ws).json()
    assert d["status"] == "new" and d["activities"] == []
