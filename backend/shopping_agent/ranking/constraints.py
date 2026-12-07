"""Hard gates, in DOC-04 §4's order, outside the score.

The sentence this module exists to make true: **no item is ever labelled compliant while a rule it
was given says otherwise.** Gates run before scoring and are not tradeable, so an option cannot buy
its way past a failed budget with a beautiful fit score. The seven gates are evaluated in order and
the earliest one that does not pass is named as the reason the option was removed - which is what a
"no result" screen has to tell the user.

The third answer is the point. :mod:`shopping_agent.selection` already refuses to turn a missing
fact into a pass; this module carries that refusal through the gate: a mandatory criterion backed by
no observation is ``unverified``, not compliant, unless the user has explicitly allowed unknowns.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from enum import IntEnum, StrEnum
from typing import Any, cast

from ..evidence.resolve import Resolution
from ..models.entities import Compliance, Criterion, Priority
from ..normalize.currency import RateTable
from ..selection import Outcome, assess, describe
from .config import RankingConfig


class Gate(IntEnum):
    """DOC-04 §4, one to seven. The number is the order a user is told about."""

    IDENTITY = 1
    AVAILABILITY = 2
    EXCLUSIONS = 3
    BUDGET = 4
    DEADLINE = 5
    CATEGORY = 6
    EVIDENCE = 7


GATE_NAMES: Mapping[Gate, str] = {
    Gate.IDENTITY: "identity and variant",
    Gate.AVAILABILITY: "availability and destination",
    Gate.EXCLUSIONS: "explicit exclusions",
    Gate.BUDGET: "maximum cost",
    Gate.DEADLINE: "delivery deadline",
    Gate.CATEGORY: "category requirements",
    Gate.EVIDENCE: "evidence sufficiency",
}

#: Fields that belong to gate 1/2 rather than to the category playbook of gate 6.
IDENTITY_FIELDS = frozenset({"identity", "variant", "product", "gtin", "mpn", "identity_confidence"})
AVAILABILITY_FIELDS = frozenset({"availability", "destination", "ships_to"})
DEADLINE_FIELDS = frozenset({"delivery_date", "deadline", "delivery_confidence"})
BUDGET_FIELDS = frozenset({"price", "delivered_cost", "total_cost"})


class ItemOutcome(StrEnum):
    COMPLIANT = "compliant"
    NON_COMPLIANT = "non_compliant"
    UNVERIFIED = "unverified"


@dataclass(frozen=True)
class GateResult:
    gate: Gate
    compliance: Compliance
    reasons: tuple[str, ...] = ()

    @property
    def name(self) -> str:
        return GATE_NAMES[self.gate]

    @property
    def blocking(self) -> bool:
        """Whether this gate alone keeps the item out of the compliant set."""
        return self.compliance in {Compliance.FAIL, Compliance.UNKNOWN, Compliance.CONFLICT,
                                   Compliance.STALE} and bool(self.reasons)


@dataclass(frozen=True)
class CriterionVerdict:
    criterion: Criterion
    gate: Gate
    compliance: Compliance
    reason: str
    blocking: bool = False

    @property
    def field(self) -> str:
        return self.criterion.field

    @property
    def rule(self) -> str:
        return describe(self.criterion)


@dataclass(frozen=True)
class ItemVerdict:
    """One candidate, seven gates, one outcome."""

    record_id: str
    outcome: ItemOutcome
    gates: tuple[GateResult, ...]
    criteria: tuple[CriterionVerdict, ...] = ()
    unknown_fields: tuple[str, ...] = ()
    allowed_unknowns: bool = False

    @property
    def compliant(self) -> bool:
        return self.outcome is ItemOutcome.COMPLIANT

    @property
    def verified(self) -> bool:
        """Compliant with no unknown standing behind it."""
        return self.compliant and not self.unknown_fields

    def gate(self, number: int | Gate) -> GateResult:
        wanted = Gate(number)
        for row in self.gates:
            if row.gate is wanted:
                return row
        raise KeyError(f"gate {int(wanted)} was not evaluated")

    @property
    def failed_gates(self) -> tuple[int, ...]:
        return tuple(int(row.gate) for row in self.gates if row.compliance is Compliance.FAIL)

    @property
    def blocking_gate(self) -> int | None:
        """The earliest gate that keeps this item out, or ``None`` when nothing does."""
        for row in self.gates:
            if row.blocking:
                return int(row.gate)
        return None

    @property
    def sentence(self) -> str:
        gate = self.blocking_gate
        if gate is None:
            if self.unknown_fields:
                return (
                    "meets every stated rule; "
                    + ", ".join(self.unknown_fields)
                    + " could not be confirmed"
                )
            return "meets every stated rule"
        row = self.gate(gate)
        return f"gate {gate} ({row.name}): " + "; ".join(row.reasons)


def gate_for(criterion: Criterion) -> Gate:
    """Which of the seven gates owns this criterion. Exclusions are their own gate by definition."""
    if criterion.priority is Priority.EXCLUSION:
        return Gate.EXCLUSIONS
    field_name = criterion.field
    if field_name in IDENTITY_FIELDS:
        return Gate.IDENTITY
    if field_name in AVAILABILITY_FIELDS:
        return Gate.AVAILABILITY
    if field_name in BUDGET_FIELDS:
        return Gate.BUDGET
    if field_name in DEADLINE_FIELDS:
        return Gate.DEADLINE
    return Gate.CATEGORY


def _money(value: object, currency: str | None) -> tuple[Decimal, str] | None:
    """Read an amount + currency pair from a fact set without inventing either half."""
    if not isinstance(value, Decimal | int | str):
        return None
    try:
        amount = value if isinstance(value, Decimal) else Decimal(str(value))
    except InvalidOperation:
        return None
    if not currency:
        return None
    return amount, currency.upper()


def _as_date(value: object) -> date | None:
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _confidence(facts: Mapping[str, object], key: str) -> float | None:
    raw = facts.get(key)
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, int | float | Decimal | str):
        try:
            return float(raw)
        except ValueError:
            return None
    return None


def _identity(
    facts: Mapping[str, object],
    criteria: Sequence[Criterion],
    config: RankingConfig,
) -> tuple[GateResult, list[CriterionVerdict]]:
    verdicts: list[CriterionVerdict] = []
    reasons: list[str] = []
    status = Compliance.PASS
    floor = config.minimum_identity_confidence
    confidence = _confidence(facts, "identity_confidence")
    if confidence is not None and confidence < floor:
        status = Compliance.FAIL
        reasons.append(f"identity confidence {confidence:.2f} is below the {floor:.2f} floor")
    for criterion in criteria:
        assessment = assess(criterion, facts)
        compliance = _compliance(assessment)
        verdicts.append(CriterionVerdict(criterion, Gate.IDENTITY, compliance, assessment.reason))
        if compliance is Compliance.FAIL:
            status = Compliance.FAIL
            reasons.append(assessment.reason)
        elif compliance is Compliance.UNKNOWN and status is Compliance.PASS:
            status = Compliance.UNKNOWN
            reasons.append(assessment.reason)
    if status is Compliance.PASS and not reasons:
        if confidence is not None:
            reasons.append(f"identity confidence {confidence:.2f} meets the {floor:.2f} floor")
        else:
            reasons.append("no identity claim was made, so this gate had nothing to test")
    return GateResult(Gate.IDENTITY, status, tuple(reasons)), verdicts


def _availability(
    facts: Mapping[str, object],
    criteria: Sequence[Criterion],
    *,
    destination: str | None,
    rates: RateTable | None,
) -> tuple[GateResult, list[CriterionVerdict]]:
    verdicts: list[CriterionVerdict] = []
    reasons: list[str] = []
    status = Compliance.PASS

    stock = facts.get("availability")
    if stock in {None, "unknown"}:
        status = Compliance.UNKNOWN
        reasons.append("the source does not state whether this is in stock")
    elif stock == "out_of_stock":
        status = Compliance.FAIL
        reasons.append("out of stock at the source")
    elif stock == "preorder":
        reasons.append("available on preorder, not on hand")
    else:
        reasons.append(f"availability: {stock}")

    ships_to = str(facts.get("ships_to") or facts.get("destination") or "").upper()
    for criterion in criteria:
        if criterion.field in {"destination", "ships_to"}:
            wanted = str(criterion.value or "").upper()
            if not ships_to:
                status = Compliance.UNKNOWN
                reasons.append(f"the source does not say where it ships; {wanted} is unconfirmed")
            elif ships_to == wanted or ships_to == "*":
                reasons.append(f"ships to {wanted}")
            else:
                status = Compliance.FAIL
                reasons.append(f"ships to {ships_to}, not {wanted}")
        assessment = assess(criterion, facts, rates=rates)
        compliance = _compliance(assessment)
        verdicts.append(CriterionVerdict(criterion, Gate.AVAILABILITY, compliance, assessment.reason))
        if compliance is Compliance.FAIL:
            status = Compliance.FAIL
            reasons.append(assessment.reason)
        elif compliance is Compliance.UNKNOWN and status is Compliance.PASS:
            status = Compliance.UNKNOWN
            reasons.append(assessment.reason)
    if not reasons:
        reasons.append("availability and destination are not stated")
        status = Compliance.UNKNOWN
    return GateResult(Gate.AVAILABILITY, status, tuple(reasons)), verdicts


def _exclusions(
    facts: Mapping[str, object],
    criteria: Sequence[Criterion],
    *,
    rates: RateTable | None,
    category: str | None,
) -> tuple[GateResult, list[CriterionVerdict]]:
    verdicts: list[CriterionVerdict] = []
    reasons: list[str] = []
    status = Compliance.PASS
    for criterion in criteria:
        assessment = assess(criterion, facts, rates=rates, category=category)
        compliance = _compliance(assessment)
        blocking = compliance in {Compliance.FAIL, Compliance.UNKNOWN}
        verdicts.append(
            CriterionVerdict(criterion, Gate.EXCLUSIONS, compliance, assessment.reason, blocking)
        )
        if compliance is Compliance.FAIL:
            status = Compliance.FAIL
            reasons.append(assessment.reason)
        elif compliance is Compliance.UNKNOWN and status is Compliance.PASS:
            status = Compliance.UNKNOWN
            reasons.append(assessment.reason)
    if not reasons:
        reasons.append("no stated exclusion applies")
    return GateResult(Gate.EXCLUSIONS, status, tuple(reasons)), verdicts


def _budget(
    facts: Mapping[str, object],
    criteria: Sequence[Criterion],
    *,
    rates: RateTable | None,
    delivered: Mapping[str, object] | None,
) -> tuple[GateResult, list[CriterionVerdict]]:
    """Gate 4. A price rule is compared with the price; a delivered rule with what is known of the
    delivered total - and an incomplete total is UNKNOWN, never the price pretending to be the total.
    """
    verdicts: list[CriterionVerdict] = []
    reasons: list[str] = []
    status = Compliance.PASS
    for criterion in criteria:
        if criterion.field in {"delivered_cost", "total_cost"}:
            compliance, reason = _delivered_check(criterion, delivered)
        else:
            assessment = assess(criterion, facts, rates=rates)
            compliance, reason = _compliance(assessment), assessment.reason
        mandatory = criterion.priority is Priority.MANDATORY
        blocking = compliance is not Compliance.PASS and mandatory
        verdicts.append(CriterionVerdict(criterion, Gate.BUDGET, compliance, reason, blocking))
        if compliance is Compliance.FAIL:
            if mandatory:
                status = Compliance.FAIL
            reasons.append(reason)
        elif compliance in {Compliance.UNKNOWN, Compliance.CONFLICT, Compliance.STALE}:
            if status is Compliance.PASS:
                status = compliance
            reasons.append(reason)
    if not reasons:
        reasons.append("no budget was set")
    return GateResult(Gate.BUDGET, status, tuple(reasons)), verdicts


def _delivered_check(
    criterion: Criterion, delivered: Mapping[str, object] | None
) -> tuple[Compliance, str]:
    if not delivered:
        return Compliance.UNKNOWN, "no delivered-cost breakdown was assembled for this item"
    incomplete = bool(delivered.get("incomplete"))
    total = delivered.get("total")
    known = delivered.get("known_total")
    currency = delivered.get("currency")
    limit = _money(criterion.value, criterion.unit or cast(str | None, currency))
    if limit is None:
        return Compliance.UNKNOWN, "the budget ceiling itself is not a readable amount"
    if incomplete or total is None:
        if isinstance(known, Decimal) and known > limit[0]:
            return (
                Compliance.FAIL,
                f"already {known} {currency} before the unknown components: over the {limit[0]} limit",
            )
        return (
            Compliance.UNKNOWN,
            f"delivered cost is incomplete ({delivered.get('note', 'a component is unknown')}), "
            "so the budget cannot be confirmed",
        )
    if isinstance(total, Decimal):
        if total <= limit[0]:
            return Compliance.PASS, f"{total} {currency} delivered, within {limit[0]}"
        return Compliance.FAIL, f"{total} {currency} delivered exceeds the limit of {limit[0]}"
    return Compliance.UNKNOWN, "the delivered total is not a readable amount"


def _arrival(facts: Mapping[str, object], arrived: date) -> str:
    """How the arrival is said: the shop's own lead time when it gave one, else the date it implies."""
    days = facts.get("delivery_days")
    if isinstance(days, int) and not isinstance(days, bool):
        unit = "day" if days == 1 else "days"
        return f"in {days} {unit} ({arrived.isoformat()})"
    return arrived.isoformat()


def _deadline(
    facts: Mapping[str, object],
    criteria: Sequence[Criterion],
    *,
    config: RankingConfig,
    today: date | None,
) -> tuple[GateResult, list[CriterionVerdict]]:
    verdicts: list[CriterionVerdict] = []
    reasons: list[str] = []
    status = Compliance.PASS
    confidence = _confidence(facts, "delivery_confidence")
    for criterion in criteria:
        if criterion.field not in DEADLINE_FIELDS:
            continue
        wanted = _as_date(criterion.value)
        arrived = _as_date(facts.get("delivery_date"))
        if wanted is None:
            compliance, reason = Compliance.UNKNOWN, "the deadline is not a readable date"
        elif arrived is None:
            compliance = Compliance.UNKNOWN
            reason = f"no delivery date is stated, so {wanted.isoformat()} cannot be confirmed"
        elif arrived > wanted:
            compliance = Compliance.FAIL
            reason = f"arrives {_arrival(facts, arrived)}, after the {wanted.isoformat()} deadline"
        elif confidence is not None and confidence < config.deadline_confidence:
            compliance = Compliance.UNKNOWN
            reason = (
                f"arrives {_arrival(facts, arrived)} on an estimate at {confidence:.2f} confidence, "
                f"below the {config.deadline_confidence:.2f} the deadline requires"
            )
        else:
            compliance = Compliance.PASS
            reason = f"arrives {_arrival(facts, arrived)}, within {wanted.isoformat()}"
        blocking = criterion.priority is Priority.MANDATORY and compliance is not Compliance.PASS
        verdicts.append(CriterionVerdict(criterion, Gate.DEADLINE, compliance, reason, blocking))
        if compliance is Compliance.FAIL:
            if criterion.priority is Priority.MANDATORY:
                status = Compliance.FAIL
            reasons.append(reason)
        elif compliance is Compliance.UNKNOWN and status is Compliance.PASS:
            if criterion.priority is Priority.MANDATORY:
                status = Compliance.UNKNOWN
            reasons.append(reason)
    if not reasons:
        reasons.extend(row.reason for row in verdicts)
    if not reasons:
        reasons.append("no deadline was set")
    return GateResult(Gate.DEADLINE, status, tuple(reasons)), verdicts


def _category(
    facts: Mapping[str, object],
    criteria: Sequence[Criterion],
    *,
    rates: RateTable | None,
    category: str | None,
    today: date | None,
) -> tuple[GateResult, list[CriterionVerdict]]:
    verdicts: list[CriterionVerdict] = []
    reasons: list[str] = []
    status = Compliance.PASS
    for criterion in criteria:
        assessment = assess(criterion, facts, rates=rates, category=category, today=today)
        compliance = _compliance(assessment)
        blocking = criterion.priority is Priority.MANDATORY and compliance is not Compliance.PASS
        verdicts.append(
            CriterionVerdict(criterion, Gate.CATEGORY, compliance, assessment.reason, blocking)
        )
        if compliance is Compliance.FAIL:
            if criterion.priority is Priority.MANDATORY:
                status = Compliance.FAIL
            reasons.append(assessment.reason)
        elif compliance is Compliance.UNKNOWN and status is Compliance.PASS:
            if criterion.priority is Priority.MANDATORY:
                status = Compliance.UNKNOWN
            reasons.append(assessment.reason)
    if not reasons:
        reasons.append("no category requirement is stated")
    return GateResult(Gate.CATEGORY, status, tuple(reasons)), verdicts


def _evidence(
    criteria: Sequence[Criterion],
    resolutions: Mapping[str, Resolution],
    *,
    user_allows_unknowns: bool,
) -> tuple[GateResult, list[CriterionVerdict]]:
    """Gate 7: the mandatory fields have to be backed, and stale critical facts are not choice-ready."""
    verdicts: list[CriterionVerdict] = []
    reasons: list[str] = []
    status = Compliance.PASS
    for criterion in criteria:
        resolution = resolutions.get(criterion.field)
        if resolution is None or criterion.priority is not Priority.MANDATORY:
            continue
        compliance = resolution.compliance(user_allows_unknown=user_allows_unknowns)
        if not resolution.ranked_eligible() and compliance is Compliance.PASS:
            compliance = Compliance.STALE
        blocking = compliance is not Compliance.PASS
        reason = f"{criterion.field}: {resolution.reason}"
        verdicts.append(CriterionVerdict(criterion, Gate.EVIDENCE, compliance, reason, blocking))
        if compliance is Compliance.FAIL:
            status = Compliance.FAIL
            reasons.append(reason)
        elif compliance is not Compliance.PASS and status is Compliance.PASS:
            status = compliance
            reasons.append(reason)
    if not reasons:
        reasons.append("every mandatory field a resolution covers is backed")
    return GateResult(Gate.EVIDENCE, status, tuple(reasons)), verdicts


def _compliance(assessment: Any) -> Compliance:
    outcome = cast(Outcome, assessment.outcome)
    return {
        Outcome.PASS: Compliance.PASS,
        Outcome.FAIL: Compliance.FAIL,
        Outcome.UNKNOWN: Compliance.UNKNOWN,
        Outcome.NOT_APPLICABLE: Compliance.NOT_APPLICABLE,
    }[outcome]


def _blocking(gate: GateResult, verdicts: Sequence[CriterionVerdict],
              *, user_allows_unknowns: bool) -> bool:
    """A gate keeps an item out when it failed, or when what it could not confirm was mandatory."""
    if gate.compliance is Compliance.FAIL:
        return True
    if gate.compliance is Compliance.PASS:
        return False
    if user_allows_unknowns and gate.compliance is Compliance.UNKNOWN:
        return False
    if gate.gate is Gate.EVIDENCE:
        return True
    explicit = [row for row in verdicts if row.gate is gate.gate]
    if explicit:
        return any(row.blocking for row in explicit)
    return gate.gate in {Gate.AVAILABILITY, Gate.BUDGET}


def evaluate(
    facts: Mapping[str, object],
    criteria: Sequence[Criterion],
    *,
    config: RankingConfig,
    resolutions: Mapping[str, Resolution] | None = None,
    delivered: Mapping[str, object] | None = None,
    rates: RateTable | None = None,
    today: date | None = None,
    category: str | None = None,
    destination: str | None = None,
    user_allows_unknowns: bool = False,
) -> ItemVerdict:
    """Run gates 1-7 in order and return one outcome, with every rule's own verdict attached.

    ``resolutions`` comes from :mod:`shopping_agent.evidence.resolve`: it is what turns "the source
    never said" into ``UNKNOWN`` at gate 7 rather than into a silent pass. ``delivered`` comes from
    :mod:`shopping_agent.ranking.cost` so a cost rule is judged on the delivered total, not the sticker.
    """
    board = tuple(criteria)
    grouped: dict[Gate, list[Criterion]] = {gate: [] for gate in Gate}
    for criterion in board:
        grouped[gate_for(criterion)].append(criterion)

    category_name = category or next(
        (str(criterion.value) for criterion in board if criterion.field == "category"), None
    )

    identity, identity_rows = _identity(facts, grouped[Gate.IDENTITY], config)
    availability, availability_rows = _availability(
        facts, grouped[Gate.AVAILABILITY], destination=destination, rates=rates
    )
    exclusions, exclusion_rows = _exclusions(
        facts, grouped[Gate.EXCLUSIONS], rates=rates, category=category_name
    )
    budget, budget_rows = _budget(facts, grouped[Gate.BUDGET], rates=rates, delivered=delivered)
    deadline, deadline_rows = _deadline(facts, grouped[Gate.DEADLINE], config=config, today=today)
    category_gate, category_rows = _category(
        facts, grouped[Gate.CATEGORY], rates=rates, category=category_name, today=today
    )
    evidence, evidence_rows = _evidence(
        grouped[Gate.EVIDENCE] or tuple(
            criterion for criterion in board if criterion.priority is Priority.MANDATORY
        ),
        resolutions or {},
        user_allows_unknowns=user_allows_unknowns,
    )

    gates = (identity, availability, exclusions, budget, deadline, category_gate, evidence)
    rows = (
        identity_rows
        + availability_rows
        + exclusion_rows
        + budget_rows
        + deadline_rows
        + category_rows
        + evidence_rows
    )

    blocking = [
        row
        for row in gates
        if _blocking(row, rows, user_allows_unknowns=user_allows_unknowns)
    ]
    if any(row.compliance is Compliance.FAIL for row in gates):
        outcome = ItemOutcome.NON_COMPLIANT
    elif blocking:
        outcome = ItemOutcome.UNVERIFIED
    else:
        outcome = ItemOutcome.COMPLIANT

    unknown_fields = tuple(
        dict.fromkeys(
            row.field
            for row in rows
            if row.compliance in {Compliance.UNKNOWN, Compliance.CONFLICT, Compliance.STALE}
        )
    )
    return ItemVerdict(
        record_id=str(facts.get("record_id") or ""),
        outcome=outcome,
        gates=gates,
        criteria=tuple(rows),
        unknown_fields=unknown_fields,
        allowed_unknowns=user_allows_unknowns,
    )


@dataclass(frozen=True)
class Relaxation:
    """One gate relaxed, and how many options that would return (DOC-04 §8, no-result screen)."""

    gate: int
    name: str
    would_return: int

    @property
    def label(self) -> str:
        return f"allowing {self.name} would bring back {self.would_return} option(s)"


@dataclass(frozen=True)
class Summary:
    compliant: int = 0
    non_compliant: int = 0
    unverified: int = 0
    by_gate: Mapping[int, int] = field(default_factory=dict)
    violations: tuple[str, ...] = ()

    @property
    def total(self) -> int:
        return self.compliant + self.non_compliant + self.unverified

    @property
    def zero_violation(self) -> bool:
        """The release-blocking invariant: no compliant item carries a failed gate."""
        return not self.violations

    @property
    def label(self) -> str:
        return (
            f"{self.compliant} compliant, {self.unverified} unverified, "
            f"{self.non_compliant} ruled out"
        )


def summarise(verdicts: Sequence[ItemVerdict]) -> Summary:
    by_gate: dict[int, int] = {}
    violations: list[str] = []
    for verdict in verdicts:
        if verdict.compliant and verdict.failed_gates:
            violations.append(
                f"{verdict.record_id} is labelled compliant but failed gate(s) "
                + ", ".join(str(number) for number in verdict.failed_gates)
            )
        gate = verdict.blocking_gate
        if gate is not None:
            by_gate[gate] = by_gate.get(gate, 0) + 1
    counts = {outcome: 0 for outcome in ItemOutcome}
    for verdict in verdicts:
        counts[verdict.outcome] += 1
    return Summary(
        compliant=counts[ItemOutcome.COMPLIANT],
        non_compliant=counts[ItemOutcome.NON_COMPLIANT],
        unverified=counts[ItemOutcome.UNVERIFIED],
        by_gate=by_gate,
        violations=tuple(violations),
    )


def relaxation_candidates(verdicts: Sequence[ItemVerdict]) -> tuple[Relaxation, ...]:
    """Which single rule, relaxed alone, would return options - biggest first, never applied here."""
    counts: dict[int, int] = {}
    for verdict in verdicts:
        if verdict.compliant:
            continue
        gate = verdict.blocking_gate
        if gate is None or len({row.gate for row in verdict.gates if row.blocking}) != 1:
            continue
        counts[gate] = counts.get(gate, 0) + 1
    rows = [
        Relaxation(gate=number, name=GATE_NAMES[Gate(number)], would_return=count)
        for number, count in counts.items()
    ]
    return tuple(sorted(rows, key=lambda row: (-row.would_return, row.gate)))
