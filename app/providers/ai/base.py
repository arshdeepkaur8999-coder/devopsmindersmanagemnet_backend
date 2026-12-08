import json
import logging
from dataclasses import dataclass
from typing import Protocol

import httpx

from app.core.config import settings
from app.core.exceptions import AppError

log = logging.getLogger(__name__)


class AIProviderError(Exception):
    """Provider call failed (network, HTTP error, malformed envelope). Message must not contain secrets."""


@dataclass
class AIResult:
    text: str
    model: str
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class AIProvider(Protocol):
    name: str

    def complete_json(self, system: str, user: str) -> AIResult: ...


class OpenAIProvider:
    name = "openai"

    def __init__(self, api_key: str, model: str, base_url: str, timeout: float, transport: httpx.BaseTransport | None = None):
        self._key, self._model, self._base, self._timeout, self._transport = api_key, model, base_url, timeout, transport

    def complete_json(self, system: str, user: str) -> AIResult:
        try:
            with httpx.Client(timeout=self._timeout, transport=self._transport) as client:
                resp = client.post(
                    f"{self._base.rstrip('/')}/chat/completions",
                    headers={"Authorization": f"Bearer {self._key}"},
                    json={
                        "model": self._model,
                        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                        "response_format": {"type": "json_object"},
                    },
                )
            resp.raise_for_status()
            data = resp.json()
            usage = data.get("usage") or {}
            return AIResult(
                text=data["choices"][0]["message"]["content"] or "",
                model=data.get("model") or self._model,
                prompt_tokens=usage.get("prompt_tokens"),
                completion_tokens=usage.get("completion_tokens"),
            )
        except httpx.HTTPStatusError as e:
            raise AIProviderError(f"provider returned HTTP {e.response.status_code}") from None
        except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError) as e:
            raise AIProviderError(f"provider call failed: {type(e).__name__}") from None


class MockAIProvider:
    """Deterministic offline provider for development and tests."""

    name = "mock"

    def complete_json(self, system: str, user: str) -> AIResult:
        if "in-app buying and marketing assistant" in system:
            payload = {"reply": "Mock assistant reply.", "steps": ["Open products", "Generate a campaign"],
                       "suggested_route": "/products"}
        elif "Requested platforms:" in user:
            line = next(x for x in user.splitlines() if x.startswith("Requested platforms:"))
            platforms = [p.strip(" .") for p in line.split(":", 1)[1].split(",")]
            payload = {"drafts": [{"platform": p, "title": f"Mock {p} title", "body": f"Mock {p} body."}
                                  for p in platforms]}
        else:
            payload = {"title": "Mock draft title", "body": "Mock generated draft body."}
        return AIResult(text=json.dumps(payload), model="mock-model", prompt_tokens=10, completion_tokens=5)


_override: AIProvider | None = None


def set_ai_provider(provider: AIProvider | None) -> None:
    global _override
    _override = provider


def get_ai_provider() -> AIProvider:
    if _override is not None:
        return _override
    if settings.ai_provider == "mock":
        return MockAIProvider()
    if settings.ai_provider == "openai" and settings.openai_api_key and settings.openai_model:
        return OpenAIProvider(
            settings.openai_api_key, settings.openai_model, settings.openai_base_url, settings.ai_timeout_seconds
        )
    raise AppError("AI_NOT_CONFIGURED", "AI generation is not configured on this server.", 503)
