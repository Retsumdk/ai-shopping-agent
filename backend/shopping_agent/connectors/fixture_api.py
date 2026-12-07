"""Marketplace-API fixture: offset paging with a hard page-size cap and one real fault.

The marketplace answers with its own vocabulary (``price.value``, ``stock_status`` in capitals) and
refuses to return more than four rows per call however politely asked. Its second page fails once -
a 503 that a caller must survive by retrying the *same* cursor, which is the only way idempotency can
be demonstrated rather than asserted.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from shopping_agent.models.money import Money, utcnow

from .base import (
    Availability,
    CapabilityManifest,
    ConnectorCapabilityError,
    ConnectorKind,
    ConnectorUnavailable,
    FreshnessProfile,
    OfferDetail,
    OfferPage,
    OfferRecord,
    Pagination,
    RateLimit,
    RightsProfile,
    SchemaDrift,
)
from .fixture_common import FixtureSource, lead_days

_CAPTURE = "api/offers.json"
_STOCK: dict[str, Availability] = {
    "IN_STOCK": "in_stock",
    "OUT_OF_STOCK": "out_of_stock",
    "PREORDER": "preorder",
}

MANIFEST = CapabilityManifest(
    source_id="fixture-api",
    name="Fixture marketplace API",
    kind=ConnectorKind.API,
    fields_available=(
        "title",
        "brand",
        "category",
        "gtin",
        "size",
        "colour",
        "price",
        "availability",
        "delivery_cost",
        "url",
    ),
    detail_supported=False,
    pagination=Pagination(kind="offset", page_size=2, max_page_size=4, reports_total=True),
    rate_limit=RateLimit(requests_per_minute=120, burst=4, min_interval_ms=600),
    freshness=FreshnessProfile(critical_ttl_minutes=30, detail_ttl_minutes=120),
    rights=RightsProfile(
        register_id="RR-FIXTURE-API",
        terms_uri="https://api.fixture-market.example/terms",
        cache_hours=6,
        notes="official partner API shape; frozen capture, no network call",
    ),
    cost_per_request_usd=Decimal("0.0012"),
    notes="no material, returns or image at listing level - a coverage ceiling, not a parsing gap",
)


class ApiConnector(FixtureSource):
    """Offset-paged marketplace search that fails its second page exactly once."""

    def __init__(
        self,
        *,
        fixtures_root: Path | None = None,
        clock: Callable[[], float] = time.monotonic,
        replay_at: datetime | None = None,
    ) -> None:
        super().__init__(MANIFEST, fixtures_root=fixtures_root, clock=clock)
        self._replay_at = replay_at or utcnow()
        self.faults_served = 0

    def search(self, query: str, *, cursor: str | None = None, page_size: int | None = None) -> OfferPage:
        row = self._read_json(_CAPTURE)
        items = row.get("items")
        if not isinstance(items, list):
            raise SchemaDrift("api capture has no items list")
        cap = int(row.get("page_size_cap", MANIFEST.pagination.max_page_size))
        size = min(page_size or MANIFEST.pagination.page_size, cap)
        offset = self._offset(query, cursor)
        request_id = self._request()
        self._maybe_fail(offset, size)
        matching = [item for item in items if isinstance(item, dict) and item.get("query") == query]
        window = matching[offset : offset + size]
        next_offset = offset + size
        return OfferPage(
            records=tuple(self._record(item) for item in window),
            query=query,
            page_index=offset // size,
            cursor=str(next_offset) if next_offset < len(matching) else None,
            declared_total=len(matching),
            request_id=request_id,
            pages_remaining=next_offset < len(matching),
        )

    def detail(self, record_id: str) -> OfferDetail:
        raise ConnectorCapabilityError("fixture-api has no detail endpoint; the manifest says so")

    def _maybe_fail(self, offset: int, size: int) -> None:
        faults = self._read_json(_CAPTURE).get("scripted_faults") or {}
        page_index = offset // size
        fault = faults.get(str(page_index))
        if not isinstance(fault, dict):
            return
        times = int(fault.get("times", 1))
        if self.faults_served < times:
            self.faults_served += 1
            status = int(fault.get("status", 503))
            raise ConnectorUnavailable(f"source answered {status} for offset {offset}; retry the same cursor")

    def _offset(self, query: str, cursor: str | None) -> int:
        if cursor is None:
            return 0
        if ":" in cursor:
            owner, _, value = cursor.partition(":")
            if owner != query:
                raise SchemaDrift(f"cursor belongs to another query: {owner!r}")
            cursor = value
        try:
            offset = int(cursor)
        except ValueError as exc:
            raise SchemaDrift(f"api cursor is not an offset: {cursor!r}") from exc
        return offset

    def _record(self, item: dict[str, Any]) -> OfferRecord:
        price = item.get("price")
        if not isinstance(price, dict) or "value" not in price:
            raise SchemaDrift(f"api item {item.get('id')!r} has no price object")
        shipping = item.get("shipping")
        brand = item.get("brand")
        return OfferRecord(
            record_id=str(item["id"]),
            source_id=MANIFEST.source_id,
            url=str(item["url"]),
            title=str(item["title"]),
            price=Money(amount=Decimal(str(price["value"])), currency=str(price["currency"])),
            observed_at=self._replay_at,
            brand=brand.get("name") if isinstance(brand, dict) else None,
            category=item.get("category"),
            gtin=item.get("gtin"),
            size=item.get("size"),
            colour=item.get("colour"),
            availability=_availability(item.get("stock_status")),
            delivery_cost=(
                Money(amount=Decimal(str(shipping["cost"])), currency=str(shipping["currency"]))
                if isinstance(shipping, dict) and "cost" in shipping
                else None
            ),
            delivery_days=lead_days(shipping.get("days") if isinstance(shipping, dict) else None),
            raw={"api_id": item.get("id")},
        )


def _availability(value: object) -> Availability:
    return _STOCK.get(str(value), "unknown")


__all__ = ["MANIFEST", "ApiConnector"]
