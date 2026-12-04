"""The shortlist: a cheap, explainable score, then diversity, then the cap.

Cheap means everything here is read from the listing that is already in hand - no page is opened, no
model is called. Three properties matter more than the score itself:

* every factor contributes a named number and every weight is declared, so "why is this third" has
  an answer that is not "the model liked it";
* a factor the listing cannot supply is left **out of the sum** and re-normalised, and the share of
  weight that went missing is reported as ``uncertainty`` - it is never filled with a neutral 0.5
  that would make an unknown look average;
* the walk is capped per brand and per source, so a shortlist of twenty is not one shop's catalogue.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from ..models.money import Money, utcnow
from ..normalize.categories import Playbook
from ..normalize.currency import CurrencyError, RateTable
from ..normalize.dedupe import DuplicateGroup, NormalisedOffer
from .budgets import Caps

WEIGHTS: Mapping[str, float] = {
    "price": 0.30,
    "coverage": 0.30,
    "identity": 0.15,
    "freshness": 0.15,
    "availability": 0.10,
}
UNCERTAINTY_PENALTY = 0.15
FRESH_HORIZON_HOURS = 24.0
DEFAULT_ATTRIBUTES = ("size", "colour", "material", "returns", "delivery_cost", "image_url")
AVAILABILITY_SCORE: Mapping[str, float] = {
    "in_stock": 1.0,
    "preorder": 0.70,
    "out_of_stock": 0.0,
    "unknown": 0.35,
}


@dataclass(frozen=True)
class Candidate:
    identity_key: str
    record_id: str
    source_id: str
    title: str
    brand_key: str
    best_price: Money
    sources: tuple[str, ...]
    score: float
    factors: Mapping[str, float]
    uncertainty: float
    unknown: tuple[str, ...]

    @property
    def ordering_score(self) -> float:
        """Score with the reported uncertainty taken off - an unknown is not a free pass."""
        return self.score - UNCERTAINTY_PENALTY * self.uncertainty


@dataclass(frozen=True)
class DroppedCandidate:
    identity_key: str
    record_id: str
    title: str
    reason: str


@dataclass(frozen=True)
class Shortlist:
    candidates: tuple[Candidate, ...]
    dropped: tuple[DroppedCandidate, ...]
    considered: int

    @property
    def by_source(self) -> Mapping[str, int]:
        counts: dict[str, int] = {}
        for candidate in self.candidates:
            counts[candidate.source_id] = counts.get(candidate.source_id, 0) + 1
        return dict(sorted(counts.items()))

    @property
    def brands(self) -> int:
        return len({candidate.brand_key for candidate in self.candidates})


def _freshest(offers: Sequence[NormalisedOffer]) -> NormalisedOffer:
    return sorted(
        offers,
        key=lambda offer: (
            -offer.record.observed_at.timestamp(),
            offer.source_id,
            offer.record.record_id,
        ),
    )[0]


def _present(offer: NormalisedOffer, names: Sequence[str]) -> tuple[int, list[str]]:
    record = offer.record
    values: Mapping[str, object] = {
        "size": record.size,
        "colour": record.colour,
        "material": record.material,
        "returns": record.returns,
        "delivery_cost": record.delivery_cost,
        "image_url": record.image_url,
        "price": record.price,
    }
    present = [name for name in names if values.get(name) not in (None, "")]
    return len(present), [name for name in names if name not in present]


def _price_factor(
    price: Money,
    budget: Money | None,
    rates: RateTable | None,
    allow_illustrative: bool,
) -> float | None:
    if budget is None:
        return None
    comparable = price
    if comparable.currency != budget.currency:
        if rates is None:
            return None
        try:
            comparable = rates.convert(comparable, budget.currency, allow_illustrative=allow_illustrative)
        except CurrencyError:
            return None
    if budget.amount <= 0:
        return None
    ratio = Decimal(1) - comparable.amount / budget.amount
    return float(min(max(ratio, Decimal(0)), Decimal(1)))


def _factors(
    offer: NormalisedOffer,
    price: Money,
    *,
    budget: Money | None,
    rates: RateTable | None,
    allow_illustrative: bool,
    attributes: Sequence[str],
    now: datetime,
) -> tuple[dict[str, float], list[str]]:
    factors: dict[str, float] = {}
    gaps: list[str] = []
    value = _price_factor(price, budget, rates, allow_illustrative)
    if value is None:
        gaps.append("price against the budget")
    else:
        factors["price"] = value
    count, missing = _present(offer, attributes)
    if attributes:
        factors["coverage"] = count / len(attributes)
        gaps.extend(f"listing has no {name}" for name in missing)
    factors["identity"] = offer.identity_confidence
    age_hours = (now - offer.record.observed_at).total_seconds() / 3600
    factors["freshness"] = float(min(max(1 - age_hours / FRESH_HORIZON_HOURS, 0.0), 1.0))
    factors["availability"] = AVAILABILITY_SCORE.get(offer.record.availability, 0.35)
    return factors, gaps


def shortlist(
    groups: Sequence[DuplicateGroup],
    kept: frozenset[str],
    caps: Caps,
    *,
    budget: Money | None = None,
    playbook: Playbook | None = None,
    now: datetime | None = None,
    unknown_by_record: Mapping[str, tuple[str, ...]] | None = None,
    rates: RateTable | None = None,
    allow_illustrative: bool = False,
) -> Shortlist:
    """Rank the surviving variants cheaply, then walk them under the diversity caps."""
    moment = now or utcnow()
    attributes: Sequence[str] = (
        tuple(dict.fromkeys(playbook.mandatory + playbook.evidence + DEFAULT_ATTRIBUTES))
        if playbook
        else DEFAULT_ATTRIBUTES
    )
    gaps_by_record = unknown_by_record or {}
    drafts: list[Candidate] = []
    for group in groups:
        survivors = [offer for offer in group.offers if offer.record.record_id in kept]
        if not survivors:
            continue
        fresh = _freshest(survivors)
        same = [
            offer.record.price
            for offer in survivors
            if offer.record.price.currency == fresh.record.price.currency
        ]
        best = min(same, key=lambda money: money.amount) if same else fresh.record.price
        factors, gaps = _factors(
            fresh,
            best,
            budget=budget,
            rates=rates,
            allow_illustrative=allow_illustrative,
            attributes=attributes,
            now=moment,
        )
        applicable = sum(WEIGHTS[name] for name in factors)
        score = sum(WEIGHTS[name] * value for name, value in factors.items()) / applicable if applicable else 0.0
        for offer in survivors:
            gaps.extend(gaps_by_record.get(offer.record.record_id, ()))
        unknown = tuple(dict.fromkeys(gaps))
        drafts.append(
            Candidate(
                identity_key=group.identity_key,
                record_id=fresh.record.record_id,
                source_id=fresh.source_id,
                title=fresh.record.title,
                brand_key=fresh.brand_key,
                best_price=best,
                sources=group.sources,
                score=round(score, 4),
                factors={name: round(value, 4) for name, value in sorted(factors.items())},
                uncertainty=round(min(1.0, (1 - applicable) + 0.1 * len(unknown)), 4),
                unknown=unknown,
            )
        )
    drafts.sort(
        key=lambda candidate: (
            -candidate.ordering_score,
            candidate.best_price.amount,
            candidate.source_id,
            candidate.record_id,
        )
    )
    chosen: list[Candidate] = []
    dropped: list[DroppedCandidate] = []
    by_brand: dict[str, int] = {}
    by_source: dict[str, int] = {}
    for candidate in drafts:
        if len(chosen) >= caps.shortlist:
            dropped.append(
                DroppedCandidate(
                    candidate.identity_key, candidate.record_id, candidate.title, "beyond the shortlist cap"
                )
            )
            continue
        if by_brand.get(candidate.brand_key, 0) >= caps.per_brand:
            dropped.append(
                DroppedCandidate(
                    candidate.identity_key,
                    candidate.record_id,
                    candidate.title,
                    f"brand already has {caps.per_brand} on the shortlist",
                )
            )
            continue
        if by_source.get(candidate.source_id, 0) >= caps.per_source_in_shortlist:
            dropped.append(
                DroppedCandidate(
                    candidate.identity_key,
                    candidate.record_id,
                    candidate.title,
                    f"source already has {caps.per_source_in_shortlist} on the shortlist",
                )
            )
            continue
        chosen.append(candidate)
        by_brand[candidate.brand_key] = by_brand.get(candidate.brand_key, 0) + 1
        by_source[candidate.source_id] = by_source.get(candidate.source_id, 0) + 1
    return Shortlist(candidates=tuple(chosen), dropped=tuple(dropped), considered=len(drafts))
