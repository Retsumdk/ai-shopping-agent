"""Measurement normalisation (DOC-03 §4, D-41).

Every length the engine stores is centimetres and every weight is kilograms, so a
size chart in inches and a chart in centimetres can be compared without a
downstream guess. A source's own wording is kept beside the converted value: the
raw text is evidence, and a claim that cannot show what it was derived from is
not evidence.

What this module refuses to do:

* guess a unit. ``"10 stone"`` raises ``UnitError`` rather than becoming 10 kg;
* convert a weight into a length. ``parse_measurement("70 kg", kind="length")``
  raises, because that is a column-shift bug in the caller, not a missing value;
* read a range as a single number. ``parse_measurement("58-60 cm")`` returns the
  upper bound and says so in ``range_low_cm``; :func:`parse_range` returns both.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal

Kind = Literal["length", "weight"]

CENT = Decimal("0.01")
THOUSANDTH = Decimal("0.001")

# Exactly these factors; each is an exact definition, not a rounded average.
LENGTH_TO_CM: dict[str, Decimal] = {
    "mm": Decimal("0.1"),
    "cm": Decimal("1"),
    "m": Decimal("100"),
    "in": Decimal("2.54"),
    "ft": Decimal("30.48"),
}
WEIGHT_TO_KG: dict[str, Decimal] = {
    "g": Decimal("0.001"),
    "kg": Decimal("1"),
    "oz": Decimal("0.028349523125"),
    "lb": Decimal("0.45359237"),
}

LENGTH_ALIASES: dict[str, str] = {
    "mm": "mm",
    "millimetre": "mm",
    "millimetres": "mm",
    "millimeter": "mm",
    "millimeters": "mm",
    "cm": "cm",
    "centimetre": "cm",
    "centimetres": "cm",
    "centimeter": "cm",
    "centimeters": "cm",
    "m": "m",
    "metre": "m",
    "metres": "m",
    "meter": "m",
    "meters": "m",
    "in": "in",
    "inch": "in",
    "inches": "in",
    '"': "in",
    "”": "in",
    "ft": "ft",
    "foot": "ft",
    "feet": "ft",
    "'": "ft",
}
WEIGHT_ALIASES: dict[str, str] = {
    "g": "g",
    "gram": "g",
    "grams": "g",
    "kg": "kg",
    "kilo": "kg",
    "kilos": "kg",
    "kilogram": "kg",
    "kilograms": "kg",
    "oz": "oz",
    "ounce": "oz",
    "ounces": "oz",
    "lb": "lb",
    "lbs": "lb",
    "pound": "lb",
    "pounds": "lb",
}

VULGAR_FRACTIONS: dict[str, str] = {
    "½": "1/2",
    "¼": "1/4",
    "¾": "3/4",
    "⅓": "1/3",
    "⅔": "2/3",
    "⅛": "1/8",
}

_NUMBER = r"(?P<number>\d+(?:\.\d+)?|\d+\s+\d+/\d+|\d+/\d+|[½¼¾⅓⅔⅛])"
_NUMBER_PLAIN = r"(?:\d+(?:\.\d+)?|\d+\s+\d+/\d+|\d+/\d+|[½¼¾⅓⅔⅛])"
_RANGE_SEP = r"\s*(?:-|–|—|to)\s*"
_UNIT = r"(?P<unit>\"|”|'|[a-z]+)"


class UnitError(ValueError):
    """Text that carries a measurement this module will not convert."""


@dataclass(frozen=True)
class Measurement:
    kind: Kind
    value: Decimal  # in the canonical unit: cm for length, kg for weight
    unit: str  # canonical unit
    original_value: Decimal
    original_unit: str
    raw: str
    range_low: Decimal | None = None  # set when the source stated a range

    def as_cm(self) -> Decimal:
        if self.kind != "length":
            raise UnitError(f"a {self.kind} is not a length")
        return self.value

    def as_kg(self) -> Decimal:
        if self.kind != "weight":
            raise UnitError(f"a {self.kind} is not a weight")
        return self.value


@dataclass(frozen=True)
class MeasurementRange:
    low: Measurement
    high: Measurement
    raw: str

    @property
    def kind(self) -> Kind:
        return self.low.kind


def _to_decimal(text: str) -> Decimal:
    cleaned = text.strip()
    for glyph, plain in VULGAR_FRACTIONS.items():
        cleaned = cleaned.replace(glyph, f" {plain}")
    cleaned = cleaned.strip()
    if "/" in cleaned and " " not in cleaned:
        numerator, _, denominator = cleaned.partition("/")
        try:
            return Decimal(numerator) / Decimal(denominator)
        except (InvalidOperation, ZeroDivisionError) as exc:  # pragma: no cover - defensive
            raise UnitError(f"not a fraction: {text!r}") from exc
    if " " in cleaned and "/" in cleaned:
        whole, _, fraction = cleaned.partition(" ")
        numerator, _, denominator = fraction.partition("/")
        try:
            return Decimal(whole) + Decimal(numerator) / Decimal(denominator)
        except (InvalidOperation, ZeroDivisionError) as exc:  # pragma: no cover - defensive
            raise UnitError(f"not a mixed fraction: {text!r}") from exc
    try:
        return Decimal(cleaned)
    except InvalidOperation as exc:
        raise UnitError(f"not a number: {text!r}") from exc


def _canonical_unit(raw: str, kind: Kind) -> str:
    token = raw.strip().lower()
    table = LENGTH_ALIASES if kind == "length" else WEIGHT_ALIASES
    other = WEIGHT_ALIASES if kind == "length" else LENGTH_ALIASES
    if token in table:
        return table[token]
    if token in other:
        spoken = "a weight" if kind == "length" else "a length"
        raise UnitError(f"{raw!r} is {spoken}, not a {kind}")
    raise UnitError(f"unknown {kind} unit: {raw!r}")


def _expected_kind(unit: str) -> Kind:
    return "length" if unit in LENGTH_TO_CM else "weight"


def _build(kind: Kind, number_text: str, unit_text: str, raw: str, range_low: Decimal | None) -> Measurement:
    unit = _canonical_unit(unit_text, kind)
    actual = _expected_kind(unit)
    if actual != kind:
        raise UnitError(f"{raw!r} carries a {actual}, not a {kind}")
    value = _to_decimal(number_text)
    if value < 0:
        raise UnitError(f"a measurement cannot be negative: {raw!r}")
    factor = LENGTH_TO_CM[unit] if kind == "length" else WEIGHT_TO_KG[unit]
    canonical_unit = "cm" if kind == "length" else "kg"
    quantum = CENT if kind == "length" else THOUSANDTH
    return Measurement(
        kind=kind,
        value=(value * factor).quantize(quantum, rounding=ROUND_HALF_UP),
        unit=canonical_unit,
        original_value=value,
        original_unit=unit,
        raw=raw,
        range_low=range_low,
    )


def to_cm(value: Decimal | str | int, unit: str) -> Decimal:
    """Convert a number in ``unit`` to centimetres."""
    canonical = _canonical_unit(unit, "length")
    return (_to_decimal(str(value)) * LENGTH_TO_CM[canonical]).quantize(CENT, rounding=ROUND_HALF_UP)


def to_kg(value: Decimal | str | int, unit: str) -> Decimal:
    """Convert a number in ``unit`` to kilograms."""
    canonical = _canonical_unit(unit, "weight")
    return (_to_decimal(str(value)) * WEIGHT_TO_KG[canonical]).quantize(THOUSANDTH, rounding=ROUND_HALF_UP)


def parse_measurement(text: str, kind: Kind = "length") -> Measurement | None:
    """Read the first measurement of ``kind`` in ``text``; ``None`` when there is none."""
    if not text:
        return None
    single = re.search(rf"{_NUMBER}\s*{_UNIT}(?![a-z])", text, flags=re.IGNORECASE)
    pattern = rf"{_NUMBER_PLAIN}{_RANGE_SEP}{_NUMBER_PLAIN}\s*{_UNIT}(?![a-z])"
    ranged = re.search(pattern, text, flags=re.IGNORECASE)
    if ranged and (single is None or ranged.start() <= single.start()):
        try:
            unit = _canonical_unit(ranged.group("unit"), kind)
        except UnitError:
            raise
        if _expected_kind(unit) != kind:
            actual = _expected_kind(unit)
            raise UnitError(f"{text!r} carries a {actual}, not a {kind}")
        numbers = re.findall(_NUMBER_PLAIN, ranged.group(0))
        low = _to_decimal(numbers[0])
        high = _to_decimal(numbers[1])
        if low > high:
            low, high = high, low
        return _build(kind, str(high), unit, text, range_low=low)
    if single is None:
        return None
    return _build(kind, single.group("number"), single.group("unit"), text, range_low=None)


def parse_range(text: str, kind: Kind = "length") -> MeasurementRange | None:
    """Read a ``low-high unit`` range; ``None`` when the text states one number only."""
    if not text:
        return None
    match = re.search(rf"{_NUMBER_PLAIN}{_RANGE_SEP}{_NUMBER_PLAIN}\s*{_UNIT}(?![a-z])", text, flags=re.IGNORECASE)
    if not match:
        return None
    numbers = re.findall(_NUMBER_PLAIN, match.group(0))
    low_value = _to_decimal(numbers[0])
    high_value = _to_decimal(numbers[1])
    if low_value > high_value:
        low_value, high_value = high_value, low_value
    unit = match.group("unit")
    low = _build(kind, str(low_value), unit, text, range_low=None)
    high = _build(kind, str(high_value), unit, text, range_low=None)
    return MeasurementRange(low=low, high=high, raw=text)


def cm_to_inches(value: Decimal) -> Decimal:
    return (value / LENGTH_TO_CM["in"]).quantize(CENT, rounding=ROUND_HALF_UP)


def kg_to_pounds(value: Decimal) -> Decimal:
    return (value / WEIGHT_TO_KG["lb"]).quantize(THOUSANDTH, rounding=ROUND_HALF_UP)
