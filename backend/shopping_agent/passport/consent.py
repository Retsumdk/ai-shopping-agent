"""Consent for the Shopping Passport (FR-B01, AC-14).

A fact may be stored and yet not be usable: storage consent and use consent are the same
grant here, so a fact with no live consent for its scope is never returned to a mission.
Revoking a scope takes effect on the next read, without rewriting any fact.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime

from shopping_agent.models.money import utcnow

SCOPES = frozenset({"shopping", "personalisation", "analytics"})


class ConsentError(ValueError):
    """A scope this module does not recognise, or a revoke of something never granted."""


@dataclass(frozen=True)
class ConsentRecord:
    user_id: str
    scope: str
    granted_at: datetime
    revoked_at: datetime | None = None

    @property
    def active(self) -> bool:
        return self.revoked_at is None


class ConsentLedger:
    """Per-user, per-scope consent, with the time it was given and withdrawn."""

    def __init__(self) -> None:
        self._records: dict[tuple[str, str], ConsentRecord] = {}

    def grant(self, user_id: str, scope: str, *, at: datetime | None = None) -> ConsentRecord:
        if scope not in SCOPES:
            raise ConsentError(f"unknown consent scope {scope!r}")
        record = ConsentRecord(user_id=user_id, scope=scope, granted_at=at or utcnow())
        self._records[(user_id, scope)] = record
        return record

    def revoke(self, user_id: str, scope: str, *, at: datetime | None = None) -> ConsentRecord:
        current = self._records.get((user_id, scope))
        if current is None or not current.active:
            raise ConsentError(f"{user_id} has no live consent for {scope!r}")
        revoked = replace(current, revoked_at=at or utcnow())
        self._records[(user_id, scope)] = revoked
        return revoked

    def granted(self, user_id: str, scope: str) -> bool:
        record = self._records.get((user_id, scope))
        return record is not None and record.active

    def scopes(self, user_id: str) -> tuple[str, ...]:
        return tuple(
            sorted(scope for (owner, scope), record in self._records.items() if owner == user_id and record.active)
        )

    def record_for(self, user_id: str, scope: str) -> ConsentRecord | None:
        return self._records.get((user_id, scope))
