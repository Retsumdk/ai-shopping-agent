"""The Shopping Passport: consent gates use, export and deletion reach derived copies (AC-14)."""

from __future__ import annotations

from typing import Any

import pytest

from shopping_agent.models.entities import PassportFact
from shopping_agent.passport.consent import ConsentError, ConsentLedger
from shopping_agent.passport.export_delete import PassportService
from shopping_agent.passport.store import ConsentRequired, PassportError, PassportStore


def _store() -> tuple[ConsentLedger, PassportStore]:
    ledger = ConsentLedger()
    ledger.grant("usr_ana", "shopping")
    return ledger, PassportStore(ledger)


def _fact(user: str = "usr_ana", **overrides: Any) -> PassportFact:
    payload: dict[str, Any] = {"user_id": user, "type": "measurement", "value": "chest 92", "unit": "cm"}
    payload.update(overrides)
    return PassportFact.model_validate(payload)


def test_ac_14_deleting_the_passport_removes_the_facts_and_every_authorised_derived_copy() -> None:
    ledger, store = _store()
    service = PassportService(store)
    kept = store.add(_fact(type="measurement", value="chest 92"))
    other = store.add(_fact(type="brand_size", value="M", source="derived", explicit_permission=True))
    service.record_use("usr_ana", kind="mission_brief", ref="msn_1", fact_ids=(kept.id, other.id))
    service.record_use("usr_ana", kind="rank_snapshot", ref="msn_1", fact_ids=(kept.id,))

    receipt = service.delete("usr_ana")

    assert receipt.facts == 2
    assert receipt.derived_copies == 2
    assert receipt.already_deleted is False
    assert service.export("usr_ana")["facts"] == []
    assert service.export("usr_ana")["derived_copies"] == []
    assert service.data_map("usr_ana")["facts"] == []


def test_deleting_twice_is_reported_as_already_deleted_and_not_as_new_work() -> None:
    _, store = _store()
    service = PassportService(store)
    store.add(_fact())
    service.delete("usr_ana")

    again = service.delete("usr_ana")

    assert again.facts == 0
    assert again.derived_copies == 0
    assert again.already_deleted is True


def test_deleting_one_users_passport_leaves_everyone_else_untouched() -> None:
    ledger, store = _store()
    ledger.grant("usr_ben", "shopping")
    service = PassportService(store)
    store.add(_fact())
    ben = store.add(_fact(user="usr_ben", value="waist 80"))

    service.delete("usr_ana")

    assert [fact.id for fact in store.for_user("usr_ben")] == [ben.id]


def test_a_fact_is_never_applied_without_live_consent() -> None:
    ledger, store = _store()
    fact = store.add(_fact())
    ledger.revoke("usr_ana", "shopping")

    applied = store.applied("usr_ana")

    assert applied.facts == []
    assert [withheld.fact_id for withheld in applied.withheld] == [fact.id]
    assert "consent revoked" in applied.withheld[0].reason


def test_storing_without_consent_is_refused_rather_than_stored_and_hidden() -> None:
    ledger = ConsentLedger()
    store = PassportStore(ledger)

    with pytest.raises(ConsentRequired):
        store.add(_fact())


def test_a_derived_fact_needs_explicit_permission_even_with_consent() -> None:
    _, store = _store()

    with pytest.raises(ConsentRequired):
        store.add(_fact(type="fit_outcome", value="runs small", source="derived"))
    allowed = store.add(_fact(type="fit_outcome", value="runs small", source="derived", explicit_permission=True))
    assert allowed.source == "derived"


def test_a_mission_scope_that_is_not_enabled_withholds_the_fact() -> None:
    _, store = _store()
    store.ledger.grant("usr_ana", "personalisation")
    fact = store.add(_fact(consent_scope="personalisation"))

    applied = store.applied("usr_ana", mission_scopes=("shopping",))

    assert applied.facts == []
    assert fact.id == applied.withheld[0].fact_id


def test_the_user_can_choose_which_facts_a_mission_uses() -> None:
    _, store = _store()
    chosen = store.add(_fact(value="chest 92"))
    store.add(_fact(value="inseam 78"))

    applied = store.applied("usr_ana", selected={chosen.id})

    assert [fact.id for fact in applied.facts] == [chosen.id]
    assert any("not selected" in withheld.reason for withheld in applied.withheld)


def test_export_carries_the_facts_the_schema_and_the_data_map() -> None:
    _, store = _store()
    service = PassportService(store)
    fact = store.add(_fact())
    service.record_use("usr_ana", kind="mission_brief", ref="msn_1", fact_ids=(fact.id,))

    payload = service.export("usr_ana")

    assert payload["schema"] == "shopping-passport/1"
    assert payload["user_id"] == "usr_ana"
    assert payload["facts"] == [{"id": fact.id, "type": "measurement", "scope": "shopping"}]
    assert payload["derived_copies"][0]["ref"] == "msn_1"
    assert payload["fact_details"][0]["value"] == "chest 92"


def test_recording_use_of_a_fact_the_user_does_not_own_is_refused() -> None:
    ledger, store = _store()
    ledger.grant("usr_ben", "shopping")
    service = PassportService(store)
    ben_fact = store.add(_fact(user="usr_ben"))

    with pytest.raises(ValueError):
        service.record_use("usr_ana", kind="mission_brief", ref="msn_1", fact_ids=(ben_fact.id,))


def test_a_fact_without_a_value_and_a_revoke_without_a_grant_are_refused() -> None:
    _, store = _store()

    with pytest.raises(PassportError):
        store.add(_fact(value="  "))
    with pytest.raises(ConsentError):
        store.ledger.revoke("usr_ana", "analytics")
    with pytest.raises(ConsentError):
        store.ledger.grant("usr_ana", "everything")


def test_a_fact_can_be_replaced_in_place_and_removed_only_by_its_owner() -> None:
    ledger, store = _store()
    ledger.grant("usr_ben", "shopping")
    fact = store.add(_fact())

    updated = store.replace(_fact(id=fact.id, value="chest 94"))
    assert updated.value == "chest 94"
    assert store.remove("usr_ben", fact.id) is False
    assert store.remove("usr_ana", fact.id) is True
    assert store.get(fact.id) is None
