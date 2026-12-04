"""The ranking configuration is data, versioned and digested, because a ranking must be replayable.

Two ranks that disagree cannot both be right, so every score carries the digest of the config that
produced it. ``replay.py`` re-runs the same config payload over the same factor utilities and has to
land on the same numbers - which is only possible if the weights, the missing-data policy and every
penalty coefficient are values in a file rather than constants in code.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, cast

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..flat import FlatError, read_flat
from ..models.entities import MissingPolicy

DEFAULT_PATH = Path(__file__).resolve().parents[1] / "data" / "config" / "ranking.yaml"

#: DOC-04 §5's factor library. A weight may be set for each; an item need not supply each.
FACTORS: tuple[str, ...] = (
    "fit",
    "material",
    "quality",
    "cost",
    "delivery",
    "returns",
    "comfort",
    "style",
    "evidence",
)

FACTOR_LABELS: Mapping[str, str] = {
    "fit": "fit",
    "material": "material match",
    "quality": "quality evidence",
    "cost": "delivered cost",
    "delivery": "delivery",
    "returns": "return convenience",
    "comfort": "comfort and use",
    "style": "style match",
    "evidence": "evidence confidence",
}


class RankingError(ValueError):
    """A ranking config this loader refuses: an unknown factor, a negative weight, no version."""


class RankingConfig(BaseModel):
    """Weights, penalties and thresholds - every number the score uses, and nothing else."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: str = Field(min_length=1)
    weights: dict[str, float]
    missing_policy: MissingPolicy = MissingPolicy.NEUTRAL
    missing_penalty: float = Field(default=0.15, ge=0.0, le=1.0)
    uncertainty_penalty: float = Field(default=0.30, ge=0.0, le=2.0)
    risk_penalty: float = Field(default=0.25, ge=0.0, le=2.0)
    conflict_penalty: float = Field(default=0.25, ge=0.0, le=2.0)
    stale_penalty: float = Field(default=0.40, ge=0.0, le=2.0)
    minimum_identity_confidence: float = Field(default=0.70, ge=0.0, le=1.0)
    deadline_confidence: float = Field(default=0.60, ge=0.0, le=1.0)
    review_support: int = Field(default=5, ge=1)
    tax_rate: dict[str, float] = Field(default_factory=dict)
    per_brand: int = Field(default=2, ge=1)

    @model_validator(mode="after")
    def _coherent(self) -> RankingConfig:
        unknown = sorted(set(self.weights) - set(FACTORS))
        if unknown:
            raise ValueError(f"weights name unknown factors: {', '.join(unknown)}")
        if not self.weights:
            raise ValueError("a ranking config needs at least one factor weight")
        for factor, weight in self.weights.items():
            if weight <= 0:
                raise ValueError(f"weight.{factor} must be positive, got {weight}")
        for destination, rate in self.tax_rate.items():
            if not 0.0 <= rate < 1.0:
                raise ValueError(f"tax.{destination} must be a fraction below 1, got {rate}")
            if destination != destination.upper():
                raise ValueError(f"tax.{destination}: destinations are upper-case ISO codes")
        return self

    def to_payload(self) -> dict[str, Any]:
        """The config as plain JSON values, in a stable order, for storing beside a ranking."""
        return cast(dict[str, Any], json.loads(self.model_dump_json()))

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> RankingConfig:
        return cls.model_validate(dict(payload))

    def digest(self) -> str:
        """A short digest of the config actually in force; quoted by every score it produced."""
        canonical = json.dumps(self.to_payload(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]

    def weight(self, factor: str) -> float:
        return float(self.weights.get(factor, 0.0))

    def applicable_weights(self, factors: Iterable[str]) -> dict[str, float]:
        """Renormalise the declared weights over the factors this item actually has."""
        usable = {name: self.weight(name) for name in factors if self.weight(name) > 0}
        total = sum(usable.values())
        if total <= 0:
            return {}
        return {name: weight / total for name, weight in sorted(usable.items())}

    def tax_for(self, destination: str | None) -> tuple[float, str] | None:
        """A configured estimate for one destination, or ``None`` - never a zero-filled guess."""
        if not destination:
            return None
        rate = self.tax_rate.get(destination.upper())
        if rate is None:
            return None
        return rate, f"configured estimate for {destination.upper()}"


def _weights(fields: Mapping[str, str], source: Path) -> dict[str, float]:
    weights: dict[str, float] = {}
    for name, raw in fields.items():
        if name not in FACTORS:
            raise RankingError(f"{source}: weight.{name} is not one of the {len(FACTORS)} factors")
        try:
            weights[name] = float(raw)
        except ValueError as exc:
            raise RankingError(f"{source}: weight.{name} is not a number: {raw!r}") from exc
    return weights


def load_ranking(path: Path | str = DEFAULT_PATH) -> RankingConfig:
    """Read ``ranking.yaml``. A typo is an error, not a default."""
    source = Path(path)
    try:
        fields = read_flat(source)
    except FlatError as exc:
        raise RankingError(str(exc)) from exc

    payload: dict[str, Any] = {
        "weights": {},
        "tax_rate": {},
    }
    weights: dict[str, str] = {}
    tax: dict[str, float] = {}
    simple = {
        "missing.policy": "missing_policy",
        "missing.penalty": "missing_penalty",
        "penalty.uncertainty": "uncertainty_penalty",
        "penalty.risk": "risk_penalty",
        "penalty.conflict": "conflict_penalty",
        "penalty.stale": "stale_penalty",
        "gate.min_identity_confidence": "minimum_identity_confidence",
        "gate.deadline_confidence": "deadline_confidence",
        "review.support": "review_support",
        "diversity.per_brand": "per_brand",
    }
    for key, raw in fields.items():
        if key == "version":
            payload["version"] = raw
        elif key.startswith("weight."):
            weights[key.split(".", 1)[1]] = raw
        elif key.startswith("tax."):
            destination = key.split(".", 1)[1]
            try:
                tax[destination] = float(raw)
            except ValueError as exc:
                raise RankingError(f"{source}: {key} is not a number: {raw!r}") from exc
        elif key in simple:
            payload[simple[key]] = raw
        else:
            raise RankingError(f"{source}: {key!r} is not a ranking setting this loader reads")

    if "version" not in payload:
        raise RankingError(f"{source}: a ranking config needs a version, so a score can quote it")
    payload["weights"] = _weights(weights, source)
    payload["tax_rate"] = tax
    try:
        return RankingConfig.model_validate(payload)
    except ValueError as exc:
        raise RankingError(f"{source}: {exc}") from exc
