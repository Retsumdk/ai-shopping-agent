"""Versioned requirements: a change is a new version, never an edit (FR-C06, AC-06).

Two invariants make the conversation safe to change your mind in:

* a version is frozen once recorded — ``RequirementBook.revise`` appends version n+1, so a
  ranked list can always say which requirements produced it;
* a change names the earliest stage it invalidates, and everything from that stage forward
  runs again. Outputs tagged with an older version are filtered out rather than blended, so
  a comparison never mixes two different briefs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from shopping_agent.models.entities import Criterion, MissionStage, Priority, RequirementVersion

STAGE_ORDER: tuple[MissionStage, ...] = (
    MissionStage.DRAFT,
    MissionStage.CLARIFYING,
    MissionStage.RESEARCHING,
    MissionStage.OVERVIEW,
    MissionStage.DEEP,
    MissionStage.RESULTS,
    MissionStage.CHOICE,
    MissionStage.HANDOFF,
)

RETRIEVAL_FIELDS = frozenset({"category", "price", "size", "delivery_date", "retailer", "source", "availability"})
ENRICHMENT_FIELDS = frozenset({"material", "colour", "condition", "attribute", "keyword", "brand"})
RANKING_FIELDS = frozenset({"priority", "use_case"})


class RequirementError(ValueError):
    """A change that cannot be recorded: no current version, or a stage outside the flow."""


@dataclass(frozen=True)
class RerunPlan:
    """What a requirement change invalidates, and why."""

    from_stage: MissionStage
    stages: tuple[MissionStage, ...]
    changed_fields: tuple[str, ...]
    reason: str

    def covers(self, stage: MissionStage) -> bool:
        return stage in self.stages


@dataclass(frozen=True)
class TaggedOutput:
    """A stage output stamped with the requirement version that produced it."""

    stage: MissionStage
    requirement_version_id: str
    payload: dict[str, Any] = field(default_factory=dict)


def _signature(criterion: Criterion) -> tuple[Any, ...]:
    return (
        criterion.field,
        criterion.operator,
        repr(criterion.value),
        criterion.unit,
        criterion.priority.value,
        criterion.optional,
    )


def changed_fields(previous: RequirementVersion, current: RequirementVersion) -> tuple[str, ...]:
    """Fields whose criteria differ between two versions, in the order they first appear."""
    before: dict[str, set[tuple[Any, ...]]] = {}
    after: dict[str, set[tuple[Any, ...]]] = {}
    for criterion in previous.criteria:
        before.setdefault(criterion.field, set()).add(_signature(criterion))
    for criterion in current.criteria:
        after.setdefault(criterion.field, set()).add(_signature(criterion))
    ordered = [criterion.field for criterion in [*previous.criteria, *current.criteria]]
    seen: list[str] = []
    for name in ordered:
        if name not in seen and before.get(name) != after.get(name):
            seen.append(name)
    return tuple(seen)


def plan_rerun(previous: RequirementVersion, current: RequirementVersion) -> RerunPlan:
    """The earliest stage a change touches, and every stage from there to the handoff."""
    fields = changed_fields(previous, current)
    if not fields:
        return RerunPlan(MissionStage.DRAFT, (), (), "no requirement changed")
    if any(name in RETRIEVAL_FIELDS for name in fields):
        earliest, why = MissionStage.RESEARCHING, "the set of offers that can qualify changed"
    elif any(name in ENRICHMENT_FIELDS for name in fields):
        earliest, why = MissionStage.DEEP, "the facts a product must show changed"
    elif any(name in RANKING_FIELDS for name in fields):
        earliest, why = MissionStage.RESULTS, "the order the same offers are presented in changed"
    else:
        earliest, why = MissionStage.DEEP, f"an unrecognised requirement changed ({', '.join(fields)})"
    index = STAGE_ORDER.index(earliest)
    return RerunPlan(earliest, STAGE_ORDER[index:], fields, why)


class RequirementBook:
    """Every version of one mission's requirements; append-only after the first record."""

    def __init__(self, mission_id: str, versions: list[RequirementVersion] | None = None) -> None:
        self.mission_id = mission_id
        self._versions: list[RequirementVersion] = sorted(versions or [], key=lambda version: version.version)
        if any(version.mission_id != mission_id for version in self._versions):
            raise RequirementError("a version belongs to a different mission")
        numbers = [version.version for version in self._versions]
        if numbers != list(range(1, len(numbers) + 1)):
            raise RequirementError("versions must be numbered 1..n with no gaps")

    def __len__(self) -> int:
        return len(self._versions)

    @property
    def versions(self) -> tuple[RequirementVersion, ...]:
        return tuple(self._versions)

    def current(self) -> RequirementVersion | None:
        return self._versions[-1] if self._versions else None

    def get(self, version: int) -> RequirementVersion:
        for candidate in self._versions:
            if candidate.version == version:
                return candidate
        raise RequirementError(f"no version {version} for {self.mission_id}")

    def record(self, criteria: list[Criterion], *, note: str | None = None) -> RequirementVersion:
        """Append the first version (n=1). Later changes go through ``revise``."""
        if self._versions:
            raise RequirementError("the first version is already recorded; use revise()")
        version = RequirementVersion(mission_id=self.mission_id, version=1, criteria=list(criteria), note=note)
        self._versions.append(version)
        return version

    def revise(
        self, criteria: list[Criterion], *, note: str | None = None
    ) -> tuple[RequirementVersion, RerunPlan]:
        previous = self.current()
        if previous is None:
            raise RequirementError("record version 1 before revising it")
        current = RequirementVersion(
            mission_id=self.mission_id, version=previous.version + 1, criteria=list(criteria), note=note
        )
        plan = plan_rerun(previous, current)
        self._versions.append(current)
        return current, plan


def current_outputs(outputs: list[TaggedOutput], requirement_version_id: str) -> list[TaggedOutput]:
    """Keep only outputs produced by the current requirements — never mix two briefs."""
    return [output for output in outputs if output.requirement_version_id == requirement_version_id]


def delegated_labels(criteria: list[Criterion]) -> list[str]:
    """The lines the brief shows for facts the user handed to the agent."""
    return [
        f"{criterion.field} delegated: {criterion.value}"
        for criterion in criteria
        if criterion.priority is Priority.DELEGATED
    ]
