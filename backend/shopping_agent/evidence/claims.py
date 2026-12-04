"""Claims and the checker that keeps a sentence honest.

A claim is the only kind of assertion the product is allowed to show (DOC-04 §1), so the checker's
job is blunt: read a sentence, find every material fact in it - a percentage, a measurement, a price -
and refuse the sentence unless a *current* claim backs each one. A stale or conflicting claim cannot
back prose (AC-03, AC-07); an AI inference cannot back a material percentage; review-derived claims
back no numbers at all. Anything left over is reported with the sentence that carried it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, Protocol

from shopping_agent.models.entities import Claim, ClaimStatus, EvidenceClass
from shopping_agent.models.money import utcnow
from shopping_agent.normalize.units import UnitError, to_cm

MATERIAL_CLASSES: frozenset[EvidenceClass] = frozenset(
    {EvidenceClass.VERIFIED, EvidenceClass.EXTRACTED, EvidenceClass.CALCULATED}
)
MONEY_CLASSES: frozenset[EvidenceClass] = MATERIAL_CLASSES | {EvidenceClass.ESTIMATED}
NUMBER_LESS_CLASSES: frozenset[EvidenceClass] = frozenset(
    {EvidenceClass.REVIEW_DERIVED, EvidenceClass.AI_INFERENCE}
)

_PERCENT = re.compile(r"(?<![\w.])(\d{1,3}(?:\.\d+)?)\s*%\s*([A-Za-z][A-Za-z\-]*)")
_MEASURE = re.compile(
    r"(?<![\w.])(\d+(?:\.\d+)?)\s*(cm|mm|in|inch|inches|ft|g|kg|oz|lbs?)\b", re.IGNORECASE
)
_MONEY_SYMBOL = re.compile(r"([$\u00a3\u20ac])\s?(\d[\d,]*(?:\.\d{1,2})?)")
_MONEY_CODE = re.compile(r"(\d[\d,]*(?:\.\d{1,2})?)\s*(USD|EUR|GBP|CAD|AUD)\b")
_SYMBOL_CURRENCY = {"$": "USD", "\u00a3": "GBP", "\u20ac": "EUR"}
_SENTENCE = re.compile(r"(?<=[.!?])\s+")


class FieldLike(Protocol):
    """Anything the page parser produces: a value, how it was reached, and how sure it is."""

    @property
    def attribute(self) -> str: ...

    @property
    def value(self) -> Any: ...

    @property
    def unit(self) -> str | None: ...

    @property
    def evidence_class(self) -> EvidenceClass: ...

    @property
    def confidence(self) -> float: ...

    @property
    def extractor_type(self) -> str: ...

    @property
    def extractor_version(self) -> str: ...


class ClaimCheckError(ValueError):
    """A sentence that cites a fact no current claim supports."""

    def __init__(self, report: SupportReport) -> None:
        self.report = report
        unsupported = ", ".join(fact.text for fact in report.unsupported)
        super().__init__(f"unsupported facts: {unsupported}")


@dataclass(frozen=True)
class Fact:
    kind: Literal["percentage", "measurement", "money"]
    number: Decimal
    label: str
    text: str
    sentence: str = ""

    def key(self) -> tuple[str, str]:
        return (self.kind, self.label)


@dataclass(frozen=True)
class SupportReport:
    supported: bool
    sentences_checked: int
    claims_used: tuple[str, ...]
    unsupported: tuple[Fact, ...]

    @property
    def reason(self) -> str:
        if self.supported:
            return "every material fact is backed by a current claim"
        return "; ".join(f"{fact.text!r} in {fact.sentence!r}" for fact in self.unsupported)


@dataclass
class ClaimBook:
    """A mission's claims, in the order they were made."""

    claims: list[Claim] = field(default_factory=list)

    def add(self, claim: Claim) -> Claim:
        self.claims.append(claim)
        return claim

    def extend(self, claims: Iterable[Claim]) -> None:
        self.claims.extend(claims)

    def for_attribute(self, attribute: str) -> tuple[Claim, ...]:
        return tuple(claim for claim in self.claims if claim.attribute == attribute)

    def current(self) -> tuple[Claim, ...]:
        return tuple(claim for claim in self.claims if claim.status is ClaimStatus.CURRENT)


def claims_from_fields(
    *,
    subject_type: Literal["product", "variant", "offer", "mission"],
    subject_id: str,
    fields: Mapping[str, FieldLike],
    source_uri: str | None = None,
    observation_id: str | None = None,
    observed_at: datetime | None = None,
) -> tuple[Claim, ...]:
    """Turn extracted fields into claims, keeping the tier and confidence that produced them."""
    when = observed_at or utcnow()
    currency = fields.get("currency")
    claims: list[Claim] = []
    for attribute in sorted(fields):
        found = fields[attribute]
        unit = found.unit
        if attribute == "price" and currency is not None:
            # A money claim without its currency is incomplete, and the checker compares the code.
            unit = str(currency.value)
        claims.append(
            Claim(
                subject_type=subject_type,
                subject_id=subject_id,
                attribute=attribute,
                value=found.value,
                unit=unit,
                evidence_class=found.evidence_class,
                status=ClaimStatus.CURRENT,
                confidence=max(0.0, min(1.0, found.confidence)),
                observed_at=when,
                source_observation_id=observation_id,
                source_uri=source_uri,
                extractor_type=found.extractor_type,
                extractor_version=found.extractor_version,
            )
        )
    return tuple(claims)


def check(text: str, claims: Sequence[Claim]) -> SupportReport:
    """Every material fact in ``text`` must be backed by a current claim of the right class."""
    if not text.strip():
        return SupportReport(supported=True, sentences_checked=0, claims_used=(), unsupported=())
    supported_facts = _claim_facts(claims)
    used: list[str] = []
    unsupported: list[Fact] = []
    sentences = [sentence.strip() for sentence in _SENTENCE.split(text.strip()) if sentence.strip()]
    for sentence in sentences:
        for fact in _text_facts(sentence):
            match = _match(fact, supported_facts)
            if match is None:
                unsupported.append(fact)
            elif match not in used:
                used.append(match)
    return SupportReport(
        supported=not unsupported,
        sentences_checked=len(sentences),
        claims_used=tuple(used),
        unsupported=tuple(unsupported),
    )


def require_support(text: str, claims: Sequence[Claim]) -> SupportReport:
    report = check(text, claims)
    if not report.supported:
        raise ClaimCheckError(report)
    return report


def _text_facts(sentence: str) -> list[Fact]:
    facts: list[Fact] = []
    for match in _PERCENT.finditer(sentence):
        facts.append(
            Fact(
                kind="percentage",
                number=_decimal(match.group(1)),
                label=_normalise_label(match.group(2)),
                text=match.group(0).strip(),
                sentence=sentence,
            )
        )
    for match in _MEASURE.finditer(sentence):
        facts.append(
            Fact(
                kind="measurement",
                number=_decimal(match.group(1)),
                label=_normalise_label(match.group(2)),
                text=match.group(0).strip(),
                sentence=sentence,
            )
        )
    for match in _MONEY_SYMBOL.finditer(sentence):
        facts.append(
            Fact(
                kind="money",
                number=_decimal(match.group(2)),
                label=_SYMBOL_CURRENCY[match.group(1)],
                text=match.group(0).strip(),
                sentence=sentence,
            )
        )
    for match in _MONEY_CODE.finditer(sentence):
        facts.append(
            Fact(
                kind="money",
                number=_decimal(match.group(1)),
                label=match.group(2).upper(),
                text=match.group(0).strip(),
                sentence=sentence,
            )
        )
    return facts


def _claim_facts(claims: Sequence[Claim]) -> list[tuple[Fact, str]]:
    facts: list[tuple[Fact, str]] = []
    for claim in claims:
        if claim.status is not ClaimStatus.CURRENT:
            continue
        if claim.evidence_class in NUMBER_LESS_CLASSES:
            continue
        for fact in _facts_of_claim(claim):
            if claim.evidence_class is EvidenceClass.ESTIMATED and fact.kind != "money":
                continue
            if fact.kind != "money" and claim.evidence_class not in MATERIAL_CLASSES:
                continue
            facts.append((fact, claim.id))
    return facts


def _facts_of_claim(claim: Claim) -> list[Fact]:
    unit = _normalise_label(claim.unit or "")
    currency = claim.unit.upper() if claim.unit and claim.unit.isalpha() and len(claim.unit) == 3 else ""
    if isinstance(claim.value, str):
        return [
            Fact(kind=fact.kind, number=fact.number, label=fact.label, text=fact.text)
            for fact in _text_facts(claim.value)
        ] + _value_fact(claim.value, unit, currency, claim.attribute)
    if isinstance(claim.value, (int, float, Decimal)):
        return _value_fact(str(claim.value), unit, currency, claim.attribute)
    if isinstance(claim.value, Mapping):
        found = _mapping_fact(claim.value, unit, currency)
        return [found] if found else []
    if isinstance(claim.value, Sequence) and not isinstance(claim.value, (str, bytes)):
        facts = []
        for part in claim.value:
            if isinstance(part, Mapping):
                found = _mapping_fact(part, unit, currency)
                if found:
                    facts.append(found)
        return facts
    return []


def _mapping_fact(payload: Mapping[str, Any], unit: str, currency: str) -> Fact | None:
    percent = payload.get("percent", payload.get("percentage"))
    if percent is not None:
        label = str(payload.get("component", payload.get("fibre", "")))
        return Fact(kind="percentage", number=_decimal(str(percent)), label=_normalise_label(label), text="")
    amount = payload.get("amount", payload.get("value"))
    if amount is not None and currency:
        return Fact(kind="money", number=_decimal(str(amount)), label=currency, text="")
    return None


def _value_fact(value: str, unit: str, currency: str, attribute: str) -> list[Fact]:
    try:
        number = _decimal(value)
    except ValueError:
        return []
    if currency:
        return [Fact(kind="money", number=number, label=currency, text="")]
    if unit in {"cm", "mm", "m", "in", "inch", "inches", "ft"}:
        return [Fact(kind="measurement", number=number, label=unit, text=attribute)]
    return []


def _match(fact: Fact, backed: list[tuple[Fact, str]]) -> str | None:
    for candidate, claim_id in backed:
        if candidate.kind != fact.kind:
            continue
        if not _same_number(fact, candidate):
            continue
        if fact.label and candidate.label and fact.label != candidate.label:
            continue
        return claim_id
    return None


def _same_number(left: Fact, right: Fact) -> bool:
    if left.kind == "money":
        return abs(left.number - right.number) <= Decimal("0.01")
    if left.kind == "percentage":
        return abs(left.number - right.number) <= Decimal("0.01")
    return abs(_canonical(left) - _canonical(right)) <= Decimal("0.6")


def _canonical(fact: Fact) -> Decimal:
    if fact.label in {"cm", "mm", "m", "in", "inch", "inches", "ft"}:
        try:
            return to_cm(fact.number, fact.label)
        except UnitError:  # pragma: no cover - aliases above are all known
            return fact.number
    return fact.number


def _normalise_label(text: str) -> str:
    return " ".join(str(text).strip().lower().replace("-", " ").split())


def _decimal(text: str) -> Decimal:
    try:
        return Decimal(str(text).replace(",", ""))
    except InvalidOperation as exc:
        raise ValueError(f"not a number: {text!r}") from exc


__all__ = [
    "ClaimBook",
    "ClaimCheckError",
    "Fact",
    "FieldLike",
    "SupportReport",
    "check",
    "claims_from_fields",
    "require_support",
]
