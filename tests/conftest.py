import os

os.environ.setdefault("APP_ENV", "test")
os.environ["DATABASE_URL"] = "sqlite://"
os.environ["RATE_LIMIT_ENABLED"] = "false"
os.environ["SECRET_KEY"] = "test-secret-key-that-is-at-least-32-chars"

import re  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.core.rate_limit import limiter  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.session import get_db, get_session_factory  # noqa: E402
from app.main import app  # noqa: E402
from app.providers.email.base import ConsoleEmailProvider, set_email_provider  # noqa: E402

PASSWORD = "correct-horse-battery"


@pytest.fixture()
def engine():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture()
def db(engine):
    with sessionmaker(bind=engine, expire_on_commit=False)() as s:
        yield s


@pytest.fixture()
def outbox():
    provider = ConsoleEmailProvider()
    set_email_provider(provider)
    return provider.outbox


@pytest.fixture()
def client(engine, outbox):
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    def _get_db():
        with factory() as s:
            yield s

    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[get_session_factory] = lambda: factory
    limiter.reset()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


class Account:
    def __init__(self, client, outbox, email, name="Test User", workspace_name=None):
        self.client, self.outbox, self.email = client, outbox, email
        body = {"name": name, "email": email, "password": PASSWORD}
        if workspace_name:
            body["workspace_name"] = workspace_name
        r = client.post("/api/v1/auth/register", json=body)
        assert r.status_code == 201, r.text
        self.user_id = r.json()["user"]["id"]
        self.workspace_id = r.json()["workspace"]["id"]
        r = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
        assert r.status_code == 200, r.text
        self.tokens = r.json()

    @property
    def headers(self):
        return {"Authorization": f"Bearer {self.tokens['access_token']}"}

    def verify_email(self):
        msg = [m for m in self.outbox if m["to"] == self.email and "Verify" in m["subject"]][-1]
        token = re.search(r"token=(\S+)", msg["body"]).group(1)
        r = self.client.post("/api/v1/auth/verify-email", json={"token": token})
        assert r.status_code == 204, r.text


@pytest.fixture()
def make_account(client, outbox):
    def _make(email, **kw):
        return Account(client, outbox, email, **kw)

    return _make


@pytest.fixture()
def workspace_team(client, make_account):
    """Owner + admin + editor + viewer in one workspace, plus an outsider in another."""
    owner = make_account("owner@example.com", workspace_name="Team")
    owner.verify_email()
    team = {"owner": owner}
    for role in ("admin", "editor", "viewer"):
        acc = make_account(f"{role}@example.com")
        r = client.post(
            f"/api/v1/workspaces/{owner.workspace_id}/members",
            headers=owner.headers,
            json={"email": acc.email, "role": role},
        )
        assert r.status_code == 201, r.text
        # members act in the team workspace via the header
        acc.headers_ws = {**acc.headers, "X-Workspace-Id": owner.workspace_id}
        team[role] = acc
    owner.headers_ws = {**owner.headers, "X-Workspace-Id": owner.workspace_id}
    team["outsider"] = make_account("outsider@example.com", workspace_name="Other")
    team["outsider"].headers_ws = team["outsider"].headers
    return team


@pytest.fixture()
def mock_ai():
    from app.providers.ai.base import MockAIProvider, set_ai_provider

    set_ai_provider(MockAIProvider())
    yield
    set_ai_provider(None)


@pytest.fixture()
def factory(engine):
    return sessionmaker(bind=engine, expire_on_commit=False)


@pytest.fixture()
def mock_provider():
    """A MockProvider registered as 'mock' for linkedin/facebook content."""
    from app.providers.social import registry
    from app.providers.social.mock import MockProvider

    p = MockProvider("mock", platforms={"linkedin", "facebook"})
    registry.register_override("mock", p)
    yield p
    registry.register_override("mock", None)
