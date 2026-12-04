import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class IntegrationOut(BaseModel):
    """Never contains credentials or secret references."""

    id: uuid.UUID
    provider: str
    account_id: str
    display_name: str
    scopes: list[str]
    status: Literal["connected", "action_required", "disconnected"]
    status_reason: str | None
    expires_at: datetime | None
    capabilities: list[str]
    created_at: datetime


class ProviderInfo(BaseModel):
    provider: str
    display_name: str
    capabilities: list[str]
    platforms: list[str]
    connectable: bool = True


class IntegrationList(BaseModel):
    items: list[IntegrationOut]
    providers: list[ProviderInfo]  # only providers that are implemented AND enabled on this server


class ConnectResponse(BaseModel):
    redirect_url: str
