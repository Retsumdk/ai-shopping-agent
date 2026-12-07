"""The ranking contract, tested against DOC-04 §4-§5 and AC-02, AC-09, AC-10, AC-13.

The release-blocking invariant lives here: **no item is labelled compliant while a rule it was given
says otherwise.** It is asserted over hand-built cases and over a generated field, because the
failure mode it guards against (a missing fact quietly read as a pass) is exactly the kind of bug a
single example misses.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

import pytest

from shopping_agent.evidence.resolve import resolve_attribute
from shopping_agent.models.entities import (
    Claim,
    Compliance,
    Criterion,
    EvidenceClass,
    Priority,
)
from shopping_agent.ranking.choose import choose, no_result
from shopping_agent.ranking.config import FACTORS, RankingConfig, RankingError, load_ranking
from shopping_agent.ranking.constraints import (
    GATE_NAMES,
    Gate,
    ItemOutcome,
    evaluate,
    relaxation_candidates,
    summarise,
)
from shopping_agent.ranking.replay import RankingRecord, ReplayError, ReplayItem, record, replay
from shopping_agent.ranking.score import explain_shift, rank, score_item


@pytest.fixture(scope="module")
def config() -> RankingConfig:
    return load_ranking()


Operator = Literal["eq", "lte", "gte", "in", "not_in", "contains", "range", "exists"]


def criterion(
    field: str,
    operator: Operator,
    value: object = None,
    *,
    unit: str | None = None,
    priority: Priority = Priority.MANDATORY,
) -> Criterion:
    return Criterion(field=field, operator=operator, value=value, unit=unit, priority=priority)


def facts(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "record_id": "ofr_1",
        "source_id": "fixture-feed",
        "title": "Northwind merino coat",
        "brand": "Northwind",
        "category": "outerwear",
        "size": "M",
        "colour": "black",
        "material": "100% wool",
        "price_amount": Decimal("180.00"),
        "price_currency": "GBP",
        "availability": "in_stock",
        "destination": "GB",
        "identity_confidence": 0.95,
        "returns": "30 days",
        "delivery_date": "2026-12-18",
        "delivery_confidence": 0.9,
    }
    base.update(overrides)
    return base


# --- the gate list itself -------------------------------------------------------------------


def test_the_seven_gates_are_numbered_in_the_specification_order() -> None:
    assert [int(gate) for gate in Gate] == [1, 2, 3, 4, 5, 6, 7]
    assert [GATE_NAMES[gate] for gate in Gate] == [
        "identity and variant",
        "availability and destination",
        "explicit exclusions",
        "maximum cost",
        "delivery deadline",
        "category requirements",
        "evidence sufficiency",
    ]


# --- AC-02: no over-budget item is ever labelled compliant ----------------------------------


def test_ac_02_an_over_budget_item_is_ruled_out_not_merely_demoted(config: RankingConfig) -> None:
    budget = [criterion("price", "lte", Decimal("200"), unit="GBP")]
    cheap = evaluate(facts(record_id="ofr_cheap"), budget, config=config)
    dear = evaluate(facts(record_id="ofr_dear", price_amount=Decimal("250")), budget, config=config)

    assert cheap.outcome is ItemOutcome.COMPLIANT
    assert dear.outcome is ItemOutcome.NON_COMPLIANT
    assert dear.blocking_gate == int(Gate.BUDGET)
    assert not dear.compliant


def test_ac_02_a_beautiful_fit_cannot_buy_past_a_failed_gate(config: RankingConfig) -> None:
    """The score is never consulted here: the item is out before a factor is read."""
    budget = [criterion("price", "lte", Decimal("200"), unit="GBP")]
    dear = evaluate(
        facts(record_id="ofr_dear", price_amount=Decimal("250")),
        budget,
        config=config,
    )
    assert not dear.compliant
    assert any(row.compliance is Compliance.FAIL for row in dear.criteria)


def test_ac_02_a_preferred_miss_lowers_the_score_instead_of_removing_the_item(
    config: RankingConfig,
) -> None:
    """A wish (\"ideally under 200\") is a factor, not a gate; only a mandatory rule removes."""
    wish = [criterion("price", "lte", Decimal("120"), unit="GBP", priority=Priority.PREFERRED)]
    verdict = evaluate(facts(price_amount=Decimal("180")), wish, config=config)
    assert verdict.compliant
    row = next(row for row in verdict.criteria if row.field == "price")
    assert row.compliance is Compliance.FAIL
    assert not row.blocking


def test_a_mandatory_rule_is_blocking_the_moment_it_cannot_be_confirmed(
    config: RankingConfig,
) -> None:
    budget = [criterion("price", "lte", Decimal("200"), unit="GBP")]
    unknown_price = evaluate(facts(price_amount=None), budget, config=config)
    assert unknown_price.outcome is ItemOutcome.UNVERIFIED
    assert not unknown_price.compliant


# --- the third answer ------------------------------------------------------------------------


def test_a_mandatory_fact_no_source_states_is_unverified_not_compliant(
    config: RankingConfig,
) -> None:
    rules = [criterion("material", "contains", "wool")]
    verdict = evaluate(facts(material=None), rules, config=config)
    assert verdict.outcome is ItemOutcome.UNVERIFIED
    assert "material" in verdict.unknown_fields
    assert not verdict.compliant


def test_allowing_unknowns_is_the_only_way_an_unknown_becomes_compliant(
    config: RankingConfig,
) -> None:
    rules = [criterion("material", "contains", "wool")]
    verdict = evaluate(facts(material=None), rules, config=config, user_allows_unknowns=True)
    assert verdict.outcome is ItemOutcome.COMPLIANT
    assert not verdict.verified


def test_an_out_of_stock_offer_is_ruled_out_at_the_availability_gate(
    config: RankingConfig,
) -> None:
    verdict = evaluate(facts(availability="out_of_stock"), [], config=config)
    assert verdict.outcome is ItemOutcome.NON_COMPLIANT
    assert verdict.blocking_gate == int(Gate.AVAILABILITY)


def test_a_source_that_does_not_state_stock_leaves_the_item_unverified(
    config: RankingConfig,
) -> None:
    verdict = evaluate(facts(availability="unknown"), [], config=config)
    assert verdict.outcome is ItemOutcome.UNVERIFIED
    assert not verdict.compliant


def test_an_identity_below_the_configured_floor_is_ruled_out(config: RankingConfig) -> None:
    verdict = evaluate(facts(identity_confidence=0.2), [], config=config)
    assert verdict.outcome is ItemOutcome.NON_COMPLIANT
    assert verdict.blocking_gate == int(Gate.IDENTITY)


# --- exclusions ------------------------------------------------------------------------------


def test_an_exclusion_the_listing_contradicts_is_a_hard_fail(config: RankingConfig) -> None:
    rules = [
        criterion("material", "not_in", ["wool"], priority=Priority.EXCLUSION),
    ]
    verdict = evaluate(facts(material="100% wool"), rules, config=config)
    assert verdict.outcome is ItemOutcome.NON_COMPLIANT
    assert verdict.blocking_gate == int(Gate.EXCLUSIONS)


def test_an_exclusion_no_listing_can_answer_is_unverified_not_a_pass(
    config: RankingConfig,
) -> None:
    rules = [criterion("material", "not_in", ["wool"], priority=Priority.EXCLUSION)]
    verdict = evaluate(facts(material=None), rules, config=config)
    assert verdict.outcome is ItemOutcome.UNVERIFIED


# --- AC-09: a deadline on an uncertain estimate is not confirmed -----------------------------


def test_ac_09_a_deadline_met_by_an_uncertain_estimate_is_not_confirmed(
    config: RankingConfig,
) -> None:
    rules = [criterion("delivery_date", "lte", "2026-12-24")]
    verdict = evaluate(
        facts(delivery_date="2026-12-20", delivery_confidence=0.30),
        rules,
        config=config,
    )
    assert verdict.outcome is ItemOutcome.UNVERIFIED
    row = next(row for row in verdict.criteria if row.field == "delivery_date")
    assert row.compliance is Compliance.UNKNOWN
    assert "confidence" in row.reason


def test_ac_09_a_deadline_met_by_a_confident_estimate_is_a_pass(config: RankingConfig) -> None:
    rules = [criterion("delivery_date", "lte", "2026-12-24")]
    verdict = evaluate(
        facts(delivery_date="2026-12-20", delivery_confidence=0.90),
        rules,
        config=config,
    )
    assert verdict.compliant


def test_a_missed_mandatory_deadline_is_ruled_out(config: RankingConfig) -> None:
    rules = [criterion("delivery_date", "lte", "2026-12-10")]
    verdict = evaluate(facts(delivery_date="2026-12-20"), rules, config=config)
    assert verdict.outcome is ItemOutcome.NON_COMPLIANT
    assert verdict.blocking_gate == int(Gate.DEADLINE)


def test_a_missing_delivery_date_cannot_confirm_a_deadline(config: RankingConfig) -> None:
    rules = [criterion("delivery_date", "lte", "2026-12-24")]
    verdict = evaluate(facts(delivery_date=None), rules, config=config)
    assert verdict.outcome is ItemOutcome.UNVERIFIED


def test_a_stated_deadline_rules_out_a_parcel_that_arrives_after_it(config: RankingConfig) -> None:
    rules = [criterion("delivery_date", "lte", "2026-12-14")]
    verdict = evaluate(
        facts(delivery_date="2026-12-21", delivery_days=14, delivery_confidence=0.85),
        rules,
        config=config,
    )

    assert verdict.outcome is ItemOutcome.NON_COMPLIANT
    assert verdict.blocking_gate == int(Gate.DEADLINE)
    row = next(item for item in verdict.criteria if item.field == "delivery_date")
    assert "in 14 days" in row.reason, "the reader is told the shop's own lead time, not only a date"


def test_a_met_deadline_says_how_it_arrived_rather_than_that_none_was_set(
    config: RankingConfig,
) -> None:
    rules = [criterion("delivery_date", "lte", "2026-12-14")]
    verdict = evaluate(
        facts(delivery_date="2026-12-10", delivery_days=3, delivery_confidence=0.85),
        rules,
        config=config,
    )

    assert verdict.outcome is ItemOutcome.COMPLIANT
    gate = verdict.gate(Gate.DEADLINE)
    assert gate.reasons and "no deadline was set" not in " ".join(gate.reasons)
    assert "in 3 days" in gate.reasons[0]

def test_a_met_deadline_says_how_the_parcel_arrives(config: RankingConfig) -> None:
    """A satisfied deadline reports the arrival; it never reads as if no deadline was given."""
    rules = [criterion("delivery_date", "lte", "2026-12-14")]
    verdict = evaluate(
        facts(delivery_date="2026-12-11", delivery_days=4, delivery_confidence=0.85),
        rules,
        config=config,
    )

    assert verdict.compliant
    gate = next(item for item in verdict.gates if item.gate is Gate.DEADLINE)
    assert "in 4 days" in " ".join(gate.reasons)
    assert "no deadline was set" not in " ".join(gate.reasons)


# --- delivered cost in the budget gate -------------------------------------------------------


def test_a_delivered_budget_on_an_incomplete_total_is_unverified(config: RankingConfig) -> None:
    rules = [criterion("delivered_cost", "lte", Decimal("300"), unit="GBP")]
    delivered = {"incomplete": True, "total": None, "known_total": Decimal("180"), "currency": "GBP"}
    verdict = evaluate(facts(), rules, config=config, delivered=delivered)
    assert verdict.outcome is ItemOutcome.UNVERIFIED
    assert verdict.blocking_gate == int(Gate.BUDGET)


def test_a_delivered_budget_already_exceeded_before_the_unknowns_is_ruled_out(
    config: RankingConfig,
) -> None:
    rules = [criterion("delivered_cost", "lte", Decimal("300"), unit="GBP")]
    delivered = {"incomplete": True, "total": None, "known_total": Decimal("350"), "currency": "GBP"}
    verdict = evaluate(facts(), rules, config=config, delivered=delivered)
    assert verdict.outcome is ItemOutcome.NON_COMPLIANT


def test_a_delivered_budget_with_no_breakdown_is_unverified(config: RankingConfig) -> None:
    rules = [criterion("delivered_cost", "lte", Decimal("300"), unit="GBP")]
    verdict = evaluate(facts(), rules, config=config)
    assert verdict.outcome is ItemOutcome.UNVERIFIED


# --- gate 7 reads the evidence engine --------------------------------------------------------


def test_a_mandatory_attribute_whose_resolution_is_unknown_fails_gate_seven(
    config: RankingConfig,
) -> None:
    resolution = resolve_attribute("material", [], mandatory=True)
    rules = [criterion("material", "contains", "wool")]
    verdict = evaluate(
        facts(material="100% wool"),
        rules,
        config=config,
        resolutions={"material": resolution},
    )
    assert verdict.outcome is ItemOutcome.UNVERIFIED
    assert verdict.blocking_gate == int(Gate.EVIDENCE)


def test_a_stale_critical_resolution_keeps_an_item_out_of_the_compliant_set(
    config: RankingConfig,
) -> None:
    stale = Claim(
        subject_type="offer",
        subject_id="ofr_1",
        attribute="price",
        value="180.00",
        evidence_class=EvidenceClass.STALE,
        confidence=0.9,
    )
    resolution = resolve_attribute("price", [stale], mandatory=True)
    rules = [criterion("price", "lte", Decimal("200"), unit="GBP")]
    verdict = evaluate(
        facts(),
        rules,
        config=config,
        resolutions={"price": resolution},
    )
    assert not verdict.compliant


# --- the invariant ---------------------------------------------------------------------------


def test_the_zero_violation_invariant_holds_over_a_generated_field(config: RankingConfig) -> None:
    rules = [
        criterion("price", "lte", Decimal("200"), unit="GBP"),
        criterion("material", "contains", "wool"),
        criterion("size", "eq", "M"),
        criterion("delivery_date", "lte", "2026-12-24"),
    ]
    verdicts = []
    for index in range(240):
        price = Decimal(120 + (index * 7) % 160)
        material = [None, "100% wool", "60% wool, 40% polyamide", "100% leather"][index % 4]
        stock = ["in_stock", "out_of_stock", "unknown", "preorder"][index % 4]
        verdicts.append(
            evaluate(
                facts(
                    record_id=f"ofr_{index:03d}",
                    price_amount=price,
                    material=material,
                    availability=stock,
                    identity_confidence=0.4 + (index % 7) / 10,
                    delivery_confidence=(index % 5) / 4,
                ),
                rules,
                config=config,
            )
        )
    summary = summarise(verdicts)
    assert summary.total == 240
    assert summary.zero_violation, summary.violations
    for verdict in verdicts:
        if verdict.compliant:
            assert not verdict.failed_gates
            assert verdict.unknown_fields == ()


def test_the_summary_counts_each_outcome_and_names_the_gate_that_removed_items(
    config: RankingConfig,
) -> None:
    verdicts = [
        evaluate(facts(record_id="ofr_a"), [], config=config),
        evaluate(facts(record_id="ofr_b", price_amount=Decimal("900")),
                 [criterion("price", "lte", Decimal("200"), unit="GBP")], config=config),
        evaluate(facts(record_id="ofr_c", material=None),
                 [criterion("material", "contains", "wool")], config=config),
    ]
    summary = summarise(verdicts)
    assert (summary.compliant, summary.non_compliant, summary.unverified) == (1, 1, 1)
    assert summary.by_gate[int(Gate.BUDGET)] == 1


def test_relaxation_candidates_name_only_a_single_blocking_rule(config: RankingConfig) -> None:
    rules = [criterion("price", "lte", Decimal("200"), unit="GBP")]
    verdicts = [
        evaluate(facts(record_id="ofr_a", price_amount=Decimal("900")), rules, config=config)
        for _ in range(3)
    ]
    candidates = relaxation_candidates(verdicts)
    assert candidates[0].gate == int(Gate.BUDGET)
    assert candidates[0].would_return == 3
    assert "maximum cost" in candidates[0].label


# --- scoring ---------------------------------------------------------------------------------


def test_weights_are_renormalised_over_the_factors_the_item_actually_has(
    config: RankingConfig,
) -> None:
    score = score_item("ofr_1", {"fit": 0.8, "cost": 0.5}, config=config)
    assert set(score.weights) == {"fit", "cost"}
    assert sum(score.weights.values()) == pytest.approx(1.0)
    assert score.contributions["fit"] == pytest.approx(score.weights["fit"] * 0.8)


def test_a_missing_factor_is_neutral_under_the_neutral_policy(config: RankingConfig) -> None:
    with_missing = score_item("ofr_1", {"fit": 0.8, "cost": 0.5, "style": None}, config=config)
    without = score_item("ofr_1", {"fit": 0.8, "cost": 0.5}, config=config)
    assert with_missing.score == without.score
    assert "style" in with_missing.missing
    assert "style" not in with_missing.weights


def test_a_missing_factor_is_deducted_under_the_penalise_policy(config: RankingConfig) -> None:
    payload = config.to_payload()
    payload["missing_policy"] = "penalise"
    strict = RankingConfig.from_payload(payload)
    with_missing = score_item("ofr_1", {"fit": 0.8, "cost": 0.5, "style": None}, config=strict)
    without = score_item("ofr_1", {"fit": 0.8, "cost": 0.5}, config=config)
    assert with_missing.score < without.score
    assert with_missing.missing_penalty > 0


def test_the_score_never_falls_when_a_factor_improves(config: RankingConfig) -> None:
    baselines = {name: 0.4 for name in FACTORS}
    for name in FACTORS:
        lower = score_item("ofr_1", {**baselines, name: 0.3}, config=config)
        higher = score_item("ofr_1", {**baselines, name: 0.9}, config=config)
        assert higher.score > lower.score, name


def test_uncertainty_conflicts_and_staleness_each_lower_the_score(config: RankingConfig) -> None:
    factors = {"fit": 0.8, "cost": 0.6}
    clean = score_item("ofr_1", factors, config=config)
    unsure = score_item("ofr_1", factors, config=config, evidence_confidence=0.3)
    conflicted = score_item("ofr_1", factors, config=config, conflicts=1)
    stale = score_item("ofr_1", factors, config=config, stale=1)
    assert unsure.score < clean.score
    assert conflicted.score < clean.score
    assert stale.score < conflicted.score  # a stale critical field is the heavier penalty


def test_every_score_quotes_the_config_that_made_it(config: RankingConfig) -> None:
    score = score_item("ofr_1", {"fit": 0.8}, config=config)
    assert score.config_version == config.version
    assert score.config_digest == config.digest()


def test_rank_is_deterministic_and_breaks_ties_by_record_id(config: RankingConfig) -> None:
    first = score_item("ofr_b", {"fit": 0.5}, config=config)
    second = score_item("ofr_a", {"fit": 0.5}, config=config)
    best = score_item("ofr_c", {"fit": 0.9}, config=config)
    assert [row.record_id for row in rank([first, second, best])] == ["ofr_c", "ofr_a", "ofr_b"]


def test_ac_13_a_rerank_says_which_priority_moved_and_why(config: RankingConfig) -> None:
    """The user raises price above quality; the leader changes and the sentence names the factor."""
    payload = config.to_payload()
    payload["weights"]["cost"] = 5.0
    cost_led = RankingConfig.from_payload(payload)
    before = [
        score_item("ofr_a", {"cost": 0.25, "quality": 1.0}, config=config),
        score_item("ofr_b", {"cost": 0.5, "quality": 0.45}, config=config),
    ]
    after = [
        score_item("ofr_a", {"cost": 0.25, "quality": 1.0}, config=cost_led),
        score_item("ofr_b", {"cost": 0.5, "quality": 0.45}, config=cost_led),
    ]
    assert rank(before)[0].record_id == "ofr_a"
    assert rank(after)[0].record_id == "ofr_b"
    text = explain_shift(rank(before), rank(after), factor="cost")
    assert "ofr_b" in text
    assert "cost" in text.lower()


def test_a_bad_factor_utility_is_refused(config: RankingConfig) -> None:
    with pytest.raises(ValueError):
        score_item("ofr_1", {"fit": 1.4}, config=config)
    with pytest.raises(ValueError):
        score_item("ofr_1", {"nonsense": 0.5}, config=config)


# --- AC-10: Choose for me --------------------------------------------------------------------


def test_ac_10_choose_for_me_names_the_pick_the_trade_off_the_uncertainty_and_the_rivals(
    config: RankingConfig,
) -> None:
    scores = [
        score_item("ofr_pick", {"fit": 0.9, "cost": 0.5, "quality": 0.7}, config=config),
        score_item(
            "ofr_rival", {"fit": 0.7, "cost": 0.9, "quality": 0.6}, config=config,
            evidence_confidence=0.6,
        ),
        score_item("ofr_third", {"fit": 0.4, "cost": 0.6, "quality": 0.5}, config=config),
    ]
    choice = choose(scores, config=config, titles={"ofr_pick": "Merino coat"})
    assert choice is not None
    assert choice.record_id == "ofr_pick"
    assert 3 <= len(choice.reasons) <= 6
    assert "cost" in choice.trade_off.lower()
    assert "Uncertainty" in choice.uncertainty or "evidence" in choice.uncertainty.lower()
    assert len(choice.alternatives) == 2
    assert all(alt.why_not for alt in choice.alternatives)
    assert "Merino coat" in choice.sentence()


def test_ac_10_choose_for_me_returns_nothing_when_nothing_passed(config: RankingConfig) -> None:
    assert choose([], config=config) is None


def test_a_no_result_names_the_gate_and_one_safe_relaxation_at_a_time(
    config: RankingConfig,
) -> None:
    rules = [criterion("price", "lte", Decimal("100"), unit="GBP")]
    verdicts = [
        evaluate(facts(record_id="ofr_a", price_amount=Decimal("180")), rules, config=config),
        evaluate(facts(record_id="ofr_b", price_amount=Decimal("240")), rules, config=config),
    ]
    result = no_result(verdicts, gate_names={int(gate): name for gate, name in GATE_NAMES.items()})
    assert result.eliminated_by[0][0] == "maximum cost"
    assert result.relaxations[0].would_admit == 2
    assert "maximum cost" in result.sentence


# --- replay ----------------------------------------------------------------------------------


def test_replay_reproduces_a_ranking_bit_for_bit(config: RankingConfig) -> None:
    items = [
        ReplayItem("ofr_a", {"fit": 0.9, "cost": 0.4}),
        ReplayItem("ofr_b", {"fit": 0.5, "cost": 0.8}, evidence_confidence=0.7),
        ReplayItem("ofr_c", {"fit": 0.6, "cost": 0.6}, stale=1),
    ]
    scores = [score_item(item.record_id, item.factors, config=config,
                         evidence_confidence=item.evidence_confidence,
                         risk=item.risk, conflicts=item.conflicts, stale=item.stale)
              for item in items]
    frozen = record("msn_1", config, items, scores)
    report = replay(RankingRecord.from_json(frozen.to_json()))
    assert report.identical, report.mismatches
    assert report.config_digest == config.digest()


def test_replay_reports_a_difference_instead_of_pretending_to_agree(config: RankingConfig) -> None:
    items = [ReplayItem("ofr_a", {"fit": 0.9, "cost": 0.4})]
    scores = [score_item("ofr_a", {"fit": 0.9, "cost": 0.4}, config=config)]
    frozen = record("msn_1", config, items, scores)
    payload = frozen.to_payload()
    payload["config"]["weights"]["fit"] = 0.1
    report = replay(RankingRecord.from_payload(payload))
    assert not report.identical
    assert "ofr_a" in report.mismatches[0]


def test_replay_refuses_a_payload_that_is_not_a_ranking() -> None:
    with pytest.raises(ReplayError):
        RankingRecord.from_json("[]")


# --- configuration ---------------------------------------------------------------------------


def test_the_config_digest_changes_when_a_weight_changes(config: RankingConfig) -> None:
    payload = config.to_payload()
    payload["weights"]["fit"] = float(payload["weights"]["fit"]) + 0.1
    assert RankingConfig.from_payload(payload).digest() != config.digest()


def test_the_loader_refuses_an_unknown_key(tmp_path: object, config: RankingConfig) -> None:
    path = tmp_path / "ranking.yaml"  # type: ignore[operator]
    path.write_text("version: test-1\nweight.fit: 1.0\nnonsense: 2\n", encoding="utf-8")
    with pytest.raises(RankingError):
        load_ranking(path)


def test_the_loader_refuses_a_config_without_a_version(tmp_path: object) -> None:
    path = tmp_path / "ranking.yaml"  # type: ignore[operator]
    path.write_text("weight.fit: 1.0\n", encoding="utf-8")
    with pytest.raises(RankingError):
        load_ranking(path)
