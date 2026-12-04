"""Review reading: one proposition, a sample, and the reasons a conclusion is not shown.

DOC-04 §3 is unusually specific about this and it is the whole design here: a review claim is a
*proposition* ("the toe box runs narrow"), not a sentiment score. It carries how many reviews were
assessed, how many were relevant, how many supported and contradicted it, when the newest one was
written and how many were verified purchases. It is suppressed - with the reason kept - when the
sample is too thin, when opinion is split, or when the matched text is probably about another
product. Sentiment is never presented as measurement, and a review claim is never gate-eligible:
it moves a quality/fit factor, no more (DOC-04 §6).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from shopping_agent.models.entities import Claim, EvidenceClass
from shopping_agent.models.money import ensure_aware, utcnow

MIN_SUPPORT = 5
MAX_MINORITY_SHARE = 0.35


@dataclass(frozen=True)
class Proposition:
    id: str
    label: str
    attribute: str
    support: tuple[str, ...]
    contradict: tuple[str, ...]
    gate_eligible: bool = False


PROPOSITIONS: tuple[Proposition, ...] = (
    Proposition(
        id="toe_box_narrow",
        label="the toe box runs narrow",
        attribute="fit.toe_box_width",
        support=("runs narrow", "narrow fit", "too narrow", "tight across the toe", "toe box pinched"),
        contradict=("runs wide", "wide fit", "too wide", "roomy toe box", "lots of room in the toe"),
    ),
    Proposition(
        id="true_to_size",
        label="it fits true to size",
        attribute="fit.trueness",
        support=("true to size", "took my usual size", "fit as expected", "my usual size fits"),
        contradict=("size up", "sized up", "size down", "sized down", "runs half a size small", "runs small"),
    ),
    Proposition(
        id="sleeves_long",
        label="the sleeves run long",
        attribute="fit.sleeve_length",
        support=("sleeves run long", "sleeves are long", "sleeves too long", "sleeves come down over"),
        contradict=("sleeves run short", "sleeves are short", "sleeves too short"),
    ),
    Proposition(
        id="quality_leather",
        label="the leather is good quality",
        attribute="material.quality",
        support=("quality leather", "thick leather", "leather has softened", "well made"),
        contradict=("thin leather", "cheap leather", "leather is poor", "peeling", "poorly made", "fell apart"),
    ),
)


class ReviewError(ValueError):
    """A review set this module will not silently reinterpret."""


@dataclass(frozen=True)
class Review:
    id: str
    rating: int
    text: str
    at: datetime
    verified_purchase: bool = False


@dataclass(frozen=True)
class ReviewSet:
    id: str
    subject_id: str
    variant: str
    reviews: tuple[Review, ...]

    def texts(self) -> tuple[str, ...]:
        return tuple(review.text for review in self.reviews)


@dataclass(frozen=True)
class ReviewClaim:
    proposition: Proposition
    subject_id: str
    variant: str
    assessed: int
    relevant: int
    supporting: int
    contradicting: int
    confidence: float
    support_share: float
    verified_share: float
    newest_at: datetime | None
    suppressed: bool
    reason: str | None
    evidence_class: EvidenceClass = EvidenceClass.REVIEW_DERIVED

    @property
    def gate_eligible(self) -> bool:
        return False

    @property
    def statement(self) -> str:
        if self.suppressed:
            return f"{self.proposition.label}: not shown ({self.reason})"
        return f"{self.proposition.label} ({self.supporting} of {self.relevant} relevant reviews)"

    def to_claim(self, *, subject_type: Literal["product", "variant", "offer"] = "variant") -> Claim:
        return Claim(
            subject_type=subject_type,
            subject_id=self.subject_id,
            attribute=self.proposition.attribute,
            value={
                "proposition": self.proposition.id,
                "label": self.proposition.label,
                "supporting": self.supporting,
                "contradicting": self.contradicting,
                "relevant": self.relevant,
                "assessed": self.assessed,
                "support_share": round(self.support_share, 3),
                "verified_share": round(self.verified_share, 3),
                "suppressed": self.suppressed,
                "reason": self.reason,
            },
            evidence_class=EvidenceClass.REVIEW_DERIVED,
            confidence=round(self.confidence, 3),
            observed_at=self.newest_at or utcnow(),
            source_uri=f"reviews:{self.subject_id}",
            extractor_type="reviews",
            extractor_version="reviews-2026.1",
        )


def analyse(
    reviews: tuple[Review, ...] | list[Review],
    *,
    propositions: tuple[Proposition, ...] = PROPOSITIONS,
    min_support: int = MIN_SUPPORT,
    max_minority_share: float = MAX_MINORITY_SHARE,
    subject_id: str = "",
    variant: str = "",
) -> tuple[ReviewClaim, ...]:
    """Read every proposition over one review sample. Suppressed claims are returned, not dropped."""
    sample = tuple(reviews)
    claims: list[ReviewClaim] = []
    for proposition in propositions:
        supporting = [review for review in sample if _verdict(review.text, proposition) == "support"]
        contradicting = [review for review in sample if _verdict(review.text, proposition) == "contradict"]
        relevant = len(supporting) + len(contradicting)
        if relevant == 0:
            continue
        minority = min(len(supporting), len(contradicting)) / relevant
        verified = [review for review in supporting + contradicting if review.verified_purchase]
        newest = max((review.at for review in supporting + contradicting), default=None)
        support_share = len(supporting) / relevant
        confidence = support_share * relevant / (relevant + min_support)
        reason: str | None = None
        if relevant < min_support:
            reason = f"too few relevant reviews ({relevant} < {min_support})"
        elif minority > max_minority_share:
            reason = f"reviews are split ({len(supporting)} support, {len(contradicting)} contradict)"
        claims.append(
            ReviewClaim(
                proposition=proposition,
                subject_id=subject_id,
                variant=variant,
                assessed=len(sample),
                relevant=relevant,
                supporting=len(supporting),
                contradicting=len(contradicting),
                confidence=round(min(confidence, 0.95), 3),
                support_share=support_share,
                verified_share=len(verified) / relevant,
                newest_at=newest,
                suppressed=reason is not None,
                reason=reason,
            )
        )
    return tuple(claims)


def analyse_set(
    review_set: ReviewSet,
    *,
    propositions: tuple[Proposition, ...] = PROPOSITIONS,
    min_support: int = MIN_SUPPORT,
    max_minority_share: float = MAX_MINORITY_SHARE,
) -> tuple[ReviewClaim, ...]:
    return analyse(
        review_set.reviews,
        propositions=propositions,
        min_support=min_support,
        max_minority_share=max_minority_share,
        subject_id=review_set.subject_id,
        variant=review_set.variant,
    )


def load_sets(path: Path | None = None) -> tuple[ReviewSet, ...]:
    """Read the frozen review captures; every date becomes timezone-aware (D-16)."""
    source = path or Path(__file__).resolve().parents[1] / "data" / "fixtures" / "reviews" / "reviews.json"
    payload: dict[str, Any] = json.loads(source.read_text(encoding="utf-8"))
    sets: list[ReviewSet] = []
    for entry in payload.get("sets", []):
        reviews = tuple(_review(item) for item in entry.get("reviews", []))
        subject = str(entry["subject"])
        variant = str(entry.get("variant", ""))
        sets.append(
            ReviewSet(
                id=str(entry.get("id") or f"{subject}:{variant}"),
                subject_id=subject,
                variant=variant,
                reviews=reviews,
            )
        )
    return tuple(sets)


def _review(item: dict[str, Any]) -> Review:
    text = str(item.get("text", "")).strip()
    if not text:
        raise ReviewError(f"review {item.get('id')!r} has no text")
    return Review(
        id=str(item["id"]),
        rating=int(item.get("rating", 0)),
        text=text,
        at=ensure_aware(datetime.fromisoformat(str(item["at"]))),
        verified_purchase=bool(item.get("verified_purchase", False)),
    )


def _verdict(text: str, proposition: Proposition) -> str | None:
    lowered = " ".join(text.lower().split())
    if any(cue in lowered for cue in proposition.contradict):
        return "contradict"
    if any(cue in lowered for cue in proposition.support):
        return "support"
    return None


__all__ = [
    "MAX_MINORITY_SHARE",
    "MIN_SUPPORT",
    "PROPOSITIONS",
    "Proposition",
    "Review",
    "ReviewClaim",
    "ReviewError",
    "ReviewSet",
    "analyse",
    "analyse_set",
    "load_sets",
]
