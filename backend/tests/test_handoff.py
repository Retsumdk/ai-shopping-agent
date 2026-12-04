"""AC-11 and AC-12: the final revalidation and the exact variant link.

AC-11: "Before hand-off the price and availability are revalidated, or the hand-off says it could
not." AC-12: "The hand-off link opens the exact variant." Both are promises about the moment a
person is about to spend money, so the tests are written from the failure side: a stale observation
must never be presented as current, and a link that cannot carry the variant must say so instead of
quietly opening the shop's front page.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from shopping_agent.connectors.base import OfferRecord
from shopping_agent.evidence.freshness import FreshnessPolicy
from shopping_agent.handoff import (
    RefreshState,
    exact_variant_link,
    final_refresh,
    handoff,
)
from shopping_agent.models.money import Money

NOW = datetime(2026, 12, 4, 18, 0, tzinfo=UTC)


def record(**overrides: object) -> OfferRecord:
    fields: dict[str, object] = {
        "record_id": "fd-0001",
        "source_id": "fixture-feed",
        "url": "https://shop.example/p/fd-0001",
        "title": "Aldergate double-faced wool coat",
        "price": Money(amount=Decimal("289.00"), currency="USD"),
        "observed_at": NOW - timedelta(minutes=20),
        "brand": "Aldergate",
        "category": "outerwear",
        "gtin": "0012345678905",
        "mpn": "AG-DW-01",
        "size": "10",
        "colour": "charcoal",
        "material": "80% wool / 20% polyamide",
        "availability": "in_stock",
    }
    fields.update(overrides)
    return OfferRecord.model_validate(fields)


# --- AC-11: the final revalidation -----------------------------------------------------------


def test_a_fresh_observation_is_current_and_can_be_called_live() -> None:
    refresh = final_refresh(record(), now=NOW)
    assert refresh.state is RefreshState.CURRENT
    assert refresh.can_claim_live is True
    assert refresh.price_age_minutes == 20
    assert "within the 240-minute limit" in refresh.sentence


def test_a_stale_observation_is_named_rather_than_presented_as_live() -> None:
    refresh = final_refresh(record(observed_at=NOW - timedelta(hours=9)), now=NOW)
    assert refresh.state is RefreshState.NEEDS_REFRESH
    assert refresh.can_claim_live is False
    assert refresh.label == "Refresh needed"
    assert "past the 240-minute limit" in refresh.sentence
    assert "before paying" in refresh.sentence


def test_the_ttl_is_the_policy_the_caller_declares() -> None:
    policy = FreshnessPolicy.from_connector(critical_ttl_minutes=30, detail_ttl_minutes=60)
    age = timedelta(minutes=45)
    assert final_refresh(record(observed_at=NOW - age), now=NOW, policy=policy).state is (
        RefreshState.NEEDS_REFRESH
    )
    assert final_refresh(record(observed_at=NOW - timedelta(minutes=10)), now=NOW, policy=policy).state is (
        RefreshState.CURRENT
    )


def test_the_revalidation_records_when_it_was_checked() -> None:
    refresh = final_refresh(record(), now=NOW)
    assert refresh.checked_at == NOW
    assert refresh.record_id == "fd-0001"


# --- AC-12: the exact variant link ----------------------------------------------------------


def test_the_link_is_exact_when_the_shop_url_already_names_the_variant() -> None:
    linked = exact_variant_link(record(url="https://shop.example/p/AG-DW-01"))
    assert linked.exact is True
    assert "already identifies this variant" in linked.note


def test_a_gtin_in_the_url_also_counts_as_exact() -> None:
    assert exact_variant_link(record(url="https://shop.example/item/0012345678905")).exact is True


def test_a_plain_listing_url_is_not_called_exact_and_says_what_to_do() -> None:
    linked = exact_variant_link(record())
    assert linked.exact is False
    assert "still needs choosing" in linked.note
    assert "10" in linked.variant["size"]
    assert "charcoal" in linked.variant["colour"]


def test_a_listing_that_states_no_variant_does_not_invent_one() -> None:
    linked = exact_variant_link(record(size=None, colour=None, gtin=None, mpn=None))
    assert linked.exact is False
    assert linked.variant == {}
    assert "states no size, colour, product code" in linked.note


# --- the two together ------------------------------------------------------------------------


def test_handoff_is_only_ready_when_the_price_is_current_at_the_moment_of_handing_over() -> None:
    fresh = handoff(record(url="https://shop.example/p/AG-DW-01"), now=NOW)
    assert fresh.ready is True
    assert fresh.warnings == ()
    assert fresh.link.url == "https://shop.example/p/AG-DW-01"

    stale = handoff(record(observed_at=NOW - timedelta(hours=9)), now=NOW)
    assert stale.ready is False
    assert any("past the 240-minute limit" in warning for warning in stale.warnings)


def test_an_inexact_link_is_a_warning_not_a_blocker() -> None:
    result = handoff(record(), now=NOW)
    assert result.link.exact is False
    assert result.ready is True
    assert len(result.warnings) == 1
    assert "still needs choosing" in result.warnings[0]


def test_a_missing_variant_is_warned_about() -> None:
    result = handoff(record(size=None, colour=None, gtin=None, mpn=None), now=NOW)
    assert any("no variant" in warning for warning in result.warnings)
