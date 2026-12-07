"""M5 — the funnel: plan, read, collapse, filter, shortlist, and the reasons for each exit.

The milestone's claim is narrow and testable: every option that leaves the funnel leaves with a
stated reason, every option that stays says what it could not be checked for, a source that fails
is a named gap rather than a quiet zero, and the same board over the same sources produces the same
overview down to the digest.

The fixture connectors are used where a real walk is the point (paging, a repeated row, an API that
answers 503 once); stubs are used where the test is about a rule the fixtures do not exercise.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from shopping_agent.agent.intake import criteria_from_brief, parse_brief
from shopping_agent.connectors.base import (
    CapabilityManifest,
    ConnectorCapabilityError,
    ConnectorUnavailable,
    OfferDetail,
    OfferPage,
    OfferRecord,
)
from shopping_agent.connectors.fixture_api import ApiConnector
from shopping_agent.connectors.fixture_feed import FeedConnector
from shopping_agent.connectors.fixture_page import PageConnector
from shopping_agent.funnel.budgets import BudgetConfig, BudgetError, Caps, load_budgets
from shopping_agent.funnel.filter import facts_of, mandatory_unknown_share, prefilter
from shopping_agent.funnel.plan import plan_funnel, search_phrases
from shopping_agent.funnel.run import board_category, run_funnel
from shopping_agent.funnel.shortlist import shortlist
from shopping_agent.models.entities import Criterion, Priority
from shopping_agent.models.money import Money
from shopping_agent.normalize.dedupe import DuplicateGroup, dedupe
from shopping_agent.selection import Outcome, assess, describe

NOW = datetime(2026, 12, 3, 18, 0, tzinfo=UTC)
COAT_TEXT = "A warm wool coat for women, size 10, under $400, delivered within 3 weeks"
QUERY = "wool coat women"


class Clock:
    """A monotonic clock that advances a second per call: normal pacing, no sleeping."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        self.now += 1.0
        return self.now


def coat_board(text: str = COAT_TEXT) -> list[Criterion]:
    """The coat brief's board, plus the use case the fixture captures were filed under."""
    board = criteria_from_brief(parse_brief(text))
    board.append(
        Criterion(field="use_case", operator="contains", value="women", priority=Priority.PREFERRED)
    )
    return board


def record(**overrides: object) -> OfferRecord:
    fields: dict[str, object] = {
        "record_id": "r-1",
        "source_id": "shop-a",
        "url": "https://shop-a.example/p/1",
        "title": "Aldergate double-faced wool coat",
        "price": Money(amount=Decimal("289.00"), currency="USD"),
        "observed_at": NOW - timedelta(minutes=10),
        "brand": "Aldergate",
        "category": "outerwear",
        "gtin": "0012345678905",
        "size": "10",
        "colour": "charcoal",
        "material": "80% wool / 20% polyamide",
        "availability": "in_stock",
    }
    fields.update(overrides)
    return OfferRecord.model_validate(fields)


class DownConnector:
    """A source that is simply not answering: the failure AC-05 has to survive."""

    def __init__(self, source_id: str = "shop-down") -> None:
        self._manifest = FeedConnector().manifest.model_copy(
            update={"source_id": source_id, "name": "A shop that is down"}
        )

    @property
    def manifest(self) -> CapabilityManifest:
        return self._manifest

    def search(self, query: str, *, cursor: str | None = None, page_size: int | None = None) -> OfferPage:
        raise ConnectorUnavailable("503 from search")

    def detail(self, record_id: str) -> OfferDetail:
        raise ConnectorCapabilityError("this stub has no detail endpoint")

    def close(self) -> None:
        return None


class FlakyConnector:
    """Delegates to a real connector but refuses its first ``failures`` calls, like a 503."""

    def __init__(self, delegate: FeedConnector, failures: int = 1) -> None:
        self._delegate = delegate
        self._left = failures
        self.searches = 0

    @property
    def manifest(self) -> CapabilityManifest:
        return self._delegate.manifest

    def search(self, query: str, *, cursor: str | None = None, page_size: int | None = None) -> OfferPage:
        self.searches += 1
        if self._left:
            self._left -= 1
            raise ConnectorUnavailable("503 from search")
        return self._delegate.search(query, cursor=cursor, page_size=page_size)

    def detail(self, record_id: str) -> OfferDetail:
        return self._delegate.detail(record_id)

    def close(self) -> None:
        self._delegate.close()


def sources() -> tuple[FeedConnector, ApiConnector]:
    """Both capture sources, replayed at the frozen test moment so two runs read the same facts."""
    return FeedConnector(clock=Clock(), replay_at=NOW), ApiConnector(clock=Clock(), replay_at=NOW)


# ---------------------------------------------------------------- caps live in config


def test_caps_are_read_from_the_shipped_config_and_quote_their_version() -> None:
    config = load_budgets()
    assert config.version.startswith("funnel-")
    assert config.defaults.records_per_source == 60
    assert config.caps_for("nothing-configured").records_per_source == 60


def test_a_source_row_overrides_the_defaults_for_that_source_only() -> None:
    config = load_budgets()
    assert config.caps_for("fixture-feed").records_per_source == 40
    assert config.caps_for("fixture-api").records_per_query == 10
    assert config.caps_for("fixture-page").records_per_query == 10
    assert config.caps_for("unconfigured-shop").records_per_query == 20


def test_a_category_row_is_applied_after_the_source_row(tmp_path: Path) -> None:
    path = tmp_path / "funnel.yaml"
    path.write_text(
        "version: test\n"
        "defaults.records_per_query: 10\n"
        "source.shop-a.records_per_query: 5\n"
        "category.coat.records_per_query: 2\n",
        encoding="utf-8",
    )
    config = load_budgets(path)
    assert config.caps_for("shop-a", "coat").records_per_query == 2
    assert config.caps_for("shop-a").records_per_query == 5
    assert config.mission_caps("coat").records_per_query == 2


def test_a_misspelt_cap_is_an_error_not_a_default(tmp_path: Path) -> None:
    path = tmp_path / "funnel.yaml"
    path.write_text("version: test\ndefaults.records_per_qeury: 10\n", encoding="utf-8")
    with pytest.raises(BudgetError, match="records_per_qeury"):
        load_budgets(path)


def test_a_config_without_a_version_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "funnel.yaml"
    path.write_text("defaults.records_per_query: 10\n", encoding="utf-8")
    with pytest.raises(BudgetError, match="version"):
        load_budgets(path)


def test_a_zero_cap_is_refused_rather_than_read_as_unlimited(tmp_path: Path) -> None:
    path = tmp_path / "funnel.yaml"
    path.write_text("version: test\ndefaults.records_per_query: 0\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_budgets(path)


def test_the_fingerprint_tracks_the_numbers_in_force() -> None:
    base = load_budgets()
    tighter = BudgetConfig(
        version="funnel-2026.1",
        defaults=base.defaults.merged({"records_per_query": 1}),
        by_source=base.by_source,
        by_category=base.by_category,
        path=base.path,
    )
    assert base.fingerprint() == load_budgets().fingerprint()
    assert base.fingerprint() != tighter.fingerprint()


# ---------------------------------------------------------------- the plan


def test_a_category_only_board_asks_one_question_per_source() -> None:
    board = [Criterion(field="category", operator="eq", value="coat", priority=Priority.MANDATORY)]
    plan = plan_funnel(board, ["shop-b", "shop-a"], load_budgets())
    assert [query.text for query in plan.queries] == ["coat", "coat"]
    assert [query.source_id for query in plan.queries] == ["shop-a", "shop-b"]
    assert plan.used_llm is False


def test_a_material_and_a_use_case_make_the_phrase_a_shopper_would_type() -> None:
    phrases = search_phrases(coat_board(), "coat")
    assert phrases == ("coat", QUERY)


def test_a_qualifier_the_category_already_carries_is_not_repeated() -> None:
    board = [Criterion(field="material", operator="contains", value="coat", priority=Priority.PREFERRED)]
    assert search_phrases(board, "coat") == ("coat",)


def test_a_board_with_nothing_searchable_sends_no_query_and_says_so() -> None:
    plan = plan_funnel([], ["shop-a"], load_budgets())
    assert plan.queries == ()
    assert plan.notes and "no query was sent" in plan.notes[0]


def test_the_plan_id_is_the_same_for_the_same_board_and_changes_with_the_caps() -> None:
    board = coat_board()
    first = plan_funnel(board, ["shop-a"], load_budgets())
    again = plan_funnel(board, ["shop-a"], load_budgets())
    assert first.plan_id == again.plan_id
    assert first.plan_id != plan_funnel(board, ["shop-a", "shop-b"], load_budgets()).plan_id


def test_the_plan_carries_the_caps_that_apply_to_each_source() -> None:
    plan = plan_funnel(coat_board(), ["fixture-feed", "fixture-api"], load_budgets())
    assert plan.for_source("fixture-feed")[0].caps.records_per_source == 40
    assert plan.for_source("fixture-api")[0].caps.records_per_query == 10


def test_the_board_category_is_read_from_the_board_not_guessed() -> None:
    assert board_category(coat_board()) == "coat"
    assert board_category([Criterion(field="price", operator="lte", value=Decimal("10"))]) is None


def test_a_delegated_category_is_not_a_decision() -> None:
    board = [Criterion(field="category", operator="eq", value="coat", priority=Priority.DELEGATED)]
    assert board_category(board) is None


# ---------------------------------------------------------------- the prefilter


def test_a_mandatory_budget_drops_an_offer_and_names_the_number() -> None:
    ceiling = Criterion(
        field="price", operator="lte", value=Decimal("250.00"), unit="USD", priority=Priority.MANDATORY
    )
    result = prefilter([record(price=Money(amount=Decimal("300.00"), currency="USD"))], [ceiling])
    assert result.kept == ()
    (rejection,) = result.rejected
    assert rejection.field == "price"
    assert "300.00" in rejection.reason and "250.00" in rejection.reason


def test_a_preferred_wish_that_is_missed_keeps_the_offer_and_is_reported() -> None:
    wish = Criterion(field="material", operator="contains", value="cashmere", priority=Priority.PREFERRED)
    result = prefilter([record()], [wish])
    assert len(result.kept) == 1
    assert result.rejected == ()
    (flag,) = result.weakened
    assert flag.field == "material" and flag.outcome is Outcome.FAIL


def test_an_exclusion_the_listing_cannot_answer_leaves_the_offer_flagged() -> None:
    no_brand = Criterion(field="brand", operator="not_in", value=("Acme",), priority=Priority.EXCLUSION)
    result = prefilter([record(brand=None)], [no_brand])
    assert len(result.kept) == 1
    assert result.unknown_for("r-1") == ("brand",)
    assert "in or out of" in result.unknown[0].reason


def test_an_out_of_stock_listing_leaves_and_is_counted() -> None:
    result = prefilter([record(availability="out_of_stock"), record(record_id="r-2")], [])
    assert [kept.record_id for kept in result.kept] == ["r-2"]
    assert result.drops_by_field == {"availability": 1}


def test_one_record_is_counted_once_even_when_the_source_repeats_the_row() -> None:
    row = record()
    result = prefilter([row, row, record(record_id="r-2", gtin=None, url="https://shop-a.example/p/2")], [])
    assert result.seen == 2


def test_a_mandatory_fact_the_listing_omits_is_unknown_not_a_fail() -> None:
    size = Criterion(field="size", operator="eq", value="10", priority=Priority.MANDATORY)
    result = prefilter([record(size=None)], [size])
    assert len(result.kept) == 1, "a size the listing omits may live on the detail page"
    assert result.unknown_for("r-1") == ("size",)


def test_the_share_of_unverified_options_is_reported_for_enrichment() -> None:
    size = Criterion(field="size", operator="eq", value="10", priority=Priority.MANDATORY)
    board = [size]
    rows = [record(size=None), record(record_id="r-2", gtin=None, url="https://shop-a.example/p/2")]
    result = prefilter(rows, board)
    assert mandatory_unknown_share(result, board) == Decimal("0.50")


def test_facts_keep_a_blank_as_blank() -> None:
    facts = facts_of(record(material=None))
    assert facts["material"] is None
    assert facts["price_amount"] == Decimal("289.00")


def test_a_preferred_needs_no_special_case_in_selection() -> None:
    verdict = assess(
        Criterion(field="price", operator="lte", value=Decimal("250.00"), unit="USD"),
        facts_of(record()),
    )
    assert verdict.outcome is Outcome.FAIL
    assert "289.00" in verdict.reason


def test_describe_renders_the_rule_the_client_can_read() -> None:
    rule = describe(Criterion(field="price", operator="lte", value=Decimal("400"), unit="USD"))
    assert "price" in rule and "400" in rule


# ---------------------------------------------------------------- the shortlist


def groups_of(records: Sequence[OfferRecord]) -> tuple[DuplicateGroup, ...]:
    return dedupe(records).groups


def test_the_diversity_cap_stops_one_brand_taking_the_shortlist() -> None:
    records = [
        record(
            record_id=f"r-{index}",
            gtin=f"00123456789{index:02d}",
            brand="Aldergate",
            title=("Aldergate Alpine parka", "Aldergate Harbour trench", "Aldergate Meadow coat",
                   "Aldergate Quarry jacket", "Aldergate Stone overcoat")[index],
            url=f"https://shop-a.example/p/{index}",
            price=Money(amount=Decimal(100 + index), currency="USD"),
        )
        for index in range(5)
    ]
    caps = Caps(shortlist=5, per_brand=2, per_source_in_shortlist=5)
    picked = shortlist(groups_of(records), frozenset(r.record_id for r in records), caps, now=NOW)
    assert len(picked.candidates) == 2
    assert {dropped.reason for dropped in picked.dropped} == {"brand already has 2 on the shortlist"}


def test_the_source_cap_keeps_one_shop_from_filling_the_list() -> None:
    records = [
        record(
            record_id=f"r-{index}",
            gtin=f"00123456789{index:02d}",
            brand=f"Brand{index}",
            title=("Ochre Alpine parka", "Slate Harbour trench", "Ivory Meadow coat",
                   "Umber Quarry jacket")[index],
            url=f"https://shop-a.example/p/{index}",
        )
        for index in range(4)
    ]
    caps = Caps(shortlist=4, per_brand=4, per_source_in_shortlist=1)
    picked = shortlist(groups_of(records), frozenset(r.record_id for r in records), caps, now=NOW)
    assert len(picked.candidates) == 1
    assert picked.dropped[0].reason.startswith("source already has 1 on the shortlist")


def test_the_order_is_the_same_every_time() -> None:
    records = [
        record(record_id="r-1", gtin="0012345678905", url="https://shop-a.example/p/1"),
        record(
            record_id="r-2",
            gtin="0012345678912",
            brand="Beaumont",
            url="https://shop-b.example/p/2",
            price=Money(amount=Decimal("199.00"), currency="USD"),
            source_id="shop-b",
        ),
    ]
    caps = Caps(shortlist=5, per_source_in_shortlist=2, per_brand=2)
    kept = frozenset(r.record_id for r in records)
    first = shortlist(groups_of(records), kept, caps, now=NOW)
    second = shortlist(groups_of(list(reversed(records))), kept, caps, now=NOW)
    assert [c.record_id for c in first.candidates] == [c.record_id for c in second.candidates]


def test_a_variant_the_listing_cannot_describe_carries_more_uncertainty() -> None:
    known = record(record_id="r-1", gtin="0012345678905", url="https://shop-a.example/p/1")
    thin = record(
        record_id="r-2",
        gtin="0012345678912",
        url="https://shop-a.example/p/2",
        brand="Beaumont",
        size=None,
        colour=None,
        material=None,
        returns=None,
        image_url=None,
    )
    caps = Caps(shortlist=5, per_source_in_shortlist=2, per_brand=2)
    picked = shortlist(
        groups_of([known, thin]), frozenset({"r-1", "r-2"}), caps, now=NOW, unknown_by_record={"r-2": ("size",)}
    )
    by_id = {candidate.record_id: candidate for candidate in picked.candidates}
    assert by_id["r-2"].uncertainty > by_id["r-1"].uncertainty
    assert "size" in by_id["r-2"].unknown
    assert "listing has no material" in by_id["r-2"].unknown
    assert "listing has no size" not in by_id["r-1"].unknown


def test_the_cheapest_surviving_listing_sets_the_price() -> None:
    dear = record(
        record_id="r-1",
        gtin="0012345678905",
        url="https://shop-a.example/p/1",
        price=Money(amount=Decimal("289.00"), currency="USD"),
        observed_at=NOW,
    )
    cheap = record(
        record_id="r-2",
        gtin="0012345678905",
        url="https://shop-b.example/p/2",
        source_id="shop-b",
        price=Money(amount=Decimal("249.00"), currency="USD"),
        observed_at=NOW - timedelta(hours=2),
    )
    caps = Caps(shortlist=5, per_source_in_shortlist=2, per_brand=2)
    picked = shortlist(groups_of([dear, cheap]), frozenset({"r-1", "r-2"}), caps, now=NOW)
    (candidate,) = picked.candidates
    assert candidate.best_price.amount == Decimal("249.00")
    assert candidate.record_id == "r-1", "the freshest listing is the one described"
    assert candidate.sources == ("shop-a", "shop-b")


# ---------------------------------------------------------------- the run, end to end


def test_a_run_over_the_fixtures_plans_reads_collapses_filters_and_describes() -> None:
    run = run_funnel(list(sources()), coat_board(), now=NOW)
    assert [source.source_id for source in run.sources] == ["fixture-api", "fixture-feed"]
    assert all(source.ok for source in run.sources)
    assert run.records_seen > run.dedupe_seen - run.duplicates
    assert run.duplicates > 0, "the feed capture carries a repeated row on purpose"
    assert run.filtered.seen < run.records_seen
    assert run.overview.variants == len(run.overview.record_ids)
    assert run.overview.offers == run.records_seen
    assert run.shortlist.considered >= len(run.shortlist.candidates)


def test_a_duplicate_row_never_changes_the_market_count() -> None:
    one = run_funnel([FeedConnector(clock=Clock(), replay_at=NOW)], coat_board(), now=NOW)
    twice = run_funnel(
        [FeedConnector(clock=Clock(), replay_at=NOW), FeedConnector(clock=Clock(), replay_at=NOW)],
        coat_board(),
        now=NOW,
    )
    assert twice.records_seen > one.records_seen
    assert twice.overview.variants == one.overview.variants


def test_the_same_board_over_the_same_sources_has_the_same_digest() -> None:
    first = run_funnel(list(sources()), coat_board(), now=NOW)
    second = run_funnel(list(reversed(sources())), coat_board(), now=NOW)
    assert first.overview.digest == second.overview.digest
    assert first.overview.price_for("USD") == second.overview.price_for("USD")


def test_a_failed_source_narrows_the_sample_out_loud_instead_of_reading_as_zero() -> None:
    run = run_funnel([FeedConnector(clock=Clock(), replay_at=NOW), DownConnector()], coat_board(), now=NOW)
    assert run.failed_sources and run.failed_sources[0].source_id == "shop-down"
    assert run.retryable == ("shop-down",)
    assert "shop-down" in run.coverage_note
    assert run.overview.coverage.reduced is True
    assert any("shop-down" in reason for reason in run.overview.reasons)
    assert run.filtered.kept, "the shops that answered still produce options"


def test_a_transient_refusal_is_retried_once_before_the_source_is_given_up() -> None:
    flaky = FlakyConnector(FeedConnector(clock=Clock(), replay_at=NOW), failures=1)
    run = run_funnel([flaky], coat_board(), now=NOW)
    (outcome,) = run.sources
    assert outcome.ok, "one retry covers a single 503"
    assert outcome.retries == 1
    assert flaky.searches >= 2


def test_a_source_that_keeps_refusing_is_reported_as_retryable_not_retried_forever() -> None:
    down = DownConnector()
    run = run_funnel([down, FeedConnector(clock=Clock(), replay_at=NOW)], coat_board(), now=NOW)
    (failed,) = run.failed_sources
    assert failed.retries == 1
    assert failed.retryable is True


def test_the_source_cap_is_enforced_and_the_truncation_is_visible(tmp_path: Path) -> None:
    path = tmp_path / "funnel.yaml"
    path.write_text(
        "version: test\ndefaults.records_per_query: 20\ndefaults.max_pages: 3\n"
        "defaults.records_per_source: 2\ndefaults.shortlist: 5\ndefaults.per_brand: 2\n"
        "defaults.per_source_in_shortlist: 5\n",
        encoding="utf-8",
    )
    run = run_funnel(
        [FeedConnector(clock=Clock(), replay_at=NOW)],
        coat_board(),
        budgets=load_budgets(path),
        now=NOW,
    )
    (outcome,) = run.sources
    assert outcome.records <= 2
    assert outcome.truncated is True


def test_the_overview_carries_the_requirement_version_it_was_computed_from() -> None:
    run = run_funnel(
        [FeedConnector(clock=Clock(), replay_at=NOW)], coat_board(), now=NOW, requirement_version="req-v7"
    )
    assert run.overview.requirement_version == "req-v7"
    assert run.overview.config_version == load_budgets().version
    assert run.overview.record_ids == tuple(sorted(run.overview.record_ids))


def test_every_trade_off_is_measured_against_the_retrieved_set_not_only_the_survivors() -> None:
    run = run_funnel(list(sources()), coat_board(), now=NOW)
    assert run.overview.tradeoff_basis >= run.overview.variants
    for tradeoff in run.overview.tradeoffs:
        assert tradeoff.without == run.overview.tradeoff_basis
        assert tradeoff.with_criterion <= tradeoff.without


def test_a_mission_whose_options_all_leave_still_reports_why() -> None:
    impossible = Criterion(
        field="price", operator="lte", value=Decimal("1.00"), unit="USD", priority=Priority.MANDATORY
    )
    run = run_funnel(list(sources()), coat_board() + [impossible], now=NOW)
    assert run.filtered.kept == ()
    assert run.shortlist.candidates == ()
    assert run.overview.variants == 0
    assert run.overview.sufficient is False
    assert run.filtered.drops_by_field["price"] >= 1


def test_the_plan_never_claims_a_model_wrote_it() -> None:
    run = run_funnel(list(sources()), coat_board(), now=NOW)
    assert run.plan.used_llm is False
    assert all(query.text for query in run.plan.queries)


def test_the_sources_carry_their_own_labels_so_a_reader_can_tell_them_apart() -> None:
    run = run_funnel(list(sources()), coat_board(), now=NOW)
    labels = {source.source_id: source.label for source in run.sources}
    assert "fixture-api" in labels["fixture-api"]
    assert str(run.sources[0].records) in labels[run.sources[0].source_id]


def test_a_page_capture_source_needs_its_detail_read_before_material_is_known() -> None:
    run = run_funnel([PageConnector(clock=Clock(), replay_at=NOW)], coat_board(), now=NOW)
    assert run.records_seen > 0
    material = next(rate for rate in run.overview.missing if rate.field == "material")
    assert material.present < material.total, "the listing rows do not carry a composition; M6 reads it"


def test_plan_and_shortlist_agree_on_the_price_band() -> None:
    board = coat_board()
    run = run_funnel(list(sources()), board, now=NOW)
    ceiling = next(c for c in board if c.field == "price" and c.operator == "lte")
    assert all(
        candidate.best_price.amount <= Decimal(str(ceiling.value)) for candidate in run.shortlist.candidates
    )


def test_the_label_states_the_offers_and_the_shops_and_the_window() -> None:
    run = run_funnel(list(sources()), coat_board(), now=NOW)
    label = run.overview.label
    assert "offers from" in label
    assert "distinct variants" in label
    assert "UTC" in label


def test_mapping_of_kept_by_source_matches_the_filter_result() -> None:
    run = run_funnel(list(sources()), coat_board(), now=NOW)
    counts: Mapping[str, int] = run.filtered.kept_by_source
    assert sum(counts.values()) == len(run.filtered.kept)
    assert set(counts) <= {source.source_id for source in run.sources}


def test_a_stated_lead_time_becomes_the_arrival_it_implies() -> None:
    record = next(r for r in FeedConnector().search(QUERY).records if r.record_id == "fd-0001")

    facts = facts_of(record, on=date(2026, 12, 7))

    assert facts["delivery_days"] == 4
    assert facts["delivery_date"] == "2026-12-11"
    assert facts["delivery_confidence"] == pytest.approx(0.85)


def test_a_listing_that_states_no_lead_time_states_no_arrival() -> None:
    record = next(r for r in PageConnector().search(QUERY).records if r.record_id == "p-3005")

    facts = facts_of(record, on=date(2026, 12, 7))

    assert facts["delivery_days"] is None
    assert facts["delivery_date"] is None
    assert facts["delivery_confidence"] is None
