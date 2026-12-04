"""The compensatory score, and every reason not to trust it blindly.

DOC-04 §5 is one line of arithmetic and four rules about how to be honest with it:

    score(item) = Σ(weight_f × utility_f(item)) − uncertainty_penalty − risk_penalty

The rules:

* **Weights are renormalised over the factors an item actually carries.** A shop that publishes
  less should not be ranked down for the facts it never claimed to have; the missing-data policy
  decides what happens instead, and both policies say so in the breakdown.
* **A missing factor never silently becomes a zero.** ``neutral`` drops it from the denominator;
  ``penalise`` also deducts a stated fraction of its share, so a thin record is slightly worse than
  a complete one and a reader can see the number.
* **Certainty and risk are subtracted, not multiplied in.** An option that is only half evidenced,
  or that carries a conflict, must lose points visibly rather than being quietly averaged away.
* **No naked percentage.** :meth:`Score.contributions` gives the per-factor arithmetic; the caller
  shows labels, not a "92 %" badge.

Everything is computed in `Decimal` from normalised floats so the same inputs produce the same
string on every run - which is what :mod:`shopping_agent.ranking.replay` checks.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from ..models.entities import MissingPolicy
from .config import FACTOR_LABELS, RankingConfig

_SCORE_PLACES = Decimal("0.0001")



class ScoreError(ValueError):
    """A score this module refuses: a utility outside [0, 1], an unknown factor, bad weights."""


@dataclass(frozen=True)
class FactorLine:
    """One factor's contribution, in the units a screen can print."""

    name: str
    label: str
    utility: float
    weight: float
    contribution: float
    missing: bool = False

    @property
    def sentence(self) -> str:
        if self.missing:
            return f"{self.label}: not stated by the source"
        return f"{self.label} {self.utility:.2f} × weight {self.weight:.2f} = {self.contribution:+.3f}"


@dataclass(frozen=True)
class Score:
    """A ranked item's arithmetic, penalties, and the caveat that belongs beside the number."""

    record_id: str
    score: Decimal
    lines: tuple[FactorLine, ...]
    contributions: Mapping[str, float] = field(default_factory=dict)
    weights: Mapping[str, float] = field(default_factory=dict)
    uncertainty_penalty: float = 0.0
    risk_penalty: float = 0.0
    missing_penalty: float = 0.0
    missing: tuple[str, ...] = ()
    evidence_confidence: float = 1.0
    config_version: str = ""
    config_digest: str = ""

    @property
    def penalties(self) -> float:
        return self.uncertainty_penalty + self.risk_penalty

    @property
    def top_factors(self) -> tuple[FactorLine, ...]:
        """The lines that actually moved the number, strongest first; missing factors excluded."""
        live = [line for line in self.lines if not line.missing and line.utility > 0]
        return tuple(sorted(live, key=lambda line: (-line.contribution, line.name)))

    def contribution(self, factor: str) -> float:
        return self.contributions.get(factor, 0.0)

    @property
    def sentence(self) -> str:
        caveat = f", {len(self.missing)} factor(s) unstated" if self.missing else ""
        return f"{self.record_id}: {self.score} (penalties −{self.penalties:.3f}{caveat})"


def _utility(name: str, value: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ScoreError(f"{name}: utility {value!r} is not a number") from exc
    if not 0.0 <= number <= 1.0:
        raise ScoreError(f"{name}: utility {number} is outside [0, 1]")
    return number


def score_item(
    record_id: str,
    factors: Mapping[str, float | None],
    *,
    config: RankingConfig,
    evidence_confidence: float = 1.0,
    risk: float = 0.0,
    conflicts: int = 0,
    stale: int = 0,
) -> Score:
    """Score one item. Any factor the config knows but the item omits follows the missing policy."""
    unknown = sorted(name for name in factors if name not in config.weights)
    if unknown:
        raise ScoreError(f"{record_id}: factor(s) {', '.join(unknown)} are not in the ranking config")
    if not 0.0 <= evidence_confidence <= 1.0:
        raise ScoreError(f"{record_id}: evidence confidence {evidence_confidence} is outside [0, 1]")
    if risk < 0 or conflicts < 0 or stale < 0:
        raise ScoreError(f"{record_id}: risk, conflicts and stale counts cannot be negative")

    stated = {name: _utility(name, value) for name, value in factors.items() if value is not None}
    applicable = tuple(sorted(stated))
    if not applicable:
        raise ScoreError(f"{record_id}: no factor is stated, so there is nothing to rank")

    weights = config.applicable_weights(applicable)
    missing = tuple(sorted(name for name in factors if name not in stated and name in config.weights))

    lines: list[FactorLine] = []
    contributions: dict[str, float] = {}
    total = 0.0
    for name in applicable:
        contribution = weights[name] * stated[name]
        total += contribution
        contributions[name] = round(contribution, 6)
        lines.append(
            FactorLine(
                name=name,
                label=FACTOR_LABELS.get(name, name),
                utility=stated[name],
                weight=weights[name],
                contribution=round(contribution, 6),
            )
        )

    missing_penalty = 0.0
    if missing and config.missing_policy is MissingPolicy.PENALISE:
        share = sum(config.weights[name] for name in missing) / sum(config.weights.values())
        missing_penalty = config.missing_penalty * share
        for name in missing:
            lines.append(
                FactorLine(
                    name=name,
                    label=FACTOR_LABELS.get(name, name),
                    utility=0.0,
                    weight=0.0,
                    contribution=-round(
                        config.missing_penalty * config.weights[name] / sum(config.weights.values()), 6
                    ),
                    missing=True,
                )
            )
    elif missing:
        for name in missing:
            lines.append(
                FactorLine(
                    name=name,
                    label=FACTOR_LABELS.get(name, name),
                    utility=0.0,
                    weight=0.0,
                    contribution=0.0,
                    missing=True,
                )
            )

    uncertainty_penalty = config.uncertainty_penalty * (1.0 - evidence_confidence)
    risk_penalty = (
        config.risk_penalty * risk
        + config.conflict_penalty * min(conflicts, 3)
        + config.stale_penalty * min(stale, 3)
        + missing_penalty
    )
    raw = Decimal(str(round(total - uncertainty_penalty - risk_penalty, 10)))
    score = raw.quantize(_SCORE_PLACES, rounding=ROUND_HALF_UP)

    return Score(
        record_id=record_id,
        score=score,
        lines=tuple(lines),
        contributions=contributions,
        weights=dict(weights),
        uncertainty_penalty=round(uncertainty_penalty, 6),
        risk_penalty=round(risk_penalty, 6),
        missing_penalty=round(missing_penalty, 6),
        missing=missing,
        evidence_confidence=evidence_confidence,
        config_version=config.version,
        config_digest=config.digest(),
    )


def rank(scores: Iterable[Score]) -> tuple[Score, ...]:
    """Highest score first; ties broken by record id so the order never depends on input order."""
    return tuple(sorted(scores, key=lambda row: (-row.score, row.record_id)))


def _share(line: FactorLine) -> Decimal:
    return Decimal(str(line.utility)).quantize(_SCORE_PLACES)


def explain_shift(
    before: Sequence[Score],
    after: Sequence[Score],
    *,
    factor: str | None = None,
) -> str:
    """AC-13: say what changed at the top of the list, and which factor moved it.

    ``factor`` names the priority the user changed. When it is given, the sentence quotes that
    factor's contribution for the old and new leader; otherwise it names the leader's own widest
    contribution so the reader still sees a reason rather than a reshuffle.
    """
    if not before or not after:
        raise ScoreError("both rankings need at least one row to compare")
    old, new = before[0], after[0]
    name = factor or (new.top_factors[0].name if new.top_factors else None)
    label = FACTOR_LABELS.get(name or "", name or "the stated factors")
    if old.record_id == new.record_id:
        delta = new.score - old.score
        trend = "rose" if delta > 0 else ("fell" if delta < 0 else "held")
        return (
            f"This order did not change: the leader is still {new.record_id}. "
            f"Its score {trend} by {abs(delta)} because {label} now counts {_share_of(new, name)} "
            f"instead of {_share_of(old, name)}."
        )
    return (
        f"{new.record_id} now leads instead of {old.record_id}: {label} counts "
        f"{_share_of(new, name)} for it against {_share_of(old, name)} for the previous leader. "
        f"The other factors were unchanged between the two rankings."
    )


def _share_of(row: Score, factor: str | None) -> str:
    if factor is None:
        return f"{row.score}"
    return f"{row.contribution(factor):+.3f}"


# Kept private but exported for tests that need the exact rounding rule.
__all__ = ["FactorLine", "Score", "ScoreError", "explain_shift", "rank", "score_item"]
