"""M3 — units, currency, sizes, colours, materials, playbooks and dedupe.

The theme of this milestone is that a number the engine uses must be the same number every time:
a size converts through one named table, a price converts through one dated rate, a composition is
read without inventing the percentages it was not given, and two listings of one variant are one
variant. Each test therefore asserts the *reason* (the basis, the band, the declared total) and not
just the arithmetic, because the arithmetic is the easy half.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from shopping_agent.connectors.base import OfferRecord
from shopping_agent.connectors.fixture_api import ApiConnector
from shopping_agent.connectors.fixture_feed import FeedConnector
from shopping_agent.models.money import Money
from shopping_agent.normalize import (
    CategoryMatch,
    Composition,
    CurrencyError,
    IllustrativeRate,
    MaterialError,
    MissingRate,
    NoEquivalent,
    Playbook,
    SizeError,
    StaleRate,
    UnitError,
    alpha_band,
    canonical_url,
    classify,
    cm_to_inches,
    colour_family,
    convert_size,
    dedupe,
    equivalent_colours,
    equivalent_sizes,
    gtin_is_valid,
    is_complete_labelling,
    load_playbook,
    load_rate_table,
    market_count,
    normalise_colour,
    normalise_gtin,
    normalise_record,
    parse_composition,
    parse_measurement,
    parse_range,
    parse_size,
    playbooks,
    rate_table_from_mapping,
    to_cm,
    to_kg,
)

OBSERVED = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def record(**overrides: object) -> OfferRecord:
    """One offer record shaped like a connector's, with the identity fields under the test's control."""
    fields: dict[str, object] = {
        "record_id": "r-1",
        "source_id": "shop-a",
        "url": "https://shop.example/p/1",
        "title": "Aldergate double-faced wool coat",
        "price": Money(amount=Decimal("289.00"), currency="USD"),
        "observed_at": OBSERVED,
        "brand": "Aldergate",
        "gtin": None,
        "mpn": None,
        "size": "10",
        "colour": "charcoal",
    }
    fields.update(overrides)
    return OfferRecord.model_validate(fields)


# ---------------------------------------------------------------- units


@pytest.mark.parametrize(
    ("text", "centimetres"),
    [
        ("12 in", "30.48"),
        ("10 inches", "25.40"),
        ("1 ft", "30.48"),
        ("1 m", "100.00"),
        ("25 mm", "2.50"),
        ("10 1/2 in", "26.67"),
        ("½ in", "1.27"),
    ],
)
def test_lengths_are_read_into_centimetres(text: str, centimetres: str) -> None:
    measurement = parse_measurement(text)
    assert measurement is not None
    assert measurement.unit == "cm"
    assert measurement.value == Decimal(centimetres)


@pytest.mark.parametrize(
    ("text", "kilograms"),
    [("1 lb", "0.454"), ("16 oz", "0.454"), ("500 g", "0.500"), ("1.2 kg", "1.200")],
)
def test_weights_are_read_into_kilograms(text: str, kilograms: str) -> None:
    measurement = parse_measurement(text, "weight")
    assert measurement is not None
    assert measurement.unit == "kg"
    assert measurement.value == Decimal(kilograms)


def test_a_range_keeps_both_ends_and_never_picks_one() -> None:
    span = parse_range("58-60 cm")
    assert span is not None
    assert (span.low.value, span.high.value) == (Decimal("58.00"), Decimal("60.00"))
    backwards = parse_range("60 to 58 cm")
    assert backwards is not None
    assert (backwards.low.value, backwards.high.value) == (Decimal("58.00"), Decimal("60.00"))
    assert parse_range("60 cm") is None


def test_a_measurement_without_a_unit_is_not_guessed() -> None:
    assert parse_measurement("about 60") is None
    assert parse_measurement("") is None


@pytest.mark.parametrize("text", ["30 days", "10 cubits", "3.5 stone"])
def test_an_unknown_or_wrong_unit_raises_instead_of_guessing(text: str) -> None:
    with pytest.raises(UnitError):
        parse_measurement(text)


def test_a_weight_offered_where_a_length_is_expected_raises() -> None:
    with pytest.raises(UnitError, match="weight"):
        parse_measurement("10 kg")


def test_conversion_is_reversible_within_display_rounding() -> None:
    # cm_to_inches returns inches at two places, so a round trip loses at most half a
    # hundredth of an inch (0.0127 cm); anything larger means the factors disagree.
    for centimetres in range(1, 200, 7):
        inches = cm_to_inches(Decimal(centimetres))
        back = to_cm(inches, "in")
        assert abs(back - Decimal(centimetres)) <= Decimal("0.02"), (centimetres, inches, back)


def test_conversion_is_monotonic() -> None:
    values = [to_cm(index, "in") for index in range(0, 50)]
    assert values == sorted(values)
    assert len(set(values)) == len(values)


def test_a_too_precise_weight_is_rounded_half_up_not_truncated() -> None:
    assert to_kg("0.5", "g") == Decimal("0.001")


# ------------------------------------------------------------- currency


def table(**overrides: object):  # type: ignore[no-untyped-def]
    payload: dict[str, object] = {
        "base": "USD",
        "as_of": "2026-12-01T00:00:00+00:00",
        "rates": {"USD": "1", "EUR": "1.09", "GBP": "1.27"},
        "source": "test",
    }
    payload.update(overrides)
    return rate_table_from_mapping(payload)


def test_a_price_converts_through_the_table_base() -> None:
    rates = table()
    assert rates.convert(Money(amount=Decimal("100.00"), currency="USD"), "EUR") == Money(
        amount=Decimal("91.74"), currency="EUR"
    )
    assert rates.convert(Money(amount=Decimal("91.74"), currency="EUR"), "USD") == Money(
        amount=Decimal("100.00"), currency="USD"
    )


def test_converting_to_the_same_currency_changes_nothing() -> None:
    money = Money(amount=Decimal("12.34"), currency="USD")
    assert table().convert(money, "usd") is money


def test_a_missing_rate_is_never_treated_as_one() -> None:
    with pytest.raises(MissingRate):
        table().convert(Money(amount=Decimal("10.00"), currency="GBP"), "SEK")


def test_a_table_must_quote_its_own_base_and_positive_rates() -> None:
    with pytest.raises(MissingRate):
        table(rates={"EUR": "1.09"})
    with pytest.raises(MissingRate):
        table(rates={"USD": "1", "EUR": "0"})


def test_a_naive_as_of_is_refused() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        table(as_of="2026-12-01T00:00:00")


def test_the_shipped_sample_is_illustrative_and_refuses_to_price_a_real_comparison() -> None:
    sample = load_rate_table()
    assert sample.illustrative is True
    with pytest.raises(IllustrativeRate):
        sample.convert(Money(amount=Decimal("100.00"), currency="USD"), "EUR")
    converted = sample.convert(
        Money(amount=Decimal("100.00"), currency="USD"), "EUR", allow_illustrative=True
    )
    assert converted == Money(amount=Decimal("91.74"), currency="EUR")


def test_age_and_freshness_are_measured_against_the_table_date() -> None:
    rates = table()
    later = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    assert rates.age_hours(later) == Decimal("36.00")
    with pytest.raises(StaleRate):
        rates.ensure_fresh(24, later)
    rates.ensure_fresh(48, later)


def test_a_malformed_table_is_refused() -> None:
    with pytest.raises(CurrencyError):
        rate_table_from_mapping({"base": "USD", "rates": {"USD": "1"}})


# ---------------------------------------------------------------- sizes


def test_a_us_size_converts_through_the_named_band() -> None:
    us = parse_size("US 10")
    assert us is not None and us.system == "US"
    assert convert_size(us, "UK").value == "14"
    assert convert_size(us, "EU").value == "42"
    eu_equivalent = parse_size("EU 42")
    assert eu_equivalent is not None
    assert equivalent_sizes(convert_size(us, "EU"), eu_equivalent)


def test_an_eu_size_reads_back_to_the_same_us_band() -> None:
    eu = parse_size("EU 38")
    assert eu is not None
    assert convert_size(eu, "US").value == "6"


def test_a_bare_number_is_an_assumption_and_says_so() -> None:
    guessed = parse_size("10")
    assert guessed is not None
    assert guessed.assumed_system is True
    assert guessed.confidence < 0.9


def test_alpha_is_a_band_not_a_number() -> None:
    medium = parse_size("M")
    assert medium is not None and medium.is_alpha
    band = alpha_band(medium)
    assert band is not None
    low, high = band
    assert (low.us, high.us) == ("8", "10")
    with pytest.raises(NoEquivalent, match="band"):
        convert_size(medium, "US")


def test_footwear_uses_its_own_bands() -> None:
    shoe = parse_size("US 8", "footwear_women")
    assert shoe is not None
    assert convert_size(shoe, "EU").value == "38.5"
    assert convert_size(shoe, "UK").value == "6"


def test_one_size_needs_no_conversion() -> None:
    free = parse_size("One Size")
    assert free is not None and free.scale == "one_size"
    assert convert_size(free, "EU") is free


def test_unreadable_sizes_are_none_not_a_guess() -> None:
    assert parse_size("banana") is None
    assert parse_size("") is None
    with pytest.raises(SizeError):
        convert_size(parse_size("US 10"), "JP")  # type: ignore[arg-type]


# -------------------------------------------------------------- colours


@pytest.mark.parametrize(
    ("word", "family"),
    [("charcoal", "grey"), ("grey", "grey"), ("gray", "grey"), ("navy", "blue"), ("cream", "white")],
)
def test_a_colour_word_lands_in_a_family(word: str, family: str) -> None:
    assert colour_family(word) == family


def test_grey_and_gray_are_one_colour_but_navy_is_not_blue() -> None:
    assert equivalent_colours(normalise_colour("grey"), normalise_colour("gray"))
    navy, blue = normalise_colour("navy"), normalise_colour("blue")
    assert navy is not None and blue is not None
    assert navy.family == blue.family == "blue"
    assert not equivalent_colours(navy, blue)


def test_a_two_colour_name_keeps_both_parts() -> None:
    both = normalise_colour("black/white")
    assert both is not None and both.is_multi
    assert {part.name for part in both.parts} == {"black", "white"}
    assert both.family == "multi"


def test_a_hyphenated_colour_is_one_word() -> None:
    off_white = normalise_colour("off-white")
    assert off_white is not None and not off_white.is_multi


def test_an_unknown_colour_is_none() -> None:
    assert normalise_colour("glorb") is None
    assert normalise_colour("") is None


# ------------------------------------------------------------ materials


def test_a_two_fibre_label_is_read_with_its_declared_total() -> None:
    composition = parse_composition("80% wool / 20% polyamide")
    assert composition is not None
    assert composition.total_percentage == Decimal("100")
    assert composition.consistent
    assert composition.dominant() is not None and composition.dominant().fibre == "wool"  # type: ignore[union-attr]
    assert is_complete_labelling(composition)


def test_parts_are_summed_separately_not_across_the_garment() -> None:
    composition = parse_composition("Shell: 80% wool / 20% polyamide; Lining: 100% polyester")
    assert composition is not None
    assert composition.consistent
    assert composition.total_percentage is None
    assert composition.contains("polyester")
    assert composition.share_of("wool") == Decimal("80")
    assert {part.part for part in composition.components} == {"shell", "lining"}


def test_an_undeclared_blend_is_not_given_numbers() -> None:
    composition = parse_composition("wool blend")
    assert composition is not None
    assert composition.declared is False
    assert composition.total_percentage is None
    assert composition.consistent is False
    assert is_complete_labelling(composition) is False


def test_an_unknown_fibre_is_carried_as_written_with_lower_confidence() -> None:
    composition = parse_composition("100% unobtainium")
    assert composition is not None
    part = composition.components[0]
    assert part.fibre == "unobtainium" and part.known is False
    assert composition.confidence < 0.95


def test_a_single_fibre_over_one_hundred_percent_raises() -> None:
    with pytest.raises(MaterialError):
        parse_composition("120% wool")


def test_a_label_that_does_not_add_up_is_flagged_not_repaired() -> None:
    composition = parse_composition("90% wool / 5% cashmere")
    assert composition is not None
    assert composition.consistent is False
    assert composition.total_percentage == Decimal("95")
    assert is_complete_labelling(composition) is False


def test_blank_composition_is_none() -> None:
    assert parse_composition("") is None
    assert parse_composition(None) is None


# ----------------------------------------------------------- playbooks


def test_the_three_reference_categories_load_and_validate() -> None:
    books = playbooks()
    assert set(books) == {"coat", "handbag", "sneaker"}
    for book in books.values():
        assert set(book.mandatory) <= set(book.attributes)
        assert set(book.evidence) <= set(book.attributes)
        assert set(book.weights) <= set(book.attributes)
        assert 0.95 <= sum(book.weights.values()) <= 1.05
        assert book.path.exists()


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Aldergate double-faced wool coat", "coat"),
        ("Fell runner walking sneaker", "sneaker"),
        ("Structured leather work tote", "handbag"),
    ],
)
def test_a_title_is_classified_by_its_own_words(title: str, expected: str) -> None:
    match = classify(title)
    assert isinstance(match, CategoryMatch)
    assert match.playbook is not None and match.playbook.id == expected
    assert match.reason == "match" and match.alias


def test_an_unknown_title_is_not_forced_into_a_category() -> None:
    match = classify("mystery object")
    assert match.playbook is None and match.reason == "none"


def test_the_source_category_can_break_a_tie_between_aliases() -> None:
    match = classify("leather bag and coat", preferred="outerwear")
    assert match.playbook is not None and match.playbook.id == "coat"


def test_a_playbook_that_weights_an_unlisted_attribute_is_refused(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "broken.yaml"
    path.write_text(
        "id: broken\nlabel: Broken\naliases: broken\nattributes: colour\n"
        "mandatory: colour\nevidence:\nweights: warmth=1.0\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="weights for attributes"):
        load_playbook(path)


def test_nested_yaml_is_refused_rather_than_half_read(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "nested.yaml"
    path.write_text("playbook:\n  id: nested\n", encoding="utf-8")
    with pytest.raises(ValueError, match="nested YAML"):
        load_playbook(path)


def test_a_playbook_whose_weights_do_not_sum_to_one_is_refused(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "light.yaml"
    path.write_text(
        "id: light\nlabel: Light\naliases: light\nattributes: colour, fit\n"
        "mandatory: colour\nevidence:\nweights: colour=0.5\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="sum to"):
        load_playbook(path)


def test_a_playbook_is_data_not_code() -> None:
    book: Playbook = playbooks()["coat"]
    assert book.covers("composition")
    assert book.unresolved(("composition", "returns")) == ("size",)


# --------------------------------------------------------------- dedupe


def test_a_gtin_is_validated_then_padded_never_repaired() -> None:
    assert normalise_gtin("0012345678905") == "00012345678905"
    assert normalise_gtin("00012345678905") == "00012345678905"
    assert gtin_is_valid("0012345678905")
    assert normalise_gtin("0012345678906") is None
    assert normalise_gtin("123") is None
    assert normalise_gtin(None) is None


def test_a_url_key_drops_tracking_and_sorts_the_query() -> None:
    first = canonical_url("HTTPS://Shop.Example.com/p/1/?utm_source=mail&b=2&a=1#top")
    second = canonical_url("https://shop.example.com/p/1?a=1&b=2")
    assert first == second == "https://shop.example.com/p/1?a=1&b=2"
    assert canonical_url("https://shop.example.com/p/1?tag=affiliate-9") == "https://shop.example.com/p/1"


def test_identity_confidence_follows_the_basis_that_was_available() -> None:
    with_gtin = normalise_record(record(gtin="0012345678905"))
    with_mpn = normalise_record(record(mpn="AG-DW-01"))
    title_only = normalise_record(record(title="Some coat", brand=None, size=None, colour=None))
    assert with_gtin.identity_basis == "gtin" and with_gtin.identity_confidence > with_mpn.identity_confidence
    assert with_mpn.identity_basis == "mpn_brand"
    assert title_only.identity_confidence < 0.7
    assert title_only.identity_basis in {"weak_title", "model"}


def test_a_bad_check_digit_is_reported_on_the_record_instead_of_hidden() -> None:
    offer = normalise_record(record(gtin="0012345678906", mpn="AG-DW-01"))
    assert offer.gtin is None
    assert "gtin_check_digit_rejected" in offer.issues
    assert offer.identity_basis == "mpn_brand"


def test_the_fixtures_contain_a_cross_source_duplicate_and_dedupe_collapses_it() -> None:
    feed = FeedConnector().search("wool coat women").records
    api = ApiConnector().search("wool coat women").records
    result = dedupe([*feed, *api])
    assert result.records_seen == len(feed) + len(api)
    shared = [group for group in result.groups if len({offer.source_id for offer in group.offers}) > 1]
    assert shared, "the fixtures are built to share the Northmoor GTIN across two sources"
    assert any(group.basis == "gtin" for group in shared)
    assert result.market_count() < result.records_seen


def test_a_duplicate_listing_cannot_move_the_market_count() -> None:
    records = [
        record(record_id="a", gtin="0012345678905"),
        record(record_id="b", gtin="0012345678905", source_id="shop-b"),
        record(record_id="c", gtin="0012345678912", size="12", colour="camel"),
    ]
    assert market_count(records) == 2
    assert market_count([*records, record(record_id="a-copy", gtin="0012345678905", source_id="shop-c")]) == 2


def test_two_sizes_of_one_product_are_two_variants_and_a_conflict() -> None:
    same_gtin_two_sizes = [
        record(record_id="a", gtin="0012345678905", size="10"),
        record(record_id="b", gtin="0012345678905", size="12"),
    ]
    result = dedupe(same_gtin_two_sizes)
    assert result.market_count() == 2
    assert result.conflicts


def test_the_representative_is_the_freshest_listing_never_the_cheapest() -> None:
    older = record(
        record_id="old",
        source_id="shop-a",
        gtin="0012345678905",
        price=Money(amount=Decimal("199.00"), currency="USD"),
        observed_at=OBSERVED,
    )
    newer = record(
        record_id="new",
        source_id="shop-b",
        gtin="0012345678905",
        price=Money(amount=Decimal("289.00"), currency="USD"),
        observed_at=OBSERVED + timedelta(hours=2),
    )
    group = dedupe([older, newer]).groups[0]
    assert group.representative.record.record_id == "new"
    assert group.duplicate_count == 1
    assert group.sources == ("shop-a", "shop-b")


def test_a_missing_colour_is_compatible_but_a_different_colour_is_not() -> None:
    known = record(record_id="a", gtin="0012345678905", colour="charcoal")
    silent = record(record_id="b", gtin="0012345678905", colour=None, source_id="shop-b")
    elsewhere = record(record_id="c", gtin="0012345678905", colour="black", source_id="shop-c")
    assert dedupe([known, silent]).market_count() == 1
    assert dedupe([known, elsewhere]).market_count() == 2


def test_title_only_matches_below_the_threshold_are_not_merged() -> None:
    first = record(record_id="a", brand=None, gtin=None, title="Wool coat", size=None, colour=None)
    second = record(
        record_id="b",
        brand=None,
        gtin=None,
        title="A completely different thing",
        size=None,
        colour=None,
        url="https://shop.example/p/2",
    )
    assert dedupe([first, second]).market_count() == 2


def test_dedupe_of_nothing_is_zero_not_an_error() -> None:
    assert dedupe([]).market_count() == 0
    assert dedupe([]).duplicate_rate == 0.0


def test_the_market_snapshot_side_is_immune_to_a_repeated_row() -> None:
    feed = FeedConnector().search("wool coat women").records
    once = market_count(feed)
    twice = market_count([*feed, *feed])
    assert once == twice


def test_composition_of_a_real_fixture_material_is_complete() -> None:
    feed = FeedConnector().search("wool coat women").records
    materials: list[Composition] = [
        composition
        for composition in (parse_composition(item.material) for item in feed)
        if composition is not None
    ]
    assert materials
    assert all(item.declared for item in materials)
