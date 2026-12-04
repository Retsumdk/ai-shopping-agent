"""Per-field freshness: one TTL, one age, and the label the UI has to show.

DOC-03 gives a connector two numbers - a critical TTL and a detail TTL - and DOC-04 §3 gives the
consequence: a stale *critical* field is refreshed, and if the refresh fails it is labelled and kept
out of the agent's choice. Everything here is arithmetic on those two numbers; nothing guesses.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from shopping_agent.models.entities import ClaimStatus
from shopping_agent.models.money import ensure_aware

CRITICAL_ATTRIBUTES: frozenset[str] = frozenset(
    {"price", "list_price", "availability", "condition", "destination", "offer.price", "offer.availability"}
)
DEFAULT_CRITICAL_MINUTES = 240
DEFAULT_DETAIL_MINUTES = 1440

FIELD_TTL_MINUTES: dict[str, int] = {
    "price": 240,
    "list_price": 240,
    "availability": 240,
    "condition": 1440,
    "destination": 1440,
    "returns": 1440,
    "material": 1440,
    "colour": 1440,
    "gtin": 1440,
    "size_chart": 1440,
    "measurements": 1440,
    "fit": 1440,
}
STALE_LABEL = "Refresh needed"

__all__ = [
    "CRITICAL_ATTRIBUTES",
    "DEFAULT_CRITICAL_MINUTES",
    "DEFAULT_DETAIL_MINUTES",
    "FIELD_TTL_MINUTES",
    "Freshness",
    "FreshnessPolicy",
    "STALE_LABEL",
]


@dataclass(frozen=True)
class FreshnessPolicy:
    critical_ttl: timedelta
    detail_ttl: timedelta

    @classmethod
    def from_connector(cls, *, critical_ttl_minutes: int, detail_ttl_minutes: int) -> FreshnessPolicy:
        if critical_ttl_minutes <= 0 or detail_ttl_minutes <= 0:
            raise ValueError("a freshness TTL must be positive")
        return cls(
            critical_ttl=timedelta(minutes=critical_ttl_minutes),
            detail_ttl=timedelta(minutes=detail_ttl_minutes),
        )

    @classmethod
    def default(cls) -> FreshnessPolicy:
        return cls.from_connector(
            critical_ttl_minutes=DEFAULT_CRITICAL_MINUTES, detail_ttl_minutes=DEFAULT_DETAIL_MINUTES
        )

    def ttl_for(self, attribute: str) -> timedelta:
        if attribute in CRITICAL_ATTRIBUTES:
            return self.critical_ttl
        if attribute in FIELD_TTL_MINUTES:
            return min(self.detail_ttl, timedelta(minutes=FIELD_TTL_MINUTES[attribute]))
        return self.detail_ttl


@dataclass(frozen=True)
class Freshness:
    attribute: str
    observed_at: datetime
    policy: FreshnessPolicy
    now: datetime

    def __post_init__(self) -> None:
        object.__setattr__(self, "observed_at", ensure_aware(self.observed_at))
        object.__setattr__(self, "now", ensure_aware(self.now))

    @property
    def ttl(self) -> timedelta:
        return self.policy.ttl_for(self.attribute)

    @property
    def age(self) -> timedelta:
        return max(self.now - self.observed_at, timedelta(0))

    @property
    def stale(self) -> bool:
        return self.age > self.ttl

    @property
    def critical(self) -> bool:
        return self.attribute in CRITICAL_ATTRIBUTES

    @property
    def label(self) -> str:
        return STALE_LABEL if self.stale else "Current"

    @property
    def status(self) -> ClaimStatus:
        return ClaimStatus.STALE if self.stale else ClaimStatus.CURRENT

    def sentence(self) -> str:
        if self.stale:
            return (
                f"{self.attribute} is {self.age.total_seconds() / 60:.0f} minutes old, past its "
                f"{self.ttl.total_seconds() / 60:.0f}-minute limit"
            )
        return f"{self.attribute} is current"

    @classmethod
    def of(
        cls, attribute: str, observed_at: datetime, *, now: datetime, policy: FreshnessPolicy | None = None
    ) -> Freshness:
        return cls(
            attribute=attribute, observed_at=observed_at, policy=policy or FreshnessPolicy.default(), now=now
        )
