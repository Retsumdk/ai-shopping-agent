"""Read a size chart off an image, deterministically (FR-D02, AC-07).

There is no OCR service in the build and there will not be one in the fixture phase: the engine reads
the text a capture already exposes (an SVG's ``<text>`` nodes, or a frozen OCR reading) and the
*confidence* is part of the fixture, so a poor reading can be exercised as a test rather than described
in a comment. The extraction is only *Extracted* when the reading clears the configured confidence and
the table passes structured validation — monotonic sizes, plausible centimetres, a stated unit. Below
that it is an inference and it can never feed a hard gate (DOC-04 §3).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

from shopping_agent.models.entities import EvidenceClass

ENGINE_VERSION = "fixture-ocr-2026.1"
_TAG = re.compile(r"<text\b(?P<attrs>[^>]*)>(?P<text>.*?)</text>", re.S | re.I)
_ATTR = re.compile(r'(?P<key>[a-z:-]+)\s*=\s*"(?P<value>[^"]*)"', re.I)
_TSPAN = re.compile(r"<[^>]+>")
_HEADER = re.compile(r"\b(size|sizes)\b.*\b(chest|bust|waist|hips?)\b", re.I)
_UNIT = re.compile(r"\((cm|in|inch|inches)\)", re.I)
_ROW = re.compile(r"^(XXS|XS|S|M|L|XL|XXL|2XL|3XL|\d{1,3}(?:\.\d)?)\s+(\d{1,3}(?:\.\d)?)$", re.I)


@dataclass(frozen=True)
class OcrThresholds:
    """What a reading must clear to be called Extracted rather than inferred."""

    extract_confidence: float = 0.85
    min_rows: int = 3
    plausible_chest_cm: tuple[Decimal, Decimal] = (Decimal("50"), Decimal("160"))


@dataclass(frozen=True)
class OcrToken:
    text: str
    x: float
    y: float
    confidence: float


@dataclass(frozen=True)
class OcrReading:
    image_ref: str
    tokens: tuple[OcrToken, ...]
    engine: str = ENGINE_VERSION

    @property
    def mean_confidence(self) -> float:
        if not self.tokens:
            return 0.0
        return sum(token.confidence for token in self.tokens) / len(self.tokens)


@dataclass(frozen=True)
class ChartRow:
    size: str
    chest_cm: Decimal
    confidence: float


@dataclass(frozen=True)
class SizeChart:
    image_ref: str
    unit: str | None
    rows: tuple[ChartRow, ...]
    confidence: float
    evidence_class: EvidenceClass
    gate_eligible: bool
    validated: bool
    problems: tuple[str, ...] = ()

    def row_map(self) -> dict[str, Decimal]:
        return {row.size.upper(): row.chest_cm for row in self.rows}

    def describe(self) -> str:
        if not self.validated:
            return f"chart not usable: {'; '.join(self.problems)}"
        return f"{len(self.rows)} sizes in {self.unit}, confidence {self.confidence:.2f}"


def recognise(image_ref: str, text: str) -> OcrReading:
    """Read the text a capture exposes. ``text`` is an SVG document or a frozen OCR block."""
    tokens: list[OcrToken] = []
    for match in _TAG.finditer(text):
        attrs = {item.group("key").lower(): item.group("value") for item in _ATTR.finditer(match.group("attrs"))}
        content = " ".join(_TSPAN.sub(" ", match.group("text")).split())
        if not content:
            continue
        confidence = float(attrs.get("data-confidence", "0.96"))
        if "?" in content or "\ufffd" in content:
            confidence = min(confidence, 0.55)
        tokens.append(
            OcrToken(
                text=content,
                x=float(attrs.get("x", "0")),
                y=float(attrs.get("y", "0")),
                confidence=confidence,
            )
        )
    if not tokens:
        for line in text.splitlines():
            content = line.strip()
            if content:
                tokens.append(OcrToken(text=content, x=0.0, y=float(len(tokens)), confidence=0.96))
    return OcrReading(image_ref=image_ref, tokens=tuple(tokens))


def read_size_chart(
    reading: OcrReading,
    *,
    declared_unit: str | None = None,
    thresholds: OcrThresholds | None = None,
) -> SizeChart:
    """Turn a reading into a validated size chart, or an honest refusal."""
    limits = thresholds or OcrThresholds()
    ordered = sorted(reading.tokens, key=lambda token: (token.y, token.x))
    header = next((token for token in ordered if _HEADER.search(token.text)), None)
    unit = _unit_of(header.text) if header is not None else None
    problems: list[str] = []
    if header is None:
        problems.append("no size/chest header")
    if unit is None:
        problems.append("unit not stated")
    if declared_unit and unit and declared_unit.lower()[:2] != unit.lower()[:2]:
        problems.append(f"unit conflict: page says {declared_unit}, chart says {unit}")

    rows: list[ChartRow] = []
    for token in ordered:
        match = _ROW.match(token.text.strip())
        if not match:
            continue
        size, raw = match.group(1), Decimal(match.group(2))
        chest = raw if (unit or "cm") != "in" else (raw * Decimal("2.54")).quantize(Decimal("0.01"))
        rows.append(ChartRow(size=size.upper(), chest_cm=chest, confidence=token.confidence))

    confidence = min((row.confidence for row in rows), default=reading.mean_confidence)
    if len(rows) < limits.min_rows:
        problems.append(f"{len(rows)} sizes read, {limits.min_rows} required")
    values = [row.chest_cm for row in rows]
    if any(left >= right for left, right in zip(values, values[1:], strict=False)):
        problems.append("sizes are not monotonic")
    low, high = limits.plausible_chest_cm
    if any(not low <= value <= high for value in values):
        problems.append(f"a measurement falls outside {low}-{high} cm")
    if confidence < limits.extract_confidence:
        problems.append(f"confidence {confidence:.2f} below {limits.extract_confidence:.2f}")

    validated = not problems
    if not rows:
        evidence = EvidenceClass.UNKNOWN
    else:
        evidence = EvidenceClass.EXTRACTED if validated else EvidenceClass.AI_INFERENCE
    return SizeChart(
        image_ref=reading.image_ref,
        unit=unit,
        rows=tuple(rows),
        confidence=confidence,
        evidence_class=evidence,
        gate_eligible=validated,
        validated=validated,
        problems=tuple(problems),
    )


def _unit_of(text: str) -> str | None:
    match = _UNIT.search(text)
    if not match:
        return None
    raw = match.group(1).lower()
    return "in" if raw.startswith("in") else "cm"


__all__ = [
    "ENGINE_VERSION",
    "ChartRow",
    "OcrReading",
    "OcrThresholds",
    "OcrToken",
    "SizeChart",
    "read_size_chart",
    "recognise",
]
