"""Turn one free-text request into a structured, reviewable brief (FR-A01–A03, AC-01).

The parser is deterministic and offline: it extracts only what the words state, records
every call it makes, and never fills a gap with a guess. Whatever it cannot read becomes a
``Gap`` (a fact the mission needs), which ``clarify.py`` turns into at most three questions —
the ones whose answer can change the search.

Priority follows the wording, not a default: a bound the user states as a rule ("under",
"must", "no …") is mandatory or an exclusion; a wish ("ideally", "would like") is preferred;
anything the user delegates ("not sure", "decide for me") becomes delegated and is labelled.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from shopping_agent.models.entities import Criterion, Priority
from shopping_agent.normalize.categories import CategoryMatch, classify
from shopping_agent.normalize.colours import Colour, normalise_colour
from shopping_agent.normalize.materials import MaterialError, parse_composition
from shopping_agent.normalize.sizes import ScaleName, SizeError, parse_size

SCALE_FOR_CATEGORY: dict[str, ScaleName] = {
    "coat": "apparel_women",
    "sneaker": "footwear_women",
}
FIT_CATEGORIES = frozenset({"coat", "sneaker"})

KNOWN_RETAILERS = frozenset(
    {
        "amazon",
        "ebay",
        "walmart",
        "target",
        "asos",
        "zalando",
        "nordstrom",
        "shein",
        "temu",
        "aliexpress",
        "etsy",
        "costco",
    }
)

_ATTRIBUTES = (
    "waterproof",
    "windproof",
    "breathable",
    "insulated",
    "lined",
    "lightweight",
    "machine washable",
    "non-slip",
    "arch support",
    "vegan",
    "wide fit",
)
_MATERIAL_CUES = (
    "wool",
    "merino",
    "cashmere",
    "cotton",
    "polyester",
    "nylon",
    "leather",
    "suede",
    "silk",
    "linen",
    "down",
    "denim",
    "fleece",
    "acrylic",
    "elastane",
    "viscose",
    "rayon",
    "hemp",
    "rubber",
    "%",
)
_USE_CASES = (
    "walking",
    "commuting",
    "office",
    "work",
    "wedding",
    "travel",
    "hiking",
    "everyday",
    "winter",
    "rain",
    "gym",
    "school",
)

_BUDGET_MAX = re.compile(
    r"\b(?:under|below|less than|no more than|up to|max(?:imum)?(?: of)?|budget(?: of)?)\s*"
    r"\$?\s*(\d[\d,]*(?:\.\d{1,2})?)",
    re.IGNORECASE,
)
_BUDGET_RANGE = re.compile(
    r"\bbetween\s*\$?\s*(\d[\d,]*(?:\.\d{1,2})?)\s*(?:and|-|to)\s*\$?\s*(\d[\d,]*(?:\.\d{1,2})?)",
    re.IGNORECASE,
)
_BUDGET_SOFT = re.compile(
    r"\b(?:around|about|approximately|roughly|~)\s*\$?\s*(\d[\d,]*(?:\.\d{1,2})?)", re.IGNORECASE
)
_BUDGET_SUFFIX = re.compile(r"\b(\d[\d,]*(?:\.\d{1,2})?)\s*(?:dollars|usd|bucks)\b", re.IGNORECASE)
_SOFT = re.compile(
    r"\b(?:ideally|prefer|preferably|would like|hopefully|if possible|around|about|nice to have)\b", re.IGNORECASE
)
_HARD = re.compile(
    r"\b(?:must|need(?:s|ed)? to|has to|have to|required|only|no more than|at most|at least)\b", re.IGNORECASE
)

_SIZE_CUE = re.compile(
    r"\b(?:size|sized|fit)\b\s*[:#]?\s*([0-9]{1,2}(?:[.,][0-9])?|[A-Za-z]{1,4}|one size)\b",
    re.IGNORECASE,
)
_SIZE_SYSTEM = re.compile(r"\b(US|UK|EU)\s*([0-9]{1,2}(?:[.,][0-9])?)\b", re.IGNORECASE)
_SIZE_BAND = re.compile(
    r"\b(?:size|sized|fit)\b\s*[:#]?\s*([0-9]{1,2}(?:[.,][0-9])?|[A-Za-z]{1,4})\s*(?:/|-|\u2013|or|to)\s*"
    r"([0-9]{1,2}(?:[.,][0-9])?|[A-Za-z]{1,4})\b",
    re.IGNORECASE,
)
_SIZE_HEDGE = re.compile(
    r"\b(?:usually|normally|typically|generally|about|around|roughly|sometimes)\b", re.IGNORECASE
)
_DEADLINE_HEDGE = re.compile(
    r"\b(?:ideally|if possible|hopefully|prefer(?:ably)?|would (?:like|love)|flexible|at a push|sometime)\b",
    re.IGNORECASE,
)
_COLOUR_CUE = re.compile(
    r"\b(?:in|colour|color|must be|needs? to be|has to be)\s+"
    r"([a-z][a-z /\-]{1,24}?)(?=[,.;]|$|\s+(?:under|below|that|which|with|from|for|and|no|not|size|before|by)\b)",
    re.IGNORECASE,
)
_NOUN_COLOUR = re.compile(
    r"\b((?:[a-z][a-z\-]{2,12}\s+){1,3})(?:coat|jacket|sneakers?|shoes?|handbag|tote|bag)\b", re.IGNORECASE
)
_COLOUR_CUE_SOFT = re.compile(
    r"\b(?:in|colour|color|ideally|preferably|would like|prefer)\s+"
    r"((?:[a-z][a-z\-]*\s+){0,2}[a-z][a-z\-]*)[,.;]?",
    re.IGNORECASE,
)
_NEXT_WEEK = re.compile(
    r"\b(?:by|before|for|until|needed)\s+(?:the\s+)?(next|this)\s+(week|weekend|month)\b", re.IGNORECASE
)
_BRAND_INCLUDE = re.compile(
    r"\b(?:from|by|brand(?:ed)?)\s+([A-Z][A-Za-z&'\-]*(?:\s+[A-Z][A-Za-z&'\-]*)?)",
)
_EXCLUSION = re.compile(
    r"\b(?:no|not|avoid|without|except|don'?t want|nothing)\s+"
    r"([a-z0-9][a-z0-9'\-]{1,20}(?:\s+[a-z0-9][a-z0-9'\-]{1,20}){0,2})",
    re.IGNORECASE,
)
_HARD_ATTRIBUTE = re.compile(
    r"\b(?:must (?:be|have)|needs? to be|has to be|has to have)\s+([a-z][a-z \-]{2,40})", re.IGNORECASE
)
_SOFT_ATTRIBUTE = re.compile(
    r"\b(?:ideally|preferably|would like|prefer)\s+(?:it\s+)?(?:to be\s+|it\s+)?([a-z][a-z \-]{2,40})",
    re.IGNORECASE,
)
_DEADLINE_DATE = re.compile(
    r"\b(?:before|by|until|no later than)\s+(?:the\s+)?"
    r"(?:(\d{4}-\d{2}-\d{2})|(\d{1,2})\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
    r"|(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})"
    r"|(monday|tuesday|wednesday|thursday|friday|saturday|sunday))",
    re.IGNORECASE,
)
_DEADLINE_RELATIVE = re.compile(
    r"\b(?:in|within)\s+(a|an|one|two|three|four|five|six|\d+)\s+(day|week|month)s?\b", re.IGNORECASE
)


class Budget(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    maximum: Decimal | None = None
    minimum: Decimal | None = None
    currency: str = "USD"
    hard: bool = True


class Gap(BaseModel):
    """A fact the mission needs and the text did not state."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    field: str
    why: str
    changes_result: bool = True
    default: str | None = None
    default_label: str | None = None


class StructuredBrief(BaseModel):
    """What the request said, in the terms the funnel and the board use."""

    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    text: str
    category: str | None = None
    category_confidence: float = 0.0
    category_reason: Literal["match", "none", "ambiguous"] = "none"
    category_candidates: tuple[str, ...] = ()
    budget: Budget = Field(default_factory=Budget)
    size: str | None = None
    sizes: tuple[str, ...] = ()
    size_flexible: bool = False
    colour: Colour | None = None
    include_brands: tuple[str, ...] = ()
    exclude_brands: tuple[str, ...] = ()
    exclude_retailers: tuple[str, ...] = ()
    exclude_materials: tuple[str, ...] = ()
    materials: tuple[str, ...] = ()
    required_materials: tuple[str, ...] = ()
    attributes: tuple[str, ...] = ()
    hard_attributes: tuple[str, ...] = ()
    exclude_colours: tuple[str, ...] = ()
    exclude_terms: tuple[str, ...] = ()
    condition: Literal["new", "used", "refurbished"] | None = None
    use_cases: tuple[str, ...] = ()
    deadline: date | None = None
    deadline_phrase: str | None = None
    deadline_flexible: bool = False
    priorities: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()
    gaps: tuple[Gap, ...] = ()
    assumptions: tuple[str, ...] = ()


def _money(raw: str) -> Decimal:
    return Decimal(raw.replace(",", "")).quantize(Decimal("0.01"))


def _read_budget(text: str) -> Budget:
    """A stated ceiling is a rule; "around X" is a wish. The phrase decides, not the sentence."""
    nested = _BUDGET_RANGE.search(text)
    if nested:
        return Budget(maximum=_money(nested.group(2)), minimum=_money(nested.group(1)), hard=True)
    bound = _BUDGET_MAX.search(text)
    if bound:
        return Budget(maximum=_money(bound.group(1)), hard=True)
    soft = _BUDGET_SOFT.search(text)
    if soft:
        return Budget(maximum=_money(soft.group(1)), hard=False)
    suffix = _BUDGET_SUFFIX.search(text)
    if suffix:
        return Budget(maximum=_money(suffix.group(1)), hard=True)
    return Budget()


def _read_category(text: str) -> CategoryMatch:
    return classify(text)


def _scale_for(category: str | None) -> ScaleName:
    return SCALE_FOR_CATEGORY.get(category or "", "apparel_women")


def _read_size(text: str, category: str | None) -> str | None:
    if category not in FIT_CATEGORIES:
        return None
    scale = _scale_for(category)
    system = _SIZE_SYSTEM.search(text)
    if system:
        label = f"{system.group(1).upper()} {system.group(2).replace(',', '.')}"
        try:
            parsed = parse_size(label, scale)
        except SizeError:
            return None
        return parsed.label() if parsed else None
    cue = _SIZE_CUE.search(text)
    if not cue:
        return None
    raw = cue.group(1).strip()
    try:
        parsed = parse_size(raw, scale)
    except SizeError:
        return None
    return parsed.label() if parsed else None


def _parse_label(raw: str, scale: ScaleName) -> str | None:
    try:
        parsed = parse_size(raw.strip(), scale)
    except SizeError:
        return None
    return parsed.label() if parsed else None


def _read_sizes(text: str, category: str | None) -> tuple[str, ...]:
    """Every size the request would accept: a band ("size S/M") is two, a single size is one."""
    if category not in FIT_CATEGORIES:
        return ()
    scale = _scale_for(category)
    band = _SIZE_BAND.search(text)
    if band:
        labels: list[str] = []
        for raw in (band.group(1), band.group(2)):
            label = _parse_label(raw, scale)
            if label and label not in labels:
                labels.append(label)
        if len(labels) > 1:
            return tuple(labels)
    single = _read_size(text, category)
    return (single,) if single else ()


def _size_is_hedged(text: str) -> bool:
    """Whether the size was a habit (a "usually size S/M") rather than a rule ("must be size 10")."""
    cue = _SIZE_BAND.search(text) or _SIZE_SYSTEM.search(text) or _SIZE_CUE.search(text)
    if cue is None:
        return False
    window = text[max(0, cue.start() - 40) : cue.start()]
    return bool(_SIZE_HEDGE.search(window))


def _deadline_is_hedged(text: str, phrase: str) -> bool:
    """Whether the date was a wish ("ideally by Friday") rather than the day the item is needed.

    Same rule as the budget and the size: the phrase decides, not the rest of the sentence. A stated
    deadline is a rule the shops are held to; a hedged one is a preference that removes nothing.
    """
    at = text.casefold().find(phrase.casefold())
    window = text[max(0, at - 40) : at] if at >= 0 else text
    return bool(_DEADLINE_HEDGE.search(window))


def _read_colour(text: str) -> Colour | None:
    for match in _COLOUR_CUE.finditer(text):
        found = normalise_colour(match.group(1))
        if found is not None:
            return found
    for match in _COLOUR_CUE_SOFT.finditer(text):
        found = normalise_colour(match.group(1))
        if found is not None:
            return found
    for match in _NOUN_COLOUR.finditer(text):
        for word in reversed(match.group(1).split()):
            found = normalise_colour(word)
            if found is not None:
                return found
    return None


def _known_fibres(sentence: str) -> list[str]:
    """Fibres named in a sentence, found word-window by word-window.

    ``parse_composition`` reads a label, so a whole sentence arrives as one unknown fibre;
    sliding one- and two-word windows over it finds the names it does know instead of
    inventing one from the surrounding prose.
    """
    words = re.findall(r"[a-z]+%?", sentence.lower())
    found: list[str] = []
    for width in (1, 2):
        for index in range(0, len(words) - width + 1):
            try:
                composition = parse_composition(" ".join(words[index : index + width]))
            except MaterialError:
                continue
            if composition is None:
                continue
            for part in composition.components:
                if part.known and part.fibre not in found:
                    found.append(part.fibre)
    return found


def _read_material(text: str) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """(wanted, unwanted, required): a fibre under "must be" is a rule, under "or" a wish."""
    lowered = text.lower()
    if not any(cue in lowered for cue in _MATERIAL_CUES):
        return (), (), ()
    asked: list[str] = []
    unwanted: list[str] = []
    required: list[str] = []
    for sentence in re.split(r"(?<=[.!?])\s+|[;,]", text):
        fibres = _known_fibres(sentence)
        if not fibres:
            continue
        exclusion = _EXCLUSION.search(sentence)
        hard = _HARD.search(sentence)
        for fibre in fibres:
            if exclusion is not None and fibre in exclusion.group(1).lower():
                if fibre not in unwanted:
                    unwanted.append(fibre)
            elif hard is not None and fibre not in required:
                required.append(fibre)
            elif fibre not in asked and fibre not in required:
                asked.append(fibre)
    asked = [fibre for fibre in asked if fibre not in required]
    return tuple(asked), tuple(unwanted), tuple(required)


def _read_attributes(text: str) -> tuple[str, ...]:
    found: list[str] = []
    for pattern in (_HARD_ATTRIBUTE, _SOFT_ATTRIBUTE):
        for match in pattern.finditer(text):
            clause = match.group(1).lower()
            for attribute in _ATTRIBUTES:
                if attribute in clause and attribute not in found:
                    found.append(attribute)
    for attribute in _ATTRIBUTES:
        if re.search(rf"\b{re.escape(attribute)}\b", text, re.IGNORECASE) and attribute not in found:
            found.append(attribute)
    if re.search(r"\bwarm(?:th)?\b", text, re.IGNORECASE) and "insulated" not in found:
        found.append("insulated")
    if re.search(r"\bwide (?:feet|foot|fit)\b", text, re.IGNORECASE) and "wide fit" not in found:
        found.append("wide fit")
    return tuple(found)


def _read_exclusions(
    text: str,
) -> tuple[
    tuple[str, ...],
    tuple[str, ...],
    tuple[str, ...],
    tuple[str, ...],
    tuple[str, ...],
    tuple[str, ...],
    tuple[str, ...],
]:
    brands: list[str] = []
    retailers: list[str] = []
    materials: list[str] = []
    attributes: list[str] = []
    condition: list[str] = []
    colours: list[str] = []
    terms: list[str] = []
    for match in _EXCLUSION.finditer(text):
        raw = match.group(1).strip(" .,")
        words = raw.split()
        if not words:
            continue
        if words[0].lower() in {"from", "at", "on", "in", "by"}:
            words = words[1:]
        if not words:
            continue
        head = words[0]
        lowered = head.lower()
        composition = parse_composition(raw) if any(cue in raw.lower() for cue in _MATERIAL_CUES) else None
        if composition is not None and any(part.known for part in composition.components):
            for part in composition.components:
                if part.known and part.fibre not in materials:
                    materials.append(part.fibre)
        elif lowered in KNOWN_RETAILERS:
            if lowered not in retailers:
                retailers.append(lowered)
        elif lowered in {"used", "second hand", "second-hand", "refurbished", "pre-owned", "preowned"}:
            condition.append("used")
        elif normalise_colour(raw) is not None:
            found = normalise_colour(raw)
            assert found is not None
            if found.name not in colours:
                colours.append(found.name)
        elif head[:1].isupper():
            if head not in brands:
                brands.append(head)
        elif lowered in _ATTRIBUTES:
            if lowered not in attributes:
                attributes.append(lowered)
        elif raw not in terms:
            terms.append(raw)
    return (
        tuple(brands),
        tuple(retailers),
        tuple(materials),
        tuple(attributes),
        tuple(condition),
        tuple(colours),
        tuple(terms),
    )


def _read_hard_attributes(text: str) -> tuple[str, ...]:
    """Attributes the request states as a rule ("must be waterproof"), not a wish."""
    found: list[str] = []
    for match in _HARD_ATTRIBUTE.finditer(text):
        clause = match.group(1).lower()
        for attribute in _ATTRIBUTES:
            if attribute in clause and attribute not in found:
                found.append(attribute)
    for attribute in _ATTRIBUTES:
        if (
            re.search(rf"\bmust\s+(?:be\s+)?{re.escape(attribute)}\b", text, re.IGNORECASE)
            and attribute not in found
        ):
            found.append(attribute)
    return tuple(found)


def _read_brands(text: str) -> tuple[str, ...]:
    found: list[str] = []
    for match in _BRAND_INCLUDE.finditer(text):
        name = match.group(1).strip()
        if name and name.lower() not in KNOWN_RETAILERS and name not in found:
            found.append(name)
    return tuple(found)


def _read_deadline(text: str, today: date) -> tuple[date | None, str | None]:
    soon = _NEXT_WEEK.search(text)
    if soon:
        phrase = soon.group(0)
        kind = soon.group(2).lower()
        if kind == "weekend":
            ahead = (5 - today.weekday()) % 7
            return today + timedelta(days=ahead or 7), phrase
        if kind == "week":
            ahead = (7 - today.weekday()) % 7 or 7
            if soon.group(1).lower() == "this" and today.weekday() < 4:
                ahead = 7 - today.weekday()
            return today + timedelta(days=ahead), phrase
        return today + timedelta(days=30), phrase
    relative = _DEADLINE_RELATIVE.search(text)
    if relative:
        amount = relative.group(1).lower()
        number = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}.get(
            amount, int(amount) if amount.isdigit() else 1
        )
        unit = relative.group(2).lower()
        days = number * {"day": 1, "week": 7, "month": 30}[unit]
        return today + timedelta(days=days), relative.group(0)
    match = _DEADLINE_DATE.search(text)
    if not match:
        return None, None
    phrase = match.group(0)
    try:
        if match.group(1):
            return date.fromisoformat(match.group(1)), phrase
        if match.group(2) and match.group(3):
            return date(today.year, _MONTHS[match.group(3).lower()], int(match.group(2))), phrase
        if match.group(4) and match.group(5):
            day = date(today.year, _MONTHS[match.group(4).lower()], int(match.group(5)))
            if day < today - timedelta(days=180):
                day = day.replace(year=day.year + 1)
            return day, phrase
        weekday = match.group(6)
        if weekday:
            target = _WEEKDAYS[weekday.lower()]
            ahead = (target - today.weekday()) % 7
            return today + timedelta(days=ahead or 7), phrase
    except ValueError:
        return None, phrase
    return None, phrase


_MONTHS = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}
_WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6}


def _read_use_cases(text: str) -> tuple[str, ...]:
    lowered = f" {text.lower()} "
    return tuple(word for word in _USE_CASES if re.search(rf"\b{word}\b", lowered))


def _read_condition(text: str) -> Literal["new", "used", "refurbished"] | None:
    lowered = text.lower()
    if re.search(r"\b(?:used|second hand|second-hand|pre-owned|preowned)\b", lowered):
        return "used"
    if "refurbished" in lowered:
        return "refurbished"
    if re.search(r"\bnew\b", lowered):
        return "new"
    return None


def _read_priorities(text: str) -> tuple[str, ...]:
    lowered = text.lower()
    found: list[str] = []
    if re.search(r"\b(?:cheapest|cheap|lowest price|budget)\b", lowered):
        found.append("price")
    if re.search(r"\b(?:best quality|quality|durab\w*|last(?:s|ing)?)\b", lowered):
        found.append("quality")
    if re.search(r"\b(?:fast(?:est)?|quick|sooner|urgent)\b", lowered):
        found.append("speed")
    return tuple(found)


def parse_brief(text: str, *, today: date | None = None) -> StructuredBrief:
    """Read one request. Every unstated fact is a gap, never a default."""
    raw = " ".join((text or "").split())
    if not raw:
        return StructuredBrief(
            text="",
            gaps=tuple(
                Gap(field=name, why=why, changes_result=True)
                for name, why in (
                    ("category", "nothing in the request names what is being bought"),
                    ("budget_max", "no spending limit is stated, and the limit decides what can qualify"),
                    ("size", "no size is stated, and fit is a hard constraint"),
                )
            ),
        )

    category = _read_category(raw)
    category_id = category.playbook.id if category.playbook is not None else None
    budget = _read_budget(raw)
    sizes = _read_sizes(raw, category_id)
    size = sizes[0] if sizes else None
    size_flexible = bool(sizes) and _size_is_hedged(raw)
    colour = _read_colour(raw)
    materials, unwanted_materials, required_materials = _read_material(raw)
    (
        brands,
        retailers,
        excluded_materials,
        excluded_attributes,
        _excluded_condition,
        excluded_colours,
        excluded_terms,
    ) = _read_exclusions(raw)
    include_brands = _read_brands(raw)
    attributes = tuple(a for a in _read_attributes(raw) if a not in excluded_attributes)
    hard_attributes = tuple(a for a in _read_hard_attributes(raw) if a in attributes)
    deadline, deadline_phrase = _read_deadline(raw, today or date.today())
    deadline_flexible = bool(deadline_phrase) and _deadline_is_hedged(raw, deadline_phrase or "")
    condition = _read_condition(raw)
    use_cases = _read_use_cases(raw)
    priorities = _read_priorities(raw)

    assumptions: list[str] = []
    if deadline_phrase and deadline is not None:
        weight = (
            "a preference, because the words hedge it"
            if deadline_flexible
            else "a rule the shops are held to, because the words state it"
        )
        assumptions.append(
            f"“{deadline_phrase}” read as {deadline.isoformat()} (the date the item is needed by), {weight}"
        )
    if size and size.startswith("US ") and not _SIZE_SYSTEM.search(raw):
        assumptions.append(f"size “{size}” read in the US system, the beta region")
    if len(sizes) > 1 and size_flexible:
        listed = " or ".join(sizes)
        assumptions.append(
            f"“usually size {listed}” read as a preference for {listed}, not a hard filter: "
            "a shop that states no size is still shown, with the gap said out loud"
        )
    elif len(sizes) > 1:
        assumptions.append(f"size “{sizes[0]}/{sizes[1]}” read as either size, both accepted")
    if budget.maximum is not None and not budget.hard:
        assumptions.append("the stated amount is treated as a budget ceiling, not a target price")

    gaps: list[Gap] = []
    if category_id is None:
        gaps.append(
            Gap(
                field="category",
                why="the request does not name a supported category, so no playbook or attribute set applies",
                changes_result=True,
                default=None,
            )
        )
    if budget.maximum is None:
        gaps.append(
            Gap(
                field="budget_max",
                why="no spending limit is stated, and the limit is a hard gate on every offer",
                changes_result=True,
                default="300",
                default_label="300 USD, the beta default for the reference categories",
            )
        )
    if category_id in FIT_CATEGORIES and size is None:
        gaps.append(
            Gap(
                field="size",
                why="fit is a hard gate for this category and no size is stated",
                changes_result=True,
                default=None,
            )
        )
    if deadline_phrase is None and re.search(
        r"\b(?:asap|urgent|in time for|holidays?|soon)\b", raw, re.IGNORECASE
    ):
        gaps.append(
            Gap(
                field="deadline",
                why="the request implies a date but names none, and the date can exclude whole markets",
                changes_result=True,
                default="28",
                default_label="four weeks from today",
            )
        )
    if budget.maximum is not None and not priorities:
        gaps.append(
            Gap(
                field="priority",
                why="inside the budget the ranking depends on whether price or quality leads",
                changes_result=True,
                default="balanced",
                default_label="balanced: best quality that stays inside the budget",
            )
        )
    if condition is None and category_id == "coat":
        gaps.append(
            Gap(
                field="condition",
                why="a used coat can satisfy the same words for far less, and the brief does not say",
                changes_result=False,
                default="new",
                default_label="new condition",
            )
        )

    return StructuredBrief(
        text=raw,
        category=category_id,
        category_confidence=category.score if category_id else 0.0,
        category_reason=category.reason,
        category_candidates=category.candidates,
        budget=budget,
        size=size,
        sizes=sizes,
        size_flexible=size_flexible,
        colour=colour,
        include_brands=include_brands,
        exclude_brands=brands,
        exclude_retailers=retailers,
        exclude_materials=unwanted_materials or excluded_materials,
        materials=materials,
        required_materials=required_materials,
        attributes=attributes,
        hard_attributes=hard_attributes,
        exclude_colours=excluded_colours,
        exclude_terms=excluded_terms,
        condition=condition,
        use_cases=use_cases,
        deadline=deadline,
        deadline_phrase=deadline_phrase,
        deadline_flexible=deadline_flexible,
        priorities=priorities,
        gaps=tuple(gaps),
        assumptions=tuple(assumptions),
    )


def criteria_from_brief(brief: StructuredBrief) -> list[Criterion]:
    """The requirement board the client may correct: one criterion per stated fact."""
    criteria: list[Criterion] = []
    if brief.category:
        criteria.append(
            Criterion(field="category", operator="eq", value=brief.category, priority=Priority.MANDATORY)
        )
    budget = brief.budget
    if budget.maximum is not None:
        criteria.append(
            Criterion(
                field="price",
                operator="lte",
                value=budget.maximum,
                unit=budget.currency,
                priority=Priority.MANDATORY if budget.hard else Priority.PREFERRED,
            )
        )
    if budget.minimum is not None:
        criteria.append(
            Criterion(
                field="price",
                operator="gte",
                value=budget.minimum,
                unit=budget.currency,
                priority=Priority.PREFERRED,
            )
        )
    if brief.size:
        wanted = brief.sizes or (brief.size,)
        criteria.append(
            Criterion(
                field="size",
                operator="in" if len(wanted) > 1 else "eq",
                value=tuple(wanted) if len(wanted) > 1 else wanted[0],
                priority=Priority.PREFERRED if brief.size_flexible else Priority.MANDATORY,
            )
        )
    if brief.colour:
        criteria.append(
            Criterion(field="colour", operator="eq", value=brief.colour.name, priority=Priority.PREFERRED)
        )
    for brand in brief.exclude_brands:
        criteria.append(Criterion(field="brand", operator="not_in", value=(brand,), priority=Priority.EXCLUSION))
    for retailer in brief.exclude_retailers:
        criteria.append(
            Criterion(field="retailer", operator="not_in", value=(retailer,), priority=Priority.EXCLUSION)
        )
    for fibre in brief.materials:
        criteria.append(Criterion(field="material", operator="contains", value=fibre, priority=Priority.PREFERRED))
    for fibre in brief.required_materials:
        criteria.append(Criterion(field="material", operator="contains", value=fibre, priority=Priority.MANDATORY))
    for fibre in brief.exclude_materials:
        criteria.append(
            Criterion(field="material", operator="not_in", value=(fibre,), priority=Priority.EXCLUSION)
        )
    for colour in brief.exclude_colours:
        criteria.append(Criterion(field="colour", operator="not_in", value=(colour,), priority=Priority.EXCLUSION))
    for attribute in brief.attributes:
        priority = Priority.MANDATORY if attribute in brief.hard_attributes else Priority.PREFERRED
        criteria.append(Criterion(field="attribute", operator="contains", value=attribute, priority=priority))
    for term in brief.exclude_terms:
        criteria.append(Criterion(field="keyword", operator="not_in", value=(term,), priority=Priority.EXCLUSION))
    if brief.condition:
        criteria.append(
            Criterion(field="condition", operator="eq", value=brief.condition, priority=Priority.PREFERRED)
        )
    if brief.deadline:
        criteria.append(
            Criterion(
                field="delivery_date",
                operator="lte",
                value=brief.deadline.isoformat(),
                unit="date",
                priority=Priority.PREFERRED if brief.deadline_flexible else Priority.MANDATORY,
            )
        )
    for use_case in brief.use_cases:
        criteria.append(
            Criterion(field="use_case", operator="contains", value=use_case, priority=Priority.PREFERRED)
        )
    if "price" in brief.priorities:
        criteria.append(Criterion(field="priority", operator="eq", value="price", priority=Priority.DELEGATED))
    if "quality" in brief.priorities:
        criteria.append(Criterion(field="priority", operator="eq", value="quality", priority=Priority.DELEGATED))
    return criteria
