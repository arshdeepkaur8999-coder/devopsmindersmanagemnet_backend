C = "/api/v1/content"
DRAFT = {"title": "Hello", "body": "World body", "platform": "linkedin", "format": "text_post"}
GEN = {
    "topic": "AI document automation for accounting firms",
    "audience": "Small accounting firms",
    "platform": "linkedin",
    "format": "text_post",
    "tone": "professional",
    "call_to_action": "Discuss a pilot",
}


def create(client, who, **over):
    r = client.post(C, headers=who.headers_ws, json={**DRAFT, **over})
    assert r.status_code == 201, r.text
    return r.json()


def test_manual_create_and_detail_versions(client, workspace_team):
    ed = workspace_team["editor"]
    item = create(client, ed)
    assert item["status"] == "draft" and item["ai_generated"] is False and item["requires_review"] is True
    r = client.patch(f"{C}/{item['id']}", headers=ed.headers_ws, json={"body": "Edited body"})
    assert r.status_code == 200 and r.json()["body"] == "Edited body"
    # no-op edit does not create a version
    client.patch(f"{C}/{item['id']}", headers=ed.headers_ws, json={"body": "Edited body"})
    d = client.get(f"{C}/{item['id']}", headers=ed.headers_ws).json()
    assert [v["version_number"] for v in d["versions"]] == [2, 1]
    assert d["versions"][1]["body_snapshot"] == "World body"


def test_viewer_cannot_write_editor_cannot_approve(client, workspace_team):
    v, ed = workspace_team["viewer"], workspace_team["editor"]
    assert client.post(C, headers=v.headers_ws, json=DRAFT).status_code == 403
    assert client.get(C, headers=v.headers_ws).status_code == 200
    item = create(client, ed)
    client.post(f"{C}/{item['id']}/submit-for-approval", headers=ed.headers_ws)
    assert client.post(f"{C}/{item['id']}/approve", headers=ed.headers_ws).status_code == 403
    assert client.post(f"{C}/{item['id']}/reject", headers=ed.headers_ws, json={"comment": "no"}).status_code == 403


def test_full_approval_workflow(client, workspace_team):
    ed, adm = workspace_team["editor"], workspace_team["admin"]
    item = create(client, ed)
    cid = item["id"]
    # cannot approve a draft
    r = client.post(f"{C}/{cid}/approve", headers=adm.headers_ws)
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE_TRANSITION"
    assert client.post(f"{C}/{cid}/submit-for-approval", headers=ed.headers_ws).json()["status"] == "awaiting_approval"
    # cannot submit twice, cannot edit while awaiting
    assert client.post(f"{C}/{cid}/submit-for-approval", headers=ed.headers_ws).status_code == 409
    assert client.patch(f"{C}/{cid}", headers=ed.headers_ws, json={"title": "x"}).status_code == 409
    # reject needs a comment
    assert client.post(f"{C}/{cid}/reject", headers=adm.headers_ws, json={}).status_code == 422
    r = client.post(f"{C}/{cid}/reject", headers=adm.headers_ws, json={"comment": "Tighten the intro"})
    assert r.json()["status"] == "draft"
    # resubmit and approve
    client.post(f"{C}/{cid}/submit-for-approval", headers=ed.headers_ws)
    r = client.post(f"{C}/{cid}/approve", headers=adm.headers_ws, json={"comment": "ok"})
    assert r.status_code == 200 and r.json()["status"] == "approved" and r.json()["requires_review"] is False
    d = client.get(f"{C}/{cid}", headers=ed.headers_ws).json()
    assert [a["status"] for a in d["approvals"]] == ["approved", "rejected"]
    assert d["approvals"][1]["comment"] == "Tighten the intro"
    # editing approved content invalidates approval
    r = client.patch(f"{C}/{cid}", headers=ed.headers_ws, json={"body": "changed after approval"})
    assert r.json()["status"] == "draft"


def test_self_approval_can_be_disabled(client, workspace_team, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "allow_self_approval", False)
    adm = workspace_team["admin"]
    cid = create(client, adm)["id"]
    client.post(f"{C}/{cid}/submit-for-approval", headers=adm.headers_ws)
    r = client.post(f"{C}/{cid}/approve", headers=adm.headers_ws)
    assert r.status_code == 403 and r.json()["error"]["code"] == "SELF_APPROVAL_NOT_ALLOWED"
    assert client.post(f"{C}/{cid}/approve", headers=workspace_team["owner"].headers_ws).status_code == 200


def test_tenant_isolation(client, workspace_team):
    ed, out = workspace_team["editor"], workspace_team["outsider"]
    cid = create(client, ed)["id"]
    # outsider acting in their own workspace: content id from another tenant is 404 for every operation
    h = out.headers
    assert client.get(f"{C}/{cid}", headers=h).status_code == 404
    assert client.patch(f"{C}/{cid}", headers=h, json={"title": "hijack"}).status_code == 404
    assert client.post(f"{C}/{cid}/submit-for-approval", headers=h).status_code == 404
    assert client.post(f"{C}/{cid}/approve", headers=h).status_code == 404
    assert client.post(f"{C}/{cid}/duplicate", headers=h).status_code == 404
    assert client.get(C, headers=h).json()["items"] == []
    # and cannot point the header at the other workspace
    r = client.get(C, headers={**h, "X-Workspace-Id": workspace_team["owner"].workspace_id})
    assert r.status_code == 404
    # original untouched
    assert client.get(f"{C}/{cid}", headers=ed.headers_ws).json()["title"] == "Hello"


def test_duplicate(client, workspace_team):
    ed = workspace_team["editor"]
    src = create(client, ed)
    client.post(f"{C}/{src['id']}/submit-for-approval", headers=ed.headers_ws)
    r = client.post(f"{C}/{src['id']}/duplicate", headers=ed.headers_ws)
    assert r.status_code == 201
    dup = r.json()
    assert dup["id"] != src["id"] and dup["status"] == "draft" and dup["title"] == "Hello (copy)" and dup["body"] == src["body"]


def test_list_filters_order_and_pagination(client, workspace_team):
    ed = workspace_team["editor"]
    ids = [create(client, ed, title=f"T{i}", platform="linkedin" if i % 2 else "facebook")["id"] for i in range(5)]
    client.post(f"{C}/{ids[0]}/submit-for-approval", headers=ed.headers_ws)
    f = client.get(f"{C}?status=awaiting_approval", headers=ed.headers_ws).json()["items"]
    assert [i["id"] for i in f] == [ids[0]]
    assert len(client.get(f"{C}?platform=facebook", headers=ed.headers_ws).json()["items"]) == 3
    seen, cursor = [], None
    while True:
        r = client.get(f"{C}?limit=2&order=asc" + (f"&cursor={cursor}" if cursor else ""), headers=ed.headers_ws).json()
        seen += [i["id"] for i in r["items"]]
        cursor = r["next_cursor"]
        if not cursor:
            break
    assert seen == ids
    desc = client.get(f"{C}?order=desc&limit=100", headers=ed.headers_ws).json()["items"]
    assert [i["id"] for i in desc] == ids[::-1]
    assert client.get(f"{C}?status=bogus", headers=ed.headers_ws).status_code == 422
    assert client.get(f"{C}?order=sideways", headers=ed.headers_ws).status_code == 422


def test_idempotency_key(client, workspace_team):
    ed = workspace_team["editor"]
    h = {**ed.headers_ws, "Idempotency-Key": "k1"}
    a = client.post(C, headers=h, json=DRAFT)
    b = client.post(C, headers=h, json=DRAFT)
    assert a.status_code == b.status_code == 201
    assert a.json() == b.json() and b.headers["idempotency-replayed"] == "true"
    assert len(client.get(C, headers=ed.headers_ws).json()["items"]) == 1
    r = client.post(C, headers=h, json={**DRAFT, "title": "Different"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


def test_validation(client, workspace_team):
    ed = workspace_team["editor"]
    assert client.post(C, headers=ed.headers_ws, json={**DRAFT, "platform": "tiktok"}).status_code == 422
    assert client.post(C, headers=ed.headers_ws, json={**DRAFT, "title": ""}).status_code == 422
    assert client.post(C, headers=ed.headers_ws, json={**DRAFT, "metadata": {"x": "y" * 9000}}).status_code == 422


def test_requires_auth(client):
    assert client.get(C).status_code == 401


# ---- AI generation ----

def test_generate_saves_draft_only(client, workspace_team, mock_ai, db):
    from app.models import AIGeneration

    ed = workspace_team["editor"]
    r = client.post(f"{C}/generate", headers=ed.headers_ws, json=GEN)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "draft" and body["ai_generated"] is True and body["requires_review"] is True
    assert body["title"] == "Mock draft title"
    rec = db.query(AIGeneration).one()
    assert (rec.model, rec.prompt_tokens, rec.completion_tokens, rec.cost_usd) == ("mock-model", 10, 5, None)
    assert str(rec.content_id) == body["id"]


def test_generate_viewer_forbidden(client, workspace_team, mock_ai):
    assert client.post(f"{C}/generate", headers=workspace_team["viewer"].headers_ws, json=GEN).status_code == 403


def test_generate_not_configured(client, workspace_team):
    r = client.post(f"{C}/generate", headers=workspace_team["editor"].headers_ws, json=GEN)
    assert r.status_code == 503 and r.json()["error"]["code"] == "AI_NOT_CONFIGURED"


def test_generate_uses_brand_and_validates_brand_id(client, workspace_team):
    from app.providers.ai.base import AIResult, set_ai_provider

    captured = {}

    class Spy:
        name = "spy"

        def complete_json(self, system, user):
            captured["user"] = user
            return AIResult('{"title":"t","body":"b"}', "spy-1")

    set_ai_provider(Spy())
    try:
        owner, ed = workspace_team["owner"], workspace_team["editor"]
        prof = client.put("/api/v1/brand-profile", headers=owner.headers_ws,
                          json={"services": ["AI automation"], "tone": "warm", "brand_guidelines": "No jargon"}).json()
        r = client.post(f"{C}/generate", headers=ed.headers_ws, json={**GEN, "brand_profile_id": prof["id"]})
        assert r.status_code == 201
        assert "AI automation" in captured["user"] and "No jargon" in captured["user"]
        bad = client.post(f"{C}/generate", headers=ed.headers_ws,
                          json={**GEN, "brand_profile_id": "00000000-0000-0000-0000-000000000000"})
        assert bad.status_code == 404
    finally:
        set_ai_provider(None)


def test_generate_provider_failure_and_bad_output(client, workspace_team, db):
    from app.models import AIGeneration, ContentItem
    from app.providers.ai.base import AIProviderError, AIResult, set_ai_provider

    class Fail:
        name = "f"

        def complete_json(self, s, u):
            raise AIProviderError("provider returned HTTP 500")

    class Junk:
        name = "j"

        def complete_json(self, s, u):
            return AIResult("not json", "m")

    ed = workspace_team["editor"]
    try:
        set_ai_provider(Fail())
        r = client.post(f"{C}/generate", headers=ed.headers_ws, json=GEN)
        assert r.status_code == 502 and r.json()["error"]["code"] == "AI_PROVIDER_ERROR"
        set_ai_provider(Junk())
        r = client.post(f"{C}/generate", headers=ed.headers_ws, json=GEN)
        assert r.status_code == 502 and r.json()["error"]["code"] == "AI_BAD_OUTPUT"
    finally:
        set_ai_provider(None)
    assert db.query(ContentItem).count() == 0 and db.query(AIGeneration).count() == 0


def test_generate_workspace_limit(client, workspace_team, mock_ai, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "ai_daily_limit_per_workspace", 2)
    ed = workspace_team["editor"]
    codes = [client.post(f"{C}/generate", headers=ed.headers_ws, json=GEN).status_code for _ in range(3)]
    assert codes == [201, 201, 429]
    # another workspace is unaffected
    out = workspace_team["outsider"]
    assert client.post(f"{C}/generate", headers=out.headers, json=GEN).status_code == 201


def test_generate_idempotent_no_second_call(client, workspace_team):
    from app.providers.ai.base import AIResult, set_ai_provider

    calls = []

    class Count:
        name = "c"

        def complete_json(self, s, u):
            calls.append(1)
            return AIResult('{"title":"t","body":"b"}', "m")

    set_ai_provider(Count())
    try:
        h = {**workspace_team["editor"].headers_ws, "Idempotency-Key": "gen-1"}
        a = client.post(f"{C}/generate", headers=h, json=GEN)
        b = client.post(f"{C}/generate", headers=h, json=GEN)
        assert a.json() == b.json() and len(calls) == 1
    finally:
        set_ai_provider(None)
