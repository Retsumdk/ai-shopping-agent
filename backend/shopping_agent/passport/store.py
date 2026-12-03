"""The Passport store: facts the user owns, and the gate that decides which may be used (FR-B01–B03).

A stored fact is not an applied fact. ``applied`` returns what a mission may see, together
with a line for every fact it withheld and why, so "unconsented facts are never applied" is
an observable result rather than a promise. Derived facts (a size inferred from past fit
outcomes) additionally need explicit permission — they are the ones a user did not type.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from shopping_agent.models.entities import PassportFact

from .consent import ConsentLedger

DERIVED_TYPES = frozenset({"fit_outcome", "preferred_size", "brand_size"})


class ConsentRequired(PermissionError):
    """The fact's scope has no live consent, or a derived fact lacks explicit permission."""


class PassportError(ValueError):
    """A fact that cannot be stored as stated (blank value, unknown user)."""


@dataclass(frozen=True)
class Withheld:
    fact_id: str
    reason: str


@dataclass
class Applied:
    """What a mission may use, and what it may not."""

    facts: list[PassportFact] = field(default_factory=list)
    withheld: list[Withheld] = field(default_factory=list)

    def types(self) -> tuple[str, ...]:
        return tuple(fact.type for fact in self.facts)


class PassportStore:
    """In-memory Passport facts behind the consent gate; one store serves one deployment."""

    def __init__(self, ledger: ConsentLedger) -> None:
        self.ledger = ledger
        self._facts: dict[str, PassportFact] = {}

    def add(self, fact: PassportFact) -> PassportFact:
        if not fact.value.strip():
            raise PassportError("a passport fact needs a value")
        if fact.source == "derived" and not fact.explicit_permission:
            raise ConsentRequired(
                f"{fact.type!r} is derived from the user's history and needs explicit permission"
            )
        if not self.ledger.granted(fact.user_id, fact.consent_scope):
            raise ConsentRequired(f"no live consent for scope {fact.consent_scope!r}")
        self._facts[fact.id] = fact
        return fact

    def get(self, fact_id: str) -> PassportFact | None:
        return self._facts.get(fact_id)

    def for_user(self, user_id: str) -> list[PassportFact]:
        return sorted(
            (fact for fact in self._facts.values() if fact.user_id == user_id),
            key=lambda fact: (fact.type, fact.created_at),
        )

    def replace(self, fact: PassportFact) -> PassportFact:
        """Update one fact in place (same id), keeping the consent gate in the path."""
        if fact.id not in self._facts:
            raise PassportError(f"no fact {fact.id!r} to replace")
        return self.add(fact)

    def remove(self, user_id: str, fact_id: str) -> bool:
        fact = self._facts.get(fact_id)
        if fact is None or fact.user_id != user_id:
            return False
        del self._facts[fact_id]
        return True

    def applied(
        self,
        user_id: str,
        *,
        mission_scopes: tuple[str, ...] = ("shopping",),
        selected: set[str] | None = None,
    ) -> Applied:
        """Facts this mission may apply. A withheld fact names the rule that stopped it."""
        result = Applied()
        for fact in self.for_user(user_id):
            if not self.ledger.granted(user_id, fact.consent_scope):
                result.withheld.append(Withheld(fact.id, "consent revoked or never granted"))
            elif fact.consent_scope not in mission_scopes:
                result.withheld.append(
                    Withheld(fact.id, f"scope {fact.consent_scope!r} not enabled for this mission")
                )
            elif selected is not None and fact.id not in selected:
                result.withheld.append(Withheld(fact.id, "not selected for this mission"))
            elif fact.source == "derived" and not fact.explicit_permission:
                result.withheld.append(Withheld(fact.id, "derived fact without explicit permission"))
            else:
                result.facts.append(fact)
        return result
