"""Delivered cost: every component labelled, and no zero standing in for a fact nobody stated.

AC-08 is the reason this file exists. "Price + 0 tax" is not a delivered cost - it is a guess with a
decimal point, and it is the number a reader would spend against. These tests pin down the three
answers (confirmed, estimated, unknown), the honesty of the total, and the refusal to add currencies.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from shopping_agent.connectors.base import OfferRecord
from shopping_agent.models.money import Money
from shopping_agent.ranking.config import RankingConfig, load_ranking
from shopping_agent.ranking.cost import (
    ComponentStatus,
    CostError,
    DeliveredCost,
    delivered_cost,
    from_offer,
)


@pytest.fixture(scope="module")
def config() -> RankingConfig:
    return load_ranking()


def gbp(amount: str) -> Money:
    return Money(amount=Decimal(amount), currency="GBP")


def record(**overrides: object) -> OfferRecord:
    payload: dict[str, object] = {
        "record_id": "ofr_1",
        "source_id": "fixture-feed",
        "url": "https://shop.example/coat",
        "title": "Wool coat",
        "price": gbp("180.00"),
        "observed_at": datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
    }
    payload.update(overrides)
    return OfferRecord.model_validate(payload)


def test_ac_08_a_missing_tax_is_marked_incomplete_and_never_filled_with_zero(
    config: RankingConfig,
) -> None:
    cost = delivered_cost(gbp("100.00"), shipping=gbp("5.00"), config=config, destination="US")
    tax = cost.component("tax")
    assert tax.amount is None
    assert tax.status is ComponentStatus.UNKNOWN
    assert cost.total is None
    assert cost.incomplete is True
    assert cost.known_total == gbp("105.00")
    assert "100" not in cost.label and "105.00" in cost.label
    assert "tax" in cost.note
    assert "no zero has been assumed" in cost.note


def test_a_configured_rate_produces_an_estimate_and_says_which_rate(
    config: RankingConfig,
) -> None:
    cost = delivered_cost(gbp("100.00"), shipping=gbp("0.00"), config=config, destination="GB")
    tax = cost.component("tax")
    assert tax.status is ComponentStatus.ESTIMATED
    assert tax.amount == gbp("20.00")
    assert "20.0%" in tax.basis
    assert cost.incomplete is False
    assert cost.status is ComponentStatus.ESTIMATED
    assert cost.total == gbp("120.00")
    assert cost.label.startswith("about ")


def test_a_tax_the_source_states_is_confirmed_not_estimated(config: RankingConfig) -> None:
    cost = delivered_cost(
            gbp("100.00"), shipping=gbp("0.00"), tax=gbp("8.25"), config=config, destination="US"
        )
    assert cost.component("tax").status is ComponentStatus.CONFIRMED
    assert cost.total == gbp("108.25")
    assert cost.status is ComponentStatus.CONFIRMED
    assert cost.exact is True


def test_missing_shipping_is_unknown_not_free(config: RankingConfig) -> None:
    cost = delivered_cost(gbp("80.00"), tax=gbp("6.40"), config=config)
    shipping = cost.component("shipping")
    assert shipping.status is ComponentStatus.UNKNOWN
    assert shipping.amount is None
    assert cost.incomplete is True
    assert "shipping" in cost.note


def test_a_discount_is_subtracted_only_when_the_source_states_it(config: RankingConfig) -> None:
    with_discount = delivered_cost(
        gbp("200.00"),
        shipping=gbp("0.00"),
        tax=gbp("40.00"),
        discount=gbp("30.00"),
        config=config,
    )
    assert with_discount.total == gbp("210.00")
    assert with_discount.component("discount").status is ComponentStatus.CONFIRMED


def test_no_stated_discount_says_none_applied_rather_than_guessing_one(
    config: RankingConfig,
) -> None:
    cost = delivered_cost(gbp("100.00"), shipping=gbp("4.00"), tax=gbp("8.00"), config=config)
    discount = cost.component("discount")
    assert discount.amount == gbp("0.00")
    assert discount.status is ComponentStatus.CONFIRMED
    assert "none is applied" in discount.basis
    assert cost.total == gbp("112.00")


def test_an_exact_total_needs_every_component_confirmed(config: RankingConfig) -> None:
    confirmed = delivered_cost(
        gbp("100.00"), shipping=gbp("5.00"), tax=gbp("8.00"), config=config
    )
    estimated = delivered_cost(gbp("100.00"), shipping=gbp("5.00"), config=config, destination="GB")
    assert confirmed.exact is True
    assert estimated.exact is True  # estimated is still a total, just labelled as one
    assert confirmed.status is ComponentStatus.CONFIRMED
    assert estimated.status is ComponentStatus.ESTIMATED


def test_currencies_are_never_added(config: RankingConfig) -> None:
    with pytest.raises(CostError):
        delivered_cost(gbp("100.00"), shipping=Money(amount=Decimal("5.00"), currency="USD"), config=config)


def test_a_negative_component_is_refused(config: RankingConfig) -> None:
    with pytest.raises(CostError):
        delivered_cost(gbp("100.00"), shipping=gbp("-5.00"), config=config)


def test_a_negative_price_is_refused(config: RankingConfig) -> None:
    with pytest.raises(CostError):
        delivered_cost(gbp("-1.00"), config=config)


def test_the_breakdown_is_always_the_same_four_lines(config: RankingConfig) -> None:
    cost = delivered_cost(gbp("50.00"), config=config, destination="DE")
    assert tuple(row.name for row in cost.components) == ("price", "shipping", "tax", "discount")
    assert [row.status for row in cost.components][0] is ComponentStatus.CONFIRMED


def test_the_unknown_components_are_named(config: RankingConfig) -> None:
    cost = delivered_cost(gbp("50.00"), config=config, destination="US")
    assert cost.unknown_components == ("shipping", "tax")


def test_a_known_subtotal_over_the_limit_is_visible_before_the_unknowns(
    config: RankingConfig,
) -> None:
    """Half the point of ``known_total``: an item already over budget cannot hide behind unknowns."""
    cost = delivered_cost(gbp("400.00"), shipping=gbp("20.00"), config=config, destination="US")
    assert cost.known_total == gbp("420.00")
    assert cost.total is None


def test_from_offer_reads_a_stated_delivery_cost_as_confirmed(config: RankingConfig) -> None:
    cost = from_offer(
        record(delivery_cost=gbp("4.95")), config=config, destination="GB"
    )
    assert cost.component("shipping").amount == gbp("4.95")
    assert cost.component("shipping").status is ComponentStatus.CONFIRMED
    assert cost.component("tax").status is ComponentStatus.ESTIMATED
    assert cost.total == gbp("220.95")


def test_from_offer_without_shipping_stays_incomplete(config: RankingConfig) -> None:
    cost = from_offer(record(), config=config, destination="US")
    assert cost.incomplete is True
    assert "shipping" in cost.unknown_components
    assert "tax" in cost.unknown_components


def test_the_facts_projection_is_what_the_gate_reads(config: RankingConfig) -> None:
    complete = delivered_cost(
        gbp("100.00"), shipping=gbp("5.00"), tax=gbp("8.00"), config=config
    )
    facts = complete.as_facts()
    assert facts["delivered_complete"] is True
    assert facts["delivered_total_amount"] == Decimal("113.00")
    assert facts["delivered_currency"] == "GBP"


def test_a_zero_price_with_known_components_is_still_a_total(config: RankingConfig) -> None:
    cost = delivered_cost(gbp("0.00"), shipping=gbp("0.00"), tax=gbp("0.00"), config=config)
    assert cost.total == gbp("0.00")
    assert cost.incomplete is False


def test_the_delivered_cost_carries_no_reference_to_a_list_price(
    config: RankingConfig,
) -> None:
    """A struck-through price is marketing, not money off - so it is never a component."""
    priced = from_offer(
            record(list_price=gbp("240.00"), delivery_cost=gbp("0.00")),
            config=config,
            destination="GB",
        )
    assert "list_price" not in {row.name for row in priced.components}
    assert priced.total == gbp("216.00")  # 180 + a 20% configured tax, no discount invented


def test_component_sentences_are_readable(config: RankingConfig) -> None:
    cost: DeliveredCost = delivered_cost(gbp("100.00"), config=config, destination="US")
    text = cost.sentence()
    assert "incomplete" in text
    assert "at least" in text
