"""Canonical commerce entities (DOC-03 §4).

Product -> Variant -> Offer -> Fulfillment is the product graph; an Observation
is what a source actually said, and a Claim is the single assertion we are
willing to show a user, with its evidence class and provenance. Nothing a user
sees is allowed to exist without a Claim behind it (DOC-04 §1).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .ids import new_id
from .money import Money, ensure_aware, quantise, utcnow


class EvidenceClass(StrEnum):
    """Nine classes, DOC-04 §1. Confidence is a separate field, never this."""

    VERIFIED = "verified"
    EXTRACTED = "extracted"
    REVIEW_DERIVED = "review_derived"
    AI_INFERENCE = "ai_inference"
    CALCULATED = "calculated"
    ESTIMATED = "estimated"
    UNKNOWN = "unknown"
    CONFLICTING = "conflicting"
    STALE = "stale"


class ClaimStatus(StrEnum):
    CURRENT = "current"
    STALE = "stale"
    CONFLICTING = "conflicting"
    SUPERSEDED = "superseded"


class Compliance(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNKNOWN = "UNKNOWN"
    CONFLICT = "CONFLICT"
    STALE = "STALE"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class Priority(StrEnum):
    MANDATORY = "mandatory"
    PREFERRED = "preferred"
    FLEXIBLE = "flexible"
    EXCLUSION = "exclusion"
    DELEGATED = "delegated"


class MissionStage(StrEnum):
    DRAFT = "draft"
    CLARIFYING = "clarifying"
    RESEARCHING = "researching"
    OVERVIEW = "market_overview"
    DEEP = "deep_analysis"
    RESULTS = "results"
    CHOICE = "agent_choice"
    HANDOFF = "handoff"
    NO_RESULT = "no_result"


class MissingPolicy(StrEnum):
    NEUTRAL = "neutral"
    PENALISE = "penalise"


class Entity(BaseModel):
    """Base for every canonical entity: an id, a tz-aware creation time."""

    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    id: str
    created_at: datetime = Field(default_factory=utcnow)

    @field_validator("created_at")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        return ensure_aware(value)


class User(Entity):
    id: str = Field(default_factory=lambda: new_id("user"))
    locale: str = "en-US"
    region: str = "US"
    currency: str = "USD"


class PassportFact(Entity):
    """One consented, user-owned fact (FR-B01..B04). No fact is used unconsented."""

    id: str = Field(default_factory=lambda: new_id("passport_fact"))
    user_id: str
    type: str
    value: str
    unit: str | None = None
    consent_scope: str = "shopping"
    explicit_permission: bool = False
    source: Literal["user", "derived"] = "user"
    updated_at: datetime = Field(default_factory=utcnow)

    @field_validator("updated_at")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        return ensure_aware(value)


@dataclass(frozen=True)
class Criterion:
    """One requirement line on the requirement board."""

    field: str
    operator: Literal["eq", "lte", "gte", "in", "not_in", "contains", "range", "exists"]
    value: Any = None
    unit: str | None = None
    priority: Priority = Priority.PREFERRED
    evidence_required: EvidenceClass | None = None
    optional: bool = False


class RequirementVersion(BaseModel):
    """Requirements are versioned, never mutated (FR-C06, AC-06)."""

    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    id: str = Field(default_factory=lambda: new_id("requirement_version"))
    mission_id: str
    version: int = Field(ge=1)
    criteria: list[Criterion] = Field(default_factory=list)
    note: str | None = None
    created_at: datetime = Field(default_factory=utcnow)

    @field_validator("created_at")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        return ensure_aware(value)

    def mandatory(self) -> list[Criterion]:
        return [c for c in self.criteria if c.priority is Priority.MANDATORY]

    def exclusions(self) -> list[Criterion]:
        return [c for c in self.criteria if c.priority is Priority.EXCLUSION]


class Mission(Entity):
    """A mission is an append-only event history with a current projection."""

    id: str = Field(default_factory=lambda: new_id("mission"))
    user_id: str
    stage: MissionStage = MissionStage.DRAFT
    brief_text: str = ""
    brief: dict[str, Any] = Field(default_factory=dict)
    requirement_version_id: str | None = None
    config_version: str = "ranking-2026.1"
    questions_asked: int = Field(default=0, ge=0, le=3)
    updated_at: datetime = Field(default_factory=utcnow)
    events: list[dict[str, Any]] = Field(default_factory=list)

    @field_validator("updated_at")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        return ensure_aware(value)

    def record(self, kind: str, **payload: Any) -> None:
        """Append one event; the mission's history is never rewritten."""
        self.events.append({"kind": kind, "at": utcnow().isoformat(), **payload})
        self.updated_at = utcnow()


class Product(Entity):
    id: str = Field(default_factory=lambda: new_id("product"))
    brand: str
    model: str | None = None
    title: str
    category: str
    attributes: dict[str, Any] = Field(default_factory=dict)


class Variant(Entity):
    id: str = Field(default_factory=lambda: new_id("variant"))
    product_id: str
    gtin: str | None = None
    mpn: str | None = None
    size: str | None = None
    colour: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)
    identity_confidence: float = Field(default=0.0, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _an_identity(self) -> Variant:
        if not any((self.gtin, self.mpn)) and self.identity_confidence > 0.9:
            raise ValueError("high identity confidence needs a GTIN or MPN")
        return self


class Offer(Entity):
    id: str = Field(default_factory=lambda: new_id("offer"))
    variant_id: str
    source_id: str
    price: Money
    list_price: Money | None = None
    availability: Literal["in_stock", "out_of_stock", "preorder", "unknown"] = "unknown"
    condition: Literal["new", "used", "refurbished", "unknown"] = "new"
    destination: str = "US"
    url: str
    observed_at: datetime = Field(default_factory=utcnow)
    cart_reference: str | None = None

    @field_validator("observed_at")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        return ensure_aware(value)

    @model_validator(mode="after")
    def _list_price_not_below_price(self) -> Offer:
        if self.list_price is not None:
            if self.list_price.currency != self.price.currency:
                raise ValueError("list price and price must share a currency")
            if self.list_price.amount < self.price.amount:
                raise ValueError("list price is below the selling price")
        return self


class Fulfillment(Entity):
    id: str = Field(default_factory=lambda: new_id("fulfillment"))
    offer_id: str
    method: Literal["standard", "express", "collect", "digital", "unknown"] = "standard"
    cost: Money
    eta_min_days: int | None = Field(default=None, ge=0)
    eta_max_days: int | None = Field(default=None, ge=0)
    destination: str = "US"

    @model_validator(mode="after")
    def _eta_order(self) -> Fulfillment:
        if (
            self.eta_min_days is not None
            and self.eta_max_days is not None
            and self.eta_min_days > self.eta_max_days
        ):
            raise ValueError("eta_min_days is after eta_max_days")
        return self


class Observation(Entity):
    """What a source actually said, before any interpretation."""

    id: str = Field(default_factory=lambda: new_id("observation"))
    source_id: str
    subject_type: Literal["product", "variant", "offer"] = "offer"
    subject_id: str
    uri: str
    observed_at: datetime = Field(default_factory=utcnow)
    payload_hash: str
    extractor: dict[str, str] = Field(default_factory=dict)

    @field_validator("observed_at")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        return ensure_aware(value)


class Claim(Entity):
    """The only kind of assertion the UI may show, with its provenance."""

    id: str = Field(default_factory=lambda: new_id("claim"))
    subject_type: Literal["product", "variant", "offer", "mission"]
    subject_id: str
    attribute: str
    value: Any
    unit: str | None = None
    evidence_class: EvidenceClass
    status: ClaimStatus = ClaimStatus.CURRENT
    confidence: float = Field(ge=0.0, le=1.0)
    observed_at: datetime = Field(default_factory=utcnow)
    source_observation_id: str | None = None
    source_uri: str | None = None
    extractor_type: str | None = None
    extractor_version: str | None = None

    @field_validator("observed_at")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        return ensure_aware(value)

    @model_validator(mode="after")
    def _provenance(self) -> Claim:
        if self.evidence_class in {
            EvidenceClass.VERIFIED,
            EvidenceClass.EXTRACTED,
            EvidenceClass.REVIEW_DERIVED,
        } and not (self.source_observation_id or self.source_uri):
            raise ValueError(f"{self.evidence_class.value} claim needs a source")
        if self.evidence_class is EvidenceClass.UNKNOWN and self.confidence > 0.5:
            raise ValueError("an unknown fact cannot be more than half-confident")
        return self


class RankResult(Entity):
    id: str = Field(default_factory=lambda: new_id("rank_result"))
    mission_id: str
    config_version: str
    rank: int = Field(ge=1)
    offer_id: str
    score: Decimal
    factors: dict[str, float] = Field(default_factory=dict)
    uncertainty_penalty: float = Field(default=0.0, ge=0.0)
    risk_penalty: float = Field(default=0.0, ge=0.0)
    missing_policy: MissingPolicy = MissingPolicy.NEUTRAL
    compliant: bool
    labels: list[str] = Field(default_factory=list)

    @field_validator("score", mode="before")
    @classmethod
    def _score(cls, value: Any) -> Decimal:
        return quantise(value)


class Handoff(Entity):
    id: str = Field(default_factory=lambda: new_id("handoff"))
    mission_id: str
    offer_id: str
    url: str
    revalidated_at: datetime = Field(default_factory=utcnow)
    identity_checked: bool = False
    destination_allowed: bool = True
    status: Literal["ready", "swapped", "blocked"] = "ready"

    @field_validator("revalidated_at")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        return ensure_aware(value)
