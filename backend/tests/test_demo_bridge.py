"""The static demo answers exactly as the server does.

The public demo has no HTTP server: it runs this package in the browser and hands
each request to ``shopping_agent.api.bridge``, which routes through the same
``dispatch`` table the FastAPI handlers use. Two answers that drift would mean the
page a stranger clicks is not the product the tests prove, so this file drives one
journey twice — once over HTTP, once through the bridge — and compares the results.

It also checks that the bundle the demo ships is complete: every module the engine
imports and every data file it reads is inside ``demo/dist/py.zip``.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from shopping_agent.api import bridge
from shopping_agent.api.main import create_app

REQUEST = "a lightweight rain shell for city cycling, size L, under 180 dollars"


def _answer(row: dict[str, Any]) -> dict[str, Any]:
    """Answer a question the way a person would: the first real option, or decide for me."""
    if row.get("decide_for_me"):
        return {"question_id": row["id"], "value": "", "kind": "decide_for_me"}
    options = row.get("options") or []
    if options:
        return {"question_id": row["id"], "value": options[0]["value"], "kind": "answer"}
    return {"question_id": row["id"], "value": "", "kind": "not_sure"}


def _journey(client: TestClient) -> dict[str, Any]:
    created = client.post("/api/v1/missions", json={"text": REQUEST})
    assert created.status_code == 201
    mission = created.json()
    mission_id = mission["mission_id"]
    if mission["questions"]:
        answers = [_answer(row) for row in mission["questions"]]
        answered = client.post(f"/api/v1/missions/{mission_id}/answers", json={"answers": answers})
        assert answered.status_code == 200
    researched = client.post(f"/api/v1/missions/{mission_id}/research")
    assert researched.status_code == 200
    chosen = client.post(f"/api/v1/missions/{mission_id}/actions", json={"type": "choose"})
    assert chosen.status_code == 200
    choice = chosen.json()["choice"]
    assert choice is not None
    handed = client.post(f"/api/v1/missions/{mission_id}/handoff", json={"record_id": choice["record_id"]})
    assert handed.status_code == 200
    return {
        "overview_keys": sorted(researched.json()),
        "choice_keys": sorted(choice),
        "choice_title": choice["title"],
        "choice_record": choice["record_id"],
        "handoff_keys": sorted(handed.json()),
        "handoff_warnings": handed.json().get("warnings"),
        "choice_reasons": choice.get("reasons"),
    }


def _bridge(
    method: str, path: str, body: dict[str, Any] | None = None, query: dict[str, str] | None = None
) -> Any:
    answer = json.loads(
        bridge.answer(json.dumps({"method": method, "path": path, "body": body or {}, "query": query or {}}))
    )
    return answer


def test_bridge_and_http_reach_the_same_choice() -> None:
    over_http = _journey(TestClient(create_app()))

    bridge.reset()
    created = _bridge("POST", "/api/v1/missions", {"text": REQUEST})
    assert created["status"] == 201
    mission = created["body"]
    mission_id = mission["mission_id"]
    if mission["questions"]:
        answers = [_answer(row) for row in mission["questions"]]
        answered = _bridge("POST", f"/api/v1/missions/{mission_id}/answers", {"answers": answers})
        assert answered["status"] == 200
    researched = _bridge("POST", f"/api/v1/missions/{mission_id}/research")
    assert researched["status"] == 200
    chosen = _bridge("POST", f"/api/v1/missions/{mission_id}/actions", {"type": "choose"})
    assert chosen["status"] == 200
    choice = chosen["body"]["choice"]
    assert choice is not None
    handed = _bridge("POST", f"/api/v1/missions/{mission_id}/handoff", {"record_id": choice["record_id"]})
    assert handed["status"] == 200
    over_bridge = {
        "overview_keys": sorted(researched["body"]),
        "choice_keys": sorted(choice),
        "choice_title": choice["title"],
        "choice_record": choice["record_id"],
        "handoff_keys": sorted(handed["body"]),
        "handoff_warnings": handed["body"].get("warnings"),
        "choice_reasons": choice.get("reasons"),
    }

    assert over_bridge == over_http


def test_bridge_answers_the_same_errors() -> None:
    assert _bridge("GET", "/api/v1/missions/nope")["status"] == 404
    assert _bridge("GET", "/api/v1/missions/nope/overview")["status"] == 404
    assert _bridge("POST", "/api/v1/missions", {"text": "hi"})["status"] == 422
    assert _bridge("GET", "/api/v1/nothing")["status"] == 404
    assert _bridge("GET", "/healthz")["status"] == 200


def test_the_demo_bundle_carries_the_engine_it_imports() -> None:
    backend = Path(__file__).resolve().parents[1]
    bundle = backend / "demo" / "dist" / "py.zip"
    if not bundle.exists():
        import pytest

        pytest.skip("demo bundle not built — run `python demo/build.py`")
    with zipfile.ZipFile(bundle) as archive:
        names = set(archive.namelist())
    required = [
        "shopping_agent/api/bridge.py",
        "shopping_agent/api/dispatch.py",
        "shopping_agent/api/missions.py",
        "shopping_agent/agent/intake.py",
        "shopping_agent/connectors/fixture_page.py",
        "shopping_agent/ranking/config.py",
        "shopping_agent/data/fixtures",
        "shopping_agent/static/app.js",
    ]
    for path in required:
        assert any(name == path or name.startswith(path + "/") for name in names), (
            f"{path} is not in the demo bundle"
        )
    assert not any("__pycache__" in name or name.endswith(".pyc") for name in names)
