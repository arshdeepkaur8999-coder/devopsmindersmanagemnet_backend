from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from app.core.config import settings
from app.core.exceptions import AppError


class ResearchProviderError(Exception):
    """Source gathering failed. Message must not contain secrets."""


@dataclass
class SourceItem:
    url: str
    title: str
    publisher: str | None
    retrieved_at: datetime
    excerpt: str | None
    evidence_type: str = "other"


class ResearchProvider(Protocol):
    name: str

    def search(self, query: str, market: str | None, window_days: int, constraints: dict | None) -> list[SourceItem]: ...


class MockResearchProvider:
    """Development only. Returns obviously fake example.com sources so nothing is mistaken for evidence."""

    name = "mock"

    def search(self, query, market, window_days, constraints):
        now = datetime.now(UTC)
        return [
            SourceItem(
                url=f"https://example.com/mock-source-{i}",
                title=f"MOCK SOURCE {i} (not real evidence)",
                publisher="example.com",
                retrieved_at=now,
                excerpt=f"Mock excerpt {i} about {query}.",
                evidence_type="article",
            )
            for i in (1, 2)
        ]


_override: ResearchProvider | None = None


def set_research_provider(p: ResearchProvider | None) -> None:
    global _override
    _override = p


def get_research_provider() -> ResearchProvider:
    if _override is not None:
        return _override
    if settings.research_provider == "mock":
        return MockResearchProvider()
    raise AppError("RESEARCH_NOT_CONFIGURED", "No research source provider is configured on this server.", 503)
