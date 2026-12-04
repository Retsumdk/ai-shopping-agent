"""Vision inference, kept where DOC-03 §8 puts it: beside the facts, never among them.

A vision reading is a *description* - structure, fit of the silhouette, pattern, finish. It may affect
a style-similarity factor; it may never produce a material percentage, a measurement or anything that
a hard gate reads. The fixture engine is deterministic, so a test can assert both halves of that
sentence: what it says, and what it refuses to say.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from shopping_agent.models.entities import Claim, EvidenceClass
from shopping_agent.models.money import utcnow

ENGINE = "fixture-vision-2026.1"
INFERENCE_CONFIDENCE = 0.5

#: Attributes a vision reading may never carry. A percentage read off a photograph is a guess with a
#: decimal point, and DOC-04 §3 forbids promoting it to a material fact.
MATERIAL_ATTRIBUTES = frozenset({"material", "garment.material_composition", "care", "fibre"})

_STRUCTURE: dict[str, tuple[str, ...]] = {
    "structured": ("structured", "boxy", "rigid", "holds its shape"),
    "soft": ("slouchy", "soft", "unstructured", "hobo"),
    "fitted": ("fitted", "slim", "tailored", "close-cut"),
}
_PATTERN: dict[str, tuple[str, ...]] = {
    "plain": ("plain", "solid", "no pattern"),
    "striped": ("striped", "pinstripe", "pinstriped"),
    "check": ("checked", "check", "plaid", "tartan"),
    "quilted": ("quilted", "channel"),
}
_FINISH: dict[str, tuple[str, ...]] = {
    "matte": ("matte", "suede", "nubuck"),
    "glossy": ("glossy", "patent", "shiny", "polished"),
}


class VisionError(ValueError):
    """An image reading asked to assert something an image cannot establish."""


@dataclass(frozen=True)
class VisionObservation:
    image_ref: str
    description: str
    attributes: dict[str, str]
    confidence: float
    engine: str = ENGINE
    evidence_class: EvidenceClass = EvidenceClass.AI_INFERENCE
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def gate_eligible(self) -> bool:
        """Never: a visual reading is a style cue (DOC-04 §3, last row)."""
        return False

    def as_claim(
        self,
        attribute: str,
        value: Any,
        *,
        subject_type: Literal["product", "variant", "offer", "mission"],
        subject_id: str,
        source_uri: str | None = None,
    ) -> Claim:
        if attribute in MATERIAL_ATTRIBUTES:
            raise VisionError(f"vision never produces {attribute!r}; ask the label OCR or the spec")
        return Claim(
            subject_type=subject_type,
            subject_id=subject_id,
            attribute=attribute,
            value=value,
            evidence_class=EvidenceClass.AI_INFERENCE,
            confidence=min(self.confidence, 0.6),
            observed_at=utcnow(),
            source_uri=source_uri or self.image_ref,
            extractor_type="vision",
            extractor_version=self.engine,
        )


class FixtureVision:
    """Deterministic stand-in for a vision model: reads words, never invents a number."""

    def describe(self, image_ref: str, *, alt_text: str = "", svg_text: str = "") -> VisionObservation:
        text = " ".join(part for part in (alt_text, svg_text) if part).lower()
        attributes: dict[str, str] = {}
        for name, cues in _STRUCTURE.items():
            if any(cue in text for cue in cues):
                attributes["structure"] = name
                break
        for name, cues in _PATTERN.items():
            if any(cue in text for cue in cues):
                attributes["pattern"] = name
                break
        for name, cues in _FINISH.items():
            if any(cue in text for cue in cues):
                attributes["finish"] = name
                break
        notes: list[str] = []
        if "%" in text:
            notes.append("a percentage appears in the image text; it is not a vision reading")
        pairs = sorted(attributes.items())
        description = ", ".join(f"{key}: {value}" for key, value in pairs) or "no style cue read"
        return VisionObservation(
            image_ref=image_ref,
            description=description,
            attributes=attributes,
            confidence=INFERENCE_CONFIDENCE,
            notes=tuple(notes),
        )


__all__ = ["ENGINE", "MATERIAL_ATTRIBUTES", "FixtureVision", "VisionError", "VisionObservation"]
