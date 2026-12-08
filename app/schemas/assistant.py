import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=2000)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    current_route: str | None = Field(default=None, max_length=200)
    history: list[ChatTurn] = Field(default_factory=list, max_length=10)

    @field_validator("message")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("message must not be blank")
        return v


_ROUTE = re.compile(r"^/(?!/)[A-Za-z0-9\-._~/?=&%#]*$")


def safe_route(value: object) -> str | None:
    """An in-app path only: starts with a single '/', no scheme or host. Anything else becomes null."""
    if isinstance(value, str) and len(value) <= 200 and _ROUTE.match(value) and ".." not in value:
        return value
    return None


class ChatResponse(BaseModel):
    reply: str
    steps: list[str] = []
    suggested_route: str | None = None
