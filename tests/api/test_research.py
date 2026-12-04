import json
from datetime import UTC, datetime

import pytest

from app.providers.ai.base import AIProviderError, AIResult, set_ai_provider
from app.providers.research.base import ResearchProviderError, SourceItem, set_research_provider

R = "/api/v1/research"
BODY = {"topic": "AI document automation for accounting firms", "market": "UK", "time_window_days": 30}


class FakeResearch:
    name = "fake"

    def __init__(self, items=None, error=False):
        self.items, self.error, self.calls = items, error, []

    def search(self, query, market, window_days, constraints):
        self.calls.append((query, market, window_days, constraints))
        if self.error:
            raise ResearchProviderError("upstream 500")
        if self.items is not None:
            return self.items
        return [
            SourceItem("https://news.example/a", "Firms adopt AI", "Example News", datetime(2026, 11, 20, tzinfo=UTC), "Excerpt A", "news"),
            SourceItem("https://stats.example/b", "Survey 2026", "Stats Org", datetime(2026, 11, 21, tzinfo=UTC), "Excerpt B", "statistic"),
        ]


class FakeAI:
    name = "fai"

    def __init__(self, text=None, error=False):
        self.text, self.error, self.prompts = text, error, []

    def complete_json(self, system, user):
        self.prompts.append(user)
        if self.error:
            raise AIProviderError("HTTP 500")
        return AIResult(self.text or json.dumps({
            "summary": "Adoption is rising.",
            "findings": [{"claim": "Firms are adopting AI", "source_indexes": [1]},
                         {"claim": "Made up", "source_indexes": [7]}],
        }), "ai-1", 10, 20)


@pytest.fixture()
def providers():
    res, ai = FakeResearch(), FakeAI()
    set_research_provider(res)
    set_ai_provider(ai)
    yield res, ai
    set_research_provider(None)
    set_ai_provider(None)


def run(client, who, body=BODY):
    r = client.post(R, headers=who.headers_ws, json=body)
    assert r.status_code == 202, r.text
    return r.json()["id"]  # TestClient runs background tasks before returning


def test_not_configured(client, workspace_team):
    r = client.post(R, headers=workspace_team["editor"].headers_ws, json=BODY)
    assert r.status_code == 503 and r.json()["error"]["code"] == "RESEARCH_NOT_CONFIGURED"
    assert client.get(R, headers=workspace_team["editor"].headers_ws).json()["items"] == []


def test_happy_path_evidence_and_separate_analysis(client, workspace_team, providers):
    res, ai = providers
    ed = workspace_team["editor"]
    rid = run(client, ed)
    assert res.calls == [("AI document automation for accounting firms", "UK", 30, None)]
    rep = client.get(f"{R}/{rid}", headers=ed.headers_ws).json()
    assert rep["status"] == "completed" and rep["source_count"] == 2 and rep["completed_at"]
    a = rep["analysis"]
    assert a["ai_generated"] is True and a["status"] == "completed" and a["summary"] == "Adoption is rising."
    assert a["model"] == "ai-1"
    assert len(a["findings"]) == 1 and a["findings"][0]["claim"] == "Firms are adopting AI"  # invented-source finding dropped
    src = client.get(f"{R}/{rid}/sources", headers=ed.headers_ws).json()["items"]
    assert {s["source_url"] for s in src} == {"https://news.example/a", "https://stats.example/b"}
    assert all(s["retrieved_at"] and s["publisher"] and s["excerpt"] for s in src)
    assert a["findings"][0]["source_ids"][0] in {s["id"] for s in src}
    assert "Excerpt A" in ai.prompts[0]


def test_ai_unavailable_still_keeps_sources(client, workspace_team):
    set_research_provider(FakeResearch())
    try:  # AI not configured at all
        rid = run(client, workspace_team["editor"])
    finally:
        set_research_provider(None)
    rep = client.get(f"{R}/{rid}", headers=workspace_team["editor"].headers_ws).json()
    assert rep["status"] == "completed" and rep["source_count"] == 2
    assert rep["analysis"]["status"] == "unavailable" and rep["analysis"]["summary"] is None


@pytest.mark.parametrize("ai", [FakeAI(error=True), FakeAI(text="garbage"), FakeAI(text='{"summary": ""}')])
def test_ai_failures_degrade_gracefully(client, workspace_team, ai):
    set_research_provider(FakeResearch())
    set_ai_provider(ai)
    try:
        rid = run(client, workspace_team["editor"])
    finally:
        set_research_provider(None)
        set_ai_provider(None)
    rep = client.get(f"{R}/{rid}", headers=workspace_team["editor"].headers_ws).json()
    assert rep["status"] == "completed" and rep["analysis"]["status"] == "unavailable" and rep["source_count"] == 2


def test_provider_failure_marks_failed(client, workspace_team):
    set_research_provider(FakeResearch(error=True))
    try:
        rid = run(client, workspace_team["editor"])
    finally:
        set_research_provider(None)
    rep = client.get(f"{R}/{rid}", headers=workspace_team["editor"].headers_ws).json()
    assert rep["status"] == "failed" and rep["error_code"] == "RESEARCH_PROVIDER_ERROR" and rep["analysis"] is None


def test_no_sources_and_bad_sources_filtered(client, workspace_team, providers):
    res, ai = providers
    res.items = [SourceItem("javascript:alert(1)", "x", None, datetime.now(UTC), None)]
    rid = run(client, workspace_team["editor"])
    rep = client.get(f"{R}/{rid}", headers=workspace_team["editor"].headers_ws).json()
    assert rep["status"] == "completed" and rep["source_count"] == 0 and rep["analysis"]["status"] == "no_sources"
    assert ai.prompts == []  # nothing to summarise, so no AI call and nothing invented


def test_job_is_idempotent(client, workspace_team, providers, engine):
    from sqlalchemy.orm import sessionmaker

    from app.services.research_service import run_report

    res, _ = providers
    rid = run(client, workspace_team["editor"])
    assert len(res.calls) == 1
    import uuid

    run_report(sessionmaker(bind=engine, expire_on_commit=False), uuid.UUID(rid))  # redelivery
    assert len(res.calls) == 1
    assert client.get(f"{R}/{rid}", headers=workspace_team["editor"].headers_ws).json()["source_count"] == 2


def test_permissions_and_isolation(client, workspace_team, providers):
    assert client.post(R, headers=workspace_team["viewer"].headers_ws, json=BODY).status_code == 403
    rid = run(client, workspace_team["editor"])
    v, out = workspace_team["viewer"], workspace_team["outsider"]
    assert client.get(f"{R}/{rid}", headers=v.headers_ws).status_code == 200
    assert client.get(f"{R}/{rid}/sources", headers=v.headers_ws).status_code == 200
    for path in (f"{R}/{rid}", f"{R}/{rid}/sources"):
        assert client.get(path, headers=out.headers).status_code == 404
    assert client.post(f"{R}/{rid}/mark-reviewed", headers=out.headers).status_code == 404
    assert client.get(R, headers=out.headers).json()["items"] == []
    assert client.post(f"{R}/{rid}/mark-reviewed", headers=v.headers_ws).status_code == 403


def test_validation_and_listing(client, workspace_team, providers):
    ed = workspace_team["editor"]
    assert client.post(R, headers=ed.headers_ws, json={"topic": "x"}).status_code == 422
    assert client.post(R, headers=ed.headers_ws, json={**BODY, "time_window_days": 0}).status_code == 422
    assert client.post(R, headers=ed.headers_ws, json={**BODY, "constraints": {"x": "y" * 5000}}).status_code == 422
    ids = [run(client, ed) for _ in range(3)]
    items = client.get(f"{R}?limit=2", headers=ed.headers_ws).json()
    assert len(items["items"]) == 2 and items["next_cursor"]
    assert [i["id"] for i in items["items"]] == ids[::-1][:2] and items["items"][0]["source_count"] == 2
    assert len(client.get(f"{R}?status=completed", headers=ed.headers_ws).json()["items"]) == 3
    assert client.get(f"{R}?status=failed", headers=ed.headers_ws).json()["items"] == []


def test_review_gate_brief_and_lead(client, workspace_team, providers):
    ed, adm = workspace_team["editor"], workspace_team["admin"]
    rid = run(client, ed)
    brief = {"platform": "linkedin", "format": "text_post"}
    lead = {"company": "Prospect Ltd", "industry": "Accounting"}
    r = client.post(f"{R}/{rid}/create-content-brief", headers=ed.headers_ws, json=brief)
    assert r.status_code == 409 and r.json()["error"]["code"] == "REPORT_NOT_REVIEWED"
    assert client.post(f"{R}/{rid}/create-lead", headers=adm.headers_ws, json=lead).status_code == 409
    rev = client.post(f"{R}/{rid}/mark-reviewed", headers=ed.headers_ws).json()
    assert rev["reviewed_at"] and rev["reviewed_by"] == ed.user_id
    assert client.post(f"{R}/{rid}/mark-reviewed", headers=ed.headers_ws).json()["reviewed_at"].rstrip("Z") == rev["reviewed_at"].rstrip("Z")  # unchanged

    c = client.post(f"{R}/{rid}/create-content-brief", headers=ed.headers_ws, json=brief)
    assert c.status_code == 201
    cb = c.json()
    assert cb["status"] == "draft" and cb["ai_generated"] is True and cb["metadata"]["research_report_id"] == rid
    assert "AI-generated analysis" in cb["body"] and "https://news.example/a" in cb["body"] and "[1]" in cb["body"]
    assert "Made up" not in cb["body"]

    # editors cannot create leads (leads:manage); admins can
    assert client.post(f"{R}/{rid}/create-lead", headers=ed.headers_ws, json=lead).status_code == 403
    l = client.post(f"{R}/{rid}/create-lead", headers=adm.headers_ws, json=lead)
    assert l.status_code == 201
    assert l.json()["status"] == "researched" and l.json()["research_report_id"] == rid and l.json()["source"] == "research"
    # viewers cannot create briefs
    assert client.post(f"{R}/{rid}/create-content-brief", headers=workspace_team["viewer"].headers_ws, json=brief).status_code == 403
    assert client.post(f"{R}/{rid}/create-content-brief", headers=workspace_team["outsider"].headers, json=brief).status_code == 404


def test_cannot_review_failed_report(client, workspace_team):
    set_research_provider(FakeResearch(error=True))
    try:
        rid = run(client, workspace_team["editor"])
    finally:
        set_research_provider(None)
    r = client.post(f"{R}/{rid}/mark-reviewed", headers=workspace_team["editor"].headers_ws)
    assert r.status_code == 409 and r.json()["error"]["code"] == "REPORT_NOT_READY"
