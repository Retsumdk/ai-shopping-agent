"""Market statistics that can be reproduced from the stored sample (FR-C03-C05, AC-04, AC-05).

Four rules hold this module together:

* it never fetches anything. It reads :class:`SampleItem` objects that the funnel already retrieved,
  so the import contract can forbid a connector here and a statistic can be recomputed offline;
* duplicate listings cannot move a number. ``variants`` counts distinct identity keys and every
  price/coverage figure is computed per variant, with the raw offer count shown beside it;
* every figure is labelled. A price is quoted in one currency, over a named window, from a named
  set of shops, with the missing rate next to it - and when the sample is below the configured
  floor the overview refuses to read as a market and says which floor it missed;
* the same input produces the same digest. Items are sorted before they are read, money is
  quantised to cents, and ``inputs`` records the observation ids and the requirement version, which
  is what "reproducible" has to mean if it is going to be checkable.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from ..flat import FlatError, read_flat
from ..models.entities import Criterion
from ..models.money import Money, ensure_aware
from ..normalize.currency import RateTable
from ..selection import Outcome, assess

CENT = Decimal("0.01")
DEFAULT_FLOOR_PATH = Path(__file__).resolve().parents[1] / "data" / "config" / "coverage.yaml"
ATTRIBUTES = ("size", "colour", "material", "returns", "image", "delivery_cost")
BUCKETS = (
    ("lowest", Decimal("0")),
    ("p10", Decimal("0.10")),
    ("p25", Decimal("0.25")),
    ("median", Decimal("0.50")),
    ("p75", Decimal("0.75")),
    ("p90", Decimal("0.90")),
    ("highest", Decimal("1")),
)


class FloorError(ValueError):
    """A coverage floor the loader refuses."""


class CoverageFloor(BaseModel):
    """The line below which a sample is too thin to describe as a market."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: str
    min_variants: int = Field(ge=1)
    min_sources: int = Field(ge=1)
    max_missing_rate: float = Field(gt=0.0, le=1.0)


@dataclass(frozen=True)
class SampleItem:
    """One distinct variant, as the funnel stored it: facts only, no way back to the network."""

    record_id: str
    source_id: str
    identity_key: str
    title: str
    observed_at: datetime
    facts: Mapping[str, object] = field(default_factory=dict)

    @property
    def price(self) -> Money | None:
        amount, currency = self.facts.get("price_amount"), self.facts.get("price_currency")
        if amount is None or currency is None:
            return None
        try:
            return Money(amount=Decimal(str(amount)), currency=str(currency))
        except ValueError:
            return None


@dataclass(frozen=True)
class Coverage:
    """Which shops the plan asked, which answered, and which failed (AC-05)."""

    sources_asked: tuple[str, ...]
    sources_ok: tuple[str, ...]
    failures: tuple[tuple[str, str], ...] = ()

    @property
    def failed(self) -> tuple[str, ...]:
        return tuple(source for source, _ in self.failures)

    @property
    def reduced(self) -> bool:
        return bool(self.failures)

    @property
    def note(self) -> str:
        asked, answered = len(self.sources_asked), len(self.sources_ok)
        if not self.failures:
            return f"{answered} of {asked} shops answered; coverage is complete"
        names = ", ".join(sorted(self.failed))
        return (
            f"{answered} of {asked} shops answered; {names} failed, so this is a narrower sample "
            "than the plan asked for and can be retried"
        )


@dataclass(frozen=True)
class MarketSample:
    """Everything the overview is allowed to read: the deduplicated items and the run's coverage."""

    items: tuple[SampleItem, ...]
    records_seen: int
    coverage: Coverage
    requirement_version: str = "unversioned"
    config_version: str = "unversioned"

    @property
    def duplicates(self) -> int:
        return max(0, self.records_seen - len(self.items))


@dataclass(frozen=True)
class PriceSummary:
    currency: str
    variants: int
    lowest: Decimal
    p10: Decimal
    p25: Decimal
    median: Decimal
    p75: Decimal
    p90: Decimal
    highest: Decimal

    @property
    def iqr(self) -> Decimal:
        return (self.p75 - self.p25).quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class MissingRate:
    field: str
    present: int
    total: int

    @property
    def rate(self) -> float:
        return 1 - (self.present / self.total) if self.total else 1.0

    @property
    def label(self) -> str:
        return f"{self.field} missing on {round(self.rate * 100)}% of {self.total} variants"


@dataclass(frozen=True)
class TradeOff:
    """What one restrictive criterion costs, holding every other criterion constant (FR-C04)."""

    field: str
    rule: str
    without: int
    with_criterion: int
    unknown: int
    currency: str
    median_without: Decimal | None = None
    median_with: Decimal | None = None

    @property
    def lost(self) -> int:
        """Options not *shown* to meet the rule: a fail and an unstated fact both count here."""
        return self.without - self.with_criterion

    @property
    def median_delta(self) -> Decimal | None:
        if self.median_with is None or self.median_without is None:
            return None
        return (self.median_with - self.median_without).quantize(CENT, rounding=ROUND_HALF_UP)

    @property
    def label(self) -> str:
        if self.without == 0:
            return f"{self.rule}: the sample holds no options to compare"
        if self.with_criterion == 0 and self.unknown == self.without:
            return f"none of the {self.without} options states enough to check {self.rule}"
        if self.with_criterion == 0:
            return f"nothing in the sample meets {self.rule}"
        if self.lost == 0:
            return f"{self.rule} costs nothing: all {self.without} options meet it"
        share = round(100 * self.lost / self.without)
        text = f"{self.rule} removes {self.lost} of {self.without} options ({share}%)"
        if self.unknown:
            text += f"; {self.unknown} could not be checked"
        return text


@dataclass(frozen=True)
class MarketOverview:
    """One labelled reading of the sample, with the inputs that reproduce it."""

    label: str
    variants: int
    offers: int
    duplicates: int
    sources: int
    brands: int
    window_from: datetime | None
    window_to: datetime | None
    prices: tuple[PriceSummary, ...]
    missing: tuple[MissingRate, ...]
    availability: Mapping[str, int]
    tradeoffs: tuple[TradeOff, ...]
    coverage: Coverage
    sufficient: bool
    reasons: tuple[str, ...]
    record_ids: tuple[str, ...]
    requirement_version: str
    config_version: str
    digest: str = ""
    tradeoff_basis: int = 0

    @property
    def refusal(self) -> str | None:
        if self.sufficient:
            return None
        return "the sample is too thin to describe a market: " + "; ".join(self.reasons)

    @property
    def window_hours(self) -> float:
        if self.window_from is None or self.window_to is None:
            return 0.0
        return round((self.window_to - self.window_from).total_seconds() / 3600, 2)

    def price_for(self, currency: str) -> PriceSummary | None:
        code = currency.strip().upper()
        return next((summary for summary in self.prices if summary.currency == code), None)


def _quantile(ordered: Sequence[Decimal], q: Decimal) -> Decimal:
    if not ordered:
        raise ValueError("no values to summarise")
    if len(ordered) == 1:
        return ordered[0].quantize(CENT, rounding=ROUND_HALF_UP)
    position = (len(ordered) - 1) * float(q)
    lower, upper = math.floor(position), math.ceil(position)
    if lower == upper:
        return ordered[lower].quantize(CENT, rounding=ROUND_HALF_UP)
    fraction = Decimal(str(position - lower))
    value = ordered[lower] + (ordered[upper] - ordered[lower]) * fraction
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _summarise(amounts: Sequence[Decimal], currency: str) -> PriceSummary:
    ordered = sorted(amounts)
    return PriceSummary(
        currency=currency,
        variants=len(ordered),
        lowest=_quantile(ordered, Decimal("0")),
        p10=_quantile(ordered, Decimal("0.10")),
        p25=_quantile(ordered, Decimal("0.25")),
        median=_quantile(ordered, Decimal("0.50")),
        p75=_quantile(ordered, Decimal("0.75")),
        p90=_quantile(ordered, Decimal("0.90")),
        highest=_quantile(ordered, Decimal("1")),
    )


_NOT_A_FACT = frozenset({"priority", "use_case"})


def _collapse(items: Sequence[SampleItem]) -> tuple[SampleItem, ...]:
    """One item per identity key. A repeated variant keeps its cheapest listing in that currency.

    The funnel already hands one item per variant, but a statistic that trusted its caller to have
    deduplicated would be one wiring mistake away from counting a variant twice (AC-04).
    """
    by_key: dict[str, SampleItem] = {}
    for item in sorted(items, key=lambda entry: entry.record_id):
        kept = by_key.get(item.identity_key)
        if kept is None:
            by_key[item.identity_key] = item
            continue
        price, other = item.price, kept.price
        if (
            price is not None
            and other is not None
            and price.currency == other.currency
            and price.amount < other.amount
        ):
            by_key[item.identity_key] = item
    return tuple(by_key.values())


def price_summaries(items: Iterable[SampleItem]) -> tuple[PriceSummary, ...]:
    """One summary per currency. Prices are never averaged across currencies (D-41)."""
    grouped: dict[str, list[Decimal]] = {}
    for item in items:
        price = item.price
        if price is None:
            continue
        grouped.setdefault(price.currency, []).append(price.amount)
    return tuple(_summarise(grouped[code], code) for code in sorted(grouped))


def stated(value: object) -> bool:
    """A fact is present when the source said something; zero is a statement, blank is not."""
    return value is not None and value != ""


def missing_rates(items: Sequence[SampleItem], attributes: Sequence[str] = ATTRIBUTES) -> tuple[MissingRate, ...]:
    total = len(items)
    return tuple(
        MissingRate(field=name, present=sum(1 for item in items if stated(item.facts.get(name))), total=total)
        for name in attributes
    )


def _median_price(items: Sequence[SampleItem], currency: str) -> Decimal | None:
    amounts = [price.amount for item in items if (price := item.price) is not None and price.currency == currency]
    if not amounts:
        return None
    return _quantile(sorted(amounts), Decimal("0.50"))


def with_without(
    items: Sequence[SampleItem],
    criteria: Sequence[Criterion],
    *,
    rates: RateTable | None = None,
    category: str | None = None,
    allow_illustrative: bool = False,
) -> tuple[TradeOff, ...]:
    """Each restrictive criterion measured against the whole sample, everything else held still."""
    rules = [criterion for criterion in criteria if criterion.field not in _NOT_A_FACT]
    prefixes = sorted({item.price.currency for item in items if item.price is not None})
    currency = prefixes[0] if prefixes else "USD"
    without = len(items)
    out: list[TradeOff] = []
    for criterion in rules:
        passed, unknown = 0, 0
        survivors: list[SampleItem] = []
        for item in items:
            verdict = assess(
                criterion,
                item.facts,
                rates=rates,
                category=category,
                allow_illustrative=allow_illustrative,
            )
            if verdict.outcome is Outcome.PASS:
                passed += 1
                survivors.append(item)
            elif verdict.outcome is Outcome.UNKNOWN:
                unknown += 1
        out.append(
            TradeOff(
                field=criterion.field,
                rule=_rule(criterion),
                without=without,
                with_criterion=passed,
                unknown=unknown,
                currency=currency,
                median_without=_median_price(items, currency),
                median_with=_median_price(survivors, currency),
            )
        )
    return tuple(out)


def _rule(criterion: Criterion) -> str:
    value = criterion.value
    if isinstance(value, tuple):
        value = ", ".join(str(item) for item in value)
    unit = f" {criterion.unit}" if criterion.unit else ""
    return f"{criterion.field} {criterion.operator} {value}{unit}".strip()


def _window(items: Sequence[SampleItem]) -> tuple[datetime | None, datetime | None]:
    if not items:
        return None, None
    moments = [ensure_aware(item.observed_at) for item in items]
    return min(moments), max(moments)


def _digest(payload: Mapping[str, object]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


def _label(
    variants: int, offers: int, sources: int, window_from: datetime | None, window_to: datetime | None
) -> str:
    shops = "1 shop" if sources == 1 else f"{sources} shops"
    if window_from is None or window_to is None:
        return f"{offers} offers from {shops}, {variants} distinct variants, no observation time recorded"
    return (
        f"{offers} offers from {shops}, {variants} distinct variants, "
        f"observed {window_from.strftime('%Y-%m-%d %H:%M')}–{window_to.strftime('%H:%M')} UTC"
    )


def market_overview(
    sample: MarketSample,
    *,
    floor: CoverageFloor,
    criteria: Sequence[Criterion] = (),
    rates: RateTable | None = None,
    category: str | None = None,
    allow_illustrative: bool = False,
    baseline: Sequence[SampleItem] | None = None,
) -> MarketOverview:
    """Read the sample once. Order of input does not change a number or the digest.

    ``baseline`` is the set the trade-offs are measured against: the retrieved variants *before* the
    hard prefilter. Measured against the kept set instead, every delta would read zero by
    construction, because the kept set is the one that already satisfies the rules.
    """
    items = tuple(sorted(_collapse(sample.items), key=lambda item: item.record_id))
    prices = price_summaries(items)
    missing = missing_rates(items)
    availability: dict[str, int] = {}
    for item in items:
        state = str(item.facts.get("availability") or "unknown")
        availability[state] = availability.get(state, 0) + 1
    brands = {str(item.facts.get("brand") or f"unknown:{item.source_id}").casefold() for item in items}
    sources = len({item.source_id for item in items})
    window_from, window_to = _window(items)
    measured_on = tuple(sorted(baseline, key=lambda item: item.record_id)) if baseline else items
    tradeoffs = with_without(
        measured_on,
        [c for c in criteria if c.field not in _NOT_A_FACT],
        rates=rates,
        category=category,
        allow_illustrative=allow_illustrative,
    )

    reasons: list[str] = []
    if len(items) < floor.min_variants:
        reasons.append(f"{len(items)} distinct variants, below the floor of {floor.min_variants}")
    if sources < floor.min_sources:
        reasons.append(f"{sources} shops answered, below the floor of {floor.min_sources}")
    worst = max(missing, key=lambda rate: rate.rate) if missing else None
    if worst is not None and worst.rate > floor.max_missing_rate:
        reasons.append(
            f"{worst.field} is missing on {round(worst.rate * 100)}% of variants, above the "
            f"{round(floor.max_missing_rate * 100)}% ceiling"
        )
    if sample.coverage.reduced:
        reasons.append(sample.coverage.note)
    sufficient = not any(
        (
            len(items) < floor.min_variants,
            sources < floor.min_sources,
            worst is not None and worst.rate > floor.max_missing_rate,
        )
    )

    payload: dict[str, object] = {
        "requirement_version": sample.requirement_version,
        "config_version": sample.config_version,
        "floor": floor.version,
        "records_seen": sample.records_seen,
        "items": [
            {
                "record_id": item.record_id,
                "identity_key": item.identity_key,
                "source_id": item.source_id,
                "price": str(item.price.amount) if item.price else None,
                "currency": item.price.currency if item.price else None,
                "observed_at": item.observed_at.isoformat(),
            }
            for item in items
        ],
        "prices": [
            {name: str(getattr(summary, name)) for name, _ in BUCKETS} | {"currency": summary.currency}
            for summary in prices
        ],
        "missing": {rate.field: [rate.present, rate.total] for rate in missing},
        "coverage": {"asked": list(sample.coverage.sources_asked), "failed": list(sample.coverage.failed)},
    }
    return MarketOverview(
        label=_label(len(items), sample.records_seen, sources, window_from, window_to),
        variants=len(items),
        offers=sample.records_seen,
        duplicates=sample.duplicates,
        sources=sources,
        brands=len(brands),
        window_from=window_from,
        window_to=window_to,
        prices=prices,
        missing=missing,
        availability=dict(sorted(availability.items())),
        tradeoffs=tradeoffs,
        coverage=sample.coverage,
        sufficient=sufficient,
        reasons=tuple(dict.fromkeys(reasons)),
        tradeoff_basis=len(measured_on),
        record_ids=tuple(item.record_id for item in items),
        requirement_version=sample.requirement_version,
        config_version=sample.config_version,
        digest=_digest(payload),
    )


def load_floor(path: Path | str = DEFAULT_FLOOR_PATH) -> CoverageFloor:
    """Read the floors. A missing key raises rather than defaulting to a number nobody chose."""
    source = Path(path)
    try:
        fields = read_flat(source)
    except FlatError as exc:
        raise FloorError(str(exc)) from exc
    missing = [key for key in ("version", "min_variants", "min_sources", "max_missing_rate") if key not in fields]
    if missing:
        raise FloorError(f"{source}: missing {', '.join(missing)}")
    unknown = [key for key in fields if key not in {"version", "min_variants", "min_sources", "max_missing_rate"}]
    if unknown:
        raise FloorError(f"{source}: unknown keys {unknown}")
    try:
        return CoverageFloor(
            version=fields["version"],
            min_variants=int(fields["min_variants"]),
            min_sources=int(fields["min_sources"]),
            max_missing_rate=float(fields["max_missing_rate"]),
        )
    except ValueError as exc:
        raise FloorError(f"{source}: {exc}") from exc
