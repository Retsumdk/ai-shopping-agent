"""At most three questions, and only the ones whose answer changes the search (FR-A04/A05, AC-01).

The rule is stated as a contract: a question exists only for a gap the parser recorded as
``changes_result``, and every question carries the reason it was asked plus the stage or gate
its answer moves. A gap that cannot change what is retrieved, gated or ranked is never asked —
it becomes a labelled assumption instead.

Answers have three exits: a value, "I'm not sure" (the mission continues with the fact
unknown, never invented) and "decide for me" (the question's own default, marked delegated).
A question with no safe default — a body measurement, a size — refuses "decide for me",
because a default there would be a guess wearing a label.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Literal

from shopping_agent.models.entities import Criterion, Priority
from shopping_agent.normalize.categories import playbooks
from shopping_agent.normalize.sizes import SizeError, parse_size

from .intake import FIT_CATEGORIES, SCALE_FOR_CATEGORY, StructuredBrief, criteria_from_brief

MAX_QUESTIONS = 3
NOT_SURE = "not_sure"
DECIDE_FOR_ME = "decide_for_me"
AnswerKind = Literal["answer", "not_sure", "decide_for_me"]


class ClarificationError(ValueError):
    """A batch or an answer this module will not accept."""


@dataclass(frozen=True)
class Option:
    value: str
    label: str


@dataclass(frozen=True)
class Question:
    """One asked question: the gap, the reason, the choices and the default."""

    id: str
    field: str
    prompt: str
    why: str
    changes: str
    options: tuple[Option, ...] = ()
    default_value: str | None = None
    default_label: str | None = None
    free_text: bool = True
    allow_not_sure: bool = True
    allow_decide_for_me: bool = True

    def payload(self) -> dict[str, object]:
        return {
            "id": self.id,
            "field": self.field,
            "prompt": self.prompt,
            "why": self.why,
            "changes": self.changes,
            "options": [{"value": option.value, "label": option.label} for option in self.options],
            "free_text": self.free_text,
            "not_sure": self.allow_not_sure,
            # A question with no safe default cannot be decided for the user, so it must not
            # offer the button: the payload and the refusal have to agree (D-44).
            "decide_for_me": self.allow_decide_for_me and self.default_value is not None,
            "default": self.default_value,
            "default_label": self.default_label,
        }


@dataclass(frozen=True)
class Clarification:
    """The batch: never more than three, never two questions about one field."""

    questions: tuple[Question, ...]

    def __post_init__(self) -> None:
        if len(self.questions) > MAX_QUESTIONS:
            raise ClarificationError(f"at most {MAX_QUESTIONS} questions, got {len(self.questions)}")
        ids = [question.id for question in self.questions]
        if len(set(ids)) != len(ids):
            raise ClarificationError("two questions share an id")

    def __len__(self) -> int:
        return len(self.questions)

    def by_id(self, question_id: str) -> Question:
        for question in self.questions:
            if question.id == question_id:
                return question
        raise ClarificationError(f"no asked question {question_id!r}")

    def payload(self) -> dict[str, object]:
        return {"questions": [question.payload() for question in self.questions], "max": MAX_QUESTIONS}


@dataclass(frozen=True)
class Answer:
    question_id: str
    value: str
    kind: AnswerKind = "answer"


@dataclass
class ClarificationOutcome:
    """The requirement board after the answers: criteria, what was delegated, what stays unknown."""

    criteria: list[Criterion] = field(default_factory=list)
    delegated: list[str] = field(default_factory=list)
    undetermined: list[str] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)


_BUDGET_OPTIONS = (
    Option("150", "under 150"),
    Option("300", "under 300"),
    Option("500", "under 500"),
)
_PRIORITY_OPTIONS = (
    Option("price", "lowest price that fits"),
    Option("quality", "best quality inside the budget"),
    Option("balanced", "a balanced choice"),
)
_DEADLINE_OPTIONS = (
    Option("14", "within two weeks"),
    Option("28", "within four weeks"),
    Option("60", "within two months"),
)


def _category_question(brief: StructuredBrief) -> Question:
    if brief.category_candidates:
        options = tuple(Option(name, name) for name in brief.category_candidates)
        prompt = "Two categories fit those words equally well — which one did you mean?"
    else:
        options = tuple(Option(book.id, book.label) for book in playbooks().values())
        prompt = "What are you shopping for?"
    return Question(
        id="category",
        field="category",
        prompt=prompt,
        why=(
            "the request does not name a supported category, so no attribute playbook "
            "or mandatory field set applies"
        ),
        changes="researching: the category chooses which sources and attributes are searched",
        options=options,
        free_text=False,
    )


def _budget_question(gap_default: str | None) -> Question:
    return Question(
        id="budget_max",
        field="budget_max",
        prompt="What is the most you would pay, delivered?",
        why="no spending limit is stated, and the limit is a hard gate on every offer",
        changes="researching: the ceiling removes offers before anything is ranked",
        options=_BUDGET_OPTIONS,
        default_value=gap_default or "300",
        default_label="300 USD, the beta default for the reference categories",
    )


def _size_question(brief: StructuredBrief) -> Question:
    scale = SCALE_FOR_CATEGORY.get(brief.category or "", "apparel_women")
    if scale.startswith("footwear"):
        labels = ("US 7", "US 8", "US 9", "US 10", "US 11")
    else:
        labels = ("XS", "S", "M", "L", "XL")
    return Question(
        id="size",
        field="size",
        prompt="Which size do you usually take in this?",
        why="fit is a hard gate for this category and no size is stated",
        changes="deep analysis: the size decides which variants are compliant and which are a fit risk",
        options=tuple(Option(label, label) for label in labels),
        free_text=True,
        allow_decide_for_me=False,
    )


def _deadline_question(gap_default: str | None) -> Question:
    return Question(
        id="deadline",
        field="deadline",
        prompt="When do you need it by?",
        why="the request implies a date but names none, and the date can exclude delivery options",
        changes="deep analysis: a delivery estimate beyond the date cannot be compliant",
        options=_DEADLINE_OPTIONS,
        default_value=gap_default or "28",
        default_label="four weeks from today",
    )


def _priority_question() -> Question:
    return Question(
        id="priority",
        field="priority",
        prompt="Inside that budget, what should lead: price or quality?",
        why="inside the budget the ranking depends on whether price or quality leads",
        changes="results: the same compliant offers are ordered differently",
        options=_PRIORITY_OPTIONS,
        default_value="balanced",
        default_label="balanced: best quality that stays inside the budget",
    )


def clarify(brief: StructuredBrief) -> Clarification:
    """The questions worth asking, in the order their answers move the mission furthest."""
    questions: list[Question] = []
    for gap in brief.gaps:
        if not gap.changes_result:
            continue
        if gap.field == "category":
            questions.append(_category_question(brief))
        elif gap.field == "budget_max":
            questions.append(_budget_question(gap.default))
        elif gap.field == "size" and brief.category in FIT_CATEGORIES:
            questions.append(_size_question(brief))
        elif gap.field == "deadline":
            questions.append(_deadline_question(gap.default))
        elif gap.field == "priority":
            questions.append(_priority_question())
    return Clarification(tuple(questions[:MAX_QUESTIONS]))


def _money(raw: str) -> Decimal:
    text = raw.strip().replace("$", "").replace(",", "").replace("usd", "").strip()
    if text.lower() in {"none", "no limit", "unlimited"}:
        raise ClarificationError("a budget answer must state a number")
    try:
        value = Decimal(text)
    except InvalidOperation as exc:
        raise ClarificationError(f"{raw!r} is not an amount") from exc
    if value <= 0:
        raise ClarificationError("a budget must be positive")
    return value.quantize(Decimal("0.01"))


def _deadline(raw: str, today: date) -> date:
    text = raw.strip().lower()
    if text.isdigit():
        return today + timedelta(days=int(text))
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise ClarificationError(f"{raw!r} is neither a number of days nor an ISO date") from exc


def _criterion_for(question: Question, raw: str, brief: StructuredBrief, today: date) -> Criterion:
    value = raw.strip()
    if question.field == "category":
        known = {book.id for book in playbooks().values()}
        if value not in known:
            raise ClarificationError(f"{value!r} is not one of the supported categories")
        return Criterion(field="category", operator="eq", value=value, priority=Priority.MANDATORY)
    if question.field == "budget_max":
        return Criterion(
            field="price", operator="lte", value=_money(value), unit="USD", priority=Priority.MANDATORY
        )
    if question.field == "size":
        scale = SCALE_FOR_CATEGORY.get(brief.category or "", "apparel_women")
        try:
            parsed = parse_size(value, scale)
        except SizeError as exc:
            raise ClarificationError(f"{value!r} is not a size on this scale") from exc
        if parsed is None:
            raise ClarificationError(f"{value!r} is not a size")
        return Criterion(field="size", operator="eq", value=parsed.label(), priority=Priority.MANDATORY)
    if question.field == "deadline":
        return Criterion(
            field="delivery_date",
            operator="lte",
            value=_deadline(value, today).isoformat(),
            unit="date",
            priority=Priority.MANDATORY,
        )
    if question.field == "priority":
        if value not in {"price", "quality", "balanced"}:
            raise ClarificationError("priority must be price, quality or balanced")
        return Criterion(field="priority", operator="eq", value=value, priority=Priority.PREFERRED)
    raise ClarificationError(f"no criterion shape for {question.field!r}")


def record_answers(
    brief: StructuredBrief,
    clarification: Clarification,
    answers: list[Answer],
    *,
    today: date | None = None,
) -> ClarificationOutcome:
    """Apply the answers onto the brief's board; never invent the ones the user skipped."""
    if len(answers) > len(clarification):
        raise ClarificationError("more answers than questions")
    day = today or date.today()
    outcome = ClarificationOutcome(criteria=criteria_from_brief(brief))
    answered: set[str] = set()
    for answer in answers:
        if answer.question_id in answered:
            raise ClarificationError(f"{answer.question_id!r} was answered twice")
        answered.add(answer.question_id)
        question = clarification.by_id(answer.question_id)
        if answer.kind == NOT_SURE:
            if not question.allow_not_sure:
                raise ClarificationError(f"{question.id!r} does not accept 'not sure'")
            outcome.undetermined.append(question.field)
            outcome.assumptions.append(f"{question.field} left unknown at the user's request")
            continue
        if answer.kind == DECIDE_FOR_ME:
            if not question.allow_decide_for_me or question.default_value is None:
                raise ClarificationError(f"{question.id!r} has no safe default to decide for the user")
            criterion = _criterion_for(question, question.default_value, brief, day)
            delegated = Criterion(
                field=criterion.field,
                operator=criterion.operator,
                value=criterion.value,
                unit=criterion.unit,
                priority=Priority.DELEGATED,
            )
            outcome.criteria = [item for item in outcome.criteria if item.field != criterion.field]
            outcome.criteria.append(delegated)
            outcome.delegated.append(f"{question.field}={criterion.value}")
            outcome.assumptions.append(question.default_label or f"{question.field} decided for the user")
            continue
        criterion = _criterion_for(question, answer.value, brief, day)
        outcome.criteria = [item for item in outcome.criteria if item.field != criterion.field]
        outcome.criteria.append(criterion)
    return outcome
