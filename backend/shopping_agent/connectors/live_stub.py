"""The live-source seam: a connector that exists so Phase A is a config change, not a rewrite.

A live adapter is written against the same ``Connector`` contract and shipped **disabled**. It boots
in the registry, advertises the manifest it *would* honour, and refuses every call with
``ConnectorDisabled`` until two things are true and written down: the client has supplied credentials
(OD-02) and the rights register has an entry for the domain. Refusing out loud is the point — a live
connector that returned an empty page would read as "the market has nothing today".
"""

from __future__ import annotations

from decimal import Decimal
from typing import NoReturn

from .base import (
    CapabilityManifest,
    ConnectorDisabled,
    ConnectorKind,
    ConnectorState,
    FreshnessProfile,
    OfferDetail,
    OfferPage,
    Pagination,
    RateLimit,
    RightsProfile,
)

MANIFEST = CapabilityManifest(
    source_id="live-retailer",
    name="Live retailer (awaiting credentials and a rights entry)",
    kind=ConnectorKind.LIVE,
    fields_available=("title", "brand", "price", "availability", "url"),
    pagination=Pagination(kind="cursor", page_size=50, max_page_size=100, reports_total=False),
    rate_limit=RateLimit(requests_per_minute=60, burst=2, min_interval_ms=1000),
    freshness=FreshnessProfile(critical_ttl_minutes=60, detail_ttl_minutes=240),
    rights=RightsProfile(
        register_id="RR-PENDING",
        terms_uri="https://example.invalid/terms-not-yet-reviewed",
        robots_allowed=True,
        notes="no rights entry yet: the connector is registered disabled on purpose",
    ),
    cost_per_request_usd=Decimal("0"),
    notes="Phase A placeholder; see docs/CONNECTORS.md before enabling",
)

REQUIRED_BEFORE_ENABLE = ("credentials in the environment", "a rights-register entry for the domain")


class LiveStubConnector:
    """Registered, listed, and refusing until the two preconditions are met."""

    def __init__(self, state: ConnectorState = ConnectorState.DISABLED) -> None:
        self._state = state

    @property
    def manifest(self) -> CapabilityManifest:
        return MANIFEST

    @property
    def state(self) -> ConnectorState:
        return self._state

    def _refuse(self) -> NoReturn:
        raise ConnectorDisabled(
            f"{MANIFEST.source_id} needs {' and '.join(REQUIRED_BEFORE_ENABLE)}; it is {self._state.value}"
        )

    def search(self, query: str, *, cursor: str | None = None, page_size: int | None = None) -> OfferPage:
        self._refuse()

    def detail(self, record_id: str) -> OfferDetail:
        self._refuse()

    def close(self) -> None:
        self._state = ConnectorState.DISABLED


__all__ = ["REQUIRED_BEFORE_ENABLE", "LiveStubConnector"]
