import uuid
from datetime import UTC, datetime

import pytest

from app.core.exceptions import AppError
from app.providers.research.base import SourceItem
from app.services import lead_state as ls
from app.services.research_service import clean_sources, parse_analysis


@pytest.mark.parametrize("cur,target,ok", [
    ("new", "researched", True), ("new", "qualified", False), ("new", "won", False),
    ("contacted", "replied", True), ("replied", "qualified", True), ("qualified", "proposal", True),
    ("proposal", "won", True), ("won", "lost", False), ("won", "new", False), ("lost", "new", True),
    ("lost", "won", False),
])
def test_lead_transitions(cur, target, ok):
    if ok:
        ls.ensure_transition(cur, target)
    else:
        with pytest.raises(AppError):
            ls.ensure_transition(cur, target)


def test_every_pipeline_stage_has_rules():
    stages = {"new", "researched", "contact_drafted", "contacted", "replied", "qualified", "proposal", "won", "lost"}
    assert set(ls.ALLOWED_TRANSITIONS) == stages
    assert all(t <= stages for t in ls.ALLOWED_TRANSITIONS.values())


def _src(url, **kw):
    return SourceItem(url=url, title=kw.get("title", "T"), publisher=None,
                      retrieved_at=kw.get("at", datetime.now(UTC)), excerpt=kw.get("excerpt"), evidence_type=kw.get("et", "article"))


def test_clean_sources_filters_and_dedupes():
    raw = [_src("https://a.com/x"), _src("https://a.com/x"), _src("javascript:alert(1)"), _src("ftp://a.com/f"),
           _src("not a url"), _src("http://b.com", et="weird", at=datetime(2026, 1, 1)), _src("https://c.com/" + "x" * 2100)]
    out = clean_sources(raw)
    assert [s.url for s in out] == ["https://a.com/x", "http://b.com"]
    assert out[1].evidence_type == "other" and out[1].retrieved_at.tzinfo is not None


def test_clean_sources_caps_count():
    assert len(clean_sources([_src(f"https://a.com/{i}") for i in range(50)])) == 20


def test_parse_analysis_drops_unsupported_findings():
    ids = [uuid.uuid4(), uuid.uuid4()]
    text = ('{"summary": " Overview ", "findings": ['
            '{"claim": "Backed", "source_indexes": [1, 2, 2]},'
            '{"claim": "Invented source", "source_indexes": [9]},'
            '{"claim": "No source", "source_indexes": []},'
            '{"claim": "Bool index", "source_indexes": [true]},'
            '{"claim": "", "source_indexes": [1]}]}')
    summary, findings = parse_analysis(text, ids)
    assert summary == "Overview"
    assert findings == [{"claim": "Backed", "source_ids": [str(ids[0]), str(ids[1])]}]


@pytest.mark.parametrize("text", ["nope", '{"findings": []}', '{"summary": "  "}', '{"summary": 3}'])
def test_parse_analysis_rejects_bad(text):
    with pytest.raises((ValueError, KeyError, TypeError)):
        parse_analysis(text, [uuid.uuid4()])
