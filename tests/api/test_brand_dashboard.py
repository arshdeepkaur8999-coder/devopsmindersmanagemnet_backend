B = "/api/v1/brand-profile"
D = "/api/v1/dashboard"
C = "/api/v1/content"


def test_brand_profile_get_default_then_put(client, workspace_team):
    owner, adm, ed, v = (workspace_team[k] for k in ("owner", "admin", "editor", "viewer"))
    empty = client.get(B, headers=v.headers_ws).json()
    assert empty["id"] is None and empty["services"] == []
    body = {"website": "https://devopsminders.com", "services": ["AI automation", " Cloud "], "audience": "SMBs",
            "tone": "practical", "default_cta": "Book a call", "brand_guidelines": "Plain English"}
    r = client.put(B, headers=adm.headers_ws, json=body)
    assert r.status_code == 200 and r.json()["services"] == ["AI automation", "Cloud"]
    pid = r.json()["id"]
    r = client.put(B, headers=owner.headers_ws, json={**body, "tone": "warm"})
    assert r.json()["id"] == pid and r.json()["tone"] == "warm"  # updates the same profile
    assert client.put(B, headers=ed.headers_ws, json=body).status_code == 403
    assert client.put(B, headers=v.headers_ws, json=body).status_code == 403
    assert client.get(B, headers=v.headers_ws).json()["tone"] == "warm"


def test_brand_profile_isolated_and_validated(client, workspace_team):
    owner, out = workspace_team["owner"], workspace_team["outsider"]
    client.put(B, headers=owner.headers_ws, json={"tone": "secret-tone"})
    assert client.get(B, headers=out.headers).json()["tone"] is None
    assert client.put(B, headers=owner.headers_ws, json={"website": "not a url"}).status_code == 422
    assert client.put(B, headers=owner.headers_ws, json={"services": [""]}).status_code == 422
    # logo asset must exist in this workspace
    r = client.put(B, headers=owner.headers_ws, json={"logo_asset_id": "00000000-0000-0000-0000-000000000000"})
    assert r.status_code == 404


def test_dashboard_summary_counts_and_unavailable_metrics(client, workspace_team):
    ed, adm = workspace_team["editor"], workspace_team["admin"]
    ids = [client.post(C, headers=ed.headers_ws, json={"title": f"t{i}", "body": "b", "platform": "linkedin",
                                                       "format": "text_post"}).json()["id"] for i in range(3)]
    client.post(f"{C}/{ids[0]}/submit-for-approval", headers=ed.headers_ws)
    s = client.get(f"{D}/summary", headers=workspace_team["viewer"].headers_ws).json()
    assert (s["posts"]["drafts"], s["posts"]["awaiting_approval"], s["posts"]["scheduled"]) == (2, 1, 0)
    assert s["posts"]["source"] == "database" and s["posts"]["as_of"]
    assert s["leads"]["status"] == "available" and s["leads"]["new"] == 0 and s["leads"]["source"] == "database"
    # provider metrics are unavailable, not zero
    assert s["social_metrics"]["status"] == "not_connected" and s["social_metrics"]["reach"] is None
    # other workspace sees nothing
    other = client.get(f"{D}/summary", headers=workspace_team["outsider"].headers).json()
    assert other["posts"]["drafts"] == 0


def test_dashboard_priorities_and_activity(client, workspace_team):
    ed = workspace_team["editor"]
    cid = client.post(C, headers=ed.headers_ws, json={"title": "Needs review", "body": "b", "platform": "linkedin",
                                                      "format": "text_post"}).json()["id"]
    client.post(f"{C}/{cid}/submit-for-approval", headers=ed.headers_ws)
    p = client.get(f"{D}/priorities", headers=ed.headers_ws).json()
    assert [(i["type"], i["title"], i["entity_id"]) for i in p["items"]] == [("approval_pending", "Needs review", cid)]
    assert client.get(f"{D}/priorities", headers=workspace_team["outsider"].headers).json()["items"] == []

    a = client.get(f"{D}/activity?limit=2", headers=ed.headers_ws).json()
    assert [i["action"] for i in a["items"]][0] == "content.submitted" and a["next_cursor"]
    assert a["items"][0]["actor_name"] and "metadata" in a["items"][0]
    page2 = client.get(f"{D}/activity?limit=100&cursor={a['next_cursor']}", headers=ed.headers_ws).json()
    assert page2["next_cursor"] is None
    actions = {i["action"] for i in a["items"] + page2["items"]}
    assert {"content.created", "content.submitted", "member.invited"} <= actions
    assert client.get(f"{D}/activity", headers=workspace_team["outsider"].headers).json()["items"][0]["action"] == "user.registered"
