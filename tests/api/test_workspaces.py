W = "/api/v1/workspaces"


def test_list_workspaces_only_own(client, make_account):
    a = make_account("a@example.com", workspace_name="Alpha")
    b = make_account("b@example.com", workspace_name="Beta")
    ra = client.get(W, headers=a.headers).json()
    assert [w["id"] for w in ra["items"]] == [a.workspace_id]
    rb = client.get(W, headers=b.headers).json()
    assert [w["id"] for w in rb["items"]] == [b.workspace_id]


def test_cross_workspace_access_denied(client, make_account):
    a = make_account("a@example.com")
    b = make_account("b@example.com")
    a.verify_email()
    b.verify_email()
    # A cannot see, invite into, or modify B's workspace. Response is 404 so ids can't be probed.
    assert client.get(f"{W}/{b.workspace_id}/members", headers=a.headers).status_code == 404
    r = client.post(
        f"{W}/{b.workspace_id}/members", headers=a.headers, json={"email": "a@example.com", "role": "viewer"}
    )
    assert r.status_code == 404
    b_members = client.get(f"{W}/{b.workspace_id}/members", headers=b.headers).json()["items"]
    r = client.patch(
        f"{W}/{a.workspace_id}/members/{b_members[0]['id']}", headers=a.headers, json={"role": "viewer"}
    )
    assert r.status_code == 404  # membership id from another workspace is not found in A's scope
    # Header cannot be used to hop workspaces either
    r = client.get("/api/v1/auth/me", headers={**a.headers, "X-Workspace-Id": b.workspace_id})
    assert r.status_code == 404


def test_invite_requires_verified_email(client, make_account):
    a = make_account("a@example.com")
    make_account("b@example.com")
    r = client.post(f"{W}/{a.workspace_id}/members", headers=a.headers, json={"email": "b@example.com", "role": "editor"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"


def test_invite_and_role_enforcement(client, make_account, db):
    from app.models import AuditLog

    owner = make_account("owner@example.com")
    owner.verify_email()
    ed = make_account("ed@example.com")
    ed.verify_email()
    viewer = make_account("v@example.com")
    viewer.verify_email()

    r = client.post(f"{W}/{owner.workspace_id}/members", headers=owner.headers, json={"email": "ed@example.com", "role": "editor"})
    assert r.status_code == 201, r.text
    editor_mid = r.json()["id"]
    r = client.post(f"{W}/{owner.workspace_id}/members", headers=owner.headers, json={"email": "v@example.com", "role": "viewer"})
    assert r.status_code == 201
    # duplicate
    r = client.post(f"{W}/{owner.workspace_id}/members", headers=owner.headers, json={"email": "v@example.com", "role": "viewer"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "ALREADY_MEMBER"
    # unknown user
    r = client.post(f"{W}/{owner.workspace_id}/members", headers=owner.headers, json={"email": "nobody@example.com", "role": "viewer"})
    assert r.status_code == 404

    # editor can read members but not manage them
    h = {**ed.headers}
    assert client.get(f"{W}/{owner.workspace_id}/members", headers=h).status_code == 200
    r = client.post(f"{W}/{owner.workspace_id}/members", headers=h, json={"email": "v@example.com", "role": "viewer"})
    assert r.status_code == 403
    r = client.patch(f"{W}/{owner.workspace_id}/members/{editor_mid}", headers=h, json={"role": "admin"})
    assert r.status_code == 403

    # role change is audited
    r = client.patch(f"{W}/{owner.workspace_id}/members/{editor_mid}", headers=owner.headers, json={"role": "admin"})
    assert r.status_code == 200 and r.json()["role"] == "admin"
    actions = [a.action for a in db.query(AuditLog).all()]
    assert "member.invited" in actions and "member.updated" in actions


def test_admin_cannot_grant_or_touch_owner_and_last_owner_protected(client, make_account):
    owner = make_account("owner@example.com")
    owner.verify_email()
    adm = make_account("adm@example.com")
    adm.verify_email()
    client.post(f"{W}/{owner.workspace_id}/members", headers=owner.headers, json={"email": "adm@example.com", "role": "admin"})
    members = client.get(f"{W}/{owner.workspace_id}/members", headers=owner.headers).json()["items"]
    owner_mid = next(m["id"] for m in members if m["email"] == "owner@example.com")

    # admin: cannot grant owner, cannot modify the owner
    r = client.post(f"{W}/{owner.workspace_id}/members", headers=adm.headers, json={"email": "adm@example.com", "role": "owner"})
    assert r.status_code in (403, 409)
    r = client.patch(f"{W}/{owner.workspace_id}/members/{owner_mid}", headers=adm.headers, json={"status": "suspended"})
    assert r.status_code == 403
    # owner cannot demote or suspend themselves as the sole owner
    r = client.patch(f"{W}/{owner.workspace_id}/members/{owner_mid}", headers=owner.headers, json={"role": "admin"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "LAST_OWNER"


def test_suspended_member_loses_access(client, make_account):
    owner = make_account("owner@example.com")
    owner.verify_email()
    v = make_account("v@example.com")
    mid = client.post(
        f"{W}/{owner.workspace_id}/members", headers=owner.headers, json={"email": "v@example.com", "role": "viewer"}
    ).json()["id"]
    assert client.get(f"{W}/{owner.workspace_id}/members", headers=v.headers).status_code == 200
    client.patch(f"{W}/{owner.workspace_id}/members/{mid}", headers=owner.headers, json={"status": "suspended"})
    r = client.get(f"{W}/{owner.workspace_id}/members", headers=v.headers)
    assert r.status_code == 403 and r.json()["error"]["code"] == "MEMBERSHIP_INACTIVE"


def test_pagination(client, make_account):
    owner = make_account("owner@example.com")
    owner.verify_email()
    for i in range(3):
        make_account(f"u{i}@example.com")
        client.post(f"{W}/{owner.workspace_id}/members", headers=owner.headers, json={"email": f"u{i}@example.com", "role": "viewer"})
    seen, cursor = [], None
    while True:
        url = f"{W}/{owner.workspace_id}/members?limit=2" + (f"&cursor={cursor}" if cursor else "")
        page = client.get(url, headers=owner.headers).json()
        seen += [m["email"] for m in page["items"]]
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert len(seen) == 4 and len(set(seen)) == 4
    assert client.get(f"{W}/{owner.workspace_id}/members?cursor=junk", headers=owner.headers).status_code == 422
    assert client.get(f"{W}/{owner.workspace_id}/members?limit=0", headers=owner.headers).status_code == 422
