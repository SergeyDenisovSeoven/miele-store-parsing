from __future__ import annotations

from collections import Counter

from .models import ParsedProduct


class QACollector:
    def __init__(self) -> None:
        self.total_items = 0
        self.total_simple = 0
        self.total_kit = 0
        self.missing_fields = Counter()
        self.urls_for_manual_check: list[str] = []

    def add(self, product: ParsedProduct) -> None:
        self.total_items += 1
        if product.product_type == "kit":
            self.total_kit += 1
        else:
            self.total_simple += 1
        self._mark_missing(product, "name", product.name)
        self._mark_missing(product, "source_url", product.source_url)
        self._mark_missing(product, "category_path", product.category_path)
        self._mark_missing(product, "identifier", product.code_store or product.article)
        self._mark_missing(product, "images", product.images)
        if product.price is None:
            self.missing_fields["price"] += 1
        if product.product_type == "kit" and not product.kit_items:
            self.missing_fields["kit_items"] += 1
        if product.warnings:
            self.urls_for_manual_check.append(product.source_url)

    def _mark_missing(self, product: ParsedProduct, field_name: str, value) -> None:
        if value:
            return
        self.missing_fields[field_name] += 1

    def as_dict(self) -> dict:
        return {
            "items_total": self.total_items,
            "items_simple": self.total_simple,
            "items_kit": self.total_kit,
            "missing_fields": dict(self.missing_fields),
            "manual_check_urls": self.urls_for_manual_check,
        }

