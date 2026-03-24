from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field


class ImageAsset(BaseModel):
    image_url: str
    title: str | None = None
    alt: str | None = None
    sort: int = 0
    local_path: str | None = None


class DocumentAsset(BaseModel):
    doc_scope: Literal["product", "kit", "kit_component"] = "product"
    component_name: str | None = None
    doc_type: Literal["manual", "installation_manual", "scheme", "cookbook", "other"] = "other"
    title: str
    file_url: str
    file_ext: str | None = None
    file_size_text: str | None = None
    local_path: str | None = None
    sort: int = 0


class SpecItem(BaseModel):
    group_name: str
    spec_name: str
    spec_value: str
    spec_sort: int = 0
    raw_text: str | None = None


class IconFeature(BaseModel):
    title: str
    description: str | None = None
    glossary_url: str | None = None
    icon_url: str | None = None
    image_url: str | None = None
    sort: int = 0


class KitItem(BaseModel):
    child_name: str
    child_url: str | None = None
    child_slug: str | None = None
    child_source_id: str | None = None
    child_price: int | None = None
    child_country: str | None = None
    child_product_key: str | None = None
    sort: int = 0


class ParsedProduct(BaseModel):
    product_key: str
    slug: str | None = None
    source_url: str
    canonical_url: str
    source_id: str | None = None
    product_type: Literal["simple", "kit"] = "simple"
    name: str
    brand: str = "Miele"
    category_path: list[str] = Field(default_factory=list)
    code_store: str | None = None
    article: str | None = None
    article_miele: str | None = None
    article_miele_raw: str | None = None
    country: str | None = None
    country_flag_url: str | None = None
    availability: str | None = None
    price: int | None = None
    old_price: int | None = None
    discount_percent: int | None = None
    price_note: str | None = None
    description_short: str | None = None
    description_full: str | None = None
    description_full_html: str | None = None
    warranty: str | None = None
    raw_title: str | None = None
    parse_status: str = "ok"
    parsed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    video_urls: list[str] = Field(default_factory=list)
    images: list[ImageAsset] = Field(default_factory=list)
    documents: list[DocumentAsset] = Field(default_factory=list)
    specs: list[SpecItem] = Field(default_factory=list)
    icon_features: list[IconFeature] = Field(default_factory=list)
    kit_items: list[KitItem] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

