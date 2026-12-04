"""Final revalidation and the exact-variant link — the last two facts before a hand-off.

DOC-04 §9 calls the hand-off "the most expensive place to be wrong": the user leaves our surface and
acts on what we said. Two things must therefore be true at the moment the link is offered, not at the
moment the mission started:

* **the price and stock are still the ones we ranked** (AC-11), and
* **the link opens the variant we ranked, not a sibling colour or a size grid** (AC-12).

Neither can be faked. This module re-reads the record's own observation time against the freshness
policy the connector declares. When the observation is inside its TTL it says *current* and the
hand-off may claim it. When it is outside, it says *needs refresh* and the hand-off carries a
refresh-needed label instead of a live claim. It never invents a second observation because it has
no way to take one; taking one is the connector's job, and a build with fixture sources has none.

The link is exact only when the shop's own URL already identifies the variant — an id in the path or
a variant parameter in the query. Otherwise the URL is still offered, with the size and colour named
so the reader selects them, because a link that lies about being pinned is worse than an honest
listing page.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from urllib.parse import parse_qs, urlsplit

from ..connectors.base import OfferRecord
from ..evidence.freshness import Freshness, FreshnessPolicy
from ..models.money import ensure_aware, utcnow

_VARIANT_KEYS = frozenset({"size", "colour", "color", "variant", "variant_id", "sku", "gtin", "mpn"})


class RefreshState(StrEnum):
    """What can honestly be said about a listing's price and stock right now."""

    CURRENT = "current"
    NEEDS_REFRESH = "needs_refresh"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Refresh:
    """One revalidation result. ``can_claim_live`` is the only field a UI may treat as a promise."""

    record_id: str
    state: RefreshState
    checked_at: datetime
    price_age_minutes: int | None
    label: str
    sentence: str

    @property
    def can_claim_live(self) -> bool:
        return self.state is RefreshState.CURRENT


@dataclass(frozen=True)
class VariantLink:
    """The retailer link, whether it pins the variant, and what the reader must still choose."""

    url: str
    exact: bool
    variant: dict[str, str] = field(default_factory=dict)
    note: str = ""


@dataclass(frozen=True)
class Handoff:
    """The whole package: the link, the revalidation, and the notice the page must print."""

    record_id: str
    url: str
    link: VariantLink
    refresh: Refresh
    notice: str

    @property
    def ready(self) -> bool:
        """Ready to hand over: the price was read inside its window. An inexact link is a warning."""
        return self.refresh.can_claim_live

    @property
    def warnings(self) -> tuple[str, ...]:
        rows: list[str] = []
        if not self.refresh.can_claim_live:
            rows.append(self.refresh.sentence)
        if not self.link.exact:
            rows.append(self.link.note)
        return tuple(rows)


def final_refresh(
    record: OfferRecord,
    *,
    now: datetime | None = None,
    policy: FreshnessPolicy | None = None,
) -> Refresh:
    """Re-read the observation against its TTL; never take a new one and call it the same thing."""
    moment = ensure_aware(now or utcnow())
    observed = ensure_aware(record.observed_at)
    price = Freshness.of("price", observed, now=moment, policy=policy)
    minutes = int(price.age.total_seconds() // 60)
    if price.stale:
        return Refresh(
            record_id=record.record_id,
            state=RefreshState.NEEDS_REFRESH,
            checked_at=moment,
            price_age_minutes=minutes,
            label="Refresh needed",
            sentence=(
                f"The price and stock were last read {minutes} minutes ago, past the "
                f"{int(price.ttl.total_seconds() // 60)}-minute limit for a hand-off. "
                "Check them at the shop before paying."
            ),
        )
    return Refresh(
        record_id=record.record_id,
        state=RefreshState.CURRENT,
        checked_at=moment,
        price_age_minutes=minutes,
        label="Current",
        sentence=(
            f"The price and stock were read {minutes} minutes ago, within the "
            f"{int(price.ttl.total_seconds() // 60)}-minute limit."
        ),
    )


def _variant(record: OfferRecord) -> dict[str, str]:
    variant: dict[str, str] = {}
    for name, value in (
        ("size", record.size),
        ("colour", record.colour),
        ("gtin", record.gtin),
        ("mpn", record.mpn),
    ):
        if value:
            variant[name] = value
    return variant


def _url_names_variant(url: str, variant: dict[str, str]) -> bool:
    parts = urlsplit(url)
    query = {key.lower(): values for key, values in parse_qs(parts.query).items()}
    for key in query:
        if key in _VARIANT_KEYS:
            return True
    haystack = f"{parts.path}?{parts.query}".lower()
    return any(value.lower() in haystack for value in variant.values() if len(value) >= 3)


def exact_variant_link(record: OfferRecord) -> VariantLink:
    """Pin the link to the variant only when the shop's URL already does; say so either way."""
    variant = _variant(record)
    if not variant:
        return VariantLink(
            url=record.url,
            exact=False,
            variant=variant,
            note=(
                "The listing states no size, colour, product code, so there is no variant to pin; "
                "the link opens the shop's page as-is."
            ),
        )
    if _url_names_variant(record.url, variant):
        return VariantLink(
            url=record.url,
            exact=True,
            variant=variant,
            note="The shop's link already identifies this variant.",
        )
    wanted = ", ".join(f"{name} {value}" for name, value in variant.items())
    return VariantLink(
        url=record.url,
        exact=False,
        variant=variant,
        note=(
            f"The shop's link opens the listing page: {wanted} still needs choosing there before "
            "adding it to the basket."
        ),
    )


def handoff(record: OfferRecord, *, now: datetime | None = None) -> Handoff:
    """Combine both checks into the package the hand-off screen renders."""
    moment = ensure_aware(now or utcnow())
    link = exact_variant_link(record)
    refresh = final_refresh(record, now=moment)
    parts = [refresh.sentence, link.note]
    if not refresh.can_claim_live:
        parts.append("This hand-off cannot claim the price is live.")
    notice = " ".join(part for part in parts if part)
    return Handoff(record_id=record.record_id, url=link.url, link=link, refresh=refresh, notice=notice)
