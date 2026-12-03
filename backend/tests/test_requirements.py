"""Requirement versions: a change never edits the brief it replaced (FR-C06, AC-06)."""

from __future__ import annotations

import pytest

from shopping_agent.agent.requirements import (
    RequirementBook,
    RequirementError,
    TaggedOutput,
    current_outputs,
    delegated_labels,
    plan_rerun,
)
from shopping_agent.models.entities import Criterion, MissionStage, Priority, RequirementVersion


def _price(amount: str) -> Criterion:
    return Criterion(field="price", operator="lte", value=amount, unit="USD", priority=Priority.MANDATORY)


def _colour(name: str) -> Criterion:
    return Criterion(field="colour", operator="eq", value=name, priority=Priority.PREFERRED)


def _priority(value: str) -> Criterion:
    return Criterion(field="priority", operator="eq", value=value, priority=Priority.PREFERRED)


def test_ac_06_a_requirement_change_creates_a_new_version_and_leaves_the_old_one_alone() -> None:
    book = RequirementBook("msn_test")
    first = book.record([_price("400"), _colour("black")], note="the original brief")

    second, plan = book.revise([_price("250"), _colour("black")], note="the client moved the ceiling")

    assert first.version == 1
    assert second.version == 2
    assert first.id != second.id
    assert first.criteria[0].value == "400", "the old version still says what it said"
    assert second.criteria[0].value == "250"
    assert book.current() is second
    assert len(book) == 2


def test_a_budget_change_reruns_from_researching_and_not_from_a_later_stage() -> None:
    book = RequirementBook("msn_test")
    book.record([_price("400"), _colour("black")])

    _, plan = book.revise([_price("250"), _colour("black")])

    assert plan.from_stage is MissionStage.RESEARCHING
    assert plan.covers(MissionStage.RESEARCHING)
    assert plan.covers(MissionStage.HANDOFF)
    assert plan.covers(MissionStage.OVERVIEW)
    assert not plan.covers(MissionStage.CLARIFYING)
    assert plan.changed_fields == ("price",)


def test_a_colour_change_reruns_from_enrichment_and_a_priority_change_from_ranking() -> None:
    book = RequirementBook("msn_test")
    book.record([_price("400"), _colour("black")])
    _, enrichment = book.revise([_price("400"), _colour("navy")])
    _, ranking = book.revise([_price("400"), _colour("navy"), _priority("price")])

    assert enrichment.from_stage is MissionStage.DEEP
    assert ranking.from_stage is MissionStage.RESULTS


def test_a_change_that_changes_nothing_reruns_nothing() -> None:
    previous = RequirementVersion(mission_id="msn_test", version=1, criteria=[_price("400")])
    current = RequirementVersion(mission_id="msn_test", version=2, criteria=[_price("400")])

    plan = plan_rerun(previous, current)

    assert plan.stages == ()
    assert plan.changed_fields == ()


def test_old_output_is_filtered_out_so_two_briefs_are_never_mixed() -> None:
    book = RequirementBook("msn_test")
    first = book.record([_price("400")])
    second = book.revise([_price("250")])[0]
    outputs = [
        TaggedOutput(MissionStage.OVERVIEW, first.id, {"median": 390}),
        TaggedOutput(MissionStage.OVERVIEW, second.id, {"median": 240}),
        TaggedOutput(MissionStage.RESULTS, second.id, {"top": 3}),
    ]

    kept = current_outputs(outputs, second.id)

    assert len(kept) == 2
    assert all(output.requirement_version_id == second.id for output in kept)
    assert all(output.payload.get("median") != 390 for output in kept)


def test_revising_before_recording_is_refused_instead_of_numbering_from_nowhere() -> None:
    book = RequirementBook("msn_test")

    with pytest.raises(RequirementError):
        book.revise([_price("250")])


def test_the_first_version_cannot_be_recorded_twice() -> None:
    book = RequirementBook("msn_test")
    book.record([_price("400")])

    with pytest.raises(RequirementError):
        book.record([_price("300")])


def test_versions_must_be_numbered_without_gaps_and_from_one_mission() -> None:
    with pytest.raises(RequirementError):
        RequirementBook(
            "msn_test",
            [
                RequirementVersion(mission_id="msn_test", version=1, criteria=[]),
                RequirementVersion(mission_id="msn_test", version=3, criteria=[]),
            ],
        )
    with pytest.raises(RequirementError):
        RequirementBook(
            "msn_test",
            [RequirementVersion(mission_id="msn_other", version=1, criteria=[])],
        )


def test_delegated_criteria_are_the_only_ones_the_brief_labels_as_the_agent_choice() -> None:
    labels = delegated_labels(
        [
            Criterion(field="priority", operator="eq", value="balanced", priority=Priority.DELEGATED),
            _price("400"),
        ]
    )

    assert labels == ["priority delegated: balanced"]
