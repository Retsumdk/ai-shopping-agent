"""Size normalisation across US / UK / EU and the alpha bands (FR-D01, DOC-04 §6).

Two rules matter more than the tables:

* a **bare number** is read in the caller's default system and marked as an
  assumption (confidence 0.7), because "10" on a US feed is not "10" in the EU;
* a conversion the table cannot make **raises** instead of rounding. A half size
  outside a band, or an alpha size asked for an exact EU number, is reported
  ``no_equivalent`` — the fit guidance in DOC-04 §6 forbids turning a guess into
  a recommendation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

SizeSystem = Literal["US", "UK", "EU", "ALPHA"]
SYSTEMS: tuple[SizeSystem, ...] = ("US", "UK", "EU", "ALPHA")
ScaleName = Literal[
    "apparel_women",
    "apparel_men",
    "footwear_women",
    "footwear_men",
    "footwear_kids",
    "one_size",
]

ALPHA_POSITIONS = ("XXS", "XS", "S", "M", "L", "XL", "XXL", "3XL")
_ALPHA_ALIASES = {
    "XXS": "XXS",
    "2XS": "XXS",
    "XS": "XS",
    "EXTRA SMALL": "XS",
    "S": "S",
    "SMALL": "S",
    "M": "M",
    "MEDIUM": "M",
    "L": "L",
    "LARGE": "L",
    "XL": "XL",
    "EXTRA LARGE": "XL",
    "XXL": "XXL",
    "2XL": "XXL",
    "3XL": "3XL",
    "XXXL": "3XL",
}


class SizeError(ValueError):
    """Base class for a size this module will not interpret."""


class NoEquivalent(SizeError):
    """The scale has no band for that value; the caller gets no number rather than a rounded one."""


@dataclass(frozen=True)
class SizeBand:
    """One row of a size chart: the same garment in three systems (alpha where the scale has one)."""

    us: str
    uk: str
    eu: str
    alpha: str | None = None
    note: str = ""

    def value(self, system: SizeSystem) -> str:
        if system == "US":
            return self.us
        if system == "UK":
            return self.uk
        if system == "EU":
            return self.eu
        if self.alpha is None:
            raise NoEquivalent("this scale has no alpha band")
        return self.alpha


@dataclass(frozen=True)
class SizeScale:
    name: ScaleName
    system_default: SizeSystem
    bands: tuple[SizeBand, ...]
    note: str = ""

    def band_for(self, value: str, system: SizeSystem) -> SizeBand:
        wanted = _size_token(value)
        for band in self.bands:
            if _size_token(band.value(system)) == wanted:
                return band
        raise NoEquivalent(f"{value!r} is not a band on {self.name} ({system})")


@dataclass(frozen=True)
class Size:
    """A size as written, plus the scale and system it was read in."""

    value: Decimal | str
    system: SizeSystem
    scale: ScaleName
    confidence: float
    assumed_system: bool = False
    raw: str = ""

    @property
    def is_alpha(self) -> bool:
        return not isinstance(self.value, Decimal)

    def label(self) -> str:
        if self.value == "one_size":
            return "one size"
        text = format(self.value.normalize(), "f") if isinstance(self.value, Decimal) else self.value
        return f"{self.system} {text}" if self.system != "ALPHA" else text


def _size_token(value: str) -> str:
    text = value.strip().upper().replace(",", ".")
    try:
        return f"{Decimal(text).normalize():f}"
    except ArithmeticError:
        return text


_WOMEN = (
    SizeBand("0", "4", "32", "XXS"),
    SizeBand("2", "6", "34", "XS"),
    SizeBand("4", "8", "36", "S"),
    SizeBand("6", "10", "38", "S"),
    SizeBand("8", "12", "40", "M"),
    SizeBand("10", "14", "42", "M"),
    SizeBand("12", "16", "44", "L"),
    SizeBand("14", "18", "46", "L"),
    SizeBand("16", "20", "48", "XL"),
    SizeBand("18", "22", "50", "XXL"),
    SizeBand("20", "24", "52", "XXL"),
)
_MEN = (
    SizeBand("34", "34", "44", "XS"),
    SizeBand("36", "36", "46", "S"),
    SizeBand("38", "38", "48", "S"),
    SizeBand("40", "40", "50", "M"),
    SizeBand("42", "42", "52", "M"),
    SizeBand("44", "44", "54", "L"),
    SizeBand("46", "46", "56", "L"),
    SizeBand("48", "48", "58", "XL"),
    SizeBand("50", "50", "60", "XXL"),
)
_SHOES_WOMEN = (
    SizeBand("5", "3", "35.5"),
    SizeBand("5.5", "3.5", "36"),
    SizeBand("6", "4", "36.5"),
    SizeBand("6.5", "4.5", "37"),
    SizeBand("7", "5", "37.5"),
    SizeBand("7.5", "5.5", "38"),
    SizeBand("8", "6", "38.5"),
    SizeBand("8.5", "6.5", "39"),
    SizeBand("9", "7", "39.5"),
    SizeBand("9.5", "7.5", "40"),
    SizeBand("10", "8", "40.5"),
    SizeBand("10.5", "8.5", "41"),
    SizeBand("11", "9", "41.5"),
    SizeBand("12", "10", "42.5"),
)
_SHOES_MEN = (
    SizeBand("6", "5", "39"),
    SizeBand("6.5", "5.5", "39.5"),
    SizeBand("7", "6", "40"),
    SizeBand("7.5", "6.5", "40.5"),
    SizeBand("8", "7", "41"),
    SizeBand("8.5", "7.5", "41.5"),
    SizeBand("9", "8", "42"),
    SizeBand("9.5", "8.5", "42.5"),
    SizeBand("10", "9", "43"),
    SizeBand("10.5", "9.5", "43.5"),
    SizeBand("11", "10", "44"),
    SizeBand("12", "11", "45"),
    SizeBand("13", "12", "46"),
)
_SHOES_KIDS = (
    SizeBand("10.5", "10", "27"),
    SizeBand("11", "10.5", "28"),
    SizeBand("12", "11.5", "29"),
    SizeBand("13", "12.5", "30"),
    SizeBand("1", "13", "31"),
    SizeBand("2", "1", "32"),
    SizeBand("3", "2", "33"),
    SizeBand("4", "3", "34"),
    SizeBand("5", "4", "35"),
)

SCALES: dict[ScaleName, SizeScale] = {
    "apparel_women": SizeScale("apparel_women", "US", _WOMEN),
    "apparel_men": SizeScale("apparel_men", "US", _MEN),
    "footwear_women": SizeScale("footwear_women", "US", _SHOES_WOMEN),
    "footwear_men": SizeScale("footwear_men", "US", _SHOES_MEN),
    "footwear_kids": SizeScale("footwear_kids", "US", _SHOES_KIDS),
}

_SYSTEM_PREFIX = re.compile(
    r"^(?P<system>US|UK|EU|EUR|EURO|EUROPEAN|ALPHA)\s*[:#-]?\s*(?P<value>[A-Z0-9.]+)$", re.IGNORECASE
)
_SYSTEM_SUFFIX = re.compile(
    r"^(?P<value>[A-Z0-9.]+)\s*[-/]?\s*(?P<system>US|UK|EU|EUR|EUROPEAN|ALPHA)$", re.IGNORECASE
)
_ALPHA = re.compile(r"^(?P<value>XXS|2XS|XS|S|M|L|XL|XXL|2XL|3XL|XXXL)$", re.IGNORECASE)
_NUMBER = re.compile(r"^(?P<value>\d+(?:\.\d+)?)$")
_ONE_SIZE = re.compile(r"^(?:ONE\s*SIZE|OS|O/S|UNIVERSAL)$", re.IGNORECASE)
_SYSTEM_MAP: dict[str, SizeSystem] = {
    "US": "US",
    "UK": "UK",
    "EU": "EU",
    "EUR": "EU",
    "EURO": "EU",
    "EUROPEAN": "EU",
    "ALPHA": "ALPHA",
}


def parse_size(text: str, scale: ScaleName = "apparel_women", *, default_system: SizeSystem = "US") -> Size | None:
    """Read one size label. Returns ``None`` for blank/unreadable text, raises only on contradictions."""
    raw = (text or "").strip()
    if not raw:
        return None
    upper = raw.upper()
    if _ONE_SIZE.match(upper):
        return Size(value="one_size", system=default_system, scale="one_size", confidence=0.99, raw=raw)
    match = _SYSTEM_PREFIX.match(upper)
    if match:
        system = _SYSTEM_MAP[match.group("system").upper()]
        return _sized(match.group("value"), system, scale, 0.95, False, raw)
    match = _SYSTEM_SUFFIX.match(upper)
    if match:
        system = _SYSTEM_MAP[match.group("system").upper()]
        return _sized(match.group("value"), system, scale, 0.95, False, raw)
    if _ALPHA.match(upper):
        normalised = _ALPHA_ALIASES.get(upper, upper)
        if normalised not in ALPHA_POSITIONS:
            raise SizeError(f"unknown alpha size: {raw!r}")
        return Size(value=normalised, system="ALPHA", scale=scale, confidence=0.9, raw=raw)
    normalised_word = _ALPHA_ALIASES.get(upper)
    if normalised_word is not None:
        return Size(value=normalised_word, system="ALPHA", scale=scale, confidence=0.9, raw=raw)
    if _NUMBER.match(upper):
        return Size(
            value=Decimal(upper),
            system=default_system,
            scale=scale,
            confidence=0.7,
            assumed_system=True,
            raw=raw,
        )
    return None


def _sized(value: str, system: SizeSystem, scale: ScaleName, confidence: float, assumed: bool, raw: str) -> Size:
    if system == "ALPHA":
        normalised = _ALPHA_ALIASES.get(value.strip().upper())
        if normalised is None:
            raise SizeError(f"unknown alpha size: {raw!r}")
        return Size(
            value=normalised,
            system="ALPHA",
            scale=scale,
            confidence=confidence,
            assumed_system=assumed,
            raw=raw,
        )
    if not _NUMBER.match(value):
        raise SizeError(f"a {system} size must be numeric, got {raw!r}")
    return Size(
        value=Decimal(value),
        system=system,
        scale=scale,
        confidence=confidence,
        assumed_system=assumed,
        raw=raw,
    )


def convert_size(size: Size, target: SizeSystem) -> Size:
    """Convert one size into ``target`` through its scale, or raise :class:`NoEquivalent`."""
    if target not in SYSTEMS:
        raise SizeError(f"unknown size system: {target!r}")
    if size.system == target:
        return size
    if size.scale == "one_size":
        return size
    if size.is_alpha:
        raise NoEquivalent(
            f"{size.raw!r} is an alpha size; it names a band, not a number — use alpha_band() to show the range"
        )
    scale = SCALES.get(size.scale)
    if scale is None:
        raise SizeError(f"unknown size scale: {size.scale!r}")
    band = scale.band_for(str(size.value), size.system)
    return Size(value=band.value(target), system=target, scale=size.scale, confidence=0.8, raw=size.raw)


def alpha_band(size: Size) -> tuple[SizeBand, SizeBand] | None:
    """The numeric band an alpha size spans on its scale, or ``None`` when the scale has no alpha row."""
    if not size.is_alpha or size.scale == "one_size":
        return None
    scale = SCALES.get(size.scale)
    if scale is None:
        return None
    rows = [band for band in scale.bands if band.alpha == size.value]
    if not rows:
        return None
    return rows[0], rows[-1]


def equivalent(left: Size, right: Size) -> bool:
    """True only when both sizes name the same band (or the same written value in one system)."""
    if left.scale != right.scale:
        return False
    if left.is_alpha or right.is_alpha:
        return str(left.value) == str(right.value) and left.system == right.system
    try:
        band_l = SCALES[left.scale].band_for(str(left.value), left.system)
        band_r = SCALES[right.scale].band_for(str(right.value), right.system)
    except NoEquivalent:
        return False
    return band_l == band_r
