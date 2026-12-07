"""M5 — one criterion against one set of facts, judged the same way in both directions.

The prefilter (which removes an option) and the market overview (which reports what a rule costs)
call the same ``assess()``. These tests therefore check the verdict *and* the reason for every
branch, because the reason is what the client reads and what keeps "no wool" apart from "no
composition stated" — the distinction the whole honest-funnel design rests on.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from shopping_agent.models.entities import Criterion, Priority
from shopping_agent.normalize.currency import RateTable
from shopping_agent.selection import Outcome, assess, describe

NOW = datetime(2026, 12, 3, 18, 0, tzinfo=UTC)
TODAY = date(2026, 12, 3)

FACTS: dict[str, object] = {
    "record_id": "r-1",
    "source_id": "shop-a",
    "title": "Aldergate double-faced wool coat",
    "brand": "Aldergate",
    "category": "outerwear",
    "size": "10",
    "colour": "charcoal",
    "material": "80% wool / 20% polyamide",
    "price_amount": Decimal("289.00"),
    "price_currency": "USD",
    "availability": "in_stock",
    "delivery_cost": Decimal("0.00"),
    "returns": "30 days free",
    "image": "https://cdn.example/x.jpg",
    "condition": None,
    "delivery_date": None,
}

RATES = RateTable(
    base="USD",
    as_of=NOW - timedelta(hours=2),
    rates={"USD": Decimal("1"), "EUR": Decimal("1.10"), "GBP": Decimal("0.80")},
    source="test",
    illustrative=True,
)


def facts(**overrides: object) -> dict[str, object]:
    merged = dict(FACTS)
    merged.update(overrides)
    return merged


def rule(field: str, operator: str, value: object = None, **kwargs: object) -> Criterion:
    return Criterion(field=field, operator=operator, value=value, **kwargs)  # type: ignore[arg-type]


# --- price -----------------------------------------------------------------------------------------


def test_a_price_inside_the_ceiling_passes_and_names_the_numbers() -> None:
    verdict = assess(rule("price", "lte", Decimal("400"), unit="USD"), facts())
    assert verdict.outcome is Outcome.PASS
    assert "289.00" in verdict.reason


def test_a_price_over_the_ceiling_fails_with_both_numbers() -> None:
    verdict = assess(rule("price", "lte", Decimal("250"), unit="USD"), facts())
    assert verdict.outcome is Outcome.FAIL
    assert "289.00" in verdict.reason and "250" in verdict.reason


def test_a_floor_is_read_as_a_minimum() -> None:
    assert assess(rule("price", "gte", Decimal("250"), unit="USD"), facts()).outcome is Outcome.PASS
    assert assess(rule("price", "gte", Decimal("300"), unit="USD"), facts()).outcome is Outcome.FAIL


def test_a_foreign_price_without_a_rate_is_unknown_not_converted_at_one() -> None:
    verdict = assess(rule("price", "lte", Decimal("400"), unit="USD"), facts(price_currency="EUR"))
    assert verdict.outcome is Outcome.UNKNOWN
    assert "no dated rate" in verdict.reason


def test_a_foreign_price_converts_only_through_a_supplied_table() -> None:
    euro = dict(facts(), price_currency="EUR")
    verdict = assess(
        rule("price", "lte", Decimal("400"), unit="USD"), euro, rates=RATES, allow_illustrative=True
    )
    assert verdict.outcome is Outcome.PASS
    assert "USD" in verdict.reason


def test_a_missing_rate_in_the_table_is_unknown_not_a_crash() -> None:
    verdict = assess(
        rule("price", "lte", Decimal("400"), unit="USD"),
        facts(price_currency="GBP"),
        rates=RateTable(base="USD", as_of=NOW, rates={"USD": Decimal("1")}, illustrative=True),
        allow_illustrative=True,
    )
    assert verdict.outcome is Outcome.UNKNOWN
    assert "GBP" in verdict.reason


def test_an_offer_with_no_price_is_unknown() -> None:
    verdict = assess(rule("price", "lte", Decimal("400"), unit="USD"), facts(price_amount=None))
    assert verdict.outcome is Outcome.UNKNOWN


# --- brand and retailer ----------------------------------------------------------------------------


def test_an_excluded_brand_fails_on_a_case_insensitive_match() -> None:
    verdict = assess(rule("brand", "not_in", ("aldergate",), priority=Priority.EXCLUSION), facts())
    assert verdict.outcome is Outcome.FAIL


def test_an_unstated_brand_cannot_be_forced_out_of_an_exclusion() -> None:
    verdict = assess(rule("brand", "not_in", ("Acme",), priority=Priority.EXCLUSION), facts(brand=None))
    assert verdict.outcome is Outcome.UNKNOWN
    assert "in or out of" in verdict.reason


def test_a_retailer_exclusion_reads_the_source_id() -> None:
    verdict = assess(rule("retailer", "not_in", ("shop-a",), priority=Priority.EXCLUSION), facts())
    assert verdict.outcome is Outcome.FAIL


# --- colour ----------------------------------------------------------------------------------------


def test_a_colour_is_compared_by_family_not_by_spelling() -> None:
    assert assess(rule("colour", "eq", "grey"), facts(colour="charcoal")).outcome is Outcome.PASS
    assert assess(rule("colour", "eq", "black"), facts(colour="charcoal")).outcome is Outcome.FAIL


def test_an_unreadable_colour_is_unknown() -> None:
    verdict = assess(rule("colour", "eq", "black"), facts(colour="iridescent"))
    assert verdict.outcome is Outcome.UNKNOWN


def test_an_excluded_colour_uses_the_same_reader() -> None:
    assert (
        assess(rule("colour", "not_in", ("black",), priority=Priority.EXCLUSION), facts()).outcome
        is Outcome.PASS
    )
    assert (
        assess(rule("colour", "not_in", ("cream",), priority=Priority.EXCLUSION), facts(colour="ivory"))
        .outcome
        is Outcome.FAIL
    )


# --- material --------------------------------------------------------------------------------------


def test_a_required_fibre_is_found_in_the_composition() -> None:
    verdict = assess(rule("material", "contains", "wool", priority=Priority.MANDATORY), facts())
    assert verdict.outcome is Outcome.PASS
    assert "wool" in verdict.reason.lower()


def test_a_composition_without_the_fibre_fails_and_says_what_it_read() -> None:
    verdict = assess(
        rule("material", "contains", "cashmere", priority=Priority.MANDATORY), facts()
    )
    assert verdict.outcome is Outcome.FAIL
    assert "cashmere" in verdict.reason


def test_an_unstated_composition_is_unknown_not_a_failure() -> None:
    verdict = assess(rule("material", "contains", "wool", priority=Priority.MANDATORY), facts(material=None))
    assert verdict.outcome is Outcome.UNKNOWN
    assert "composition" in verdict.reason


def test_an_excluded_material_is_unknown_when_the_label_is_missing() -> None:
    verdict = assess(
        rule("material", "not_in", ("polyester",), priority=Priority.EXCLUSION), facts(material=None)
    )
    assert verdict.outcome is Outcome.UNKNOWN


def test_an_unparseable_composition_is_unknown_rather_than_assumed() -> None:
    verdict = assess(rule("material", "contains", "wool"), facts(material="a mystery fabric"))
    assert verdict.outcome is Outcome.UNKNOWN


# --- size ------------------------------------------------------------------------------------------


def test_a_size_matches_across_systems_on_the_same_scale() -> None:
    verdict = assess(rule("size", "eq", "10", priority=Priority.MANDATORY), facts(), category="coat")
    assert verdict.outcome is Outcome.PASS


def test_an_adjacent_size_fails() -> None:
    verdict = assess(rule("size", "eq", "12", priority=Priority.MANDATORY), facts(), category="coat")
    assert verdict.outcome is Outcome.FAIL


def test_an_unstated_size_is_unknown() -> None:
    verdict = assess(rule("size", "eq", "10", priority=Priority.MANDATORY), facts(size=None), category="coat")
    assert verdict.outcome is Outcome.UNKNOWN


def test_an_alpha_size_against_a_numeric_board_is_unknown_not_a_guess() -> None:
    verdict = assess(
        rule("size", "eq", "10", priority=Priority.MANDATORY), facts(size="medium"), category="coat"
    )
    assert verdict.outcome is Outcome.UNKNOWN
    assert "medium" in verdict.reason


# --- category --------------------------------------------------------------------------------------


def test_a_title_that_reads_as_the_asked_category_passes() -> None:
    verdict = assess(rule("category", "eq", "coat", priority=Priority.MANDATORY), facts())
    assert verdict.outcome is Outcome.PASS


def test_a_sneaker_filed_under_outerwear_is_not_a_coat() -> None:
    mismatched = facts(title="Trail walking sneaker", category="outerwear")
    verdict = assess(rule("category", "eq", "coat", priority=Priority.MANDATORY), mismatched)
    assert verdict.outcome is Outcome.FAIL
    assert "sneaker" in verdict.reason


def test_a_listing_that_names_no_category_is_unknown() -> None:
    verdict = assess(
        rule("category", "eq", "coat", priority=Priority.MANDATORY),
        facts(title="Item 4471", category=None),
    )
    assert verdict.outcome is Outcome.UNKNOWN


# --- condition, deadline, keyword, attribute, priority ---------------------------------------------


def test_condition_is_unknown_because_a_listing_does_not_state_it() -> None:
    verdict = assess(rule("condition", "eq", "new"), facts())
    assert verdict.outcome is Outcome.UNKNOWN


def test_a_stated_condition_is_compared() -> None:
    assert assess(rule("condition", "eq", "new"), facts(condition="new")).outcome is Outcome.PASS
    assert assess(rule("condition", "eq", "new"), facts(condition="used")).outcome is Outcome.FAIL


def test_a_deadline_without_a_delivery_date_is_unknown_not_met() -> None:
    verdict = assess(rule("delivery_date", "lte", TODAY.isoformat(), unit="date"), facts(), today=TODAY)
    assert verdict.outcome is Outcome.UNKNOWN
    assert "delivery" in verdict.reason


def test_a_delivery_date_is_compared_with_the_run_date() -> None:
    in_time = facts(delivery_date=(TODAY - timedelta(days=1)).isoformat())
    late = facts(delivery_date=(TODAY + timedelta(days=1)).isoformat())
    assert assess(rule("delivery_date", "lte", TODAY.isoformat()), in_time, today=TODAY).outcome is Outcome.PASS
    assert assess(rule("delivery_date", "lte", TODAY.isoformat()), late, today=TODAY).outcome is Outcome.FAIL


def test_a_keyword_the_title_carries_is_found_case_insensitively() -> None:
    verdict = assess(rule("keyword", "not_in", ("Fur",), priority=Priority.EXCLUSION), facts())
    assert verdict.outcome is Outcome.PASS
    verdict = assess(
        rule("keyword", "not_in", ("double-faced",), priority=Priority.EXCLUSION), facts()
    )
    assert verdict.outcome is Outcome.FAIL


def test_an_attribute_no_listing_carries_is_unknown_and_says_why() -> None:
    verdict = assess(rule("attribute", "contains", "waterproof"), facts())
    assert verdict.outcome is Outcome.UNKNOWN
    assert "detail page" in verdict.reason


def test_a_priority_line_is_not_a_filter() -> None:
    verdict = assess(rule("priority", "eq", "price", priority=Priority.DELEGATED), facts())
    assert verdict.outcome is Outcome.NOT_APPLICABLE


def test_an_unknown_field_is_refused_out_loud() -> None:
    verdict = assess(rule("scent", "eq", "vanilla"), facts())
    assert verdict.outcome is Outcome.UNKNOWN
    assert "scent" in verdict.reason


def test_describe_reads_a_rule_the_way_the_client_would_say_it() -> None:
    assert describe(rule("price", "lte", Decimal("400"), unit="USD")) == "price lte 400 USD"
    assert describe(rule("brand", "not_in", ("Acme", "Zeta"))) == "brand not_in Acme, Zeta"


@pytest.mark.parametrize("operator", ["lte", "gte", "eq"])
def test_a_price_operator_is_applied_not_ignored(operator: str) -> None:
    verdict = assess(rule("price", operator, Decimal("289.00"), unit="USD"), facts())
    assert verdict.outcome is Outcome.PASS


def test_a_size_range_accepts_any_size_it_names() -> None:
    verdict = assess(
        rule("size", "in", ("S", "M"), priority=Priority.PREFERRED), facts(size="M"), category="coat"
    )
    assert verdict.outcome is Outcome.PASS
    assert "M" in verdict.reason


def test_a_size_outside_the_range_fails_and_names_the_range() -> None:
    verdict = assess(
        rule("size", "in", ("S", "M"), priority=Priority.MANDATORY), facts(size="L"), category="coat"
    )
    assert verdict.outcome is Outcome.FAIL
    assert "S or M" in verdict.reason


def test_a_size_range_against_an_unstated_size_is_unknown_not_a_fail() -> None:
    verdict = assess(
        rule("size", "in", ("S", "M"), priority=Priority.PREFERRED), facts(size=None), category="coat"
    )
    assert verdict.outcome is Outcome.UNKNOWN
