"""Fibre composition parsing (DOC-03 attribute playbooks, D-35, D-41).

A composition is what the source said, read into components: part (shell, lining,
sole…), fibre, percentage. Three things this module refuses to do:

* invent a missing percentage — an unlabelled fibre keeps ``percentage=None``;
* rename a fibre it does not know — the word is kept with ``known=False``;
* hide an inconsistent total — ``consistent`` is computed and the number is kept
  so evidence can say *"the label adds up to 95%"* instead of quietly re-scaling it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

_FIBRES: dict[str, str] = {
    "wool": "wool",
    "lambswool": "wool",
    "merino": "wool",
    "merino wool": "wool",
    "virgin wool": "wool",
    "cashmere": "cashmere",
    "mohair": "mohair",
    "alpaca": "alpaca",
    "cotton": "cotton",
    "organic cotton": "cotton",
    "pima cotton": "cotton",
    "polyester": "polyester",
    "recycled polyester": "polyester",
    "polyamide": "polyamide",
    "nylon": "polyamide",
    "polypropylene": "polypropylene",
    "elastane": "elastane",
    "spandex": "elastane",
    "lycra": "elastane",
    "viscose": "viscose",
    "rayon": "viscose",
    "modal": "modal",
    "lyocell": "lyocell",
    "tencel": "lyocell",
    "acetate": "acetate",
    "triacetate": "triacetate",
    "acrylic": "acrylic",
    "silk": "silk",
    "linen": "linen",
    "flax": "linen",
    "hemp": "hemp",
    "jute": "jute",
    "bamboo": "bamboo",
    "leather": "leather",
    "suede": "suede",
    "nubuck": "leather",
    "rubber": "rubber",
    "eva": "eva",
    "ethylene vinyl acetate": "eva",
    "polyurethane": "polyurethane",
    "pu": "polyurethane",
    "tpu": "polyurethane",
    "down": "down",
    "duck down": "down",
    "goose down": "down",
    "feather": "feather",
    "feathers": "feather",
    "metal": "metal",
    "steel": "metal",
    "brass": "metal",
    "glass": "glass",
    "wood": "wood",
    "cork": "cork",
    "canvas": "canvas",
    "denim": "cotton",
    "tweed": "wool",
    "felt": "wool",
    "wool blend": "wool",
}

KNOWN_FIBRES = frozenset(_FIBRES.values())


_PERCENT = re.compile(r"(?P<pct>\d+(?:[.,]\d+)?)\s*%")
_PART = re.compile(r"^(?P<part>[A-Za-z][A-Za-z /&-]{0,40}?)\s*:\s*(?P<body>.+)$")
_SPLIT = re.compile(r"\s*(?:,|;|\+|/|\band\b)\s*", re.IGNORECASE)


class MaterialError(ValueError):
    """A composition string this module will not silently reinterpret."""


@dataclass(frozen=True)
class FibreComponent:
    fibre: str
    percentage: Decimal | None
    part: str | None = None
    known: bool = True
    raw: str = ""

    def share(self) -> float:
        return float(self.percentage) if self.percentage is not None else 0.0


@dataclass(frozen=True)
class Composition:
    components: tuple[FibreComponent, ...]
    raw: str
    total_percentage: Decimal | None
    consistent: bool
    confidence: float

    @property
    def declared(self) -> bool:
        """True when every component carries a percentage (the label is a full composition)."""
        return bool(self.components) and all(part.percentage is not None for part in self.components)

    def contains(self, fibre: str) -> bool:
        wanted = _fibre(fibre)
        return any(part.fibre == wanted for part in self.components)

    def share_of(self, fibre: str) -> Decimal | None:
        wanted = _fibre(fibre)
        for part in self.components:
            if part.fibre == wanted:
                return part.percentage
        return None

    def dominant(self) -> FibreComponent | None:
        declared = [part for part in self.components if part.percentage is not None]
        if not declared:
            return None
        return max(declared, key=lambda part: part.percentage or Decimal(0))


def _fibre(text: str) -> str:
    key = " ".join(text.strip().lower().replace("-", " ").split())
    return _FIBRES.get(key, key)


def _percentage(text: str) -> Decimal | None:
    match = _PERCENT.search(text)
    if match is None:
        return None
    try:
        value = Decimal(match.group("pct").replace(",", "."))
    except InvalidOperation as exc:  # pragma: no cover - the regex only admits digits
        raise MaterialError(f"not a percentage: {match.group('pct')!r}") from exc
    if value > 100:
        raise MaterialError(f"a single fibre cannot be {value}% of a garment")
    return value


def parse_composition(text: str | None) -> Composition | None:
    """Read a composition string. Blank returns ``None``; an unreadable one raises."""
    raw = (text or "").strip()
    if not raw:
        return None
    body = raw
    parts: list[tuple[str | None, str]] = []
    for chunk in re.split(r";|\n", body):
        stripped = chunk.strip()
        if not stripped:
            continue
        labelled = _PART.match(stripped)
        if labelled:
            parts.append((labelled.group("part").strip().lower(), labelled.group("body")))
        else:
            parts.append((None, stripped))
    components: list[FibreComponent] = []
    for part, chunk in parts:
        for piece in _SPLIT.split(chunk):
            piece = piece.strip(" .")
            if not piece:
                continue
            percentage = _percentage(piece)
            name = _PERCENT.sub("", piece).strip(" .")
            if not name:
                continue
            if name.lower() in {"approx", "approximately", "about"}:
                continue
            known = _fibre(name) in KNOWN_FIBRES
            components.append(
                FibreComponent(
                    fibre=_fibre(name),
                    percentage=percentage,
                    part=part,
                    known=known,
                    raw=piece,
                )
            )
    if not components:
        raise MaterialError(f"no fibre components in {raw!r}")
    by_part: dict[str | None, list[FibreComponent]] = {}
    for component in components:
        by_part.setdefault(component.part, []).append(component)
    totals: list[Decimal] = []
    for group in by_part.values():
        if any(component.percentage is None for component in group):
            totals = []
            break
        totals.append(sum((component.percentage or Decimal(0) for component in group), Decimal(0)))
    total = totals[0] if len(totals) == 1 else None
    consistent = bool(totals) and all(Decimal("99.5") <= value <= Decimal("100.5") for value in totals)
    confidence = 0.55
    if consistent:
        confidence = 0.95 if all(part.known for part in components) else 0.8
    elif totals:
        confidence = 0.45
    return Composition(
        components=tuple(components),
        raw=raw,
        total_percentage=total,
        consistent=consistent,
        confidence=confidence,
    )


def is_complete_labelling(composition: Composition | None) -> bool:
    """A composition can be shown as complete only when every fibre and the total are declared."""
    return composition is not None and composition.declared and composition.consistent
