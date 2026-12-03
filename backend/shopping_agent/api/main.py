"""FastAPI application factory.

``create_app()`` is the only entry point; ``/healthz`` answers without touching
the database so a container health check cannot be blocked by a cold migration.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from shopping_agent import __version__
from shopping_agent.db.base import database_url, make_engine
from shopping_agent.db.tables import Base


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Create the schema when asked to; a production deploy runs migrations."""
    if os.environ.get("SHOPPING_AGENT_AUTO_MIGRATE", "").strip() in {"1", "true", "yes"}:
        engine = make_engine(database_url())
        Base.metadata.create_all(engine)
        engine.dispose()
    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title="Shopping Agent API",
        version=__version__,
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok", "version": __version__, "stage": "m1"}

    @app.get("/api/v1/healthz")
    def healthz_v1() -> dict[str, str]:
        return {"status": "ok", "version": __version__, "stage": "m1"}

    @app.exception_handler(Exception)
    async def unhandled(_request: Any, exc: Exception) -> JSONResponse:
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

    return app


app = create_app()
