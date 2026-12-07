"""M8 — the API the PWA reads: create, clarify, research, results, choose, hand-off.

The point of these tests is not that FastAPI routes exist. It is that the wiring does not invent a
fact on its way to the screen: every figure the page renders has to be reachable in the engine, every
product fact carries the id of the claim that states it, and a delivered total missing its tax stays
missing instead of becoming the sticker price.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from shopping_agent.api.main import create_app

COAT = "A warm wool coat for women, size 10, under $400, delivered within 3 weeks"


def client() -> TestClient:
    return TestClient(create_app())


def researched(app: TestClient) -> dict[str, object]:
    created = app.post("/api/v1/missions", json={"text": COAT})
    assert created.status_code == 201
    mission: dict[str, object] = created.json()
    answered = app.post(f"/api/v1/missions/{mission['mission_id']}/answers", json={"answers": []})
    assert answered.status_code == 200
    overview = app.post(f"/api/v1/missions/{mission['mission_id']}/research")
    assert overview.status_code == 200, overview.text
    return mission


def test_creating_a_mission_returns_the_brief_and_at_most_three_questions() -> None:
    with client() as app:
        body = app.post("/api/v1/missions", json={"text": COAT}).json()
    assert body["stage"] == "clarify"
    assert 0 < len(body["questions"]) <= 3
    assert body["brief"]["category"] == "coat"
    assert body["brief"]["budget"]["maximum"] == "400.00"
    assert body["requirement_version"] == 1
    assert any(rule["field"] == "category" for rule in body["criteria"])


def test_decide_for_me_is_recorded_as_a_delegated_rule_with_its_default() -> None:
    with client() as app:
        mission = app.post("/api/v1/missions", json={"text": COAT}).json()
        question = mission["questions"][0]
        answered = app.post(
            f"/api/v1/missions/{mission['mission_id']}/answers",
            json={"answers": [{"question_id": question["id"], "kind": "decide_for_me"}]},
        )
    assert answered.status_code == 200
    body = answered.json()
    assert body["stage"] == "ready"
    assert body["requirement_version"] == 2
    assert any(rule["priority"] == "delegated" for rule in body["criteria"])


def test_research_reads_all_three_fixture_shops_and_describes_the_market() -> None:
    with client() as app:
        mission = researched(app)
        overview = app.get(f"/api/v1/missions/{mission['mission_id']}/overview").json()
    coverage = overview["coverage"]
    assert sorted(coverage["asked"]) == ["fixture-api", "fixture-feed", "fixture-page"]
    assert coverage["failures"] == []
    assert overview["offers"] > 0 and overview["variants"] > 0
    assert overview["offers"] >= overview["variants"]
    assert overview["digest"]
    assert overview["prices"], "a market with offers must publish at least one price summary"


def test_every_product_fact_on_a_card_carries_its_claim_id() -> None:
    with client() as app:
        mission = researched(app)
        results = app.get(f"/api/v1/missions/{mission['mission_id']}/results?top=5").json()
    assert results["items"], "the coat mission must produce options"
    for item in results["items"]:
        claims = item["claims"]
        assert set(claims) >= {"price", "title", "availability"}
        assert all(claim.startswith("clm_") for claim in claims.values())
        assert item["delivered"]["total"] is not None or item["delivered"]["incomplete"] is True


def test_a_delivered_total_never_quietly_becomes_the_sticker_price() -> None:
    with client() as app:
        mission = researched(app)
        results = app.get(f"/api/v1/missions/{mission['mission_id']}/results?top=10").json()
    incomplete = [item for item in results["items"] if item["delivered"]["incomplete"]]
    assert incomplete, "fixture shops omit tax or shipping, so at least one total must be incomplete"
    for item in incomplete:
        assert item["delivered"]["total"] is None
        assert item["delivered"]["label"] and item["delivered"]["note"]


def test_choose_for_me_names_a_trade_off_uncertainty_and_its_rivals() -> None:
    with client() as app:
        mission = researched(app)
        decided = app.post(f"/api/v1/missions/{mission['mission_id']}/actions", json={"type": "choose"})
    assert decided.status_code == 200, decided.text
    body = decided.json()
    assert body["choice"] is not None, body.get("no_result")
    choice = body["choice"]
    assert choice["reasons"]
    assert choice["trade_off"]
    assert choice["uncertainty"]
    assert choice["alternatives"] or choice["rivals_note"], "a pick must name its rivals or say why it has none"


def test_handoff_revalidates_and_says_whether_the_link_names_the_variant() -> None:
    with client() as app:
        mission = researched(app)
        decided = app.post(f"/api/v1/missions/{mission['mission_id']}/actions", json={"type": "choose"}).json()
        record_id = decided["choice"]["record_id"]
        body = app.post(
            f"/api/v1/missions/{mission['mission_id']}/handoff", json={"record_id": record_id}
        ).json()
    package = body["handoff"]
    assert package["refresh"]["state"] in {"current", "needs_refresh"}
    assert package["refresh"]["checked_at"]
    assert package["url"].startswith("https://")
    assert isinstance(package["link"]["exact"], bool)
    exact_and_current = package["link"]["exact"] and package["refresh"]["state"] == "current"
    assert package["warnings"] == ([] if exact_and_current else package["warnings"])
    assert package["refresh"]["can_claim_live"] is (package["refresh"]["state"] == "current")


def test_evidence_answers_with_the_claim_and_its_freshness() -> None:
    with client() as app:
        mission = researched(app)
        results = app.get(f"/api/v1/missions/{mission['mission_id']}/results?top=1").json()
        item = results["items"][0]
        body = app.get(
            f"/api/v1/offers/{item['record_id']}/evidence",
            params={"mission_id": mission["mission_id"]},
        ).json()
    assert body["claims"]
    assert body["freshness"]["price"]["label"] in {"Current", "Refresh needed"}
    assert body["verdict"]["outcome"] in {"compliant", "unverified", "non_compliant"}


def test_a_missing_mission_is_a_404_in_the_documented_error_shape() -> None:
    with client() as app:
        response = app.get("/api/v1/missions/mis_does_not_exist")
    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "no_mission"
    assert set(error) == {"code", "message", "hint"}


def test_the_app_shell_and_the_pwa_manifest_are_served() -> None:
    with client() as app:
        page = app.get("/")
        manifest = app.get("/manifest.webmanifest")
        worker = app.get("/sw.js")
    assert page.status_code == 200
    assert "Shopping Agent" in page.text
    assert manifest.json()["display"] == "standalone"
    assert any(icon["sizes"] == "512x512" for icon in manifest.json()["icons"])
    assert worker.status_code == 200


def test_refining_a_requirement_from_the_market_screen_makes_a_new_version_and_rereads_the_shops() -> None:
    with client() as app:
        mission = researched(app)
        mission_id = mission["mission_id"]
        before = app.get(f"/api/v1/missions/{mission_id}").json()["requirement_version"]
        first_overview = app.get(f"/api/v1/missions/{mission_id}/overview").json()
        refined = app.patch(
            f"/api/v1/missions/{mission_id}/requirements",
            json={"changes": [{"field": "price", "value": "250"}]},
        )
        assert refined.status_code == 200, refined.text
        body = refined.json()
        overview = app.get(f"/api/v1/missions/{mission_id}/overview").json()

    assert body["requirement_version"] == before + 1
    assert body["rerun"]["research_rerun"] is True
    assert "price" in body["rerun"]["changed"]
    assert body["rerun"]["from"] == "researching"
    assert any(rule["field"] == "price" and "250" in rule["rule"] for rule in body["mission"]["criteria"])
    assert overview["requirement_version"] != first_overview["requirement_version"]
    assert overview["requirement_version"] == body["run_requirement_version"]


def test_a_refine_that_changes_nothing_is_refused_instead_of_recording_an_empty_version() -> None:
    with client() as app:
        mission = researched(app)
        mission_id = mission["mission_id"]
        first = app.patch(
            f"/api/v1/missions/{mission_id}/requirements",
            json={"changes": [{"field": "size", "value": "M"}]},
        )
        assert first.status_code == 200, first.text
        again = app.patch(
            f"/api/v1/missions/{mission_id}/requirements",
            json={"changes": [{"field": "size", "value": "M"}]},
        )

    assert again.status_code == 400
    assert again.json()["error"]["code"] == "bad_requirement"


def test_a_material_refine_keeps_the_read_shops_and_only_reruns_the_later_stages() -> None:
    with client() as app:
        mission = researched(app)
        mission_id = mission["mission_id"]
        refined = app.patch(
            f"/api/v1/missions/{mission_id}/requirements",
            json={"changes": [{"field": "material", "value": "Cashmere"}]},
        )
        assert refined.status_code == 200, refined.text
        body = refined.json()
        results = app.get(f"/api/v1/missions/{mission_id}/results").json()

    assert body["rerun"]["research_rerun"] is False
    assert body["rerun"]["from"] == "deep_analysis"
    rules = body["mission"]["criteria"]
    assert any(rule["field"] == "material" and "cashmere" in rule["rule"].lower() for rule in rules)
    assert results["requirement_version"] == body["requirement_version"]


BRIEF_EXAMPLE = (
    "I need a black winter coat. I'm 5'3\", usually size S/M, want something warm but not bulky, "
    "preferably wool, below the knee, under $200, and delivered to Washington, DC within one week."
)


def test_the_briefs_own_example_reaches_a_recommendation_without_raw_scores() -> None:
    with client() as app:
        mission = app.post("/api/v1/missions", json={"text": BRIEF_EXAMPLE}).json()
        mission_id = mission["mission_id"]
        assert app.post(f"/api/v1/missions/{mission_id}/answers", json={"answers": []}).status_code == 200
        assert app.post(f"/api/v1/missions/{mission_id}/research").status_code == 200
        results = app.get(f"/api/v1/missions/{mission_id}/results").json()
        chosen = app.post(f"/api/v1/missions/{mission_id}/actions", json={"type": "choose"})

    assert chosen.status_code == 200, chosen.text
    body = chosen.json()
    assert results["compliant"] >= 1, "the brief's own example leaves at least one option compliant"
    assert body["choice"] is not None, "Choose for me answers with a pick, not a dead end"
    pick = body["choice"]
    assert pick["reasons"] and pick["trade_off"] and pick["uncertainty"]
    narration = " ".join([*pick["reasons"], pick["trade_off"], pick["uncertainty"], pick["sentence"]])
    assert "config digest" not in narration
    assert "score 0." not in narration
    assert "uncertainty penalty" not in narration
