#!/usr/bin/env bash
# Start the app, run the browser journey against it, stop it. Exits non-zero on any failure.
set -euo pipefail
cd "$(dirname "$0")/../.."
PORT="${PORT:-8124}"
.venv/bin/python -m uvicorn shopping_agent.api.main:app --host 127.0.0.1 --port "$PORT" > /tmp/shopping-agent-e2e.log 2>&1 &
SERVER=$!
trap 'kill "$SERVER" 2>/dev/null || true' EXIT
for _ in $(seq 1 50); do
  if curl -fsS "http://127.0.0.1:$PORT/healthz" > /dev/null 2>&1; then break; fi
  sleep 0.2
done
if [ -x .venv/bin/python ]; then PYTHON=.venv/bin/python; else PYTHON=python3; fi
"$PYTHON" tests/e2e/primary_journey.py --base "http://127.0.0.1:$PORT"
