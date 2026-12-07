"""The connector contract (DOC-03 §5): manifest, rights profile, offer records, lifecycle errors.

A connector is the only place that talks to a retailer. Everything downstream — normalisation,
dedupe, funnel, evidence, ranking — reads :class:`OfferRecord` objects and nothing else, which is
why a source can be swapped, degraded or switched off without touching the engine (AC-05).

Two rules are encoded here rather than trusted to each connector:

* **The manifest is a promise.** A connector declares what it can supply; certification checks the
  behaviour against the declaration (a field that is promised must arrive, a capability that is
  denied must raise), so "attribute coverage" in the PoC report is measured against the promise
  instead of being discovered in production.
* **Missing data is carried, never invented.** Every field a source does not publish is ``None``
  and counted; a connector that fills a gap with a guess would poison the evidence classes in
  DOC-04 §1. Duplicate offers are likewise surfaced, not collapsed — dedupe belongs to
  ``normalize.dedupe`` where it can be counted (FR-C02, AC-04).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..models.money import Money, ensure_aware

Availability = Literal["in_stock", "out_of_stock", "preorder", "unknown"]

REQUIRED_FIELDS: tuple[str, ...] = (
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
)


class ConnectorKind(StrEnum):
    FEED = "feed"
    API = "api"
    PAGE = "page"
    LIVE = "live"


class ConnectorState(StrEnum):
    ENABLED = "enabled"
    DEGRADED = "degraded"
    DISABLED = "disabled"


class ConnectorError(Exception):
    """Base class for every connector failure the engine is expected to handle."""


class ConnectorUnavailable(ConnectorError):
    """The source did not answer (timeout, 5xx, dropped connection). Safe to retry once."""


class RateLimited(ConnectorError):
    """The source asked us to slow down. ``retry_after_ms`` is what it told us, else our interval."""

    def __init__(self, retry_after_ms: int, message: str = "source rate limit reached") -> None:
        super().__init__(message)
        self.retry_after_ms = retry_after_ms


class ConnectorCapabilityError(ConnectorError):
    """A capability the manifest denies was called. Never a silent empty result."""


class ConnectorDisabled(ConnectorError):
    """The rights register or the operator switched this source off."""


class SchemaDrift(ConnectorError):
    """The source answered with a shape we do not recognise — stop, do not guess."""


class RightsProfile(BaseModel):
    """What we are allowed to do with this source (OD-02 rights register)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    register_id: str
    terms_uri: str
    redisplay_allowed: bool = True
    cache_hours: int = Field(default=24, ge=0)
    robots_allowed: bool = True
    notes: str = ""

    @field_validator("register_id", "terms_uri")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("a rights profile needs a register id and a terms uri")
        return value


class FreshnessProfile(BaseModel):
    """Per-field TTLs. A price older than ``critical_ttl_minutes`` is *Refresh needed*, not a price."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    critical_ttl_minutes: int = Field(gt=0)
    detail_ttl_minutes: int = Field(gt=0)
    max_clock_skew_minutes: int = Field(default=5, ge=0)

    @model_validator(mode="after")
    def _detail_not_shorter_than_critical(self) -> FreshnessProfile:
        if self.detail_ttl_minutes < self.critical_ttl_minutes:
            raise ValueError("detail_ttl_minutes cannot be shorter than critical_ttl_minutes")
        return self


class RateLimit(BaseModel):
    """The source's published limits, in the units we enforce them."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    requests_per_minute: int = Field(gt=0)
    burst: int = Field(ge=1)
    min_interval_ms: int = Field(ge=0)


class Pagination(BaseModel):
    """How the source pages, and whether it tells us how much exists (silent truncation, D-01)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["none", "offset", "cursor"]
    page_size: int = Field(gt=0)
    max_page_size: int = Field(gt=0)
    reports_total: bool = False

    @model_validator(mode="after")
    def _max_not_smaller(self) -> Pagination:
        if self.max_page_size < self.page_size:
            raise ValueError("max_page_size cannot be smaller than page_size")
        return self


class CapabilityManifest(BaseModel):
    """What a source can supply, how fast, how fresh and under what rights."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source_id: str
    name: str
    kind: ConnectorKind
    fields_available: tuple[str, ...]
    fields_requiring_detail: tuple[str, ...] = ()
    detail_supported: bool = False
    surfaces_duplicates: bool = True
    pagination: Pagination
    rate_limit: RateLimit
    freshness: FreshnessProfile
    rights: RightsProfile
    cost_per_request_usd: Decimal = Field(default=Decimal("0"), ge=0)
    cost_per_1k_offers_usd: Decimal = Field(default=Decimal("0"), ge=0)
    notes: str = ""

    @field_validator("source_id", "name")
    @classmethod
    def _identified(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("a manifest needs a source id and a name")
        return value

    @field_validator("fields_available")
    @classmethod
    def _known_fields(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        unknown = sorted(set(value) - set(REQUIRED_FIELDS))
        if unknown:
            raise ValueError(f"fields_available names fields the contract does not define: {unknown}")
        return tuple(f for f in REQUIRED_FIELDS if f in value)

    @model_validator(mode="after")
    def _promised_fields_are_reachable(self) -> CapabilityManifest:
        for field in ("title", "price", "url"):
            if field not in self.fields_available:
                raise ValueError(f"every source must supply {field}")
        if self.fields_requiring_detail and not self.detail_supported:
            raise ValueError("fields_requiring_detail needs detail_supported")
        missing_from_available = sorted(set(self.fields_requiring_detail) - set(self.fields_available))
        if missing_from_available:
            raise ValueError(f"fields_requiring_detail must also be available: {missing_from_available}")
        if self.kind is ConnectorKind.PAGE and not self.rights.robots_allowed:
            raise ValueError("a page source that robots.txt forbids must not be registered")
        return self

    def supports(self, field: str) -> bool:
        return field in self.fields_available

    def missing_fields(self) -> tuple[str, ...]:
        """The DOC-03 required fields this source cannot supply at all (a coverage ceiling)."""
        return tuple(f for f in REQUIRED_FIELDS if f not in self.fields_available)


class OfferRecord(BaseModel):
    """One offer as the source stated it. Nothing is normalised beyond shape and units-of-fact.

    ``delivery_cost`` and ``list_price`` are optional because plenty of feeds omit them; the
    missing-data policy lives in ranking, not here.

    ``delivery_days`` is a lead time the shop itself stated, in whole days ("arrives in 3"). It stays
    a duration here on purpose: the calendar date it implies depends on the day the reader asks, so
    it is derived where the deadline is compared, and a source that states nothing stays ``None``.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    record_id: str
    source_id: str
    url: str
    title: str
    price: Money
    observed_at: datetime
    brand: str | None = None
    category: str | None = None
    gtin: str | None = None
    mpn: str | None = None
    size: str | None = None
    colour: str | None = None
    material: str | None = None
    list_price: Money | None = None
    availability: Availability = "unknown"
    delivery_cost: Money | None = None
    delivery_days: int | None = Field(default=None, ge=0, le=120)
    returns: str | None = None
    image_url: str | None = None
    chart_image_url: str | None = None
    raw: dict[str, Any] = Field(default_factory=dict)

    @field_validator("record_id", "source_id", "title")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("record_id, source_id and title must not be blank")
        return value

    @field_validator("url")
    @classmethod
    def _absolute_http(cls, value: str) -> str:
        if not value.startswith(("https://", "http://")):
            raise ValueError(f"offer url must be absolute http(s): {value!r}")
        return value

    @field_validator("observed_at", mode="after")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        return ensure_aware(value)

    def identity_keys(self) -> tuple[str, ...]:
        """Keys dedupe may collapse on, strongest first (FR-C02). Never a guess."""
        keys = [f"gtin:{self.gtin}" if self.gtin else "", f"mpn:{self.mpn}" if self.mpn else "", f"url:{self.url}"]
        return tuple(k for k in keys if k)


class OfferDetail(BaseModel):
    """A detail-page reading: the fields the listing did not carry, plus its extraction provenance."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    record_id: str
    source_id: str
    url: str
    observed_at: datetime
    description: str | None = None
    chart_image_url: str | None = None
    fields: dict[str, str | None] = Field(default_factory=dict)
    extractor: dict[str, str] = Field(default_factory=dict)

    @field_validator("observed_at", mode="after")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        return ensure_aware(value)


class OfferPage(BaseModel):
    """One page of a query, with the cursor that continues it and the total the source declared."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    records: tuple[OfferRecord, ...]
    query: str
    page_index: int = Field(ge=0)
    cursor: str | None = None
    declared_total: int | None = None
    request_id: str
    pages_remaining: bool = False


@runtime_checkable
class Connector(Protocol):
    """What every source must implement. Stateless calls: the cursor is the whole position."""

    @property
    def manifest(self) -> CapabilityManifest: ...

    def search(self, query: str, *, cursor: str | None = None, page_size: int | None = None) -> OfferPage: ...

    def detail(self, record_id: str) -> OfferDetail: ...

    def close(self) -> None: ...
