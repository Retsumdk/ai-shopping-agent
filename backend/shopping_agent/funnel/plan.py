"""The query plan a requirement board produces, with no model in the loop.

Search is the expensive half of a mission, so the plan is a rule: the category the board fixed is the
query, plus at most one qualifier that narrows it; everything else on the board is a deterministic
filter and does not need a second request. When the board states nothing a search can use, the plan
says so rather than inventing a phrase. ``used_llm`` is written down (always false here) so a later
stage cannot quietly claim a model made this decision.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from ..models.entities import Criterion, Priority
from .budgets import BudgetConfig, Caps

MAX_QUERIES_PER_SOURCE = 2
_CATEGORY = "category"
_QUALIFIERS = ("material", "attribute", "keyword", "use_case")
_DELEGATED = Priority.DELEGATED


@dataclass(frozen=True)
class QuerySpec:
    """One search to send one source, with the caps that bound it and why it exists."""

    source_id: str
    text: str
    caps: Caps
    reason: str


@dataclass(frozen=True)
class FunnelPlan:
    category: str | None
    criteria: tuple[Criterion, ...]
    queries: tuple[QuerySpec, ...]
    used_llm: bool = False
    plan_id: str = field(default="")
    notes: tuple[str, ...] = field(default=())

    def for_source(self, source_id: str) -> tuple[QuerySpec, ...]:
        return tuple(query for query in self.queries if query.source_id == source_id)


def _values(criterion: Criterion) -> tuple[str, ...]:
    value = criterion.value
    if isinstance(value, str):
        return (value,) if value.strip() else ()
    if isinstance(value, Sequence):
        return tuple(str(item) for item in value if str(item).strip())
    return ()


def category_of(criteria: Iterable[Criterion]) -> str | None:
    """The category the board fixed, if it fixed one (never guessed from the other lines)."""
    for criterion in criteria:
        if criterion.field == _CATEGORY and criterion.priority is not _DELEGATED:
            values = _values(criterion)
            if values:
                return values[0].strip()
    return None


def _phrase(words: Sequence[str]) -> str:
    """Join phrase words once each: a qualifier the category already carries adds nothing."""
    kept: list[str] = []
    seen: set[str] = set()
    for raw in words:
        for word in raw.split():
            if not word or word.casefold() in seen:
                continue
            seen.add(word.casefold())
            kept.append(word)
    return " ".join(kept)


def search_phrases(criteria: Sequence[Criterion], category: str | None) -> tuple[str, ...]:
    """The category alone, then the category with one qualifier - and nothing else.

    A qualifier costs a second request, and only the first stated one is worth it: the rest are
    deterministic filters that run for free. Words keep English noun-phrase order (qualifier before
    the noun, audience after it) because that is what a source's own search box expects.
    """
    if not category:
        for criterion in criteria:
            if criterion.field in (_QUALIFIERS + (_CATEGORY,)) and criterion.priority is not _DELEGATED:
                values = _values(criterion)
                if values:
                    return (_phrase(values[:1]),)
        return ()
    phrases = [_phrase((category,))]
    before: tuple[str, ...] = ()
    for criterion in criteria:
        if criterion.field in _QUALIFIERS and criterion.priority is not _DELEGATED:
            values = _values(criterion)
            if values:
                before = values[:1]
                break
    after: tuple[str, ...] = ()
    for criterion in criteria:
        if criterion.field == "use_case" and criterion.priority is not _DELEGATED:
            after = _values(criterion)[:1]
            break
    qualified = _phrase((*before, category, *after))
    if qualified and qualified != phrases[0]:
        phrases.append(qualified)
    return tuple(phrases)


def _plan_id(payload: dict[str, object]) -> str:
    body = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


def plan_funnel(
    criteria: Sequence[Criterion],
    sources: Iterable[str],
    budgets: BudgetConfig,
    *,
    category: str | None = None,
) -> FunnelPlan:
    """Turn the current requirement board into the searches this mission will run."""
    rules = tuple(criteria)
    fixed = category or category_of(rules)
    phrases = search_phrases(rules, fixed)
    queries: list[QuerySpec] = []
    seen: set[tuple[str, str]] = set()
    for source_id in sorted(set(sources)):
        caps = budgets.caps_for(source_id, fixed)
        for phrase in phrases[:MAX_QUERIES_PER_SOURCE]:
            if (source_id, phrase) in seen:
                continue
            seen.add((source_id, phrase))
            queries.append(
                QuerySpec(
                    source_id=source_id,
                    text=phrase,
                    caps=caps,
                    reason="category" if phrase == phrases[0] else "category + qualifier",
                )
            )
    notes: list[str] = []
    if not queries:
        notes.append("the requirement board states nothing a search can use; no query was sent")
    elif fixed is None:
        notes.append("no category on the board, so the query is the first stated fact")
    plan = FunnelPlan(
        category=fixed,
        criteria=rules,
        queries=tuple(queries),
        notes=tuple(notes),
    )
    return FunnelPlan(
        category=plan.category,
        criteria=plan.criteria,
        queries=plan.queries,
        used_llm=False,
        plan_id=_plan_id(
            {
                "category": plan.category,
                "phrases": [query.text for query in plan.queries],
                "sources": sorted({query.source_id for query in plan.queries}),
                "budgets": budgets.fingerprint(),
                "criteria": [
                    {"field": c.field, "operator": c.operator, "value": c.value, "priority": c.priority}
                    for c in rules
                ],
            }
        ),
        notes=plan.notes,
    )
