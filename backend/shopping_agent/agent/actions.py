"""The named actions a person can ask for once the options are on screen.

The brief names nine of them (R9): top 10, best 3, cheaper, arrives sooner, prioritise quality,
prioritise fit, different brands, rerank and choose for me. This module owns the ordering of eight
of them; *choose* stays in ``ranking/choose.py`` because a choice has to name its trade-off.

One rule governs everything here: a listing that does not state a fact cannot be sorted by it. An
option whose delivery time is unstated is not "slow" - it is unknown, so it is listed after the
options that do state one, and the sentence beside the list says how many were moved for want of a
fact. Nothing in this module invents a rating, a delivery date or a size that the shop did not
publish.
"""

from __future__ import annotations

import contextlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from typing import Any, Protocol, cast

from ..enrich.reviews import ReviewSet, load_sets
from ..models.entities import Compliance
from ..ranking.config import FACTOR_LABELS
from ..ranking.constraints import ItemVerdict
from ..ranking.score import Score

#: Every action the API accepts, in the brief's own words.
ACTIONS: tuple[str, ...] = (
    "top10",
    "top3",
    "cheaper",
    "sooner",
    "quality",
    "fit",
    "brands",
    "rerank",
    "choose",
)

#: What a rerank may name, including the brief's phrasing for the same factor.
PRIORITY_ALIASES: Mapping[str, str] = {
    "price": "cost",
    "cheaper": "cost",
    "cost": "cost",
    "delivery": "delivery",
    "sooner": "delivery",
    "quality": "quality",
    "fit": "fit",
    "material": "material",
    "returns": "returns",
    "evidence": "evidence",
    "comfort": "comfort",
    "style": "style",
}

#: Below this many reviews a mean rating is an anecdote, not evidence.
MIN_REVIEWS = 3
#: A delivery this many days out, or later, earns no credit for speed.
MAX_SOON_DAYS = 30.0


class ActionError(ValueError):
    """An action this module refuses: an unknown kind, a rerank with nothing to rerank by."""


class ActionRow(Protocol):
    """What one evaluated option must expose for these orderings: the record, its verdict, its score."""

    @property
    def record(self) -> Any: ...

    @property
    def cost(self) -> Any: ...

    @property
    def verdict(self) -> ItemVerdict: ...

    @property
    def score(self) -> Score: ...


@dataclass(frozen=True)
class ActionOutcome:
    """The rows in the order the person asked for, with the sentence that says how they got there."""

    kind: str
    label: str
    note: str
    moved: int
    rows: tuple[ActionRow, ...]


@lru_cache(maxsize=1)
def _review_sets() -> tuple[ReviewSet, ...]:
    """The frozen review captures, read once per process; absent captures are not an error."""
    with contextlib.suppress(OSError, ValueError):
        return load_sets()
    return ()


def _review_by_subject() -> dict[str, ReviewSet]:
    return {review_set.subject_id: review_set for review_set in _review_sets()}


def _days_until(raw: object, today: date) -> float | None:
    """How many days a stated delivery date is away; ``None`` when the date cannot be read."""
    if isinstance(raw, date):
        return float((raw - today).days)
    if not isinstance(raw, str) or not raw.strip():
        return None
    with contextlib.suppress(ValueError):
        return float((date.fromisoformat(raw.strip()[:10]) - today).days)
    return None


def _number(raw: object) -> float | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int | float):
        return float(raw)
    if isinstance(raw, str):
        with contextlib.suppress(ValueError):
            return float(raw.strip())
    return None


def _delivery_utility(row: ActionRow, today: date) -> float | None:
    raw = row.record.raw if isinstance(row.record.raw, dict) else {}
    days = _days_until(raw.get("delivery_date"), today)
    if days is None:
        days = _number(raw.get("delivery_days"))
    if days is None:
        return None
    if days <= 2:
        return 1.0
    share = 1.0 - (days - 2.0) / (MAX_SOON_DAYS - 2.0)
    return round(max(0.0, min(1.0, share)), 4)


def _quality_utility(row: ActionRow) -> float | None:
    review_set = _review_by_subject().get(row.record.record_id)
    if review_set is None or len(review_set.reviews) < MIN_REVIEWS:
        return None
    mean = sum(review.rating for review in review_set.reviews) / len(review_set.reviews)
    return round(max(0.0, min(1.0, mean / 5.0)), 4)


def _fit_utility(row: ActionRow) -> float | None:
    """How much the listing lets a person judge fit: a passing size rule, a chart, or a size."""
    rule = next((verdict for verdict in row.verdict.criteria if verdict.field == "size"), None)
    if rule is not None and rule.compliance is Compliance.PASS:
        return 1.0
    raw = row.record.raw if isinstance(row.record.raw, dict) else {}
    chart = bool(row.record.chart_image_url) or bool(raw.get("size_chart"))
    stated = bool(row.record.size)
    if chart and stated:
        return 0.7
    if chart:
        return 0.6
    if stated:
        return 0.5
    return None


def _line_utility(row: ActionRow, factor: str) -> float | None:
    for line in row.score.lines:
        if line.name == factor and not line.missing:
            return float(line.utility)
    return None


def _utility(row: ActionRow, factor: str, today: date) -> float | None:
    """A factor's utility for one row: the live signal first, then the score's own arithmetic."""
    signal: float | None = None
    if factor == "delivery":
        signal = _delivery_utility(row, today)
    elif factor == "quality":
        signal = _quality_utility(row)
    elif factor == "fit":
        signal = _fit_utility(row)
    if signal is not None:
        return signal
    return _line_utility(row, factor)


def _by_utility(rows: Sequence[ActionRow], utilities: Sequence[float | None]) -> tuple[ActionRow, ...]:
    """Highest utility first, ties by score then id; rows with no reading keep their order below."""
    indexed = list(enumerate(rows))
    valued = [(utilities[index], index, row) for index, row in indexed if utilities[index] is not None]
    valued.sort(key=lambda item: (-cast(float, item[0]), -float(item[2].score.score), item[2].record.record_id))
    missing = [row for index, row in indexed if utilities[index] is None]
    return tuple(item[2] for item in valued) + tuple(missing)


def _moved(before: Sequence[ActionRow], after: Sequence[ActionRow]) -> int:
    return sum(1 for old, new in zip(before, after, strict=True) if old.record.record_id != new.record.record_id)


def _identity(kind: str, rows: Sequence[ActionRow]) -> ActionOutcome:
    return ActionOutcome(
        kind=kind,
        label="the ranking as scored",
        note="The options in the order the rules and the stated weights produced.",
        moved=0,
        rows=tuple(rows),
    )


def _cheaper(rows: Sequence[ActionRow]) -> ActionOutcome:
    """Cheapest delivered total first - and a total that is unknown is not a cheap one."""
    known: dict[int, tuple[str, Any]] = {}
    for index, row in enumerate(rows):
        total = row.cost.total
        if total is not None:
            known[index] = (total.currency, total.amount)
    currencies = {currency for currency, _ in known.values()}
    valued = sorted(known, key=lambda index: (known[index][0], known[index][1], -float(rows[index].score.score)))
    missing = [index for index in range(len(rows)) if index not in known]
    ordered = tuple(rows[index] for index in valued) + tuple(rows[index] for index in missing)
    if missing:
        note = (
            f"{len(missing)} of {len(rows)} options do not state tax or shipping, so their delivered "
            "total cannot be compared; they are listed after the options that do."
        )
    else:
        note = "Every option states enough to compare its delivered total."
    if len(currencies) > 1:
        note += (
            f" Totals are stated in {len(currencies)} currencies "
            f"({', '.join(sorted(currencies))}), so they are compared only within each currency."
        )
    return ActionOutcome(
        kind="cheaper",
        label="cheapest delivered total first",
        note=note,
        moved=_moved(rows, ordered),
        rows=ordered,
    )


def _boost(kind: str, factor: str, rows: Sequence[ActionRow], today: date, label: str) -> ActionOutcome:
    utilities = [_utility(row, factor, today) for row in rows]
    ordered = _by_utility(rows, utilities)
    valued = sum(1 for value in utilities if value is not None)
    if factor == "delivery":
        note = (
            f"{valued} of {len(rows)} options state a delivery time. The others are listed after "
            "them because no listing said when they arrive - not because they are slow."
        )
    elif factor == "quality":
        note = (
            f"{valued} of {len(rows)} options carry at least {MIN_REVIEWS} reviews. The others keep "
            "their scored order below, because there is no review evidence to rank them by."
        )
    else:
        note = (
            f"{valued} of {len(rows)} options state a size or publish a size chart. Fit is judged "
            "from that evidence only; an option that states neither was not assumed to fit."
        )
    return ActionOutcome(kind=kind, label=label, note=note, moved=_moved(rows, ordered), rows=ordered)


def _brands(rows: Sequence[ActionRow]) -> ActionOutcome:
    """One option per brand first, then the rest: different shops, not the same coat five times."""
    seen: dict[str, int] = {}
    first: list[ActionRow] = []
    rest: list[ActionRow] = []
    for row in rows:
        brand = (row.record.brand or "").strip().casefold() or "~not-stated"
        if seen.get(brand, 0) == 0:
            first.append(row)
            seen[brand] = 1
        else:
            rest.append(row)
    ordered = tuple(first) + tuple(rest)
    note = (
        f"{len(first)} different brands across {len(rows)} options. The list leads with one option "
        "per brand; a brand's other options follow once every brand has had its turn."
    )
    return ActionOutcome(
        kind="brands",
        label="one per brand first",
        note=note,
        moved=_moved(rows, ordered),
        rows=ordered,
    )


def _clean_weights(weights: Mapping[object, object]) -> dict[str, float]:
    cleaned: dict[str, float] = {}
    for name, value in weights.items():
        factor = PRIORITY_ALIASES.get(str(name).strip().casefold())
        if factor is None:
            known = ", ".join(sorted(set(PRIORITY_ALIASES)))
            raise ActionError(f"unknown factor {name!r}; name one of: {known}")
        number = _number(value)
        if number is None:
            raise ActionError(f"weight for {name!r} is not a number: {value!r}")
        if number < 0:
            raise ActionError(f"weight for {name!r} cannot be negative")
        cleaned[factor] = number
    if not cleaned:
        raise ActionError("a rerank needs at least one weight")
    if sum(cleaned.values()) <= 0:
        raise ActionError("a rerank needs at least one weight above zero")
    return cleaned


def _rerank(rows: Sequence[ActionRow], params: Mapping[str, object], today: date) -> ActionOutcome:
    priority = params.get("prioritise", params.get("priority", params.get("factor")))
    weights = params.get("weights")
    if priority is not None:
        factor = PRIORITY_ALIASES.get(str(priority).strip().casefold())
        if factor is None:
            known = ", ".join(sorted(set(PRIORITY_ALIASES)))
            raise ActionError(f"unknown priority {priority!r}; name one of: {known}")
        return _boost(
            "rerank",
            factor,
            rows,
            today,
            f"{FACTOR_LABELS.get(factor, factor)} first",
        )
    if isinstance(weights, Mapping):
        cleaned = _clean_weights(cast(Mapping[object, object], weights))
        utilities: list[float | None] = []
        for row in rows:
            row_weights = 0.0
            row_total = 0.0
            for factor, weight in cleaned.items():
                value = _utility(row, factor, today)
                if value is None:
                    continue
                row_weights += weight
                row_total += weight * value
            utilities.append(round(row_total / row_weights, 4) if row_weights else None)
        ordered = _by_utility(rows, utilities)
        valued = sum(1 for value in utilities if value is not None)
        note = (
            "Re-scored with the weights you gave ("
            + ", ".join(f"{FACTOR_LABELS.get(name, name)} {weight:g}" for name, weight in cleaned.items())
            + f"). {valued} of {len(rows)} options carried at least one of those factors; the rest "
            "keep their scored order below because none of the weights applied to them."
        )
        return ActionOutcome(
            kind="rerank",
            label="re-scored with your weights",
            note=note,
            moved=_moved(rows, ordered),
            rows=ordered,
        )
    raise ActionError('A rerank needs params.prioritise (for example "delivery") or params.weights.')


def perform(
    kind: str,
    rows: Sequence[ActionRow],
    *,
    params: Mapping[str, object] | None = None,
    today: date | None = None,
) -> ActionOutcome:
    """Order ``rows`` the way ``kind`` asks. Every branch either answers or refuses with a reason."""
    if kind not in ACTIONS:
        raise ActionError(f"unknown action {kind!r}; name one of: {', '.join(ACTIONS)}")
    if kind == "choose":
        raise ActionError("choose is answered by ranking/choose.py, not by an ordering")
    moment = today or date.today()
    work = tuple(rows)
    if not work:
        return ActionOutcome(
            kind=kind,
            label="no options yet",
            note="There is no option on the table to order.",
            moved=0,
            rows=(),
        )
    if kind in {"top3", "top10"}:
        return _identity(kind, work)
    if kind == "cheaper":
        return _cheaper(work)
    if kind == "sooner":
        return _boost("sooner", "delivery", work, moment, "the soonest stated delivery first")
    if kind == "quality":
        return _boost("quality", "quality", work, moment, "the strongest review evidence first")
    if kind == "fit":
        return _boost("fit", "fit", work, moment, "the clearest fit evidence first")
    if kind == "brands":
        return _brands(work)
    return _rerank(work, params or {}, moment)


__all__ = ["ACTIONS", "ActionError", "ActionOutcome", "ActionRow", "perform"]
