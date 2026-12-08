import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator, BaseModel, ConfigDict, Field, HttpUrl, TypeAdapter, computed_field, field_validator, model_validator,
)

from app.schemas.content import ContentDraftResponse, Platform

_url = TypeAdapter(HttpUrl)


def _http_url(v: str) -> str:
    v = v.strip()
    _url.validate_python(v)  # http/https only; the original text is stored unchanged
    return v


Url = Annotated[str, Field(max_length=1000), AfterValidator(_http_url)]
Currency = Annotated[str, Field(pattern=r"^[A-Z]{3}$", description="ISO 4217 code, upper case")]
Price = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]


class ProductCreate(BaseModel):
    sku: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=200)
    category: str = Field(min_length=1, max_length=100)
    price: Price
    original_price: Price | None = None  # MRP; must not be below price
    currency: Currency
    image_url: Url | None = None
    product_url: Url
    description: str = Field(default="", max_length=5000)
    in_stock: bool = True

    @model_validator(mode="after")
    def _mrp(self):
        if self.original_price is not None and self.original_price < self.price:
            raise ValueError("original_price must not be lower than price")
        return self

    @field_validator("sku", "title", "category")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("must not be blank")
        return v


class ProductUpdate(BaseModel):
    sku: str | None = Field(default=None, min_length=1, max_length=100)
    title: str | None = Field(default=None, min_length=1, max_length=200)
    category: str | None = Field(default=None, min_length=1, max_length=100)
    price: Price | None = None
    original_price: Price | None = None  # send null to clear
    currency: Currency | None = None
    image_url: Url | None = None  # send null to clear
    product_url: Url | None = None
    description: str | None = Field(default=None, max_length=5000)
    in_stock: bool | None = None

    @field_validator("sku", "title", "category")
    @classmethod
    def _strip(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip()
        if not v:
            raise ValueError("must not be blank")
        return v


class ProductOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    sku: str
    title: str
    category: str
    price: Decimal  # serialised as a string to avoid float rounding, e.g. "19.99"
    original_price: Decimal | None
    currency: str
    image_url: str | None
    product_url: str
    description: str
    in_stock: bool
    created_at: datetime
    updated_at: datetime

    @computed_field
    @property
    def discount_percent(self) -> float | None:
        """(original_price - price) / original_price * 100, rounded to 2 places; null when there is no discount."""
        if self.original_price is None or self.original_price <= self.price:
            return None
        return float(round((self.original_price - self.price) * 100 / self.original_price, 2))


class CategoryStock(BaseModel):
    category: str
    total: int
    in_stock: int


class ProductSummary(BaseModel):
    total_products: int
    in_stock: int
    out_of_stock: int
    categories: list[CategoryStock]


class CampaignRequest(BaseModel):
    platforms: list[Platform] = Field(default_factory=lambda: ["instagram", "facebook", "linkedin", "website"],
                                      min_length=1, max_length=4)
    tone: str | None = Field(default=None, max_length=100)
    call_to_action: str | None = Field(default=None, max_length=300)

    @field_validator("platforms")
    @classmethod
    def _unique(cls, v):
        if len(set(v)) != len(v):
            raise ValueError("platforms must be unique")
        return v


class CampaignOut(BaseModel):
    product_id: uuid.UUID
    drafts: list[ContentDraftResponse]


EventType = Literal["view", "search", "click", "cart"]
SourcePlatform = Literal["website", "instagram", "facebook", "linkedin"]


class EventTrack(BaseModel):
    visitor_id: str = Field(min_length=1, max_length=100)
    product_id: uuid.UUID | None = None
    event_type: EventType
    source_platform: SourcePlatform = "website"
    metadata: dict[str, Any] | None = None

    @field_validator("metadata")
    @classmethod
    def _size(cls, v):
        import json

        if v is not None and len(json.dumps(v)) > 4096:
            raise ValueError("metadata is too large (max 4 KB).")
        return v


class PixelEventTrack(EventTrack):
    """Public pixel payload. The key identifies the workspace; there is no login."""

    pixel_key: str = Field(min_length=1, max_length=64)


class PixelKeyOut(BaseModel):
    pixel_key: str | None  # null until the first rotate


class EventOut(BaseModel):
    id: uuid.UUID
    created_at: datetime


class TopProduct(BaseModel):
    product_id: uuid.UUID
    title: str
    views: int
    clicks: int
    carts: int
    unique_visitors: int
    intent_score: int  # view=1, click=2, cart=5


class EventSummary(BaseModel):
    period_days: int
    total_events: int
    unique_visitors: int
    by_platform: dict[str, int]
    by_event_type: dict[str, int]
    top_products: list[TopProduct]
