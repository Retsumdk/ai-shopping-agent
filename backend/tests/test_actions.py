"""R9 - the nine named actions exist, and none of them invents a fact to sort by.

The brief names the ways a person may re-order the options after seeing the market (R9). Round 1
found five of them answering 422. These tests check the two halves of the answer: the ordering logic
in ``agent/actions.py`` puts the stated evidence first and the unstated after it, and the API route
answers every one of the nine with the documented shape while the static demo answers identically.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient

from shopping_agent.agent.actions import ActionError, perform
from shopping_agent.api import bridge
from shopping_agent.api.main import create_app
from shopping_agent.connectors.base import OfferRecord
from shopping_agent.models.entities import Compliance
from shopping_agent.models.money import Money
from shopping_agent.ranking.config import load_ranking
from shopping_agent.ranking.score import score_item

COAT = "A warm wool coat for women, size 10, under $400, delivered within 3 weeks"
TODAY = date(2026, 12, 7)


def _record(
    record_id: str, *, brand: str | None, size: str | None, raw: dict[str, Any] | None = None
) -> OfferRecord:
    return OfferRecord(
        record_id=record_id,
        source_id="fixture-feed",
        url=f"https://fixture-feed.example/p/{record_id}",
        title=f"Option {record_id}",
        price=Money(amount=Decimal("100.00"), currency="USD"),
        observed_at=datetime(2026, 12, 7, tzinfo=UTC),
        brand=brand,
        size=size,
        raw=raw or {},
    )


def _row(
    record: OfferRecord,
    *,
    total: str | None = "120.00",
    size_rule: Compliance | None = None,
    score_factors: dict[str, float] | None = None,
) -> SimpleNamespace:
    criteria = [] if size_rule is None else [SimpleNamespace(field="size", compliance=size_rule)]
    score = score_item(
        record.record_id,
        score_factors or {"cost": 0.5, "evidence": 0.8},
        config=load_ranking(),
    )
    cost = SimpleNamespace(
        total=None if total is None else Money(amount=Decimal(total), currency="USD"),
        label="total",
    )
    return SimpleNamespace(
        record=record,
        cost=cost,
        verdict=SimpleNamespace(criteria=criteria),
        score=score,
    )


def _ids(outcome: Any) -> list[str]:
    return [row.record.record_id for row in outcome.rows]


def test_sooner_leads_with_the_stated_delivery_and_never_calls_an_unstated_one_slow() -> None:
    slow = _row(_record("r-slow", brand="A", size="10", raw={"delivery_days": 21}))
    quick = _row(_record("r-quick", brand="A", size="10", raw={"delivery_days": 2}))
    silent = _row(_record("r-silent", brand="A", size="10"))
    outcome = perform("sooner", [slow, silent, quick], today=TODAY)
    assert _ids(outcome) == ["r-quick", "r-slow", "r-silent"]
    assert "2 of 3 options state a delivery time" in outcome.note
    assert "not because they are slow" in outcome.note


def test_quality_reads_review_evidence_and_keeps_an_unreviewed_option_below() -> None:
    reviewed = _row(_record("p-3001", brand="A", size="10"))
    unreviewed = _row(_record("r-none", brand="B", size="10"))
    outcome = perform("quality", [unreviewed, reviewed], today=TODAY)
    assert _ids(outcome)[0] == "p-3001"
    assert "carry at least" in outcome.note


def test_fit_prefers_a_listing_that_confirms_the_size() -> None:
    confirmed = _row(_record("r-fit", brand="A", size="10"), size_rule=Compliance.PASS)
    charted = _row(_record("r-chart", brand="B", size=None))
    charted.record = charted.record.model_copy(update={"chart_image_url": "https://x.example/chart.png"})
    outcome = perform("fit", [charted, confirmed], today=TODAY)
    assert _ids(outcome) == ["r-fit", "r-chart"]
    assert "judged" in outcome.note


def test_brands_gives_every_brand_a_turn_before_a_repeat() -> None:
    rows = [
        _row(_record("r-1", brand="Aldergate", size="10")),
        _row(_record("r-2", brand="Aldergate", size="10")),
        _row(_record("r-3", brand="Northmoor", size="10")),
    ]
    outcome = perform("brands", rows, today=TODAY)
    assert _ids(outcome) == ["r-1", "r-3", "r-2"]
    assert "2 different brands" in outcome.note


def test_cheaper_compares_the_delivered_total_and_leaves_an_unknown_one_out_of_the_ranking() -> None:
    dear = _row(_record("r-dear", brand="A", size="10"), total="300.00")
    cheap = _row(_record("r-cheap", brand="A", size="10"), total="90.00")
    unknown = _row(_record("r-unknown", brand="A", size="10"), total=None)
    outcome = perform("cheaper", [dear, unknown, cheap], today=TODAY)
    assert _ids(outcome) == ["r-cheap", "r-dear", "r-unknown"]
    assert "1 of 3 options do not state tax or shipping" in outcome.note


def test_rerank_needs_a_priority_or_weights_and_refuses_an_unknown_factor() -> None:
    rows = [_row(_record("r-1", brand="A", size="10"))]
    try:
        perform("rerank", rows, today=TODAY)
    except ActionError as exc:
        assert "params.prioritise" in str(exc)
    else:  # pragma: no cover - the refusal is the behaviour under test
        raise AssertionError("a rerank with no priority must be refused")
    try:
        perform("rerank", rows, params={"prioritise": "vibes"}, today=TODAY)
    except ActionError as exc:
        assert "unknown priority" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("an unknown priority must be refused")


def test_rerank_with_weights_re_scores_only_the_factors_an_option_carries() -> None:
    rich = _row(_record("r-rich", brand="A", size="10"), score_factors={"cost": 0.1, "evidence": 0.9})
    lean = _row(_record("r-lean", brand="B", size="10"), score_factors={"cost": 0.9, "evidence": 0.2})
    outcome = perform("rerank", [lean, rich], params={"weights": {"quality": 1}}, today=TODAY)
    assert set(_ids(outcome)) == {"r-rich", "r-lean"}
    assert "carried at least one" in outcome.note


def test_every_named_action_answers_over_http_with_the_documented_shape() -> None:
    with TestClient(create_app()) as app:
        created = app.post("/api/v1/missions", json={"text": COAT}).json()
        mission_id = created["mission_id"]
        app.post(f"/api/v1/missions/{mission_id}/answers", json={"answers": []})
        assert app.post(f"/api/v1/missions/{mission_id}/research").status_code == 200
        for kind, params in (
            ("top10", {}),
            ("top3", {}),
            ("cheaper", {}),
            ("sooner", {}),
            ("quality", {}),
            ("fit", {}),
            ("brands", {}),
            ("rerank", {"prioritise": "delivery"}),
        ):
            answer = app.post(f"/api/v1/missions/{mission_id}/actions", json={"type": kind, "params": params})
            assert answer.status_code == 200, (kind, answer.text)
            body = answer.json()
            assert body["action"]["type"] == kind
            assert body["action"]["note"]
            assert isinstance(body["items"], list)
            for item in body["items"]:
                assert item["record_id"]


def test_an_unrunnable_action_answers_the_documented_error_shape() -> None:
    with TestClient(create_app()) as app:
        created = app.post("/api/v1/missions", json={"text": COAT}).json()
        mission_id = created["mission_id"]
        app.post(f"/api/v1/missions/{mission_id}/answers", json={"answers": []})
        app.post(f"/api/v1/missions/{mission_id}/research")
        answer = app.post(f"/api/v1/missions/{mission_id}/actions", json={"type": "rerank", "params": {}})
    assert answer.status_code == 422
    error = answer.json()["error"]
    assert error["code"] == "bad_action"
    assert error["hint"]


def test_the_static_demo_answers_a_re_order_exactly_as_the_server_does() -> None:
    with TestClient(create_app()) as http:
        created = http.post("/api/v1/missions", json={"text": COAT}).json()
        mission_id = created["mission_id"]
        http.post(f"/api/v1/missions/{mission_id}/answers", json={"answers": []})
        http.post(f"/api/v1/missions/{mission_id}/research")
        over_http = http.post(
            f"/api/v1/missions/{mission_id}/actions", json={"type": "quality", "params": {}}
        ).json()

    bridge.reset()
    created = bridge.answer(json.dumps({"method": "POST", "path": "/api/v1/missions", "body": {"text": COAT}}))
    mission = json.loads(created)["body"]
    bridge_id = mission["mission_id"]
    bridge.answer(
        json.dumps({"method": "POST", "path": f"/api/v1/missions/{bridge_id}/answers", "body": {"answers": []}})
    )
    bridge.answer(json.dumps({"method": "POST", "path": f"/api/v1/missions/{bridge_id}/research"}))
    over_bridge = json.loads(
        bridge.answer(
            json.dumps(
                {
                    "method": "POST",
                    "path": f"/api/v1/missions/{bridge_id}/actions",
                    "body": {"type": "quality", "params": {}},
                }
            )
        )
    )["body"]

    assert over_bridge["action"] == over_http["action"]
    assert [item["record_id"] for item in over_bridge["items"]] == [
        item["record_id"] for item in over_http["items"]
    ]
    assert over_bridge["compliant"] == over_http["compliant"]
