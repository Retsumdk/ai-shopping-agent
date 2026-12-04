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
- `backend/shopping_agent/connectors` — the connector contract, three fixture sources, certification and the PoC kit
- `backend/shopping_agent/normalize` — units, currency, sizes, colours, materials, category playbooks, offer identity
- `backend/shopping_agent/funnel` — query plan, config-budgeted retrieval, deterministic prefilter, shortlist
- `backend/shopping_agent/market` — market overview computed from stored offers (counts, quantiles, missing rates, trade-offs)
- `backend/shopping_agent/enrich` — page parsing (JSON-LD, microdata, DOM), size-chart OCR with validation, vision kept to style, proposition-based review claims
- `backend/shopping_agent/evidence` — observations to claims, the DOC-04 §3 resolution table, precedence, freshness and the claim checker
- `backend/shopping_agent/ranking` — the seven hard gates in DOC-04 order, weighted utility with a declared missing-data policy, delivered cost with honest components, "choose for me", and a replayable ranking record
- `backend/shopping_agent/selection.py` — one criterion judged against one set of facts (PASS / FAIL / UNKNOWN)
- `backend/shopping_agent/agent` — intake, clarification and versioned requirements
- `backend/shopping_agent/passport` — consented profile facts, export and delete
- `backend/shopping_agent/api` — FastAPI app, `/healthz`, versioned routes under `/api/v1`
- `backend/migrations` — Alembic; the migration is the schema
- `docs/` — architecture, connector and data-source notes

## Status

Milestones 1–7 are complete: canonical model and schema, the connector contract with three fixture
sources and certification, normalisation and offer identity, intake/clarification/requirements and
the consented profile store, the funnel with its market overview, the enrichment and evidence
engine — page parsing, size-chart OCR with validation, review propositions, the claim resolution
table and a checker that refuses a sentence no current claim backs — and the ranking engine: seven
hard gates in DOC-04 order, weighted utility with a declared missing-data policy, delivered cost
whose unknown components are never zero-filled, "choose for me" with its trade-off, and a
config-digested ranking record that replays bit-for-bit. The app shell follows in the next
milestones. Data access rights are a separate,
client-funded decision — see `docs/DATA-SOURCES.md` when it lands.
