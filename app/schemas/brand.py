import uuid
from datetime import datetime

from pydantic import BaseModel, Field, HttpUrl, field_validator


class BrandProfileIn(BaseModel):
    logo_asset_id: uuid.UUID | None = None
    website: HttpUrl | None = None
    services: list[str] = Field(default_factory=list, max_length=30)
    audience: str | None = Field(default=None, max_length=500)
    tone: str | None = Field(default=None, max_length=200)
    default_cta: str | None = Field(default=None, max_length=300)
    brand_guidelines: str | None = Field(default=None, max_length=5000)

    @field_validator("services")
    @classmethod
    def _services(cls, v):
        if any(not s.strip() or len(s) > 100 for s in v):
            raise ValueError("Each service must be 1-100 characters.")
        return [s.strip() for s in v]


class BrandProfileOut(BaseModel):
    id: uuid.UUID | None = None  # null until the workspace saves a profile
    logo_asset_id: uuid.UUID | None = None
    logo_url: str | None = None  # public https URL of the uploaded logo, resolved from logo_asset_id
    website: str | None = None
    services: list[str] = []
    audience: str | None = None
    tone: str | None = None
    default_cta: str | None = None
    brand_guidelines: str | None = None
    updated_at: datetime | None = None
