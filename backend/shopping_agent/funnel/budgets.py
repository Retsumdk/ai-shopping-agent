"""Funnel caps that live in config, not in code (DOC-03 cost control).

DOC-03 is explicit that the illustrative 100,000 -> 8,000 -> ... funnel is *not* a product
guarantee, and that candidate thresholds must be configurable per source and per category. So every
number here is read from ``data/config/funnel.yaml``: a flat file (``key: value``, dotted keys for
the three blocks) so a mistyped edit fails loudly instead of half-loading.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..flat import FlatError, read_flat

DEFAULT_PATH = Path(__file__).resolve().parents[1] / "data" / "config" / "funnel.yaml"


class BudgetError(ValueError):
    """A cap the loader refuses: a zero, a negative, or a key nobody reads."""


class Caps(BaseModel):
    """How much of one source one mission may read, and how much of it reaches analysis."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    max_pages: int = Field(default=3, ge=1, le=50)
    records_per_query: int = Field(default=20, ge=1, le=500)
    records_per_source: int = Field(default=60, ge=1, le=5_000)
    shortlist: int = Field(default=20, ge=1, le=200)
    per_brand: int = Field(default=3, ge=1, le=50)
    per_source_in_shortlist: int = Field(default=8, ge=1, le=200)

    @model_validator(mode="after")
    def _coherent(self) -> Caps:
        if self.per_source_in_shortlist > self.shortlist:
            raise ValueError("per_source_in_shortlist cannot exceed the shortlist size")
        if self.per_brand > self.shortlist:
            raise ValueError("per_brand cannot exceed the shortlist size")
        return self

    def merged(self, override: Mapping[str, int]) -> Caps:
        payload = self.model_dump()
        payload.update(override)
        return Caps.model_validate(payload)


CAP_FIELDS = frozenset(Caps.model_fields)


@dataclass(frozen=True)
class BudgetConfig:
    """Defaults, plus the overrides a source row and a category row may state."""

    version: str
    defaults: Caps
    by_source: Mapping[str, Mapping[str, int]]
    by_category: Mapping[str, Mapping[str, int]]
    path: Path

    def caps_for(self, source_id: str, category: str | None = None) -> Caps:
        """Resolve the caps for one source. The source row applies, then the category row.

        The category row is applied last because a cap tuned for the product class is the more
        specific statement; the source row is about the shop's rate limit and breadth.
        """
        caps = self.defaults
        if source_id in self.by_source:
            caps = caps.merged(self.by_source[source_id])
        if category and category in self.by_category:
            caps = caps.merged(self.by_category[category])
        return caps

    def mission_caps(self, category: str | None = None) -> Caps:
        """The caps that belong to the mission rather than to one shop: shortlist size, diversity.

        They come from the defaults and the category row only - a per-source cap is a statement
        about that shop's breadth, not about how wide the analysis set may be.
        """
        caps = self.defaults
        if category and category in self.by_category:
            caps = caps.merged(self.by_category[category])
        return caps

    def fingerprint(self) -> str:
        """A digest of the caps actually in force, quoted by a reproducible market statistic."""
        payload = {
            "version": self.version,
            "defaults": self.defaults.model_dump(),
            "by_source": {key: dict(value) for key, value in sorted(self.by_source.items())},
            "by_category": {key: dict(value) for key, value in sorted(self.by_category.items())},
        }
        return hashlib.sha256(repr(sorted(payload.items())).encode("utf-8")).hexdigest()[:16]


def _caps_from(block: str, keys: Mapping[str, str], source: Path) -> Mapping[str, int]:
    values: dict[str, int] = {}
    for name, raw in keys.items():
        if name not in CAP_FIELDS:
            raise BudgetError(f"{source}: {block} names {name!r}, which is not a cap")
        try:
            values[name] = int(raw)
        except ValueError as exc:
            raise BudgetError(f"{source}: {block}.{name} is not a whole number: {raw!r}") from exc
    return values


def load_budgets(path: Path | str = DEFAULT_PATH) -> BudgetConfig:
    """Read the caps. Every cap must be positive; a misspelt block or key raises."""
    source = Path(path)
    version = ""
    defaults: dict[str, str] = {}
    sources: dict[str, dict[str, str]] = {}
    categories: dict[str, dict[str, str]] = {}
    try:
        fields = read_flat(source)
    except FlatError as exc:
        raise BudgetError(str(exc)) from exc
    for key, value in fields.items():
        parts = key.split(".")
        if parts[0] == "version":
            version = value
            continue
        if parts[0] == "floor":
            continue  # owned by the market overview, which reads the same file
        if parts[0] == "defaults":
            if len(parts) != 2:
                raise BudgetError(f"{source}: default caps are written 'defaults.<cap>', got {key!r}")
            target, cap = defaults, parts[1]
        elif parts[0] in {"source", "category"} and len(parts) == 3:
            block = sources if parts[0] == "source" else categories
            target, cap = block.setdefault(parts[1], {}), parts[2]
        else:
            raise BudgetError(
                f"{source}: key {key!r} is not defaults.<cap>, source.<id>.<cap> or category.<id>.<cap>"
            )
        if cap in target:
            raise BudgetError(f"{source}: duplicate key {key!r}")
        target[cap] = value
    if not version:
        raise BudgetError(f"{source}: a config needs a version, so a run can quote it")
    if not defaults:
        raise BudgetError(f"{source}: no defaults block")
    clean_defaults = Caps.model_validate(_caps_from("defaults", defaults, source))
    by_source = {owner: _caps_from(f"source.{owner}", keys, source) for owner, keys in sources.items()}
    by_category = {
        owner: _caps_from(f"category.{owner}", keys, source) for owner, keys in categories.items()
    }
    config = BudgetConfig(
        version=version,
        defaults=clean_defaults,
        by_source=by_source,
        by_category=by_category,
        path=source,
    )
    for owner in by_source:
        config.caps_for(owner)
    for owner in by_category:
        config.caps_for("default", owner)
    return config
