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
