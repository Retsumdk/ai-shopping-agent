"""The deterministic prefilter: the cheapest place a wrong option dies, and it keeps the receipt.

Two things this module refuses to do: drop an option on a preferred wish (a preference that removes
options is a mandatory rule wearing the wrong label), and treat a fact a source did not state as a
fact it contradicted. A mandatory criterion the listing cannot answer leaves the option alive and
flagged ``unknown`` — enrichment may still fill it, and a label saying so is not a defect.

Out-of-stock listings are dropped here because the mission cannot hand off a listing nobody can buy;
that is reported like any other rejection, with the field it came from, so the funnel counts add up.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from ..connectors.base import OfferRecord
from ..models.entities import Criterion, Priority
from ..normalize.currency import RateTable
from ..selection import Assessment, Outcome, assess, describe

_DROPPING = frozenset({Priority.MANDATORY, Priority.EXCLUSION})
_OUT_OF_STOCK = "out_of_stock"


@dataclass(frozen=True)
class Flag:
    """A kept option and the fact about it this pass could not settle."""

    record_id: str
    source_id: str
    field: str
    outcome: Outcome
    reason: str


@dataclass(frozen=True)
class Rejection:
    """Why one listing left the funnel. Kept in full because a cost that is not counted is a guess."""

    record_id: str
    source_id: str
    title: str
    field: str
    reason: str


@dataclass(frozen=True)
class FilterResult:
    seen: int
    kept: tuple[OfferRecord, ...]
    rejected: tuple[Rejection, ...]
    unknown: tuple[Flag, ...]
    weakened: tuple[Flag, ...]

    @property
    def dropped(self) -> int:
        return len(self.rejected)

    @property
    def kept_by_source(self) -> Mapping[str, int]:
        counts: dict[str, int] = {}
        for record in self.kept:
            counts[record.source_id] = counts.get(record.source_id, 0) + 1
        return dict(sorted(counts.items()))

    @property
    def drops_by_field(self) -> Mapping[str, int]:
        counts: dict[str, int] = {}
        for rejection in self.rejected:
            counts[rejection.field] = counts.get(rejection.field, 0) + 1
        return dict(sorted(counts.items()))

    def unknown_for(self, record_id: str) -> tuple[str, ...]:
        """The mandatory facts one kept listing does not state, in board order."""
        return tuple(flag.field for flag in self.unknown if flag.record_id == record_id)


#: How firmly a shop's stated lead time answers a deadline. A published delivery window is a stated
#: estimate rather than a promise - above the gate's 0.60 confidence floor, short of certainty.
_DELIVERY_CONFIDENCE = 0.85


def facts_of(record: OfferRecord, *, on: date | None = None) -> dict[str, object]:
    """The fact set one listing states, in the vocabulary :func:`selection.assess` reads.

    Nothing is inferred here: a field the source left blank stays ``None`` and becomes ``UNKNOWN``
    at the criterion, which is the difference between "no wool" and "no composition stated".

    The one piece of arithmetic is the delivery date. A shop that states a lead time ("arrives in
    three days") has stated when the parcel would reach the reader, counted from the day the reader
    asks - so the date is derived here with the duration it came from carried beside it, and a source
    that states neither a date nor a lead time keeps ``None``, which is still ``UNKNOWN``.
    """
    moment = on or date.today()
    stated_days = record.delivery_days
    arrives = (moment + timedelta(days=stated_days)).isoformat() if stated_days is not None else None
    return {
        "record_id": record.record_id,
        "source_id": record.source_id,
        "title": record.title,
        "brand": record.brand,
        "category": record.category,
        "size": record.size,
        "colour": record.colour,
        "material": record.material,
        "price_amount": record.price.amount,
        "price_currency": record.price.currency,
        "list_price_amount": record.list_price.amount if record.list_price is not None else None,
        "availability": record.availability,
        "delivery_cost": record.delivery_cost.amount if record.delivery_cost is not None else None,
        "returns": record.returns,
        "image": record.image_url,
        "chart_image": record.chart_image_url,
        "condition": None,
        "delivery_days": stated_days,
        "delivery_date": arrives,
        "delivery_confidence": _DELIVERY_CONFIDENCE if arrives else None,
    }


def _assessment(
    criterion: Criterion,
    facts: Mapping[str, object],
    rates: RateTable | None,
    category: str | None,
    allow_illustrative: bool,
    today: date | None,
) -> Assessment:
    return assess(
        criterion,
        facts,
        rates=rates,
        category=category,
        allow_illustrative=allow_illustrative,
        today=today,
    )


def prefilter(
    records: Iterable[OfferRecord],
    criteria: Sequence[Criterion],
    *,
    rates: RateTable | None = None,
    category: str | None = None,
    allow_illustrative: bool = False,
    today: date | None = None,
    drop_out_of_stock: bool = True,
) -> FilterResult:
    """Apply the board's hard rules to every listing and keep the reasons for the ones that go."""
    unique = {record.record_id: record for record in records}
    ordered = sorted(unique.values(), key=lambda record: (record.source_id, record.record_id))
    rules = [criterion for criterion in criteria if criterion.priority is not Priority.DELEGATED]
    kept: list[OfferRecord] = []
    rejected: list[Rejection] = []
    unknown: list[Flag] = []
    weakened: list[Flag] = []
    for record in ordered:
        facts = facts_of(record, on=today)
        if drop_out_of_stock and record.availability == _OUT_OF_STOCK:
            rejected.append(
                Rejection(
                    record_id=record.record_id,
                    source_id=record.source_id,
                    title=record.title,
                    field="availability",
                    reason="out of stock at the source, so it cannot be handed off",
                )
            )
            continue
        decisive: Rejection | None = None
        for criterion in rules:
            verdict = _assessment(criterion, facts, rates, category, allow_illustrative, today)
            if verdict.outcome is Outcome.FAIL and criterion.priority in _DROPPING:
                decisive = Rejection(
                    record_id=record.record_id,
                    source_id=record.source_id,
                    title=record.title,
                    field=criterion.field,
                    reason=f"{describe(criterion)}: {verdict.reason}",
                )
                break
            if verdict.outcome is Outcome.FAIL:
                weakened.append(
                    Flag(
                        record_id=record.record_id,
                        source_id=record.source_id,
                        field=criterion.field,
                        outcome=Outcome.FAIL,
                        reason=f"{describe(criterion)}: {verdict.reason}",
                    )
                )
            elif verdict.outcome is Outcome.UNKNOWN and criterion.priority in _DROPPING:
                unknown.append(
                    Flag(
                        record_id=record.record_id,
                        source_id=record.source_id,
                        field=criterion.field,
                        outcome=Outcome.UNKNOWN,
                        reason=f"{describe(criterion)}: {verdict.reason}",
                    )
                )
        if decisive is not None:
            rejected.append(decisive)
        else:
            kept.append(record)
    return FilterResult(
        seen=len(ordered),
        kept=tuple(kept),
        rejected=tuple(rejected),
        unknown=tuple(unknown),
        weakened=tuple(weakened),
    )


def mandatory_unknown_share(result: FilterResult, criteria: Sequence[Criterion]) -> Decimal:
    """How much of the kept set is still unverified on a mandatory line — the enrichment case."""
    mandatory = [criterion.field for criterion in criteria if criterion.priority is Priority.MANDATORY]
    if not result.kept or not mandatory:
        return Decimal("0")
    flagged = sum(1 for record in result.kept if result.unknown_for(record.record_id))
    return (Decimal(flagged) / Decimal(len(result.kept))).quantize(Decimal("0.01"))
