"""Affiliate-feed fixture: one frozen file, offset paging, duplicates left in on purpose.

An affiliate network hands over a file of every variant it has. It is broad and cheap and it is
edited by somebody else, so the same product turns up twice under two row ids, material is blank on
a third of the rows, and a row somebody retired sits on the file until the next export. The connector
reports all of that: collapsing duplicates is dedupe's job (FR-C02) and hiding a blank field is how
a coverage number starts lying.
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

_CAPTURE = "feed/coats.json"

MANIFEST = CapabilityManifest(
    source_id="fixture-feed",
    name="Fixture affiliate feed",
    kind=ConnectorKind.FEED,
    fields_available=(
        "title",
        "brand",
        "category",
        "gtin",
        "mpn",
        "size",
        "colour",
        "material",
        "price",
        "list_price",
        "availability",
        "delivery_cost",
        "returns",
        "image_url",
        "url",
    ),
    detail_supported=False,
    pagination=Pagination(kind="offset", page_size=5, max_page_size=20, reports_total=True),
    rate_limit=RateLimit(requests_per_minute=200, burst=4, min_interval_ms=600),
    freshness=FreshnessProfile(critical_ttl_minutes=60, detail_ttl_minutes=240),
    rights=RightsProfile(
        register_id="RR-FIXTURE-FEED",
        terms_uri="https://fixture-feed.example/terms",
        cache_hours=24,
        notes="frozen capture; no network call is made by this connector",
    ),
    cost_per_request_usd=Decimal("0.0006"),
    notes="one file per export; duplicates and blank attributes are what the file actually said",
)


def _money(payload: Any, field: str) -> Money | None:
    if payload is None:
        return None
    if not isinstance(payload, dict) or "amount" not in payload or "currency" not in payload:
        raise SchemaDrift(f"{field} is not a money object")
    return Money(amount=Decimal(str(payload["amount"])), currency=str(payload["currency"]))


class FeedConnector(FixtureSource):
    """Walks the frozen export with offset cursors, one query at a time."""

    def __init__(
        self,
        *,
        fixtures_root: Path | None = None,
        clock: Callable[[], float] = time.monotonic,
        replay_at: datetime | None = None,
    ) -> None:
        super().__init__(MANIFEST, fixtures_root=fixtures_root, clock=clock)
        self._replay_at = replay_at or utcnow()

    def search(self, query: str, *, cursor: str | None = None, page_size: int | None = None) -> OfferPage:
        row = self._read_json(_CAPTURE)
        items = row.get("items")
        if not isinstance(items, list):
            raise SchemaDrift("feed capture has no items list")
        size = min(page_size or MANIFEST.pagination.page_size, MANIFEST.pagination.max_page_size)
        offset = self._offset(query, cursor)
        self._request()
        matching = [item for item in items if isinstance(item, dict) and item.get("query") == query]
        window = matching[offset : offset + size]
        records = tuple(self._record(item) for item in window)
        next_offset = offset + size
        return OfferPage(
            records=records,
            query=query,
            page_index=offset // size,
            cursor=str(next_offset) if next_offset < len(matching) else None,
            declared_total=len(matching),
            request_id=f"{MANIFEST.source_id}-offset-{offset}",
            pages_remaining=next_offset < len(matching),
        )

    def detail(self, record_id: str) -> OfferDetail:
        raise ConnectorCapabilityError("fixture-feed has no detail endpoint; the manifest says so")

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
            raise SchemaDrift(f"feed cursor is not an offset: {cursor!r}") from exc
        if offset < 0:
            raise SchemaDrift("feed cursor is negative")
        return offset

    def _record(self, item: dict[str, Any]) -> OfferRecord:
        price = _money(item.get("price"), "price")
        if price is None:
            raise SchemaDrift(f"feed row {item.get('record_id')!r} has no price")
        availability = item.get("availability", "unknown")
        if not isinstance(availability, str) or availability not in ("in_stock", "out_of_stock", "preorder"):
            availability = "unknown"
        return OfferRecord(
            record_id=str(item["record_id"]),
            source_id=MANIFEST.source_id,
            url=str(item["url"]),
            title=str(item["title"]),
            price=price,
            observed_at=self._replay_at,
            brand=item.get("brand"),
            category=item.get("category"),
            gtin=item.get("gtin"),
            mpn=item.get("mpn"),
            size=item.get("size"),
            colour=item.get("colour"),
            material=item.get("material"),
            list_price=_money(item.get("list_price"), "list_price"),
            availability=_availability(availability),
            delivery_cost=_money(item.get("delivery_cost"), "delivery_cost"),
            delivery_days=lead_days(item.get("delivery_days")),
            returns=item.get("returns"),
            image_url=item.get("image_url"),
            raw={"row": item.get("record_id")},
        )


def _availability(value: str) -> Availability:
    return "in_stock" if value == "in_stock" else "out_of_stock" if value == "out_of_stock" else (
        "preorder" if value == "preorder" else "unknown"
    )


__all__ = ["MANIFEST", "FeedConnector"]
