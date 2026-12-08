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
import re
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


def test_bridge_and_http_answer_the_same_refine_and_passport() -> None:
    http = TestClient(create_app())
    created = http.post("/api/v1/missions", json={"text": REQUEST}).json()
    mission_id = created["mission_id"]
    http.post(
        f"/api/v1/missions/{mission_id}/answers",
        json={"answers": [_answer(row) for row in created["questions"]]},
    )
    http.post(f"/api/v1/missions/{mission_id}/research")
    over_http = http.patch(
        f"/api/v1/missions/{mission_id}/requirements", json={"changes": [{"field": "price", "value": "150"}]}
    ).json()

    bridge.reset()
    seen = _bridge("POST", "/api/v1/missions", {"text": REQUEST})["body"]
    mirror_id = seen["mission_id"]
    answers = [_answer(row) for row in seen["questions"]]
    _bridge("POST", f"/api/v1/missions/{mirror_id}/answers", {"answers": answers})
    _bridge("POST", f"/api/v1/missions/{mirror_id}/research")
    over_bridge = _bridge(
        "PATCH", f"/api/v1/missions/{mirror_id}/requirements", {"changes": [{"field": "price", "value": "150"}]}
    )["body"]

    assert sorted(over_bridge) == sorted(over_http)
    assert over_bridge["requirement_version"] == over_http["requirement_version"]
    assert over_bridge["rerun"] == over_http["rerun"]
    assert over_bridge["mission"]["criteria"] == over_http["mission"]["criteria"]

    passport_body = {
        "user_id": "usr_ana",
        "grant_scopes": ["shopping"],
        "facts": [{"type": "measurement", "value": "chest 92", "unit": "cm"}],
    }

    def shape(payload: dict[str, Any]) -> dict[str, Any]:
        """The same answer with the generated ids taken out: two stores mint different ones."""
        return {
            **{key: value for key, value in payload.items() if key not in {"facts", "usable_for_shopping"}},
            "facts": sorted(
                (row["type"], row["scope"], row["id"].split("_")[0]) for row in payload.get("facts", [])
            ),
            "usable": len(payload.get("usable_for_shopping", [])),
        }

    http_put = http.put("/api/v1/passport", json=passport_body).json()
    bridge.reset()
    assert shape(_bridge("PUT", "/api/v1/passport", passport_body)["body"]) == shape(http_put)
    assert shape(_bridge("GET", "/api/v1/passport", None, {"user_id": "usr_ana"})["body"]) == shape(
        http.get("/api/v1/passport", params={"user_id": "usr_ana"}).json()
    )
    http_delete = http.delete("/api/v1/passport", params={"user_id": "usr_ana"}).json()
    bridge_delete = _bridge("DELETE", "/api/v1/passport", None, {"user_id": "usr_ana"})["body"]
    assert sorted(bridge_delete) == sorted(http_delete)
    assert bridge_delete["facts_deleted"] == http_delete["facts_deleted"]
    assert bridge_delete["already_deleted"] == http_delete["already_deleted"]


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
    ]
    for path in required:
        assert any(name == path or name.startswith(path + "/") for name in names), (
            f"{path} is not in the demo bundle"
        )
    assert not any("__pycache__" in name or name.endswith(".pyc") for name in names)
    assert not any(name.startswith("shopping_agent/static/") for name in names), (
        "the client's shell is copied into demo/dist, not bundled into the engine zip"
    )


def test_the_demo_shell_points_at_a_bundle_it_ships() -> None:
    backend = Path(__file__).resolve().parents[1]
    dist = backend / "demo" / "dist"
    shell = dist / "index.html"
    if not shell.exists():
        import pytest

        pytest.skip("demo bundle not built — run `python demo/build.py`")
    html = shell.read_text(encoding="utf-8")
    assets = re.findall(r'(?:src|href)="(/assets/[^"]+)"', html)
    assert assets, "the demo shell loads no hashed bundle — the demo would render nothing"
    for asset in assets:
        assert (dist / asset.lstrip("/")).is_file(), f"{asset} is referenced but not in demo/dist"
