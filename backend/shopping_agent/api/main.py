"""FastAPI application factory.

``create_app()`` is the only entry point; ``/healthz`` answers without touching
the database so a container health check cannot be blocked by a cold migration.

The mission routes are the API the PWA reads. They are thin: every rule lives
in the engine modules, and every error is the same ``{error:{code,message,hint}}``
shape so the page can print the hint next to the field that caused it.
"""

from __future__ import annotations

import mimetypes
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, cast

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from shopping_agent import __version__
from shopping_agent.api.missions import MissionError, MissionService, MissionStageError
from shopping_agent.db.base import database_url, make_engine
from shopping_agent.db.tables import Base
from shopping_agent.models.entities import PassportFact
from shopping_agent.passport.consent import ConsentError, ConsentLedger
from shopping_agent.passport.export_delete import PassportService
from shopping_agent.passport.store import ConsentRequired, PassportError, PassportStore

FRONTEND = Path(__file__).resolve().parents[1] / "static"
mimetypes.add_type("application/manifest+json", ".webmanifest")


class MissionCreate(BaseModel):
    text: str = Field(min_length=3, max_length=2000)


class AnswerRow(BaseModel):
    question_id: str
    value: str = ""
    kind: Literal["answer", "not_sure", "decide_for_me"] = "answer"


class AnswersBody(BaseModel):
    answers: list[AnswerRow] = Field(default_factory=list)


class ActionBody(BaseModel):
    type: Literal["choose", "top3", "top10", "cheaper"]
    record_id: str | None = None


class RequirementChange(BaseModel):
    """One line the market screen changed: which rule, and the new value."""

    field: Literal["price", "size", "material", "delivery_date"]
    value: str = Field(min_length=1, max_length=80)


class RequirementsBody(BaseModel):
    changes: list[RequirementChange] = Field(default_factory=list)


class PassportFactRow(BaseModel):
    type: str = Field(min_length=1, max_length=40)
    value: str = Field(min_length=1, max_length=120)
    unit: str | None = Field(default=None, max_length=20)
    consent_scope: Literal["shopping", "personalisation", "analytics"] = "shopping"
    source: Literal["user", "derived"] = "user"
    explicit_permission: bool = False


class PassportBody(BaseModel):
    user_id: str = Field(min_length=3, max_length=64)
    grant_scopes: list[Literal["shopping", "personalisation", "analytics"]] = Field(default_factory=list)
    revoke_scopes: list[Literal["shopping", "personalisation", "analytics"]] = Field(default_factory=list)
    facts: list[PassportFactRow] = Field(default_factory=list)


def _passport_payload(service: PassportService, user_id: str) -> dict[str, object]:
    """What the passport page shows: the facts, what a mission may use, and what it may not."""
    data = service.data_map(user_id)
    applied = service.store.applied(user_id)
    return {
        "user_id": user_id,
        "scopes": list(service.store.ledger.scopes(user_id)),
        "facts": cast(list[object], data["facts"]),
        "usable_for_shopping": [fact.id for fact in applied.facts],
        "withheld": [{"id": row.fact_id, "reason": row.reason} for row in applied.withheld],
        "derived_copies": cast(list[object], data["derived_copies"]),
    }


class HandoffBody(BaseModel):
    record_id: str | None = None


def _error(status: int, code: str, message: str, hint: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message, "hint": hint}})


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Create the schema when asked to; a production deploy runs migrations."""
    if os.environ.get("SHOPPING_AGENT_AUTO_MIGRATE", "").strip() in {"1", "true", "yes"}:
        engine = make_engine(database_url())
        Base.metadata.create_all(engine)
        engine.dispose()
    yield


def create_app(service: MissionService | None = None) -> FastAPI:
    app = FastAPI(
        title="Shopping Agent API",
        version=__version__,
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    missions = service or MissionService()
    app.state.missions = missions
    passport = PassportService(PassportStore(ConsentLedger()))
    app.state.passport = passport

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok", "version": __version__, "stage": "m8"}

    @app.get("/api/v1/healthz")
    def healthz_v1() -> dict[str, str]:
        return {"status": "ok", "version": __version__, "stage": "m8"}

    @app.post("/api/v1/missions", status_code=201)
    def create_mission(body: MissionCreate) -> Any:
        mission = missions.create(body.text)
        return missions.mission_payload(mission)

    @app.get("/api/v1/missions/{mission_id}")
    def get_mission(mission_id: str) -> Any:
        try:
            return missions.mission_payload(missions.get(mission_id))
        except MissionError as exc:
            return _error(404, "no_mission", "That mission does not exist.", str(exc))

    @app.post("/api/v1/missions/{mission_id}/answers")
    def answer_mission(mission_id: str, body: AnswersBody) -> Any:
        try:
            mission = missions.answer(mission_id, [row.model_dump() for row in body.answers])
            return missions.mission_payload(mission)
        except MissionError as exc:
            return _error(404, "no_mission", "That mission does not exist.", str(exc))
        except MissionStageError as exc:
            return _error(400, "bad_answer", "That answer cannot be applied.", str(exc))

    @app.post("/api/v1/missions/{mission_id}/research")
    def research_mission(mission_id: str) -> Any:
        try:
            missions.research(mission_id)
            return missions.overview_payload(mission_id)
        except MissionError as exc:
            return _error(404, "no_mission", "That mission does not exist.", str(exc))
        except MissionStageError as exc:
            return _error(409, "wrong_stage", "The mission is not ready for that.", str(exc))

    @app.get("/api/v1/missions/{mission_id}/overview")
    def overview(mission_id: str) -> Any:
        try:
            return missions.overview_payload(mission_id)
        except MissionError as exc:
            return _error(404, "no_mission", "That mission does not exist.", str(exc))
        except MissionStageError as exc:
            return _error(409, "wrong_stage", "Research has not run yet.", str(exc))

    @app.get("/api/v1/missions/{mission_id}/results")
    def results(mission_id: str, top: int = Query(default=10, ge=1, le=20)) -> Any:
        try:
            return missions.results(mission_id, top=top)
        except MissionError as exc:
            return _error(404, "no_mission", "That mission does not exist.", str(exc))
        except MissionStageError as exc:
            return _error(409, "wrong_stage", "Research has not run yet.", str(exc))

    @app.post("/api/v1/missions/{mission_id}/actions")
    def act(mission_id: str, body: ActionBody) -> Any:
        try:
            if body.type == "choose":
                return missions.choose(mission_id)
            top = 3 if body.type == "top3" else 10
            ranked = missions.results(mission_id, top=top)
            if body.type == "cheaper":
                items = cast(list[dict[str, Any]], ranked["items"])
                rows = sorted(
                    items,
                    key=lambda row: Decimal(str((row["price"] or {}).get("amount", "0"))),
                )
                return {**ranked, "items": rows}
            return ranked
        except MissionError as exc:
            return _error(404, "no_mission", "That mission does not exist.", str(exc))
        except MissionStageError as exc:
            return _error(409, "wrong_stage", "Research has not run yet.", str(exc))

    @app.post("/api/v1/missions/{mission_id}/handoff")
    def hand_off(mission_id: str, body: HandoffBody) -> Any:
        try:
            record_id = body.record_id
            if record_id is None:
                decided = missions.choose(mission_id)
                choice = decided.get("choice")
                if not isinstance(choice, dict):
                    return _error(409, "no_result", "No option meets the rules yet.", "Relax one rule first.")
                record_id = str(choice["record_id"])
            return missions.handoff(mission_id, record_id)
        except MissionError as exc:
            return _error(404, "no_option", "That option is not on this mission.", str(exc))
        except MissionStageError as exc:
            return _error(409, "wrong_stage", "Research has not run yet.", str(exc))

    @app.get("/api/v1/missions/{mission_id}/claims/{claim_id}")
    def get_claim(mission_id: str, claim_id: str) -> Any:
        try:
            return missions.claim(mission_id, claim_id)
        except MissionError as exc:
            return _error(404, "no_claim", "That claim is not on this mission.", str(exc))

    @app.get("/api/v1/offers/{record_id}/evidence")
    def get_evidence(record_id: str, mission_id: str = Query(...)) -> Any:
        try:
            return missions.evidence(mission_id, record_id)
        except MissionError as exc:
            return _error(404, "no_option", "That option is not on this mission.", str(exc))
        except MissionStageError as exc:
            return _error(409, "wrong_stage", "Research has not run yet.", str(exc))

    @app.patch("/api/v1/missions/{mission_id}/requirements")
    def refine_requirements(mission_id: str, body: RequirementsBody) -> Any:
        try:
            return missions.revise_requirements(mission_id, [row.model_dump() for row in body.changes])
        except MissionError as exc:
            return _error(404, "no_mission", "That mission does not exist.", str(exc))
        except MissionStageError as exc:
            return _error(400, "bad_requirement", "That change cannot be applied.", str(exc))

    @app.get("/api/v1/passport")
    def read_passport(user_id: str = Query(min_length=3, max_length=64)) -> Any:
        return _passport_payload(passport, user_id)

    @app.get("/api/v1/passport/export")
    def export_passport(user_id: str = Query(min_length=3, max_length=64)) -> Any:
        return passport.export(user_id)

    @app.put("/api/v1/passport")
    def write_passport(body: PassportBody) -> Any:
        for scope in body.grant_scopes:
            try:
                passport.store.ledger.grant(body.user_id, scope)
            except ConsentError as exc:
                return _error(400, "bad_scope", "That permission does not exist.", str(exc))
        for scope in body.revoke_scopes:
            try:
                passport.store.ledger.revoke(body.user_id, scope)
            except ConsentError as exc:
                return _error(400, "bad_scope", "That permission is not in force.", str(exc))
        for row in body.facts:
            try:
                passport.store.add(PassportFact(user_id=body.user_id, **row.model_dump()))
            except ConsentRequired as exc:
                return _error(403, "consent_required", "Your passport needs your permission first.", str(exc))
            except PassportError as exc:
                return _error(400, "bad_fact", "That fact cannot be stored.", str(exc))
        return _passport_payload(passport, body.user_id)

    @app.delete("/api/v1/passport")
    def delete_passport(user_id: str = Query(min_length=3, max_length=64)) -> Any:
        return passport.delete(user_id).as_dict()

    @app.exception_handler(Exception)
    async def unhandled(_request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "internal_error",
                    "message": "The request could not be completed.",
                    "hint": type(exc).__name__,
                }
            },
        )

    if FRONTEND.is_dir():
        app.mount("/", StaticFiles(directory=FRONTEND, html=True), name="app")

    return app


app = create_app()
