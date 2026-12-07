"""One criterion against one set of facts: PASS, FAIL or UNKNOWN — never a guess.

The prefilter (``funnel/filter.py``) and the market overview (``market/stats.py``) must agree about
what a criterion means: the rule that removes an option and the rule whose cost is reported have to
be the same rule, or the "this criterion costs you 12 options" sentence is fiction. So both read
:func:`assess`, and neither owns it.

A fact set is a plain mapping. Keys this module reads:

``price_amount`` (Decimal), ``price_currency`` (str), ``brand``, ``category``, ``title``,
``source_id``, ``size`` (as written), ``colour`` (as written), ``material`` (as written),
``availability``, ``condition``, ``returns``, ``image``, ``delivery_date`` (ISO date, when known),
``delivery_cost`` (when known).

The hard part is not the comparison; it is the third answer. A listing that does not state its
material has not been shown to lack wool, and a budget in dollars cannot be compared with a price in
euros without a dated rate. Those are ``UNKNOWN``, they are counted, and they are never folded into
a pass. A mandatory criterion that comes back ``UNKNOWN`` keeps the option alive and labels it
unverified, which is exactly where an enrichment step earns its cost.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import cast

from .models.entities import Criterion
from .models.money import Money
from .normalize.categories import classify
from .normalize.colours import Colour, normalise_colour
from .normalize.colours import equivalent as equivalent_colours
from .normalize.currency import CurrencyError, RateTable
from .normalize.materials import Composition, MaterialError, parse_composition
from .normalize.sizes import (
    NoEquivalent,
    ScaleName,
    SizeError,
    parse_size,
)
from .normalize.sizes import (
    equivalent as equivalent_sizes,
)


class Outcome(StrEnum):
    """What one criterion can say about one option, given what the source actually stated."""

    PASS = "pass"
    FAIL = "fail"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"


@dataclass(frozen=True)
class Assessment:
    outcome: Outcome
    reason: str

    @property
    def decisive(self) -> bool:
        return self.outcome is Outcome.FAIL


def assess(
    criterion: Criterion,
    facts: Mapping[str, object],
    *,
    rates: RateTable | None = None,
    category: str | None = None,
    allow_illustrative: bool = False,
    today: date | None = None,
) -> Assessment:
    """Judge ``criterion`` against ``facts``. Every branch that cannot decide says why."""
    field = criterion.field
    if field == "price":
        return _price(criterion, facts, rates, allow_illustrative)
    if field == "brand":
        return _text(criterion, facts, "brand", "brand")
    if field == "retailer":
        return _text(criterion, facts, "source_id", "retailer")
    if field == "colour":
        return _colour(criterion, facts)
    if field == "material":
        return _material(criterion, facts)
    if field == "size":
        return _size(criterion, facts, category)
    if field == "category":
        return _category(criterion, facts)
    if field == "condition":
        return _condition(criterion, facts)
    if field == "delivery_date":
        return _deadline(criterion, facts, today)
    if field == "keyword":
        return _keyword(criterion, facts)
    if field == "attribute":
        return Assessment(
            Outcome.UNKNOWN,
            f"the listing does not carry the {criterion.value!r} attribute; a detail page could",
        )
    if field == "use_case":
        return Assessment(
            Outcome.UNKNOWN,
            f"no listing states a use case, so {criterion.value!r} cannot be read from it",
        )
    if field == "priority":
        return Assessment(Outcome.NOT_APPLICABLE, "a priority steers the score, it does not filter")
    return Assessment(Outcome.UNKNOWN, f"no rule in this engine reads the {field!r} field")


def describe(criterion: Criterion) -> str:
    """The rule in words, for a report a person reads: ``price lte 400 USD``."""
    value = criterion.value
    if isinstance(value, tuple | list | set | frozenset):
        value = ", ".join(sorted(str(item) for item in value))
    unit = f" {criterion.unit}" if criterion.unit else ""
    return f"{criterion.field} {criterion.operator} {value}{unit}".strip()


def _number(raw: object) -> Decimal | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        return Decimal(str(raw).replace(",", ""))
    except (InvalidOperation, ValueError):
        return None


def _money(facts: Mapping[str, object]) -> Money | None:
    amount, currency = facts.get("price_amount"), facts.get("price_currency")
    if amount is None or currency is None:
        return None
    try:
        return Money(amount=Decimal(str(amount)), currency=str(currency))
    except (ValueError, InvalidOperation):
        return None


def _price(
    criterion: Criterion,
    facts: Mapping[str, object],
    rates: RateTable | None,
    allow_illustrative: bool,
) -> Assessment:
    price = _money(facts)
    if price is None:
        return Assessment(Outcome.UNKNOWN, "the listing states no usable price")
    target = _number(criterion.value)
    if target is None:
        return Assessment(Outcome.UNKNOWN, f"price criterion {criterion.value!r} is not a number")
    unit = (criterion.unit or price.currency).strip().upper()
    if price.currency != unit:
        if rates is None:
            return Assessment(
                Outcome.UNKNOWN,
                f"price is in {price.currency} and the budget in {unit}; no dated rate to compare them",
            )
        try:
            price = rates.convert(price, unit, allow_illustrative=allow_illustrative)
        except (CurrencyError, ValueError) as exc:
            return Assessment(Outcome.UNKNOWN, f"cannot convert {price.currency} to {unit}: {exc}")
    amount = price.amount
    operator = criterion.operator
    shown = f"{amount} {unit}"
    if operator == "lte":
        return _verdict(amount <= target, f"{shown} within {target} {unit}", f"{shown} above {target} {unit}")
    if operator == "gte":
        return _verdict(amount >= target, f"{shown} at or above {target} {unit}", f"{shown} below {target} {unit}")
    if operator == "eq":
        return _verdict(amount == target, f"{shown} equals {target} {unit}", f"{shown} is not {target} {unit}")
    if operator == "range":
        low, high = _range(criterion.value)
        if low is None or high is None:
            return Assessment(Outcome.UNKNOWN, f"range {criterion.value!r} is not two numbers")
        inside = low <= amount <= high
        return _verdict(
            inside,
            f"{shown} inside {low}-{high} {unit}",
            f"{shown} outside {low}-{high} {unit}",
        )
    return Assessment(Outcome.UNKNOWN, f"operator {operator!r} is not read for a price")


def _range(value: object) -> tuple[Decimal | None, Decimal | None]:
    if isinstance(value, tuple | list) and len(value) == 2:
        return _number(value[0]), _number(value[1])
    return None, None


def _verdict(ok: bool, when_true: str, when_false: str) -> Assessment:
    return Assessment(Outcome.PASS if ok else Outcome.FAIL, when_true if ok else when_false)


def _words(value: object) -> tuple[str, ...]:
    if isinstance(value, str):
        return (value.strip().casefold(),)
    if isinstance(value, Sequence):
        return tuple(str(item).strip().casefold() for item in value)
    return ()


def _text(criterion: Criterion, facts: Mapping[str, object], fact_key: str, noun: str) -> Assessment:
    stated = facts.get(fact_key)
    if stated is None or not str(stated).strip():
        return Assessment(
            Outcome.UNKNOWN,
            f"the source names no {noun}, so it cannot be placed in or out of {describe(criterion)}",
        )
    value = str(stated).strip().casefold()
    wanted = _words(criterion.value)
    if criterion.operator in {"not_in"}:
        return _verdict(value not in wanted, f"{noun} {value!r} is not excluded", f"{noun} {value!r} is excluded")
    if criterion.operator in {"in", "eq"}:
        return _verdict(value in wanted, f"{noun} {value!r} matches", f"{noun} {value!r} does not match")
    return Assessment(Outcome.UNKNOWN, f"operator {criterion.operator!r} is not read for a {noun}")


def _colour(criterion: Criterion, facts: Mapping[str, object]) -> Assessment:
    stated = facts.get("colour")
    colour = normalise_colour(str(stated)) if stated else None
    if colour is None:
        return Assessment(Outcome.UNKNOWN, "the listing states no readable colour")
    wanted: list[Colour] = []
    for name in _words(criterion.value):
        found = normalise_colour(name)
        if found is not None:
            wanted.append(found)
    if not wanted:
        return Assessment(Outcome.UNKNOWN, f"no colour named in {describe(criterion)}")
    if criterion.operator == "eq":
        match = any(_same_colour(colour, other) for other in wanted)
        return _verdict(
            match,
            f"colour {colour.name} ({colour.family})",
            f"colour {colour.name} ({colour.family}) is not {describe(criterion)}",
        )
    if criterion.operator == "not_in":
        match = any(_same_colour(colour, other) for other in wanted)
        return _verdict(not match, f"colour {colour.name} is allowed", f"colour {colour.name} is excluded")
    return Assessment(Outcome.UNKNOWN, f"operator {criterion.operator!r} is not read for a colour")


def _same_colour(left: Colour, right: Colour) -> bool:
    """Same colour if they read alike or sit in one family: charcoal answers a request for grey.

    The family, not the word, is what a shopper means - and the reason printed beside the verdict
    names both, so a family-level match can be checked rather than trusted.
    """
    if equivalent_colours(left, right):
        return True
    return left.family == right.family


def _material(criterion: Criterion, facts: Mapping[str, object]) -> Assessment:
    stated = facts.get("material")
    if stated is None or not str(stated).strip():
        return Assessment(
            Outcome.UNKNOWN,
            "the listing states no composition, so a fibre cannot be shown present or absent",
        )
    try:
        composition = parse_composition(str(stated))
    except MaterialError as exc:
        return Assessment(Outcome.UNKNOWN, f"composition {stated!r} is unreadable: {exc}")
    if composition is None or not composition.components:
        return Assessment(Outcome.UNKNOWN, f"composition {stated!r} names no fibre")
    fibres = _words(criterion.value)
    if any(not part.known for part in composition.components):
        unread = ", ".join(part.raw for part in composition.components if not part.known)
        return Assessment(
            Outcome.UNKNOWN,
            f"the composition names {unread!r}, which this reader cannot place, so it cannot say "
            f"whether {', '.join(fibres)} is present",
        )
    present = [fibre for fibre in fibres if _contains(composition, fibre)]
    if criterion.operator == "contains":
        if present:
            return Assessment(Outcome.PASS, f"composition includes {', '.join(present)}")
        return Assessment(Outcome.FAIL, f"composition {_fibres(composition)} has no {', '.join(fibres)}")
    if criterion.operator == "not_in":
        if present:
            return Assessment(Outcome.FAIL, f"composition includes the excluded {', '.join(present)}")
        return Assessment(Outcome.PASS, f"composition {_fibres(composition)} excludes {', '.join(fibres)}")
    return Assessment(Outcome.UNKNOWN, f"operator {criterion.operator!r} is not read for a material")


def _contains(composition: Composition, fibre: str) -> bool:
    try:
        return composition.contains(fibre)
    except MaterialError:
        return False


def _fibres(composition: Composition) -> str:
    return " / ".join(part.fibre for part in composition.components)


def _size(criterion: Criterion, facts: Mapping[str, object], category: str | None) -> Assessment:
    stated = facts.get("size")
    if stated is None or not str(stated).strip():
        return Assessment(Outcome.UNKNOWN, "the listing states no size")
    if criterion.operator not in {"eq", "in"}:
        return Assessment(Outcome.UNKNOWN, f"operator {criterion.operator!r} is not read for a size")
    scale = _scale(category)
    try:
        left = parse_size(str(stated), scale)
    except SizeError as exc:
        return Assessment(Outcome.UNKNOWN, f"size could not be read: {exc}")
    if left is None:
        return Assessment(Outcome.UNKNOWN, f"size {stated!r} is unreadable")
    wanted = _wanted_sizes(criterion.value)
    other_scale = False
    for raw in wanted:
        try:
            right = parse_size(str(raw), scale)
        except SizeError as exc:
            return Assessment(Outcome.UNKNOWN, f"size could not be read: {exc}")
        if right is None:
            return Assessment(Outcome.UNKNOWN, f"size {raw!r} is unreadable")
        if left.is_alpha != right.is_alpha:
            other_scale = True
            continue
        try:
            match = equivalent_sizes(left, right)
        except NoEquivalent as exc:
            return Assessment(Outcome.UNKNOWN, f"the size charts disagree: {exc}")
        if match:
            return Assessment(Outcome.PASS, f"size {stated} matches {raw}")
    if other_scale:
        return Assessment(
            Outcome.UNKNOWN,
            f"size {stated!r} and {_size_words(wanted)} are written on different scales; a size chart "
            "is needed before they can be called the same or different",
        )
    return Assessment(Outcome.FAIL, f"size {stated} is not {_size_words(wanted)}")


def _wanted_sizes(value: object) -> tuple[object, ...]:
    """The sizes a rule accepts: one written value, or every member of a stated band."""
    if isinstance(value, tuple | list | set | frozenset):
        return tuple(value)
    return (value,)


def _size_words(wanted: tuple[object, ...]) -> str:
    return " or ".join(str(item) for item in wanted)


def _scale(category: str | None) -> ScaleName:
    if not category:
        return "apparel_women"
    try:
        match = classify(category)
    except Exception:  # pragma: no cover - a playbook directory that will not load
        return "apparel_women"
    if match.reason != "match" or match.playbook is None or not match.playbook.size_scales:
        return "apparel_women"
    return cast(ScaleName, match.playbook.size_scales[0])


def _category(criterion: Criterion, facts: Mapping[str, object]) -> Assessment:
    """Place the listing by its own title first; the source's broad category is only a fallback.

    A shop files a sneaker under "outerwear" and the source's category string then says the same
    word as a coat playbook alias - which is why the title decides, and the source's bucket is
    consulted only when the title names nothing. A title that reads as another playbook is a FAIL,
    not an ambiguity.
    """
    wanted = _words(criterion.value)
    wanted_ids = {
        match.playbook.id
        for name in wanted
        if (match := classify(name)).reason == "match" and match.playbook is not None
    }
    title = str(facts.get("title") or "").strip()
    by_title = classify(title) if title else None
    if by_title is not None and by_title.reason == "match" and by_title.playbook is not None:
        if not wanted_ids or by_title.playbook.id in wanted_ids:
            return Assessment(Outcome.PASS, f"title reads as {by_title.playbook.id!r}")
        return Assessment(
            Outcome.FAIL,
            f"title reads as {by_title.playbook.id!r}, the board asks for {', '.join(wanted)}",
        )
    stated = str(facts.get("category") or "").strip()
    if stated:
        lowered = stated.casefold()
        if lowered in wanted:
            return Assessment(Outcome.PASS, f"source category {stated!r} matches")
        by_source = classify(stated)
        if by_source.reason == "match" and by_source.playbook is not None:
            if not wanted_ids or by_source.playbook.id in wanted_ids:
                return Assessment(
                    Outcome.PASS,
                    f"source category {stated!r} reads as {by_source.playbook.id!r}",
                )
            asked = ", ".join(wanted)
            return Assessment(
                Outcome.FAIL,
                f"source category {stated!r} reads as {by_source.playbook.id!r}; the board asks for {asked}",
            )
        if wanted and not wanted_ids:
            return Assessment(Outcome.FAIL, f"source category {stated!r} is not {', '.join(wanted)}")
    if by_title is not None and by_title.reason == "ambiguous":
        return Assessment(Outcome.UNKNOWN, "the title fits two categories, so it is not placed")
    if not title and not stated:
        return Assessment(Outcome.UNKNOWN, "neither the source category nor the title names a category")
    return Assessment(Outcome.UNKNOWN, "the title names no category the playbooks know")


def _condition(criterion: Criterion, facts: Mapping[str, object]) -> Assessment:
    stated = facts.get("condition")
    if stated is None or not str(stated).strip():
        return Assessment(Outcome.UNKNOWN, "the listing does not state condition")
    return _verdict(
        str(stated).casefold() == str(criterion.value).casefold(),
        f"condition {stated}",
        f"condition {stated} is not {criterion.value}",
    )


def _deadline(criterion: Criterion, facts: Mapping[str, object], today: date | None) -> Assessment:
    stated = facts.get("delivery_date")
    if stated is None or not str(stated).strip():
        return Assessment(Outcome.UNKNOWN, "the listing gives no delivery estimate to compare a deadline with")
    try:
        promised = date.fromisoformat(str(stated))
        deadline = date.fromisoformat(str(criterion.value))
    except ValueError:
        return Assessment(Outcome.UNKNOWN, f"deadline {criterion.value!r} is not a date")
    if today is not None and deadline < today:
        return Assessment(Outcome.UNKNOWN, f"deadline {deadline.isoformat()} has already passed")
    return _verdict(
        promised <= deadline,
        f"delivery {promised.isoformat()} is by {deadline.isoformat()}",
        f"delivery {promised.isoformat()} is after {deadline.isoformat()}",
    )


def _keyword(criterion: Criterion, facts: Mapping[str, object]) -> Assessment:
    haystack = f"{facts.get('title') or ''} {facts.get('material') or ''}".casefold()
    terms = [term for term in _words(criterion.value) if term]
    present = [term for term in terms if term in haystack]
    if criterion.operator == "not_in":
        return _verdict(
            not present,
            f"none of {', '.join(terms)} in the title",
            f"title contains {', '.join(present)}",
        )
    if criterion.operator in {"contains", "in"}:
        return _verdict(bool(present), f"title contains {', '.join(present)}", f"title has no {', '.join(terms)}")
    return Assessment(Outcome.UNKNOWN, f"operator {criterion.operator!r} is not read for a keyword")
