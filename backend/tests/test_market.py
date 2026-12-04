"""M5 — the market overview: every number reproducible, labelled, and refused when thin.

AC-04 asks that every count and range be reproducible from the retrieved, deduplicated data; AC-05
asks that a failed connector narrows the sample *out loud*. These tests therefore check the things
that make a statistic trustworthy rather than the arithmetic: two listings of one variant cannot move
a count, the same inputs produce the same digest whatever the input order, a currency is never mixed
with another, every figure carries its caveat, and a sample below the floor is refused instead of
described.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from shopping_agent.market.stats import (
    BUCKETS,
    Coverage,
    CoverageFloor,
    FloorError,
    MarketSample,
    MissingRate,
    PriceSummary,
    SampleItem,
    load_floor,
    market_overview,
    missing_rates,
    price_summaries,
    with_without,
)
from shopping_agent.models.entities import Criterion, Priority

NOW = datetime(2026, 12, 3, 18, 0, tzinfo=UTC)
FLOOR = CoverageFloor(version="test-floor", min_variants=3, min_sources=2, max_missing_rate=0.5)


def item(
    record_id: str,
    *,
    source: str = "shop-a",
    identity: str | None = None,
    price: str = "100.00",
    currency: str = "USD",
    brand: str = "Acme",
    age_hours: int = 1,
    **facts: object,
) -> SampleItem:
    base: dict[str, object] = {
        "record_id": record_id,
        "source_id": source,
        "title": f"{brand} coat",
        "brand": brand,
        "category": "coat",
        "price_amount": Decimal(price),
        "price_currency": currency,
        "availability": "in_stock",
        "size": "10",
        "colour": "black",
        "material": "100% wool",
        "returns": "30 days",
        "image": "https://cdn.example/x.jpg",
        "delivery_cost": "0.00",
    }
    base.update(facts)
    return SampleItem(
        record_id=record_id,
        source_id=source,
        identity_key=identity or f"gtin:{record_id}",
        title=str(base["title"]),
        observed_at=NOW - timedelta(hours=age_hours),
        facts=base,
    )


def sample(
    items: list[SampleItem], *, seen: int | None = None, failures: tuple[tuple[str, str], ...] = ()
) -> MarketSample:
    asked = tuple(sorted({entry.source_id for entry in items} | {source for source, _ in failures}))
    coverage = Coverage(
        sources_asked=asked or ("shop-a",),
        sources_ok=tuple(sorted({entry.source_id for entry in items})),
        failures=failures,
    )
    return MarketSample(
        items=tuple(items),
        records_seen=seen if seen is not None else len(items),
        coverage=coverage,
        requirement_version="req-v1",
        config_version="funnel-test",
    )


THREE = [
    item("a", price="100.00"),
    item("b", source="shop-b", price="200.00"),
    item("c", source="shop-c", price="300.00"),
]


# --- a count is a count of variants, not of rows ---------------------------------------------------


def test_offers_and_variants_are_reported_separately_so_duplicates_are_visible() -> None:
    reading = market_overview(sample(THREE, seen=7), floor=FLOOR)
    assert reading.offers == 7
    assert reading.variants == 3
    assert reading.duplicates == 4


def test_two_listings_of_one_identity_count_once_and_do_not_move_the_median() -> None:
    alone = market_overview(sample(THREE), floor=FLOOR)
    twice = market_overview(
        sample([*THREE, item("a-again", identity="gtin:a", price="10.00")], seen=4), floor=FLOOR
    )
    assert (alone.variants, twice.variants) == (3, 3)
    assert alone.price_for("USD").median == twice.price_for("USD").median  # type: ignore[union-attr]


# --- quantiles and currencies ---------------------------------------------------------------------


def test_quantiles_follow_the_documented_interpolation() -> None:
    one = price_summaries([item("a", price="10.00")])[0]
    assert (one.lowest, one.median, one.highest) == (Decimal("10.00"), Decimal("10.00"), Decimal("10.00"))
    odd = price_summaries([item(str(n), price=f"{n}.00") for n in (10, 20, 30, 40, 50)])[0]
    assert (odd.median, odd.p25, odd.p75) == (Decimal("30.00"), Decimal("20.00"), Decimal("40.00"))
    assert odd.iqr == Decimal("20.00")
    even = price_summaries([item(str(n), price=f"{n}.00") for n in (10, 20, 30, 40)])[0]
    assert even.median == Decimal("25.00")


def test_two_currencies_are_never_averaged_together() -> None:
    summaries = price_summaries(
        [item("a", price="100.00", currency="USD"), item("b", price="80.00", currency="EUR")]
    )
    assert [summary.currency for summary in summaries] == ["EUR", "USD"]
    assert [summary.median for summary in summaries] == [Decimal("80.00"), Decimal("100.00")]


def test_a_price_summary_reports_how_many_variants_it_read() -> None:
    summary: PriceSummary = price_summaries([item("a"), item("b", price="120.00", identity="gtin:b")])[0]
    assert summary.variants == 2


def test_an_item_without_a_usable_price_is_left_out_rather_than_zero_filled() -> None:
    broken = item("x", price_amount=None, price_currency=None)
    summaries = price_summaries([item("a"), broken])
    assert len(summaries) == 1
    assert summaries[0].variants == 1


# --- labels ---------------------------------------------------------------------------------------


def test_the_label_names_offers_shops_variants_and_the_window() -> None:
    reading = market_overview(
        sample([item("a", age_hours=2), item("b", source="shop-b", age_hours=1)], seen=3), floor=FLOOR
    )
    assert "3 offers" in reading.label
    assert "2 shops" in reading.label
    assert "2 distinct variants" in reading.label
    assert "2026-12-03" in reading.label
    assert reading.window_hours == pytest.approx(1.0)


def test_a_single_shop_is_named_in_the_singular() -> None:
    reading = market_overview(sample([item("a"), item("b", identity="gtin:b")]), floor=FLOOR)
    assert "1 shop" in reading.label


# --- missing rates ---------------------------------------------------------------------------------


def test_missing_rates_count_absence_per_variant() -> None:
    rows = [item("a"), item("b", colour=None, material=None), item("c", source="shop-b", material=None)]
    rates = {rate.field: rate for rate in missing_rates(rows)}
    assert rates["material"].present == 1
    assert rates["material"].total == 3
    assert rates["material"].rate == pytest.approx(2 / 3)
    assert rates["material"].label == "material missing on 67% of 3 variants"


def test_a_rate_over_no_items_refuses_to_claim_full_coverage() -> None:
    assert MissingRate(field="size", present=0, total=0).rate == 1.0


# --- with vs without --------------------------------------------------------------------------------


def test_a_criterion_reports_what_it_removes_and_what_it_leaves_unknown() -> None:
    rows = [
        item("a", price="100.00"),
        item("b", source="shop-b", price="300.00"),
        item("c", source="shop-c", price="500.00"),
        item("d", source="shop-d", price_amount=None, price_currency=None),
    ]
    ceiling = Criterion(
        field="price", operator="lte", value=Decimal("250.00"), unit="USD", priority=Priority.MANDATORY
    )
    (tradeoff,) = with_without(rows, [ceiling])
    assert (tradeoff.without, tradeoff.with_criterion, tradeoff.unknown) == (4, 1, 1)
    assert tradeoff.lost == 3
    assert tradeoff.median_without == Decimal("300.00")
    assert tradeoff.median_with == Decimal("100.00")
    assert tradeoff.label.startswith("price lte 250.00 USD removes 3 of 4 options")


def test_a_criterion_that_costs_nothing_says_so() -> None:
    ceiling = Criterion(
        field="price", operator="lte", value=Decimal("200.00"), unit="USD", priority=Priority.MANDATORY
    )
    (tradeoff,) = with_without(THREE[:2], [ceiling])
    assert tradeoff.lost == 0
    assert tradeoff.label == "price lte 200.00 USD costs nothing: all 2 options meet it"


def test_a_criterion_nothing_meets_says_nothing_meets_it() -> None:
    ceiling = Criterion(
        field="price", operator="lte", value=Decimal("1.00"), unit="USD", priority=Priority.MANDATORY
    )
    (tradeoff,) = with_without(THREE[:2], [ceiling])
    assert tradeoff.with_criterion == 0
    assert "nothing in the sample meets" in tradeoff.label


def test_only_facts_about_an_offer_become_tradeoff_rows() -> None:
    criteria = [
        Criterion(field="price", operator="lte", value=Decimal("500.00"), unit="USD", priority=Priority.MANDATORY),
        Criterion(field="priority", operator="eq", value="price", priority=Priority.DELEGATED),
        Criterion(field="use_case", operator="contains", value="commuting", priority=Priority.PREFERRED),
    ]
    rules = [criterion.field for criterion in with_without(THREE, criteria)]
    assert rules == ["price"]


# --- the floor --------------------------------------------------------------------------------------


def test_a_thin_sample_is_refused_with_the_floor_it_missed() -> None:
    reading = market_overview(sample(THREE[:2]), floor=FLOOR)
    assert reading.sufficient is False
    assert "below the floor of 3" in reading.reasons[0]
    assert reading.refusal is not None
    assert reading.refusal.startswith("the sample is too thin to describe a market")


def test_one_shop_is_below_a_two_shop_floor_and_is_named() -> None:
    rows = [item("a"), item("b", identity="gtin:b"), item("c", identity="gtin:c")]
    reading = market_overview(sample(rows), floor=FLOOR)
    assert reading.sufficient is False
    assert any("1 shops answered" in reason for reason in reading.reasons)


def test_a_worst_attribute_above_the_missing_ceiling_is_a_reason() -> None:
    rows = [item("a", material=None), item("b", source="shop-b", material=None), item("c", source="shop-c")]
    reading = market_overview(sample(rows), floor=FLOOR)
    assert reading.sufficient is False
    assert any("material is missing" in reason for reason in reading.reasons)


def test_a_sample_at_the_floor_is_described_normally() -> None:
    rows = [item("a"), item("b", source="shop-b"), item("c", source="shop-c", material=None)]
    reading = market_overview(sample(rows), floor=FLOOR)
    assert reading.sufficient is True
    assert reading.refusal is None
    assert reading.reasons == ()


def test_a_failed_connector_narrows_the_sample_out_loud() -> None:
    reading = market_overview(sample(THREE, failures=(("shop-z", "503 from search"),)), floor=FLOOR)
    assert reading.coverage.reduced is True
    assert "shop-z" in reading.coverage.note
    assert "can be retried" in reading.coverage.note
    assert any("narrower sample" in reason for reason in reading.reasons)
    assert any("shop-z" in reason for reason in reading.reasons)


def test_coverage_says_complete_when_every_shop_answered() -> None:
    reading = market_overview(sample(THREE), floor=FLOOR)
    assert reading.coverage.reduced is False
    assert reading.coverage.note == "3 of 3 shops answered; coverage is complete"


# --- reproducibility --------------------------------------------------------------------------------


def test_the_same_sample_in_a_different_order_produces_the_same_digest() -> None:
    forward = market_overview(sample(THREE), floor=FLOOR)
    backward = market_overview(sample(list(reversed(THREE))), floor=FLOOR)
    assert forward.digest == backward.digest
    assert forward.record_ids == ("a", "b", "c")


def test_a_changed_price_or_requirement_version_changes_the_digest() -> None:
    base = market_overview(sample(THREE), floor=FLOOR)
    pricier = market_overview(sample([item("a", price="101.00"), *THREE[1:]]), floor=FLOOR)
    assert base.digest != pricier.digest
    other_version = market_overview(
        MarketSample(
            items=tuple(THREE),
            records_seen=3,
            coverage=Coverage(
                sources_asked=("shop-a", "shop-b", "shop-c"), sources_ok=("shop-a", "shop-b", "shop-c")
            ),
            requirement_version="req-v2",
            config_version="funnel-test",
        ),
        floor=FLOOR,
    )
    assert other_version.digest != base.digest
    assert base.requirement_version == "req-v1"


def test_the_digest_inputs_name_every_record_that_was_read() -> None:
    reading = market_overview(sample(THREE, seen=5), floor=FLOOR)
    assert reading.record_ids == ("a", "b", "c")
    assert reading.offers == 5


def test_the_buckets_are_the_documented_ones() -> None:
    assert [name for name, _ in BUCKETS] == ["lowest", "p10", "p25", "median", "p75", "p90", "highest"]


# --- the floor file ---------------------------------------------------------------------------------


def test_the_shipped_floor_file_loads() -> None:
    floor = load_floor()
    assert floor.version.startswith("coverage-")
    assert floor.min_variants >= 1
    assert 0 < floor.max_missing_rate <= 1


def test_a_floor_file_missing_a_key_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "floor.yaml"
    path.write_text("version: x\nmin_variants: 3\n", encoding="utf-8")
    with pytest.raises(FloorError, match="missing"):
        load_floor(path)


def test_a_floor_file_with_an_unknown_key_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "floor.yaml"
    path.write_text(
        "version: x\nmin_variants: 3\nmin_sources: 2\nmax_missing_rate: 0.5\nfudge: 1\n", encoding="utf-8"
    )
    with pytest.raises(FloorError, match="unknown keys"):
        load_floor(path)


def test_a_floor_below_one_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "floor.yaml"
    path.write_text("version: x\nmin_variants: 0\nmin_sources: 2\nmax_missing_rate: 0.5\n", encoding="utf-8")
    with pytest.raises(FloorError):
        load_floor(path)


def test_a_nested_floor_file_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "floor.yaml"
    path.write_text("version: x\n  min_variants: 3\n", encoding="utf-8")
    with pytest.raises(FloorError, match="nested YAML"):
        load_floor(path)
