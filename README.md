# Shopping Agent

An AI shopping agent that researches a product brief, shows what the evidence supports and
hands the customer an exact retailer link. This repository holds the backend engine
(`backend/`), the PWA (`frontend/`, from milestone 8) and the design record (`docs/`).

The conversational layer is thin on purpose: the commerce-data library
(`connectors`, `normalize`, `funnel`, `enrich`, `evidence`, `ranking`, `market`) has no
knowledge of the agent or the HTTP API, and a CI contract enforces that.

## Run it

```bash
cd backend
uv venv .venv && uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/alembic upgrade head
.venv/bin/uvicorn shopping_agent.api.main:app --port 8000
curl localhost:8000/healthz
```

## Check it

```bash
cd backend
.venv/bin/ruff check . && .venv/bin/mypy shopping_agent tests && .venv/bin/lint-imports
.venv/bin/python -m pytest --cov=shopping_agent
```

## Layout

- `backend/shopping_agent/models` — canonical entities (product, variant, offer, claim, mission …)
- `backend/shopping_agent/db` — SQLAlchemy tables and engine plumbing (SQLite locally, PostgreSQL-compatible)
- `backend/shopping_agent/api` — FastAPI app, `/healthz`, versioned routes under `/api/v1`
- `backend/migrations` — Alembic; the migration is the schema
- `docs/` — architecture, connector and data-source notes

## Status

Milestone 1 (skeleton, canonical model, migrations, CI, health check) is complete; the connector
layer, evidence engine and ranking follow in later milestones. Data access rights are a separate,
client-funded decision — see `docs/DATA-SOURCES.md` when it lands.
