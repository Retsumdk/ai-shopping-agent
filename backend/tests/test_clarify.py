"""Clarification: at most three questions, each one decision-changing (FR-A04/A05, AC-01)."""

from __future__ import annotations

from datetime import date

import pytest

from shopping_agent.agent.clarify import (
    MAX_QUESTIONS,
    Answer,
    Clarification,
    ClarificationError,
    Question,
    clarify,
    record_answers,
)
from shopping_agent.agent.intake import parse_brief
from shopping_agent.models.entities import Priority

TODAY = date(2026, 12, 3)


def test_ac_01_the_agent_asks_only_questions_that_can_change_the_search() -> None:
    brief = parse_brief("A coat under $400, must be wool.", today=TODAY)
    batch = clarify(brief)

    assert 1 <= len(batch) <= MAX_QUESTIONS
    assert [question.field for question in batch.questions] == ["size", "priority"]
    assert "price" not in [question.field for question in batch.questions]
    assert "category" not in [question.field for question in batch.questions]
    for question in batch.questions:
        assert question.why
        assert question.changes
        assert question.allow_not_sure is True


def test_the_batch_never_exceeds_three_questions() -> None:
    batch = clarify(parse_brief("Something nice.", today=TODAY))

    assert len(batch) <= MAX_QUESTIONS
    with pytest.raises(ClarificationError):
        Clarification(
            tuple(
                Question(id=f"q{index}", field="category", prompt="?", why="why", changes="researching")
                for index in range(MAX_QUESTIONS + 1)
            )
        )


def test_a_question_carries_its_reason_and_the_stage_its_answer_moves() -> None:
    batch = clarify(parse_brief("A coat under $400.", today=TODAY))
    size = batch.by_id("size")

    assert "hard gate" in size.why or "fit" in size.why
    assert size.changes.startswith("deep analysis")
    assert size.options, "a size offers the common bands, with free text for the rest"
    assert size.default_value is None, "a size has no safe default, so decide-for-me is refused"
    assert size.payload()["not_sure"] is True
    assert size.payload()["decide_for_me"] is False, (
        "the page must not offer a button the answer would refuse (D-44)"
    )


def test_size_refuses_decide_for_me_because_a_default_would_be_a_guess() -> None:
    brief = parse_brief("A coat under $400.", today=TODAY)
    batch = clarify(brief)

    with pytest.raises(ClarificationError):
        record_answers(brief, batch, [Answer("size", "", kind="decide_for_me")], today=TODAY)


def test_a_gap_with_a_safe_default_can_be_delegated_and_is_labelled() -> None:
    brief = parse_brief("A coat under $400.", today=TODAY)
    batch = clarify(brief)
    outcome = record_answers(brief, batch, [Answer("priority", "", kind="decide_for_me")], today=TODAY)

    delegated = [criterion for criterion in outcome.criteria if criterion.priority is Priority.DELEGATED]
    assert len(delegated) == 1
    assert delegated[0].field == "priority"
    assert delegated[0].value == "balanced"
    assert outcome.delegated == ["priority=balanced"]
    assert any("balanced" in line for line in outcome.assumptions)


def test_not_sure_keeps_the_fact_unknown_instead_of_inventing_it() -> None:
    brief = parse_brief("A coat under $400.", today=TODAY)
    batch = clarify(brief)
    outcome = record_answers(brief, batch, [Answer("size", "", kind="not_sure")], today=TODAY)

    assert outcome.undetermined == ["size"]
    assert not [criterion for criterion in outcome.criteria if criterion.field == "size"]
    assert any("left unknown" in line for line in outcome.assumptions)


def test_an_answer_replaces_the_matching_criterion() -> None:
    brief = parse_brief("A coat under $400.", today=TODAY)
    batch = clarify(brief)
    outcome = record_answers(brief, batch, [Answer("size", "M")], today=TODAY)

    sizes = [criterion for criterion in outcome.criteria if criterion.field == "size"]
    assert len(sizes) == 1
    assert sizes[0].value == "M"
    assert sizes[0].priority is Priority.MANDATORY


def test_a_budget_answer_becomes_the_new_ceiling() -> None:
    brief = parse_brief("A coat.", today=TODAY)
    batch = clarify(brief)
    outcome = record_answers(brief, batch, [Answer("budget_max", "250")], today=TODAY)

    prices = [criterion for criterion in outcome.criteria if criterion.field == "price"]
    assert len(prices) == 1
    assert str(prices[0].value) == "250.00"


def test_a_deadline_answer_is_read_in_days_from_today() -> None:
    brief = parse_brief("A coat under $400, needed soon.", today=TODAY)
    batch = clarify(brief)
    outcome = record_answers(brief, batch, [Answer("deadline", "14")], today=TODAY)

    dates = [criterion for criterion in outcome.criteria if criterion.field == "delivery_date"]
    assert dates[0].value == "2026-12-17"


def test_an_answer_to_a_question_that_was_not_asked_is_refused() -> None:
    brief = parse_brief("A coat under $400.", today=TODAY)
    batch = clarify(brief)

    with pytest.raises(ClarificationError):
        record_answers(brief, batch, [Answer("colour", "black")], today=TODAY)


def test_the_same_question_cannot_be_answered_twice_and_more_answers_than_questions_is_a_bug() -> None:
    brief = parse_brief("A coat under $400.", today=TODAY)
    batch = clarify(brief)

    with pytest.raises(ClarificationError):
        record_answers(brief, batch, [Answer("size", "M"), Answer("size", "L")], today=TODAY)
    with pytest.raises(ClarificationError):
        record_answers(
            brief,
            batch,
            [Answer(question.id, "M") for question in batch.questions] + [Answer("extra", "x")],
            today=TODAY,
        )


def test_a_category_the_agent_does_not_support_is_refused_rather_than_guessed() -> None:
    brief = parse_brief("Something nice.", today=TODAY)
    batch = clarify(brief)

    with pytest.raises(ClarificationError):
        record_answers(brief, batch, [Answer("category", "spaceship")], today=TODAY)
