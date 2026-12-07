"""HTML-page fixture: a listing with JSON-LD, and detail pages that hold what the listing omits.

The listing is the cheap sweep - title, brand, price, availability, five cards, two of which are the
same product. Composition, colour, GTIN, the returns policy and the size-chart image only exist on the
detail page, so the manifest declares them as ``fields_requiring_detail`` and the connector refuses to
invent them at listing time. A source that reports a missing field as missing is the only kind whose
coverage numbers mean anything.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from shopping_agent.models.money import Money, utcnow

from .base import (
    CapabilityManifest,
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
from .fixture_common import FixtureSource

_CAPTURES = "pages/captures.json"
_LD = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.DOTALL)
_IN_STOCK = "https://schema.org/InStock"

MANIFEST = CapabilityManifest(
    source_id="fixture-page",
    name="Fixture department-store pages",
    kind=ConnectorKind.PAGE,
    fields_available=(
        "title",
        "brand",
        "price",
        "availability",
        "url",
        "category",
        "gtin",
        "colour",
        "material",
        "returns",
    ),
    fields_requiring_detail=("gtin", "colour", "material", "returns"),
    detail_supported=True,
    pagination=Pagination(kind="none", page_size=50, max_page_size=50, reports_total=True),
    rate_limit=RateLimit(requests_per_minute=20, burst=2, min_interval_ms=600),
    freshness=FreshnessProfile(critical_ttl_minutes=240, detail_ttl_minutes=1440),
    rights=RightsProfile(
        register_id="RR-FIXTURE-PAGE",
        terms_uri="https://fixture-page.example/terms",
        cache_hours=12,
        robots_allowed=True,
        notes="capture of a page whose robots.txt allows the paths used; structured data only",
    ),
    notes="listing sweep is shallow by design; detail pages carry composition, returns and the chart",
)


class PageConnector(FixtureSource):
    """Reads a listing capture, then one detail capture per product on request."""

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
        if cursor is not None:
            raise SchemaDrift("fixture-page returns one page per listing; there is no cursor")
        capture = self._capture_for(query)
        html = self._read_text(f"pages/{capture['listing']}")
        self._request()
        names = capture.get("details", {})
        records: list[OfferRecord] = []
        for position, entry in enumerate(_listing_entries(html), start=1):
            product = entry.get("item", entry)
            if not isinstance(product, dict):
                raise SchemaDrift("listing entry has no product object")
            url = str(entry.get("url") or "")
            offers = product.get("offers")
            if not isinstance(offers, dict):
                # Some captures' listings are a JS-rendered grid with no offer block; the only
                # honest reading left is to open the card and take its structured data.
                detail_file = str(names.get(url, ""))
                if not detail_file:
                    raise SchemaDrift(f"listing entry {position} has no offer and no detail capture")
                product = _product_json_ld(self._read_text(f"pages/{detail_file}"))
                offers = product.get("offers")
                if not isinstance(offers, dict):
                    raise SchemaDrift(f"detail capture {detail_file} has no offer")
            url = url or str(offers.get("url") or "")
            records.append(
                OfferRecord(
                    record_id=_record_id(names, url, capture["listing"], position),
                    source_id=MANIFEST.source_id,
                    url=url,
                    title=str(product.get("name", "")),
                    price=Money(
                        amount=Decimal(str(offers.get("price", "0"))),
                        currency=str(offers.get("priceCurrency", "USD")),
                    ),
                    observed_at=self._replay_at,
                    brand=_brand(product.get("brand")),
                    category=capture.get("category"),
                    availability="in_stock" if offers.get("availability") == _IN_STOCK else "unknown",
                    delivery_days=_transit_days(offers.get("shippingDetails")),
                    raw={"listing": capture["listing"], "position": position},
                )
            )
        return OfferPage(
            records=tuple(records),
            query=query,
            page_index=0,
            cursor=None,
            declared_total=len(records),
            request_id=f"{MANIFEST.source_id}-{capture['listing']}",
            pages_remaining=False,
        )

    def detail(self, record_id: str) -> OfferDetail:
        capture_file = self._detail_file(record_id)
        html = self._read_text(f"pages/{capture_file}")
        self._request()
        product = _product_json_ld(html)
        offers = product.get("offers")
        if not isinstance(offers, dict):
            raise SchemaDrift(f"detail capture {capture_file} has no offer")
        shipping = offers.get("shippingDetails")
        rate = shipping.get("shippingRate") if isinstance(shipping, dict) else None
        returns = offers.get("hasMerchantReturnPolicy")
        return OfferDetail(
            record_id=record_id,
            source_id=MANIFEST.source_id,
            url=str(offers.get("url", "")),
            observed_at=self._replay_at,
            description=str(product.get("name", "")),
            chart_image_url=_chart_image(html),
            fields={
                "gtin": str(product["gtin13"]) if product.get("gtin13") else None,
                "colour": product.get("color"),
                "material": product.get("material"),
                "returns": (
                    f"{returns.get('merchantReturnDays')} days"
                    if isinstance(returns, dict) and returns.get("merchantReturnDays")
                    else None
                ),
                "delivery_cost": str(rate.get("value")) if isinstance(rate, dict) and "value" in rate else None,
                "delivery_days": str(days) if (days := _transit_days(shipping)) is not None else None,
            },
            extractor={"type": "json-ld", "version": "page-2026.1"},
        )

    def _capture_for(self, query: str) -> dict[str, Any]:
        index = self._read_json(_CAPTURES)
        captures = index.get("captures")
        if not isinstance(captures, list):
            raise SchemaDrift("page capture index has no captures list")
        for capture in captures:
            if isinstance(capture, dict) and capture.get("query") == query:
                return capture
        if not captures:
            raise SchemaDrift("page capture index is empty")
        first = captures[0]
        if not isinstance(first, dict):  # pragma: no cover - guarded above
            raise SchemaDrift("page capture index is malformed")
        return {**first, "query": query, "empty": True}

    def _detail_file(self, record_id: str) -> str:
        index = self._read_json(_CAPTURES)
        for capture in index.get("captures", []):
            details = capture.get("details", {}) if isinstance(capture, dict) else {}
            for url, filename in details.items():
                if record_id in (url, filename, Path(str(filename)).stem):
                    return str(filename)
        if (self._root / "pages" / f"{record_id}.html").exists():
            return f"{record_id}.html"
        raise SchemaDrift(f"no detail capture for {record_id!r}")


def _record_id(names: Any, url: str, listing: str, position: int) -> str:
    """The card's own id: the capture file without its suffix, else the path's stem."""
    mapped = names.get(url) if isinstance(names, dict) else None
    if isinstance(mapped, str) and mapped:
        return Path(mapped).stem
    if url:
        return Path(url.split("?")[0]).stem
    return f"{listing}#{position}"


def _listing_entries(html: str) -> list[dict[str, Any]]:
    for block in _LD.findall(html):
        payload = json.loads(block)
        if isinstance(payload, dict) and payload.get("@type") == "ItemList":
            entries = payload.get("itemListElement")
            if isinstance(entries, list):
                return [e for e in entries if isinstance(e, dict)]
    raise SchemaDrift("listing capture has no ItemList JSON-LD")


def _product_json_ld(html: str) -> dict[str, Any]:
    for block in _LD.findall(html):
        payload = json.loads(block)
        if isinstance(payload, dict) and payload.get("@type") == "Product":
            return payload
    raise SchemaDrift("detail capture has no Product JSON-LD")


def _brand(value: object) -> str | None:
    if isinstance(value, dict):
        name = value.get("name")
        return str(name) if name else None
    return str(value) if value else None


def _transit_days(shipping: object) -> int | None:
    """The transit window the page itself states, in whole days, read at its latest promise.

    ``deliveryTime.transitTime`` is a range ("2-4 days"). A deadline is judged against the last day
    the shop names, because that is the day it has promised. A window in another unit, or no window
    at all, states nothing this engine can count: ``None``, never a guess.
    """
    if not isinstance(shipping, dict):
        return None
    timing = shipping.get("deliveryTime")
    transit = timing.get("transitTime") if isinstance(timing, dict) else None
    if not isinstance(transit, dict) or str(transit.get("unitCode", "")).upper() != "DAY":
        return None
    for key in ("maxValue", "minValue"):
        raw = transit.get(key)
        if isinstance(raw, bool) or not isinstance(raw, int | float | str):
            continue
        try:
            value = int(float(str(raw)))
        except ValueError:
            continue
        if 0 <= value <= 120:
            return value
    return None


def _chart_image(html: str) -> str | None:
    match = re.search(r'<img[^>]+src="([^"]*chart[^"]*)"', html)
    return match.group(1) if match else None


__all__ = ["MANIFEST", "PageConnector"]
