"""One router table for the mission API, with no web framework in it.

The FastAPI handlers and the browser demo both need the same answers, and two
copies of that logic would drift the moment a rule changed. This module holds
the routing and the error shape only: every decision is still made by
``MissionService``, which is the engine.

``tests/test_demo_bridge.py`` drives the same journey through FastAPI and
through :func:`dispatch` and asserts the two JSON bodies are identical, so the
static demo cannot answer differently from the server it stands in for.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from ..models.entities import PassportFact
from ..passport.consent import ConsentError, ConsentLedger
from ..passport.export_delete import PassportService
from ..passport.store import ConsentRequired, PassportError, PassportStore
from .missions import MissionError, MissionService, MissionStageError

PREFIX = "/api/v1"

_MISSION = re.compile(r"^/api/v1/missions/(?P<mission>[A-Za-z0-9_-]+)$")
_ANSWERS = re.compile(r"^/api/v1/missions/(?P<mission>[A-Za-z0-9_-]+)/answers$")
_RESEARCH = re.compile(r"^/api/v1/missions/(?P<mission>[A-Za-z0-9_-]+)/research$")
_OVERVIEW = re.compile(r"^/api/v1/missions/(?P<mission>[A-Za-z0-9_-]+)/overview$")
_RESULTS = re.compile(r"^/api/v1/missions/(?P<mission>[A-Za-z0-9_-]+)/results$")
_ACTIONS = re.compile(r"^/api/v1/missions/(?P<mission>[A-Za-z0-9_-]+)/actions$")
_HANDOFF = re.compile(r"^/api/v1/missions/(?P<mission>[A-Za-z0-9_-]+)/handoff$")
_CLAIM = re.compile(r"^/api/v1/missions/(?P<mission>[A-Za-z0-9_-]+)/claims/(?P<claim>[A-Za-z0-9_-]+)$")
_EVIDENCE = re.compile(r"^/api/v1/offers/(?P<record>[A-Za-z0-9_-]+)/evidence$")
_REQUIREMENTS = re.compile(r"^/api/v1/missions/(?P<mission>[A-Za-z0-9_-]+)/requirements$")

_PASSPORT: PassportService | None = None


def passport_service() -> PassportService:
    """One passport service for the life of the process (or the page), as the server keeps one."""
    global _PASSPORT
    if _PASSPORT is None:
        _PASSPORT = PassportService(PassportStore(ConsentLedger()))
    return _PASSPORT


def forget_passport() -> None:
    """Drop every stored fact — tests and the page's *start again* use this."""
    global _PASSPORT
    _PASSPORT = None


def _passport_payload(service: PassportService, user_id: str) -> dict[str, Any]:
    """The facts, what a search may use, and what it may not."""
    data = service.data_map(user_id)
    applied = service.store.applied(user_id)
    return {
        "user_id": user_id,
        "scopes": list(service.store.ledger.scopes(user_id)),
        "facts": data["facts"],
        "usable_for_shopping": [fact.id for fact in applied.facts],
        "withheld": [{"id": row.fact_id, "reason": row.reason} for row in applied.withheld],
        "derived_copies": data["derived_copies"],
    }


def error(status: int, code: str, message: str, hint: str) -> tuple[int, dict[str, Any]]:
    """The one error shape the page knows how to print."""
    return status, {"error": {"code": code, "message": message, "hint": hint}}


def _top(query: dict[str, str]) -> int:
    raw = query.get("top", "10")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return 10
    return min(20, max(1, value))


def _rows(body: dict[str, Any]) -> list[dict[str, Any]]:
    rows = body.get("answers") or []
    if not isinstance(rows, list):
        raise MissionStageError("answers must be a list")
    out: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            raise MissionStageError("each answer must be an object")
        out.append(
            {
                "question_id": str(row.get("question_id", "")),
                "value": str(row.get("value", "")),
                "kind": str(row.get("kind", "answer")),
            }
        )
    return out


def dispatch(
    service: MissionService,
    method: str,
    path: str,
    query: dict[str, str] | None = None,
    body: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    """Answer one request exactly as the HTTP routes do.

    ``path`` is the part after the host (``/api/v1/...``); ``query`` and ``body``
    are already parsed, so this function can be called from a server, a test or
    a browser with the same result.
    """
    method = method.upper()
    query = query or {}
    body = body or {}

    if path in {"/healthz", f"{PREFIX}/healthz"}:
        return 200, {"status": "ok", "stage": "demo"}

    try:
        if method == "POST" and path == f"{PREFIX}/missions":
            text = str(body.get("text", ""))
            if not 3 <= len(text) <= 2000:
                return error(
                    422,
                    "bad_text",
                    "Describe what you need in a few words.",
                    "Between 3 and 2000 characters.",
                )
            mission = service.create(text)
            return 201, service.mission_payload(mission)

        match = _MISSION.match(path)
        if match:
            if method != "GET":
                return error(405, "method", "That address does not take that request.", "GET only.")
            return 200, service.mission_payload(service.get(match["mission"]))

        match = _ANSWERS.match(path)
        if match:
            if method != "POST":
                return error(405, "method", "That address does not take that request.", "POST only.")
            mission = service.answer(match["mission"], _rows(body))
            return 200, service.mission_payload(mission)

        match = _RESEARCH.match(path)
        if match:
            if method != "POST":
                return error(405, "method", "That address does not take that request.", "POST only.")
            service.research(match["mission"])
            return 200, service.overview_payload(match["mission"])

        match = _OVERVIEW.match(path)
        if match:
            return 200, service.overview_payload(match["mission"])

        match = _RESULTS.match(path)
        if match:
            return 200, service.results(match["mission"], top=_top(query))

        match = _ACTIONS.match(path)
        if match:
            if method != "POST":
                return error(405, "method", "That address does not take that request.", "POST only.")
            kind = str(body.get("type", "choose"))
            mission_id = match["mission"]
            if kind == "choose":
                return 200, service.choose(mission_id)
            top = 3 if kind == "top3" else 10
            ranked = service.results(mission_id, top=top)
            if kind == "cheaper":
                raw = ranked.get("items")
                items: list[dict[str, Any]] = (
                    [row for row in raw if isinstance(row, dict)] if isinstance(raw, list) else []
                )
                rows = sorted(items, key=lambda row: Decimal(str((row.get("price") or {}).get("amount", "0"))))
                return 200, {**ranked, "items": rows}
            return 200, ranked

        match = _HANDOFF.match(path)
        if match:
            if method != "POST":
                return error(405, "method", "That address does not take that request.", "POST only.")
            record_id = body.get("record_id")
            if record_id is None:
                decided = service.choose(match["mission"])
                choice = decided.get("choice")
                if not isinstance(choice, dict):
                    return error(409, "no_result", "No option meets the rules yet.", "Relax one rule first.")
                record_id = str(choice["record_id"])
            return 200, service.handoff(match["mission"], str(record_id))

        match = _CLAIM.match(path)
        if match:
            return 200, service.claim(match["mission"], match["claim"])

        match = _EVIDENCE.match(path)
        if match:
            mission_id = query.get("mission_id", "")
            if not mission_id:
                return error(400, "no_mission", "Which mission is this option from?", "Pass mission_id.")
            return 200, service.evidence(mission_id, match["record"])

        match = _REQUIREMENTS.match(path)
        if match:
            if method != "PATCH":
                return error(405, "method", "That address does not take that request.", "PATCH only.")
            raw = body.get("changes") or []
            if not isinstance(raw, list):
                return error(400, "bad_requirement", "That change cannot be applied.", "changes must be a list")
            changes = [
                {"field": str(row.get("field", "")), "value": str(row.get("value", ""))}
                for row in raw
                if isinstance(row, dict)
            ]
            try:
                return 200, service.revise_requirements(match["mission"], changes)
            except MissionStageError as exc:
                return error(400, "bad_requirement", "That change cannot be applied.", str(exc))

        if path == f"{PREFIX}/passport":
            user_id = str(query.get("user_id") or body.get("user_id") or "").strip()
            if len(user_id) < 3:
                return error(400, "no_user", "Which passport is this?", "Pass user_id.")
            passport = passport_service()
            if method == "GET":
                return 200, _passport_payload(passport, user_id)
            if method == "DELETE":
                return 200, passport.delete(user_id).as_dict()
            if method != "PUT":
                return error(405, "method", "That address does not take that request.", "GET, PUT or DELETE.")
            scopes = body.get("grant_scopes") or []
            if not isinstance(scopes, list):
                return error(400, "bad_scope", "Those permissions cannot be read.", "grant_scopes must be a list.")
            for scope in scopes:
                try:
                    passport.store.ledger.grant(user_id, str(scope))
                except ConsentError as exc:
                    return error(400, "bad_scope", "That permission does not exist.", str(exc))
            facts = body.get("facts") or []
            if not isinstance(facts, list):
                return error(400, "bad_fact", "Those facts cannot be read.", "facts must be a list.")
            for row in facts:
                if not isinstance(row, dict):
                    continue
                try:
                    passport.store.add(
                        PassportFact(
                            user_id=user_id,
                            type=str(row.get("type", "")),
                            value=str(row.get("value", "")),
                            unit=str(row["unit"]) if row.get("unit") else None,
                            consent_scope=str(row.get("consent_scope") or "shopping"),
                            source=str(row.get("source") or "user"),  # type: ignore[arg-type]
                            explicit_permission=bool(row.get("explicit_permission")),
                        )
                    )
                except ConsentRequired as exc:
                    return error(403, "consent_required", "Your passport needs your permission first.", str(exc))
                except PassportError as exc:
                    return error(400, "bad_fact", "That fact cannot be stored.", str(exc))
                except ValueError as exc:
                    return error(400, "bad_fact", "That fact cannot be stored.", str(exc))
            return 200, _passport_payload(passport, user_id)

        if path == f"{PREFIX}/passport/export":
            user_id = str(query.get("user_id") or "").strip()
            if len(user_id) < 3:
                return error(400, "no_user", "Which passport is this?", "Pass user_id.")
            return 200, passport_service().export(user_id)

    except MissionError as exc:
        return error(404, "no_mission", "That mission does not exist.", str(exc))
    except MissionStageError as exc:
        return error(409, "wrong_stage", "The mission is not ready for that.", str(exc))

    return error(404, "no_route", "That address is not part of this API.", f"{method} {path}")
