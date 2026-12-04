"""Choose for me: one item, its reasons, its trade-off, its uncertainty and its closest rivals.

DOC-04 §8 sets the contract, and AC-10 is the test: "One item, trade-off, uncertainty and closest
alternatives are explained." A recommendation that lists only reasons to buy is not an
explanation - it is an advertisement. So this module is deliberately obliged to name the factor on
which the runner-up beats the pick, to say how much of the pick's picture is unread, and to give the
reason each alternative lost.

Nothing here computes a score. It reads :class:`~shopping_agent.ranking.score.Score` values, which
already carry their factor contributions and the digest of the config that made them.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal

from ..models.entities import Compliance
from .config import FACTOR_LABELS, RankingConfig
from .constraints import ItemVerdict
from .score import Score

MAX_REASONS = 6
MIN_REASONS = 3


@dataclass(frozen=True)
class Alternative:
    """A near miss, and the reason it lost - not merely that it scored less."""

    record_id: str
    score: Decimal
    why_not: str


@dataclass(frozen=True)
class Choice:
    """The pick, with the three things a person needs before trusting it."""

    record_id: str
    score: Decimal
    reasons: tuple[str, ...]
    trade_off: str
    uncertainty: str
    alternatives: tuple[Alternative, ...]
    label: str

    def sentence(self) -> str:
        return f"{self.label}: {self.reasons[0].lower()}. {self.trade_off} {self.uncertainty}"


@dataclass(frozen=True)
class Relaxation:
    """One rule, removed on its own, and what that would re-admit."""

    field: str
    description: str
    would_admit: int


@dataclass(frozen=True)
class NoResult:
    """Nothing was compliant. Which gates did it, and the safe one-at-a-time relaxations."""

    eliminated_by: tuple[tuple[str, int], ...]
    relaxations: tuple[Relaxation, ...]
    sentence: str


def _label(title: str | None, record_id: str) -> str:
    return title.strip() if title and title.strip() else record_id


def _top_contributors(score: Score, count: int = 4) -> list[tuple[str, float]]:
    rows = [(name, value) for name, value in score.contributions.items() if value > 0]
    rows.sort(key=lambda row: (-row[1], row[0]))
    return rows[:count]


def choose(
    scored: Sequence[Score],
    *,
    config: RankingConfig,
    titles: Mapping[str, str] | None = None,
    limit: int = 3,
) -> Choice | None:
    """Pick the best-scoring item and explain it against its closest rivals.

    ``scored`` must already be restricted to items that passed the hard gates; choosing among
    non-compliant items is the one thing this function must never do.
    """
    ranked = sorted(scored, key=lambda item: (-item.score, item.record_id))
    if not ranked:
        return None

    best = ranked[0]
    titles = titles or {}
    label = _label(titles.get(best.record_id), best.record_id)

    reasons: list[str] = []
    for name, contribution in _top_contributors(best):
        reasons.append(
            f"{FACTOR_LABELS.get(name, name).capitalize()} is the {contribution:.2f} "
            f"contribution to the score"
        )
    if best.evidence_confidence >= 0.8:
        reasons.append("Most of the facts behind it were read, not inferred")
    elif best.evidence_confidence < 0.5:
        reasons.append("Only part of its picture could be verified, and the score says so")
    if best.missing:
        reasons.append(
            "It is still ranked without " + ", ".join(FACTOR_LABELS.get(name, name) for name in best.missing)
        )
    if len(reasons) < MIN_REASONS:
        reasons.append(f"It scored {best.score:.2f} against a field of {len(ranked)}")
        reasons.append(f"Its config digest is {best.config_digest}")
    reasons = reasons[:MAX_REASONS]

    alternatives: list[Alternative] = []
    for rival in ranked[1 : 1 + limit]:
        lost: tuple[str, float] | None = None
        for name, contribution in rival.contributions.items():
            mine = best.contributions.get(name, 0.0)
            better = lost is None or contribution - mine > lost[1] - best.contributions.get(lost[0], 0.0)
            if contribution > mine + 1e-9 and better:
                lost = (name, contribution)
        if lost is None:
            why = f"it scored {rival.score:.2f} against {best.score:.2f} with no single factor in its favour"
        else:
            gap = lost[1] - best.contributions.get(lost[0], 0.0)
            why = (
                f"it is stronger on {FACTOR_LABELS.get(lost[0], lost[0])} "
                f"({gap:+.2f}) but weaker overall ({rival.score:.2f} against {best.score:.2f})"
            )
        alternatives.append(Alternative(rival.record_id, rival.score, why))

    trade_off = _trade_off(best, ranked[1] if len(ranked) > 1 else None, len(ranked) - 1)
    uncertainty = _uncertainty(best)

    return Choice(
        record_id=best.record_id,
        score=best.score,
        reasons=tuple(reasons),
        trade_off=trade_off,
        uncertainty=uncertainty,
        alternatives=tuple(alternatives),
        label=label,
    )


def _trade_off(best: Score, runner_up: Score | None, compared: int) -> str:
    """Naming the compromise is mandatory, even when the pick is the best on every factor."""
    if runner_up is None:
        return "There was nothing else to compare it with, so the trade-off is untested."
    gains: list[tuple[str, float]] = []
    for name, contribution in runner_up.contributions.items():
        gap = contribution - best.contributions.get(name, 0.0)
        if gap > 1e-9:
            gains.append((name, gap))
    if not gains:
        return (
            "No runner-up beat it on any single factor; the cost is that the field was small, "
            f"so only {compared} other option(s) were compared."
        )
    gains.sort(key=lambda row: (-row[1], row[0]))
    name, gap = gains[0]
    if best.missing:
        missing = ", ".join(FACTOR_LABELS.get(item, item) for item in best.missing)
        return (
            f"It gives up {gap:.2f} of {FACTOR_LABELS.get(name, name)} to the runner-up, "
            f"and {missing} could not be read at all."
        )
    return (
        f"It gives up {gap:.2f} of {FACTOR_LABELS.get(name, name)} to the runner-up - "
        "a real compromise, stated rather than buried."
    )


def _uncertainty(best: Score) -> str:
    unread = 1.0 - best.evidence_confidence
    if unread <= 0.1 and not best.missing:
        return "Its evidence is nearly complete; the remaining risk is what no listing states."
    parts = [f"{unread * 100:.0f}% of its evidence is unread"]
    if best.missing:
        parts.append("no data for " + ", ".join(FACTOR_LABELS.get(item, item) for item in best.missing))
    if best.uncertainty_penalty > 0:
        parts.append(f"an uncertainty penalty of {best.uncertainty_penalty:.2f} is already applied")
    return "Uncertainty: " + "; ".join(parts) + "."


def no_result(
    verdicts: Sequence[ItemVerdict],
    *,
    gate_names: Mapping[int, str] | None = None,
) -> NoResult:
    """AC "no result": say which gates eliminated candidates and what one relaxation would admit.

    Relaxations are offered one at a time and only for gates that actually removed something, so
    the suggestion is measured against the real field rather than invented.
    """
    names = gate_names or {}
    counts: dict[int, int] = {}
    fields: dict[str, int] = {}
    for verdict in verdicts:
        if verdict.compliant:
            continue
        gate = verdict.blocking_gate
        if gate is None:
            continue
        counts[gate] = counts.get(gate, 0) + 1
        for row in verdict.criteria:
            if row.blocking and row.compliance is not Compliance.PASS:
                fields[row.criterion.field] = fields.get(row.criterion.field, 0) + 1

    eliminated = tuple(
        sorted(
            ((names.get(gate, f"gate {gate}"), count) for gate, count in counts.items()),
            key=lambda row: (-row[1], row[0]),
        )
    )
    relaxations = tuple(
        Relaxation(field, f"relax {field} by one step", count)
        for field, count in sorted(fields.items(), key=lambda row: (-row[1], row[0]))
    )
    if not eliminated:
        sentence = "Nothing was eliminated by a hard constraint, so the field itself was empty."
    else:
        first = eliminated[0]
        sentence = (
            f"{first[1]} option(s) went at {first[0]}. "
            "Relaxing one rule at a time is the safe way back: "
            + "; ".join(f"{item.field} would re-admit {item.would_admit}" for item in relaxations[:3])
        )
    return NoResult(eliminated_by=eliminated, relaxations=relaxations, sentence=sentence)
