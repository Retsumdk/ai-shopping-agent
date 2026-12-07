"""The mission service: what the screens ask for, answered by the engine.

Nothing here re-implements a rule. Intake parses the request, clarification asks the questions that
can change the answer, the funnel reads the shops, ranking removes what breaks a rule and scores what
survives, and the hand-off revalidates before it offers a link. This module's only job is to hold one
mission's state between requests and to turn those objects into the shapes the page renders, with
every number carrying the label that says how it was obtained.

Every product fact the page shows is a claim: ``claims_from_fields`` records the listing as its
provenance, so a card can link to the sentence that supports it. Values are never invented here; a
field the shop left blank has no claim at all.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, cast

from ..agent.actions import perform
from ..agent.clarify import Answer, AnswerKind, Clarification, ClarificationError, clarify, record_answers
from ..agent.intake import StructuredBrief, criteria_from_brief, parse_brief
from ..agent.requirements import RequirementBook, plan_rerun
from ..connectors.base import Connector, OfferRecord
from ..connectors.fixture_api import ApiConnector
from ..connectors.fixture_feed import FeedConnector
from ..connectors.fixture_page import PageConnector
from ..evidence.claims import ClaimBook, claims_from_fields
from ..evidence.freshness import Freshness
from ..funnel.filter import facts_of
from ..funnel.run import FunnelRun, run_funnel
from ..handoff.revalidate import Handoff, handoff
from ..models.entities import Claim, Criterion, EvidenceClass, MissionStage, Priority, RequirementVersion
from ..models.ids import new_id
from ..models.money import utcnow
from ..ranking.choose import Choice, NoResult, choose, no_result
from ..ranking.config import RankingConfig, load_ranking
from ..ranking.constraints import GATE_NAMES, ItemVerdict, evaluate, summarise
from ..ranking.cost import DeliveredCost, from_offer
from ..ranking.score import Score, rank, score_item

MAX_RESULTS = 20
REFINE_FIELDS: tuple[str, ...] = ("price", "size", "material", "delivery_date")
_GATE_NAMES_BY_NUMBER: dict[int, str] = {int(gate): name for gate, name in GATE_NAMES.items()}
_AUDIENCE = re.compile(r"\bfor (women|men|kids|children)\b|\b(women|men|kids|children)'?s\b", re.IGNORECASE)
_RETURN_FRIENDLY = ("30", "60", "90", "free", "day")
_CLAIM_FIELDS = ("brand", "size", "colour", "material", "returns", "gtin", "mpn")


class MissionError(LookupError):
    """A request about a mission or an option that does not exist."""


class MissionStageError(ValueError):
    """The screens asked for a stage the mission has not reached yet."""


@dataclass(frozen=True)
class Stated:
    """One field the listing states, in the shape the claim builder reads."""

    attribute: str
    value: str
    unit: str | None = None
    evidence_class: EvidenceClass = EvidenceClass.EXTRACTED
    confidence: float = 0.9
    extractor_type: str = "listing"
    extractor_version: str = "m8"


def _stated_fields(record: OfferRecord) -> dict[str, Stated]:
    """Every fact the listing states plainly. A blank field is absent, never a null claim."""
    stated: dict[str, Stated] = {
        "title": Stated("title", record.title),
        "price": Stated("price", str(record.price.amount), unit=record.price.currency),
        "availability": Stated("availability", str(record.availability)),
    }
    for name in _CLAIM_FIELDS:
        value = getattr(record, name)
        if value:
            stated[name] = Stated(name, str(value))
    return stated


def _claims_for(record: OfferRecord) -> tuple[Claim, ...]:
    """Every product fact the listing states, with the listing as its provenance."""
    return claims_from_fields(
        subject_type="offer",
        subject_id=record.record_id,
        fields=_stated_fields(record),
        source_uri=record.url,
        observation_id=record.record_id,
        observed_at=record.observed_at,
    )


@dataclass
class Mission:
    """One client request and everything derived from it, in order."""

    mission_id: str
    text: str
    brief: StructuredBrief
    clarification: Clarification
    book: RequirementBook
    stage: str
    created_at: datetime
    run: FunnelRun | None = None
    claims: ClaimBook = field(default_factory=ClaimBook)
    updated_at: datetime = field(default_factory=utcnow)

    @property
    def criteria(self) -> list[Criterion]:
        current = self.book.current()
        if current is None:  # pragma: no cover - a mission always records version 1
            raise MissionStageError("the requirement board has no version")
        return list(current.criteria)

    @property
    def claim_index(self) -> dict[str, dict[str, str]]:
        """record_id -> attribute -> claim id, built from the claims themselves."""
        index: dict[str, dict[str, str]] = {}
        for claim in self.claims.claims:
            index.setdefault(claim.subject_id, {})[claim.attribute] = claim.id
        return index


def _audience(text: str) -> str | None:
    """The audience word a shop search needs, read only when the request says it plainly."""
    match = _AUDIENCE.search(text)
    if match is None:
        return None
    word = (match.group(1) or match.group(2) or "").lower()
    return "children" if word in {"kids", "children"} else word


class _Clock:
    """A monotonic clock that advances a second per call: normal pacing, no sleeping."""

    def __init__(self) -> None:
        self._now = 1000.0

    def __call__(self) -> float:
        self._now += 1.0
        return self._now


def _with_audience(criteria: list[Criterion], brief: StructuredBrief) -> list[Criterion]:
    """Keep the audience word the query planner needs after answers replace the board."""
    audience = _audience(brief.text)
    if audience is None or any(item.field == "use_case" for item in criteria):
        return criteria
    return [
        *criteria,
        Criterion(field="use_case", operator="contains", value=audience, priority=Priority.PREFERRED),
    ]


def _board(brief: StructuredBrief) -> list[Criterion]:
    criteria = criteria_from_brief(brief)
    audience = _audience(brief.text)
    if audience is not None and not any(item.field == "use_case" for item in criteria):
        criteria.append(
            Criterion(field="use_case", operator="contains", value=audience, priority=Priority.PREFERRED)
        )
    return criteria


def _refined_criterion(field: str, value: str, current: list[Criterion]) -> Criterion:
    """One criterion from a line the market screen sent, or a refusal that names the field."""
    if field == "price":
        try:
            amount = Decimal(value.replace(",", "").strip()).quantize(Decimal("0.01"))
        except (ArithmeticError, ValueError) as exc:
            raise MissionStageError(f"{value!r} is not a price") from exc
        if amount <= 0:
            raise MissionStageError("a budget has to be more than zero")
        currency = next((item.unit for item in current if item.field == "price" and item.unit), "USD")
        return Criterion(field="price", operator="lte", value=amount, unit=currency, priority=Priority.MANDATORY)
    if field == "size":
        return Criterion(field="size", operator="eq", value=value, priority=Priority.MANDATORY)
    if field == "material":
        return Criterion(field="material", operator="contains", value=value.lower(), priority=Priority.PREFERRED)
    if field == "delivery_date":
        try:
            when = date.fromisoformat(value)
        except ValueError as exc:
            raise MissionStageError(f"{value!r} is not a date (YYYY-MM-DD)") from exc
        return Criterion(
            field="delivery_date", operator="lte", value=when.isoformat(), unit="date", priority=Priority.MANDATORY
        )
    raise MissionStageError(f"{field!r} is not a requirement the market screen can change")


def _money(value: Decimal | None, currency: str | None) -> dict[str, object] | None:
    if value is None:
        return None
    return {"amount": str(value), "currency": currency}


def _cost_payload(cost: DeliveredCost) -> dict[str, object]:
    return {
        "currency": cost.currency,
        "total": str(cost.total.amount) if cost.total is not None else None,
        "known_total": str(cost.known_total.amount),
        "incomplete": cost.incomplete,
        "status": cost.status.value,
        "label": cost.label,
        "note": cost.note,
        "components": [
            {
                "name": component.name,
                "status": component.status.value,
                "amount": str(component.amount.amount) if component.amount is not None else None,
                "currency": component.amount.currency if component.amount is not None else cost.currency,
            }
            for component in cost.components
        ],
    }


def _criterion_text(criterion: Criterion) -> str:
    value = "" if criterion.value is None else f" {criterion.value}"
    unit = f" {criterion.unit}" if criterion.unit else ""
    return f"{criterion.field.replace('_', ' ')} {criterion.operator}{value}{unit}".strip()


def _verdict_payload(verdict: ItemVerdict) -> dict[str, object]:
    return {
        "outcome": verdict.outcome.value,
        "compliant": verdict.compliant,
        "verified": verdict.verified,
        "sentence": verdict.sentence,
        "blocking_gate": verdict.blocking_gate,
        "failed_gates": list(verdict.failed_gates),
        "unknown_fields": list(verdict.unknown_fields),
        "gates": [
            {
                "gate": int(row.gate),
                "name": GATE_NAMES[row.gate],
                "compliance": row.compliance.value,
                "blocking": row.blocking,
                "reasons": list(row.reasons),
            }
            for row in verdict.gates
        ],
        "criteria": [
            {
                "field": row.criterion.field,
                "rule": _criterion_text(row.criterion),
                "priority": row.criterion.priority.value,
                "compliance": row.compliance.value,
                "blocking": row.blocking,
                "reason": row.reason,
            }
            for row in verdict.criteria
        ],
    }


def _score_payload(score: Score) -> dict[str, object]:
    return {
        "value": str(score.score),
        "config_version": score.config_version,
        "config_digest": score.config_digest,
        "penalties": round(score.penalties, 4),
        "missing": list(score.missing),
        "evidence_confidence": score.evidence_confidence,
        "factors": [
            {
                "name": line.name,
                "label": line.label,
                "utility": round(line.utility, 4),
                "weight": round(line.weight, 4),
                "contribution": round(line.contribution, 4),
                "missing": line.missing,
            }
            for line in score.lines
        ],
    }


def _price_factors(records: list[OfferRecord]) -> dict[str, float]:
    """One utility per record: its price read against the cheapest and dearest in the sample."""
    amounts = [record.price.amount for record in records if record.price is not None]
    if not amounts:
        return {}
    low, high = min(amounts), max(amounts)
    factors: dict[str, float] = {}
    for record in records:
        if record.price is None:
            continue
        if high == low:
            factors[record.record_id] = 1.0
        else:
            share = float((high - record.price.amount) / (high - low))
            factors[record.record_id] = max(0.0, min(1.0, round(share, 6)))
    return factors


def _ranking_factors(record: OfferRecord, verdict: ItemVerdict, price: float | None) -> dict[str, float | None]:
    returns = record.returns.casefold() if record.returns else ""
    factors: dict[str, float | None] = {
        "cost": price,
        "returns": 1.0 if returns and any(token in returns for token in _RETURN_FRIENDLY) else None,
        "evidence": 1.0 if verdict.verified else (0.5 if verdict.compliant else 0.2),
    }
    if record.material:
        factors["material"] = 1.0
    return factors


@dataclass(frozen=True)
class Evaluated:
    """One shortlisted record, judged and scored, with the arithmetic kept."""

    record: OfferRecord
    cost: DeliveredCost
    verdict: ItemVerdict
    score: Score


class MissionService:
    """A process-local store of live missions. Restarting the process restarts the store."""

    def __init__(self, config: RankingConfig | None = None) -> None:
        self._missions: dict[str, Mission] = {}
        self._lock = threading.RLock()
        self._config = config or load_ranking()

    # -- lifecycle ------------------------------------------------------------------------

    def create(self, text: str, *, now: datetime | None = None) -> Mission:
        moment = now or utcnow()
        brief = parse_brief(text)
        clarification = clarify(brief)
        mission_id = new_id("mission")
        mission = Mission(
            mission_id=mission_id,
            text=text,
            brief=brief,
            clarification=clarification,
            book=RequirementBook(mission_id),
            stage="clarify" if len(clarification) else "ready",
            created_at=moment,
        )
        mission.book.record(_board(brief), note="version 1 from the request")
        with self._lock:
            self._missions[mission_id] = mission
        return mission

    def get(self, mission_id: str) -> Mission:
        with self._lock:
            mission = self._missions.get(mission_id)
        if mission is None:
            raise MissionError(f"no mission {mission_id!r}")
        return mission

    def answer(self, mission_id: str, answers: list[dict[str, Any]], *, today: date | None = None) -> Mission:
        mission = self.get(mission_id)
        parsed: list[Answer] = []
        for row in answers:
            kind = cast(AnswerKind, row.get("kind") or "answer")
            parsed.append(
                Answer(question_id=str(row["question_id"]), value=str(row.get("value") or ""), kind=kind)
            )
        try:
            outcome = record_answers(mission.brief, mission.clarification, parsed, today=today)
        except ClarificationError as exc:
            raise MissionStageError(str(exc)) from exc
        with self._lock:
            mission.book.revise(_with_audience(outcome.criteria, mission.brief), note="answers recorded")
            mission.stage = "ready"
            mission.updated_at = utcnow()
        return mission

    def revise_requirements(
        self, mission_id: str, changes: list[dict[str, Any]], *, now: datetime | None = None
    ) -> dict[str, object]:
        """One refine from the market screen: a new version, then only the stages it invalidates."""
        mission = self.get(mission_id)
        current = mission.book.current()
        if current is None:  # pragma: no cover - a mission always records version 1
            raise MissionStageError("the requirement board has no version")
        if not changes:
            raise MissionStageError("a refine needs at least one change")
        updated = list(current.criteria)
        for change in changes:
            field = str(change.get("field") or "").strip()
            value = str(change.get("value") or "").strip()
            if not value:
                raise MissionStageError(f"a new {field or 'requirement'} needs a value")
            updated = [item for item in updated if item.field != field]
            updated.append(_refined_criterion(field, value, current.criteria))
        updated = _with_audience(updated, mission.brief)
        candidate = RequirementVersion(
            mission_id=mission.mission_id, version=current.version + 1, criteria=updated
        )
        preview = plan_rerun(current, candidate)
        if not preview.stages:
            raise MissionStageError("that change leaves the requirements as they are")
        moment = now or utcnow()
        with self._lock:
            version, plan = mission.book.revise(updated, note="requirements refined from the market overview")
            mission.updated_at = utcnow()
        reran = False
        if plan.covers(MissionStage.RESEARCHING):
            self.research(mission_id, now=moment)
            reran = True
        run = mission.run
        return {
            "mission": self.mission_payload(mission),
            "requirement_version": version.version,
            "run_requirement_version": run.overview.requirement_version if run is not None else None,
            "rerun": {
                "from": plan.from_stage.value,
                "stages": [stage.value for stage in plan.stages],
                "changed": list(plan.changed_fields),
                "reason": plan.reason,
                "research_rerun": reran,
            },
        }

    # -- the stages the screens drive -------------------------------------------------------

    def research(self, mission_id: str, *, now: datetime | None = None) -> Mission:
        mission = self.get(mission_id)
        current = mission.book.current()
        if current is None:  # pragma: no cover
            raise MissionStageError("research needs a requirement version")
        moment = now or utcnow()
        clock = _Clock()
        connectors: list[Connector] = [
            FeedConnector(clock=clock, replay_at=moment),
            ApiConnector(clock=clock, replay_at=moment),
            PageConnector(clock=clock, replay_at=moment),
        ]
        run = run_funnel(
            connectors,
            current.criteria,
            category=mission.brief.category,
            now=moment,
            requirement_version=current.id,
        )
        book = ClaimBook()
        for record in run.filtered.kept:
            book.extend(_claims_for(record))
        with self._lock:
            mission.run = run
            mission.claims = book
            mission.stage = "researched"
            mission.updated_at = utcnow()
        return mission

    def evaluate(self, mission_id: str, *, now: datetime | None = None) -> list[Evaluated]:
        mission = self.get(mission_id)
        run = mission.run
        if run is None:
            raise MissionStageError("the shops have not been read yet")
        moment = now or utcnow()
        kept = {record.record_id: record for record in run.filtered.kept}
        picked = [
            kept[candidate.record_id] for candidate in run.shortlist.candidates if candidate.record_id in kept
        ]
        prices = _price_factors(picked)
        evaluated: list[Evaluated] = []
        for record in picked:
            facts = facts_of(record, on=moment.date())
            facts["identity_confidence"] = 1.0 if record.gtin or record.mpn else 0.75
            cost = from_offer(record, config=self._config, destination=None)
            verdict = evaluate(
                facts,
                mission.criteria,
                config=self._config,
                delivered=cost.as_facts(),
                today=moment.date(),
                category=record.category or mission.brief.category,
            )
            score = score_item(
                record.record_id,
                _ranking_factors(record, verdict, prices.get(record.record_id)),
                config=self._config,
                evidence_confidence=1.0 if verdict.verified else 0.5 if verdict.compliant else 0.2,
            )
            evaluated.append(Evaluated(record=record, cost=cost, verdict=verdict, score=score))
        order = {row.record_id: position for position, row in enumerate(rank(row.score for row in evaluated))}
        return sorted(evaluated, key=lambda row: order[row.record.record_id])

    def results(self, mission_id: str, *, top: int = 10, now: datetime | None = None) -> dict[str, object]:
        mission = self.get(mission_id)
        if mission.run is None:
            raise MissionStageError("the shops have not been read yet")
        rows = self.evaluate(mission_id, now=now)
        return self._results_payload(mission, rows, max(1, min(top, MAX_RESULTS)))

    def act(
        self,
        mission_id: str,
        kind: str,
        params: dict[str, Any] | None = None,
        *,
        now: datetime | None = None,
    ) -> dict[str, object]:
        """One of the brief's nine named actions, ordered by ``agent.actions`` and shaped like results."""
        if kind == "choose":
            return self.choose(mission_id, now=now)
        mission = self.get(mission_id)
        if mission.run is None:
            raise MissionStageError("the shops have not been read yet")
        moment = now or utcnow()
        rows = self.evaluate(mission_id, now=moment)
        outcome = perform(kind, rows, params=params or {}, today=moment.date())
        limit = 3 if kind == "top3" else 10
        ordered = cast(list[Evaluated], list(outcome.rows))
        payload = self._results_payload(mission, ordered, limit)
        payload["action"] = {
            "type": outcome.kind,
            "label": outcome.label,
            "note": outcome.note,
            "moved": outcome.moved,
        }
        return payload

    def _results_payload(self, mission: Mission, rows: list[Evaluated], limit: int) -> dict[str, object]:
        run = mission.run
        if run is None:
            raise MissionStageError("the shops have not been read yet")
        compliant = [row for row in rows if row.verdict.compliant]
        summary = summarise([row.verdict for row in rows])
        current = mission.book.current()
        index = mission.claim_index
        return {
            "mission_id": mission.mission_id,
            "stage": mission.stage,
            "requirement_version": current.version if current else 0,
            "searched": run.records_seen,
            "shortlisted": len(rows),
            "compliant": len(compliant),
            "summary": {
                "compliant": summary.compliant,
                "non_compliant": summary.non_compliant,
                "unverified": summary.unverified,
                "zero_violation": summary.zero_violation,
            },
            "coverage": {
                "note": run.overview.coverage.note,
                "reduced": run.overview.coverage.reduced,
                "asked": list(run.overview.coverage.sources_asked),
                "ok": list(run.overview.coverage.sources_ok),
                "failures": [list(row) for row in run.overview.coverage.failures],
            },
            "items": [self._item_payload(row, index.get(row.record.record_id, {})) for row in rows[:limit]],
            "comparison": [self._comparison_row(row) for row in rows[:limit]],
        }

    def choose(self, mission_id: str, *, limit: int = 3, now: datetime | None = None) -> dict[str, object]:
        mission = self.get(mission_id)
        rows = self.evaluate(mission_id, now=now)
        passes = [row for row in rows if row.verdict.compliant]
        picked: Choice | NoResult
        if passes:
            titles = {row.record.record_id: row.record.title for row in passes}
            choice = choose([row.score for row in passes], config=self._config, titles=titles, limit=limit)
            picked = (
                choice
                if choice is not None
                else no_result([row.verdict for row in rows], gate_names=_GATE_NAMES_BY_NUMBER)
            )
        else:
            picked = no_result([row.verdict for row in rows], gate_names=_GATE_NAMES_BY_NUMBER)
        if isinstance(picked, Choice):
            return {
                "mission_id": mission.mission_id,
                "choice": self._choice_payload(picked, rows),
                "no_result": None,
            }
        return {
            "mission_id": mission.mission_id,
            "choice": None,
            "no_result": {
                "eliminated_by": [list(row) for row in picked.eliminated_by],
                "relaxations": [
                    {"field": row.field, "description": row.description, "would_admit": row.would_admit}
                    for row in picked.relaxations
                ],
                "sentence": picked.sentence,
            },
        }

    def handoff(self, mission_id: str, record_id: str, *, now: datetime | None = None) -> dict[str, object]:
        mission = self.get(mission_id)
        row = next(
            (item for item in self.evaluate(mission_id, now=now) if item.record.record_id == record_id), None
        )
        if row is None:
            raise MissionError(f"{record_id!r} is not a shortlisted option of this mission")
        package: Handoff = handoff(row.record, now=now)
        return {
            "mission_id": mission.mission_id,
            "handoff": {
                "record_id": package.record_id,
                "title": row.record.title,
                "url": package.url,
                "ready": package.ready,
                "link": {
                    "url": package.link.url,
                    "exact": package.link.exact,
                    "variant": dict(package.link.variant),
                    "note": package.link.note,
                },
                "refresh": {
                    "state": package.refresh.state.value,
                    "label": package.refresh.label,
                    "can_claim_live": package.refresh.can_claim_live,
                    "checked_at": package.refresh.checked_at.isoformat(),
                    "price_age_minutes": package.refresh.price_age_minutes,
                    "sentence": package.refresh.sentence,
                },
                "notice": package.notice,
                "warnings": list(package.warnings),
            },
            "verdict": _verdict_payload(row.verdict),
        }

    def claim(self, mission_id: str, claim_id: str) -> dict[str, object]:
        mission = self.get(mission_id)
        found = next((claim for claim in mission.claims.claims if claim.id == claim_id), None)
        if found is None:
            raise MissionError(f"no claim {claim_id!r} on this mission")
        return {
            "claim_id": found.id,
            "attribute": found.attribute,
            "value": str(found.value),
            "unit": found.unit,
            "evidence_class": found.evidence_class.value,
            "status": found.status.value,
            "confidence": found.confidence,
            "observed_at": found.observed_at.isoformat(),
            "source_uri": found.source_uri,
            "subject_id": found.subject_id,
        }

    def evidence(self, mission_id: str, record_id: str) -> dict[str, object]:
        mission = self.get(mission_id)
        row = next(
            (item for item in self.evaluate(mission_id) if item.record.record_id == record_id), None
        )
        if row is None:
            raise MissionError(f"{record_id!r} is not a shortlisted option of this mission")
        now = utcnow()
        index = mission.claim_index.get(record_id, {})
        freshness = {
            name: {
                "label": Freshness.of(name, row.record.observed_at, now=now).label,
                "sentence": Freshness.of(name, row.record.observed_at, now=now).sentence(),
            }
            for name in ("price", "availability")
        }
        return {
            "mission_id": mission.mission_id,
            "record_id": record_id,
            "title": row.record.title,
            "source_id": row.record.source_id,
            "url": row.record.url,
            "claims": [
                {**self.claim(mission_id, claim_id), "attribute_name": attribute}
                for attribute, claim_id in sorted(index.items())
            ],
            "freshness": freshness,
            "verdict": _verdict_payload(row.verdict),
        }

    # -- payloads --------------------------------------------------------------------------

    def mission_payload(self, mission: Mission) -> dict[str, object]:
        current = mission.book.current()
        return {
            "mission_id": mission.mission_id,
            "stage": mission.stage,
            "text": mission.text,
            "brief": mission.brief.model_dump(mode="json"),
            "questions": cast(list[object], mission.clarification.payload()["questions"]),
            "requirement_version": current.version if current else 0,
            "criteria": [
                {"field": item.field, "rule": _criterion_text(item), "priority": item.priority.value}
                for item in (current.criteria if current else [])
            ],
            "created_at": mission.created_at.isoformat(),
        }

    def overview_payload(self, mission_id: str) -> dict[str, object]:
        mission = self.get(mission_id)
        if mission.run is None:
            raise MissionStageError("the shops have not been read yet")
        overview = mission.run.overview
        return {
            "mission_id": mission.mission_id,
            "label": overview.label,
            "variants": overview.variants,
            "offers": overview.offers,
            "duplicates": overview.duplicates,
            "sources": overview.sources,
            "brands": overview.brands,
            "window_hours": overview.window_hours,
            "prices": [
                {
                    "currency": price.currency,
                    "variants": price.variants,
                    "lowest": str(price.lowest),
                    "p10": str(price.p10),
                    "p25": str(price.p25),
                    "median": str(price.median),
                    "p75": str(price.p75),
                    "p90": str(price.p90),
                    "highest": str(price.highest),
                }
                for price in overview.prices
            ],
            "missing": [
                {"field": rate.field, "rate": round(rate.rate, 3), "label": rate.label}
                for rate in overview.missing
            ],
            "availability": dict(overview.availability),
            "tradeoffs": [
                {
                    "field": row.field,
                    "rule": row.rule,
                    "without": row.without,
                    "with": row.with_criterion,
                    "unknown": row.unknown,
                    "lost": row.lost,
                    "median_delta": str(row.median_delta) if row.median_delta is not None else None,
                    "label": row.label,
                }
                for row in overview.tradeoffs
            ],
            "coverage": {
                "note": overview.coverage.note,
                "reduced": overview.coverage.reduced,
                "asked": list(overview.coverage.sources_asked),
                "ok": list(overview.coverage.sources_ok),
                "failures": [list(row) for row in overview.coverage.failures],
            },
            "sufficient": overview.sufficient,
            "refusal": overview.refusal,
            "reasons": list(overview.reasons),
            "digest": overview.digest,
            "requirement_version": overview.requirement_version,
            "config_version": overview.config_version,
        }

    def _item_payload(self, row: Evaluated, claims: dict[str, str]) -> dict[str, object]:
        record = row.record
        return {
            "record_id": record.record_id,
            "title": record.title,
            "brand": record.brand,
            "source_id": record.source_id,
            "url": record.url,
            "image_url": record.image_url,
            "size": record.size,
            "colour": record.colour,
            "material": record.material,
            "availability": record.availability,
            "returns": record.returns,
            "price": _money(record.price.amount, record.price.currency),
            "list_price": _money(record.list_price.amount, record.list_price.currency)
            if record.list_price is not None
            else None,
            "delivered": _cost_payload(row.cost),
            "verdict": _verdict_payload(row.verdict),
            "score": _score_payload(row.score),
            "claims": claims,
            "outcome": row.verdict.outcome.value,
        }

    def _comparison_row(self, row: Evaluated) -> dict[str, object]:
        record = row.record
        return {
            "record_id": record.record_id,
            "title": record.title,
            "brand": record.brand,
            "price": str(record.price.amount),
            "currency": record.price.currency,
            "delivered_total": str(row.cost.total.amount) if row.cost.total is not None else None,
            "delivered_label": row.cost.label,
            "outcome": row.verdict.outcome.value,
            "score": str(row.score.score),
            "size": record.size,
            "colour": record.colour,
            "returns": record.returns,
            "unknown_fields": list(row.verdict.unknown_fields),
        }

    def _choice_payload(self, choice: Choice, rows: list[Evaluated]) -> dict[str, object]:
        by_id = {row.record.record_id: row for row in rows}
        picked = by_id.get(choice.record_id)
        return {
            "record_id": choice.record_id,
            "label": choice.label,
            "title": picked.record.title if picked else choice.label,
            "url": picked.record.url if picked else None,
            "score": str(choice.score),
            "reasons": list(choice.reasons),
            "trade_off": choice.trade_off,
            "uncertainty": choice.uncertainty,
            "sentence": choice.sentence(),
            "alternatives": [
                {
                    "record_id": row.record_id,
                    "title": by_id[row.record_id].record.title if row.record_id in by_id else row.record_id,
                    "score": str(row.score),
                    "why_not": row.why_not,
                }
                for row in choice.alternatives
            ],
            "rivals_note": None
            if choice.alternatives
            else (
                "No other option met every stated rule, so this pick has no close rival; the "
                "options list shows what each other one missed."
            ),
        }


__all__ = [
    "MAX_RESULTS",
    "Evaluated",
    "Mission",
    "MissionError",
    "MissionService",
    "MissionStageError",
]
