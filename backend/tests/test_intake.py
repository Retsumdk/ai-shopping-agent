"""Intake: free text into a structured, reviewable brief (FR-A01-A03, AC-01)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from shopping_agent.agent.intake import StructuredBrief, criteria_from_brief, parse_brief
from shopping_agent.models.entities import Criterion, Priority

TODAY = date(2026, 12, 3)


def _field(criteria: list[Criterion], name: str) -> list[Criterion]:
    return [criterion for criterion in criteria if criterion.field == name]


def test_ac_01_an_incomplete_request_structures_the_known_facts_and_asks_only_about_gaps() -> None:
    brief = parse_brief("Something nice.", today=TODAY)

    assert isinstance(brief, StructuredBrief)
    assert brief.category is None
    assert brief.budget.maximum is None
    assert [gap.field for gap in brief.gaps] == ["category", "budget_max"]
    assert all(gap.changes_result for gap in brief.gaps)
    assert brief.text == "Something nice."


def test_an_empty_request_names_the_three_facts_a_mission_cannot_start_without() -> None:
    brief = parse_brief("", today=TODAY)

    assert [gap.field for gap in brief.gaps] == ["category", "budget_max", "size"]


def test_a_full_sentence_is_read_into_facts_not_echoed_back() -> None:
    brief = parse_brief(
        "Looking for mens sneakers from Nike, around $150, for walking, size 10, not white, and not from Amazon.",
        today=TODAY,
    )

    assert brief.category == "sneaker"
    assert brief.include_brands == ("Nike",)
    assert brief.size == "US 10"
    assert brief.exclude_retailers == ("amazon",)
    assert brief.exclude_colours == ("white",)
    assert brief.use_cases == ("walking",)
    assert brief.budget.maximum == Decimal("150.00")
    assert brief.budget.hard is False, "“around” is a wish, not a ceiling the user imposed"


def test_a_stated_bound_is_mandatory_and_a_wish_is_preferred() -> None:
    hard = criteria_from_brief(parse_brief("A coat under $400.", today=TODAY))
    soft = criteria_from_brief(parse_brief("A coat around $400.", today=TODAY))

    assert _field(hard, "price")[0].priority is Priority.MANDATORY
    assert _field(soft, "price")[0].priority is Priority.PREFERRED


def test_materials_are_read_as_word_windows_and_must_means_mandatory() -> None:
    brief = parse_brief("A black wool coat under $400, must be lined.", today=TODAY)
    required = parse_brief("A coat under $400, must be leather.", today=TODAY)

    assert "wool" in brief.materials
    assert "leather" in required.required_materials
    assert required.materials == ()
    decision = _field(criteria_from_brief(required), "material")[0]
    assert decision.priority is Priority.MANDATORY


def test_an_excluded_material_colour_and_retailer_are_exclusions_not_preferences() -> None:
    brief = parse_brief("A handbag under $200, no leather, not black, and not from Amazon.", today=TODAY)
    criteria = criteria_from_brief(brief)

    assert brief.exclude_materials == ("leather",)
    assert brief.exclude_colours == ("black",)
    assert brief.exclude_retailers == ("amazon",)
    assert all(
        criterion.priority is Priority.EXCLUSION for criterion in criteria if criterion.operator == "not_in"
    )


def test_an_ambiguous_category_is_reported_not_guessed() -> None:
    brief = parse_brief("Sneakers that fit a laptop bag, under $120.", today=TODAY)

    assert brief.category is None
    assert brief.category_reason == "ambiguous"
    assert set(brief.category_candidates) >= {"handbag", "sneaker"}
    assert brief.size is None, "“fit a laptop bag” is not a shoe size"
    assert any(gap.field == "category" for gap in brief.gaps)


def test_a_deadline_phrase_becomes_a_date_the_mission_can_gate_on() -> None:
    brief = parse_brief("A warm winter coat, needed by next week.", today=TODAY)

    assert brief.deadline == date(2026, 12, 7)
    assert brief.deadline_phrase == "by next week"
    assert any("2026-12-07" in line for line in brief.assumptions)
    delivery = _field(criteria_from_brief(brief), "delivery_date")[0]
    assert delivery.operator == "lte"
    assert delivery.value == "2026-12-07"

def test_a_stated_deadline_is_a_rule_and_a_hedged_one_is_a_wish() -> None:
    stated = parse_brief("A warm winter coat under $400, delivered within one week.", today=TODAY)
    hedged = parse_brief("A warm winter coat under $400, ideally within one week.", today=TODAY)

    assert stated.deadline_flexible is False
    assert hedged.deadline_flexible is True
    assert stated.deadline == hedged.deadline, "the date is the same; only its weight differs"
    assert _field(criteria_from_brief(stated), "delivery_date")[0].priority is Priority.MANDATORY
    assert _field(criteria_from_brief(hedged), "delivery_date")[0].priority is Priority.PREFERRED
    assert any("a rule the shops are held to" in line for line in stated.assumptions)
    assert any("a preference" in line and "hedge" in line for line in hedged.assumptions)


def test_warmth_and_a_hard_attribute_are_both_kept_with_the_right_priority() -> None:
    brief = parse_brief("A waterproof coat under $400, must be machine washable.", today=TODAY)
    criteria = criteria_from_brief(brief)

    assert "insulated" not in brief.attributes
    assert brief.hard_attributes == ("machine washable",)
    washable = [criterion for criterion in criteria if criterion.value == "machine washable"][0]
    waterproof = [criterion for criterion in criteria if criterion.value == "waterproof"][0]
    assert washable.priority is Priority.MANDATORY
    assert waterproof.priority is Priority.PREFERRED


def test_the_board_carries_one_criterion_per_stated_fact() -> None:
    brief = parse_brief("A black wool coat under $400, size M, not from Amazon.", today=TODAY)
    fields = [criterion.field for criterion in criteria_from_brief(brief)]

    assert fields.count("price") == 1
    assert fields.count("size") == 1
    assert fields.count("colour") == 1
    assert fields.count("material") == 1
    assert fields.count("retailer") == 1
    assert fields.index("category") == 0


def test_an_explicit_system_is_not_an_assumption_but_a_bare_number_is() -> None:
    explicit = parse_brief("Sneakers, US 8, under $200.", today=TODAY)
    bare = parse_brief("Sneakers, size 8, under $200.", today=TODAY)

    assert explicit.size == "US 8"
    assert not any("US system" in line for line in explicit.assumptions)
    assert bare.size == "US 8"
    assert any("US system" in line for line in bare.assumptions)


def test_zero_criteria_come_from_a_brief_with_no_facts() -> None:
    assert criteria_from_brief(parse_brief("", today=TODAY)) == []


THE_BRIEF_EXAMPLE = (
    "I need a black winter coat. I'm 5'3\", usually size S/M, want something warm but not bulky, "
    "preferably wool, below the knee, under $200, and delivered to Washington, DC within one week."
)


def test_the_briefs_own_example_reads_size_as_a_hedged_range_not_a_hard_rule() -> None:
    brief = parse_brief(THE_BRIEF_EXAMPLE, today=TODAY)

    assert brief.sizes == ("S", "M")
    assert brief.size == "S"
    assert brief.size_flexible is True
    assert any("preference" in line and "S or M" in line for line in brief.assumptions)
    size_rule = _field(criteria_from_brief(brief), "size")[0]
    assert size_rule.operator == "in"
    assert size_rule.value == ("S", "M")
    assert size_rule.priority is Priority.PREFERRED


def test_a_size_band_without_a_hedge_stays_a_rule_that_either_size_satisfies() -> None:
    brief = parse_brief("A wool coat, size S/M, under $200.", today=TODAY)

    assert brief.sizes == ("S", "M")
    assert brief.size_flexible is False
    size_rule = _field(criteria_from_brief(brief), "size")[0]
    assert size_rule.operator == "in"
    assert size_rule.priority is Priority.MANDATORY


def test_a_stated_size_instruction_is_not_softened_into_a_preference() -> None:
    brief = parse_brief("A coat, must be size 10, under $300.", today=TODAY)

    assert brief.size_flexible is False
    size_rule = _field(criteria_from_brief(brief), "size")[0]
    assert size_rule.operator == "eq"
    assert size_rule.value == "US 10"
    assert size_rule.priority is Priority.MANDATORY
