"""Export and deletion with a data map (FR-B04, AC-14).

Deletion has to reach the derived copies too: a size the agent inferred from past fit
outcomes is still the user's data even though they never typed it. ``record_use`` is how a
mission registers that it applied a fact, which is what the data map reports and what
``delete`` follows; the receipt counts what was removed so the client can see the flow ran
end to end rather than trust a 204.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from shopping_agent.models.entities import PassportFact
from shopping_agent.models.money import utcnow

from .store import PassportStore

EXPORT_SCHEMA = "shopping-passport/1"


@dataclass(frozen=True)
class DerivedCopy:
    """A place a user's facts were used, and which facts reached it."""

    user_id: str
    kind: str
    ref: str
    fact_ids: tuple[str, ...]
    at: str


@dataclass
class DeletionReceipt:
    user_id: str
    facts: int
    derived_copies: int
    at: str
    already_deleted: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "user_id": self.user_id,
            "facts_deleted": self.facts,
            "derived_copies_deleted": self.derived_copies,
            "deleted_at": self.at,
            "already_deleted": self.already_deleted,
        }


@dataclass
class PassportService:
    """The user-facing surface: data map, export, delete."""

    store: PassportStore
    _copies: list[DerivedCopy] = field(default_factory=list)

    def record_use(self, user_id: str, *, kind: str, ref: str, fact_ids: tuple[str, ...]) -> DerivedCopy:
        owned = {fact.id for fact in self.store.for_user(user_id)}
        foreign = sorted(set(fact_ids) - owned)
        if foreign:
            raise ValueError(f"facts not owned by {user_id}: {foreign}")
        copy = DerivedCopy(user_id=user_id, kind=kind, ref=ref, fact_ids=tuple(fact_ids), at=utcnow().isoformat())
        self._copies.append(copy)
        return copy

    def data_map(self, user_id: str) -> dict[str, Any]:
        facts = self.store.for_user(user_id)
        copies = [copy for copy in self._copies if copy.user_id == user_id]
        return {
            "user_id": user_id,
            "facts": [{"id": fact.id, "type": fact.type, "scope": fact.consent_scope} for fact in facts],
            "derived_copies": [
                {"kind": copy.kind, "ref": copy.ref, "fact_ids": list(copy.fact_ids), "at": copy.at}
                for copy in copies
            ],
        }

    def export(self, user_id: str) -> dict[str, Any]:
        payload = self.data_map(user_id)
        facts: list[dict[str, Any]] = []
        for fact in self.store.for_user(user_id):
            facts.append(self._fact_json(fact))
        return {
            "schema": EXPORT_SCHEMA,
            "exported_at": utcnow().isoformat(),
            **payload,
            "fact_details": facts,
        }

    def delete(self, user_id: str) -> DeletionReceipt:
        facts = self.store.for_user(user_id)
        copies = [copy for copy in self._copies if copy.user_id == user_id]
        for fact in facts:
            self.store.remove(user_id, fact.id)
        self._copies = [copy for copy in self._copies if copy.user_id != user_id]
        return DeletionReceipt(
            user_id=user_id,
            facts=len(facts),
            derived_copies=len(copies),
            at=utcnow().isoformat(),
            already_deleted=not facts and not copies,
        )

    @staticmethod
    def _fact_json(fact: PassportFact) -> dict[str, Any]:
        return {
            "id": fact.id,
            "type": fact.type,
            "value": fact.value,
            "unit": fact.unit,
            "consent_scope": fact.consent_scope,
            "explicit_permission": fact.explicit_permission,
            "source": fact.source,
            "created_at": fact.created_at.isoformat(),
            "updated_at": fact.updated_at.isoformat(),
        }
