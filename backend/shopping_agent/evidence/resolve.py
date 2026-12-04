"""Claim resolution: nine evidence classes, eight conditions, one decision per attribute.

DOC-04 §3 is a table, so it lives here as a table - :data:`RESOLUTION_TABLE` - and each row has a
function that produces it. The rules that matter and are easy to get wrong:

* a material conflict is never silently resolved; it is penalised, or it hard-fails a mandatory rule;
* an unknown *mandatory* field is ``unverified``, which is not compliant;
* a stale critical field is refreshed, else labelled and kept out of the agent's choice;
* a review pattern is a quality/fit factor, never a measurement;
* a visual inference may shape style similarity, never a material threshold;
* marketing copy is not evidence of composition, whatever it says.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Any

from shopping_agent.evidence.freshness import CRITICAL_ATTRIBUTES
from shopping_agent.models.entities import Claim, ClaimStatus, Compliance, EvidenceClass
from shopping_agent.normalize.materials import Composition, MaterialError, parse_composition
from shopping_agent.normalize.units import Measurement, UnitError, parse_measurement


class Outcome(StrEnum):
    ACCEPT = "single_current_verified"
    AGREEMENT = "multiple_agreeing"
    CONFLICT = "material_conflict"
    UNKNOWN = "unknown_optional"
    UNVERIFIED = "unknown_mandatory"
    STALE = "stale_critical"
    REVIEW_PATTERN = "review_pattern"
    VISUAL_ONLY = "visual_inference"


class Effect(StrEnum):
    NORMAL = "normal_factor_score"
    SUPPORT = "confidence_support_only"
    HARD_FAIL = "hard_fail"
    PENALTY = "penalty"
    NEUTRAL = "neutral_or_configurable_penalty"
    EXCLUDE_COMPLIANT = "exclude_from_compliant_set"
    EXCLUDE_CHOICE = "exclude_from_agent_choice"
    RANKING_ONLY = "quality_or_fit_factor_only"
    STYLE_ONLY = "style_similarity_only"
    NEVER_MATERIAL = "never_material_threshold"


@dataclass(frozen=True)
class ResolutionRule:
    outcome: Outcome
    condition: str
    rule: str
    effect: Effect


RESOLUTION_TABLE: tuple[ResolutionRule, ...] = (
    ResolutionRule(
        Outcome.ACCEPT,
        "Single current verified observation",
        "accept within the source's confidence and identity checks",
        Effect.NORMAL,
    ),
    ResolutionRule(
        Outcome.AGREEMENT,
        "Multiple agreeing observations",
        "retain all; increase support, not the value",
        Effect.SUPPORT,
    ),
    ResolutionRule(
        Outcome.CONFLICT,
        "Material conflict",
        "do not silently choose unless a precedence rule applies",
        Effect.PENALTY,
    ),
    ResolutionRule(
        Outcome.UNKNOWN,
        "Unknown optional field",
        "display unknown",
        Effect.NEUTRAL,
    ),
    ResolutionRule(
        Outcome.UNVERIFIED,
        "Unknown mandatory field",
        "outcome is unverified, not compliant",
        Effect.EXCLUDE_COMPLIANT,
    ),
    ResolutionRule(
        Outcome.STALE,
        "Stale critical field",
        "refresh; if refresh fails, label stale",
        Effect.EXCLUDE_CHOICE,
    ),
    ResolutionRule(
        Outcome.REVIEW_PATTERN,
        "Review pattern",
        "require a support threshold and a contradiction check",
        Effect.RANKING_ONLY,
    ),
    ResolutionRule(
        Outcome.VISUAL_ONLY,
        "Visual inference",
        "keep separate from factual fields",
        Effect.STYLE_ONLY,
    ),
)

DEFAULT_PRECEDENCE: tuple[str, ...] = (
    "manufacturer_spec",
    "json-ld",
    "microdata",
    "label_ocr",
    "retailer_feed",
    "dom",
    "description",
    "vision",
    "reviews",
)

ATTRIBUTE_PRECEDENCE: dict[str, tuple[str, ...]] = {
    "material": ("manufacturer_spec", "json-ld", "microdata", "label_ocr"),
    "garment.material_composition": ("manufacturer_spec", "json-ld", "microdata", "label_ocr"),
    "colour": ("manufacturer_spec", "json-ld", "microdata", "label_ocr", "dom"),
    "measurements": ("label_ocr", "manufacturer_spec", "json-ld", "microdata", "dom"),
    "size_chart": ("label_ocr", "manufacturer_spec", "json-ld"),
    "price": ("json-ld", "microdata", "retailer_feed", "dom"),
    "availability": ("json-ld", "microdata", "retailer_feed", "dom"),
    "returns": ("manufacturer_spec", "json-ld", "microdata", "dom"),
    "fit.trueness": ("reviews",),
    "fit.sleeve_length": ("reviews",),
    "fit.toe_box_width": ("reviews",),
    "material.quality": ("reviews",),
}

MATERIAL_ATTRIBUTES: frozenset[str] = frozenset({"material", "garment.material_composition", "care"})

#: DOC-04 §6: conflicting charts or units mean *no recommendation*, not a ranking of the two. So a
#: precedence rule may reject an ineligible reading here, but it may never settle a real disagreement.
NO_PRECEDENCE_ATTRIBUTES: frozenset[str] = frozenset({"measurements", "size_chart"})


@dataclass(frozen=True)
class Resolution:
    attribute: str
    outcome: Outcome
    effect: Effect
    chosen: Claim | None
    candidates: tuple[Claim, ...]
    confidence: float
    mandatory: bool
    reason: str
    precedence_applied: bool = False
    rejected: tuple[tuple[str, str], ...] = ()
    extras: Mapping[str, Any] = field(default_factory=dict)

    @property
    def rule(self) -> ResolutionRule:
        return next(row for row in RESOLUTION_TABLE if row.outcome is self.outcome)

    @property
    def label(self) -> str:
        if self.chosen is None:
            return "Unknown / unverified"
        return {
            EvidenceClass.VERIFIED: "Verified",
            EvidenceClass.EXTRACTED: "Extracted from source",
            EvidenceClass.REVIEW_DERIVED: "From reviews",
            EvidenceClass.AI_INFERENCE: "AI inference",
            EvidenceClass.CALCULATED: "Calculated",
            EvidenceClass.ESTIMATED: "Estimated",
            EvidenceClass.UNKNOWN: "Unknown / unverified",
            EvidenceClass.CONFLICTING: "Conflicting information",
            EvidenceClass.STALE: "Refresh needed",
        }[self.chosen.evidence_class]

    def compliance(self, *, user_allows_unknown: bool = False) -> Compliance:
        if self.outcome in {Outcome.ACCEPT, Outcome.AGREEMENT}:
            return Compliance.PASS
        if self.outcome is Outcome.CONFLICT:
            return Compliance.CONFLICT
        if self.outcome is Outcome.STALE:
            return Compliance.STALE
        if self.outcome is Outcome.VISUAL_ONLY or self.outcome is Outcome.REVIEW_PATTERN:
            return Compliance.NOT_APPLICABLE
        if self.outcome is Outcome.UNKNOWN and user_allows_unknown:
            return Compliance.PASS
        return Compliance.UNKNOWN

    def ranked_eligible(self) -> bool:
        return self.effect not in {Effect.EXCLUDE_CHOICE, Effect.EXCLUDE_COMPLIANT, Effect.HARD_FAIL}


def resolve_attribute(
    attribute: str,
    claims: Sequence[Claim],
    *,
    mandatory: bool = False,
    precedence: Sequence[str] | None = None,
    min_review_support: int = 5,
) -> Resolution:
    """Apply DOC-04 §3 to one attribute's claims and return the decision plus its ranking effect."""
    live = tuple(claim for claim in claims if claim.status is not ClaimStatus.SUPERSEDED)
    if not live:
        return _unknown(attribute, mandatory, (), "no observation at all")

    precedence_order = tuple(precedence) if precedence is not None else ATTRIBUTE_PRECEDENCE.get(
        attribute, DEFAULT_PRECEDENCE
    )
    rejected: list[tuple[str, str]] = []
    eligible: list[Claim] = []
    for claim in live:
        tier = claim.extractor_type or ""
        if attribute in MATERIAL_ATTRIBUTES and tier in {"dom", "description", "vision", "reviews"}:
            rejected.append((claim.id, f"{tier} is never evidence of {attribute}"))
            continue
        if attribute in ATTRIBUTE_PRECEDENCE and tier not in precedence_order:
            rejected.append((claim.id, f"{tier} is not evidence of {attribute}"))
            continue
        eligible.append(claim)

    conflicting = [claim for claim in eligible if _is_conflict(claim)]
    if conflicting:
        winner = _by_precedence(eligible, precedence_order)
        if (
            winner is not None
            and attribute not in NO_PRECEDENCE_ATTRIBUTES
            and all(winner is not claim for claim in conflicting)
        ):
            return Resolution(
                attribute=attribute,
                outcome=Outcome.ACCEPT,
                effect=Effect.NORMAL,
                chosen=winner,
                candidates=tuple(eligible),
                confidence=winner.confidence,
                mandatory=mandatory,
                reason=f"conflict resolved by precedence: {winner.extractor_type} outranks the rest",
                precedence_applied=True,
                rejected=tuple(rejected),
                extras={"conflicts": tuple(claim.id for claim in conflicting)},
            )
        return Resolution(
            attribute=attribute,
            outcome=Outcome.CONFLICT,
            effect=Effect.HARD_FAIL if mandatory else Effect.PENALTY,
            chosen=None,
            candidates=tuple(eligible),
            confidence=0.0,
            mandatory=mandatory,
            reason="material conflict; no silent choice",
            rejected=tuple(rejected),
            extras={"conflicts": tuple(claim.id for claim in conflicting)},
        )

    if not eligible:
        why = rejected[0][1] if rejected else "only ineligible evidence"
        return _unknown(attribute, mandatory, tuple(live), why, rejected=tuple(rejected), extras={"declined": why})

    reviews = [claim for claim in eligible if claim.evidence_class is EvidenceClass.REVIEW_DERIVED]
    if reviews and len(reviews) == len(eligible):
        claim = max(reviews, key=lambda item: item.confidence)
        support = _review_support(claim)
        if support < min_review_support:
            return Resolution(
                attribute=attribute,
                outcome=Outcome.UNKNOWN,
                effect=Effect.RANKING_ONLY,
                chosen=None,
                candidates=tuple(eligible),
                confidence=0.0,
                mandatory=mandatory,
                reason=f"review pattern suppressed: {support} relevant reviews < {min_review_support}",
                rejected=tuple(rejected),
            )
        return Resolution(
            attribute=attribute,
            outcome=Outcome.REVIEW_PATTERN,
            effect=Effect.RANKING_ONLY,
            chosen=claim,
            candidates=tuple(eligible),
            confidence=claim.confidence,
            mandatory=False,
            reason=f"review pattern over {support} relevant reviews; never a measurement",
            rejected=tuple(rejected),
        )

    if all(claim.evidence_class is EvidenceClass.AI_INFERENCE for claim in eligible):
        claim = max(eligible, key=lambda item: item.confidence)
        effect = Effect.NEVER_MATERIAL if attribute in MATERIAL_ATTRIBUTES else Effect.STYLE_ONLY
        return Resolution(
            attribute=attribute,
            outcome=Outcome.VISUAL_ONLY,
            effect=effect,
            chosen=claim,
            candidates=tuple(eligible),
            confidence=min(claim.confidence, 0.6),
            mandatory=False,
            reason="visual inference stays separate from factual fields",
            rejected=tuple(rejected),
        )

    stale = [
        claim
        for claim in eligible
        if claim.status is ClaimStatus.STALE or claim.evidence_class is EvidenceClass.STALE
    ]
    if stale and len(stale) == len(eligible):
        return Resolution(
            attribute=attribute,
            outcome=Outcome.STALE,
            effect=Effect.EXCLUDE_CHOICE if attribute in CRITICAL_ATTRIBUTES else Effect.NEUTRAL,
            chosen=None,
            candidates=tuple(eligible),
            confidence=0.0,
            mandatory=mandatory,
            reason="refresh first; labelled stale until it succeeds",
            rejected=tuple(rejected),
        )

    current = [claim for claim in eligible if claim not in stale]
    if not current:
        return _unknown(attribute, mandatory, tuple(eligible), "no current observation")
    for stale_claim in stale:
        rejected.append((stale_claim.id, "stale; refreshed before use"))

    groups = _group_by_value(current)
    winner = _by_precedence(current, precedence_order)
    if len(groups) > 1:
        settles = winner is not None and attribute not in NO_PRECEDENCE_ATTRIBUTES
        if settles and winner is not None and len(_group_by_value([winner])) == 1:
            return Resolution(
                attribute=attribute,
                outcome=Outcome.ACCEPT,
                effect=Effect.NORMAL,
                chosen=winner,
                candidates=tuple(current),
                confidence=winner.confidence,
                mandatory=mandatory,
                reason=(
                    f"precedence applied: {winner.extractor_type} "
                    f"outranks {len(current) - 1} other observation(s)"
                ),
                precedence_applied=True,
                rejected=tuple(rejected),
                extras={"disagreement": tuple(claim.id for claim in current if claim is not winner)},
            )
        return Resolution(
            attribute=attribute,
            outcome=Outcome.CONFLICT,
            effect=Effect.HARD_FAIL if mandatory else Effect.PENALTY,
            chosen=None,
            candidates=tuple(current),
            confidence=0.0,
            mandatory=mandatory,
            reason="sources disagree materially and no precedence rule settles it",
            rejected=tuple(rejected),
        )

    chosen = winner or current[0]
    confidence = min(0.99, max(claim.confidence for claim in current) + 0.02 * (len(current) - 1))
    agreeing = len(current) > 1
    return Resolution(
        attribute=attribute,
        outcome=Outcome.AGREEMENT if agreeing else Outcome.ACCEPT,
        effect=Effect.SUPPORT if agreeing else Effect.NORMAL,
        chosen=chosen,
        candidates=tuple(current),
        confidence=confidence,
        mandatory=mandatory,
        reason=(
            f"{len(current)} independent observations agree; support rises, the value does not change"
            if agreeing
            else "single current observation, accepted within its confidence"
        ),
        rejected=tuple(rejected),
    )


@dataclass(frozen=True)
class SizeConflict:
    size: str
    chart_cm: Decimal
    declared_cm: Decimal
    declared_raw: str
    delta_cm: Decimal
    tolerance_cm: Decimal

    @property
    def effect(self) -> Effect:
        return Effect.PENALTY

    def sentence(self) -> str:
        return (
            f"{self.size}: the size chart says {self.chart_cm} cm, the page says {self.declared_raw} "
            f"({self.declared_cm} cm) - a {self.delta_cm} cm difference"
        )


def size_conflicts(
    chart_rows: Mapping[str, Decimal],
    declared: Mapping[str, Any],
    *,
    tolerance_cm: Decimal = Decimal("2.0"),
) -> tuple[SizeConflict, ...]:
    """AC-07: a page note and a size-chart row that disagree are visible, not averaged."""
    conflicts: list[SizeConflict] = []
    for size, page_value in declared.items():
        chart_cm = chart_rows.get(size)
        if chart_cm is None:
            continue
        measurement = page_value if isinstance(page_value, Measurement) else parse_measurement(str(page_value))
        if measurement is None or measurement.kind != "length":
            continue
        measured = measurement.as_cm()
        delta = abs(measured - chart_cm)
        if delta > tolerance_cm:
            conflicts.append(
                SizeConflict(
                    size=size,
                    chart_cm=chart_cm,
                    declared_cm=measured,
                    declared_raw=measurement.raw,
                    delta_cm=delta,
                    tolerance_cm=tolerance_cm,
                )
            )
    return tuple(conflicts)


def composition_of(claim: Claim) -> Composition | None:
    """Read a composition claim, or ``None`` when the text is not a composition at all."""
    if not isinstance(claim.value, str):
        return None
    try:
        return parse_composition(claim.value)
    except (MaterialError, UnitError):
        return None


def _unknown(
    attribute: str,
    mandatory: bool,
    candidates: Sequence[Claim],
    why: str,
    *,
    rejected: tuple[tuple[str, str], ...] = (),
    extras: Mapping[str, Any] | None = None,
) -> Resolution:
    return Resolution(
        attribute=attribute,
        outcome=Outcome.UNVERIFIED if mandatory else Outcome.UNKNOWN,
        effect=Effect.EXCLUDE_COMPLIANT if mandatory else Effect.NEUTRAL,
        chosen=None,
        candidates=tuple(candidates),
        confidence=0.0,
        mandatory=mandatory,
        reason=why,
        rejected=rejected,
        extras=extras or {},
    )


def _review_support(claim: Claim) -> int:
    value = claim.value
    if isinstance(value, Mapping):
        try:
            return int(value.get("relevant", 0) or 0)
        except (TypeError, ValueError):
            return 0
    return 0


def _is_conflict(claim: Claim) -> bool:
    return claim.status is ClaimStatus.CONFLICTING or claim.evidence_class is EvidenceClass.CONFLICTING


def _by_precedence(claims: Sequence[Claim], order: Sequence[str]) -> Claim | None:
    ranked = [claim for claim in claims if (claim.extractor_type or "") in order]
    if not ranked:
        return None
    best = min(order.index(claim.extractor_type or "") for claim in ranked)
    top = [claim for claim in ranked if order.index(claim.extractor_type or "") == best]
    if len({_fingerprint(claim) for claim in top}) > 1:
        return None
    return max(top, key=lambda claim: claim.confidence)


def _group_by_value(claims: Sequence[Claim]) -> list[str]:
    return sorted({_fingerprint(claim) for claim in claims})


def _fingerprint(claim: Claim) -> str:
    value = claim.value
    if isinstance(value, str) and claim.attribute in MATERIAL_ATTRIBUTES:
        parsed = composition_of(claim)
        if parsed is not None:
            return "|".join(
                sorted(
                    f"{part.fibre}:{part.percentage}"
                    for part in parsed.components
                    if part.percentage is not None
                )
            )
    if isinstance(value, (int, float, Decimal)):
        return str(Decimal(str(value)).normalize())
    if isinstance(value, str):
        text = f"{value} {claim.unit}" if claim.unit else value
        return " ".join(text.lower().replace("-", " ").split())
    return str(value)


__all__ = [
    "ATTRIBUTE_PRECEDENCE",
    "DEFAULT_PRECEDENCE",
    "Effect",
    "MATERIAL_ATTRIBUTES",
    "NO_PRECEDENCE_ATTRIBUTES",
    "Outcome",
    "RESOLUTION_TABLE",
    "Resolution",
    "ResolutionRule",
    "SizeConflict",
    "composition_of",
    "resolve_attribute",
    "size_conflicts",
]
