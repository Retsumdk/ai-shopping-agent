# Shopping Agent

An AI shopping agent that researches a product brief, shows what the evidence supports and
hands the customer an exact retailer link. This repository holds the backend engine
(`backend/`) and the installable PWA it serves (`backend/shopping_agent/static/`), plus the
design record (`docs/`).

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
open http://localhost:8000/          # the installable app (the API is under /api/v1)
```

## Check it

```bash
cd backend
.venv/bin/ruff check . && .venv/bin/mypy shopping_agent tests && .venv/bin/lint-imports
.venv/bin/python scripts/check_acceptance.py   # every acceptance criterion has a named test
.venv/bin/python -m pytest --cov=shopping_agent
.venv/bin/python -m playwright install chromium   # once
bash tests/e2e/run_e2e.sh
```

`tests/e2e/run_e2e.sh` starts the app on port 8124, walks the primary journey in Chromium, opens the
evidence drawer, reaches the hand-off, finishes the first half again with the keyboard alone, repeats
the journey at 390 px wide, and runs axe on three screens; one serious violation fails it.
To point it at an app already running: `python3 tests/e2e/primary_journey.py --base http://127.0.0.1:8000`.

`tests/e2e/vendor/axe.min.js` is axe-core 4.14.1, MPL-2.0, vendored so the accessibility
check runs without a network. Playwright is in the `dev` extra; install its Chromium once with
`.venv/bin/python -m playwright install chromium`.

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
- `backend/shopping_agent/api` — FastAPI app, `/healthz`, the mission service and the versioned routes under `/api/v1`
- `backend/shopping_agent/handoff` — the final revalidation (how old the price is) and the exact-variant link
- `backend/shopping_agent/static` — the built client the server serves: composer, questions, market, options, choice, evidence drawer, offline shell
- `frontend/` — the client's source: React 18 + TypeScript on Vite, one state machine (`src/flow.ts`), six screens, 22 component tests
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
config-digested ranking record that replays bit-for-bit.

Milestone 8 is complete: the PWA reads one API, every product fact on a card carries the
claim id that backs it, the evidence drawer shows the fact, its freshness and the rules it
was judged against, and the hand-off revalidates the price and says whether the shop link
names the variant. The primary journey runs in a real browser with zero serious axe
violations.

Milestone 9 is complete: the same app runs as a static page with no server. `python demo/build.py`
stages the shipped PWA unchanged plus the Python package and a boot script that starts Pyodide and
answers each `/api/v1` call through `shopping_agent.api.bridge` — the same dispatch table the FastAPI
routes use, with a parity test that holds the two answers equal. The public demo ships as that bundle on
GitHub Pages.

## The client

The app is a React 18 + TypeScript single-page client, built with Vite. Its built output is committed
into `backend/shopping_agent/static`, so the server and the static demo both serve the same files and
neither needs a Node toolchain to run one:

```bash
cd frontend
npm ci
npm run build:app        # typecheck, then build into ../backend/shopping_agent/static
npm test                 # 22 component tests (vitest + Testing Library)
```

`backend/tests/test_a11y.py` loads the served page in Chromium and judges the rendered DOM, so a mount
element that does not exist or a control that is not natively focusable fails the suite.

## Demo

```bash
cd backend
python demo/build.py --serve      # builds demo/dist and serves it on http://127.0.0.1:8130
```

Open the page, describe a request, answer the one or two questions, and walk market → options →
choice. Everything is computed in the browser by the product's own engine; there is no backend and
no sign-in. The CDN copy of Pyodide is fetched on first load, so the very first paint needs a network
connection; afterwards the shell is cached by the service worker. Data access rights are still a separate, client-funded decision — see
`docs/DATA-SOURCES.md` (the ten questions the brief asked, answered against this code).
