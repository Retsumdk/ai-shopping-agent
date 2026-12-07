"""The Shopping Passport over HTTP: consent-gated writes, an export and a deletion (AC-14).

The passport modules were tested in isolation while no client could reach them. These tests drive
the routes the app calls, so "the passport is reachable" is a request that answers rather than a
module that exists: a write without permission is refused, a stored fact comes back with the
consent that allows its use, the export carries the facts and the data map, and deleting removes
both the facts and the record of where they were used.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from shopping_agent.api.main import create_app

USER = "usr_ana"


def client() -> TestClient:
    return TestClient(create_app())


def test_a_passport_write_without_consent_is_refused_and_stores_nothing() -> None:
    with client() as app:
        refused = app.put(
            "/api/v1/passport",
            json={"user_id": USER, "facts": [{"type": "measurement", "value": "chest 92", "unit": "cm"}]},
        )
        assert refused.status_code == 403
        assert refused.json()["error"]["code"] == "consent_required"
        empty = app.get("/api/v1/passport", params={"user_id": USER}).json()
    assert empty["facts"] == []
    assert empty["scopes"] == []


def test_the_passport_is_written_read_exported_and_deleted_from_the_app() -> None:
    with client() as app:
        stored = app.put(
            "/api/v1/passport",
            json={
                "user_id": USER,
                "grant_scopes": ["shopping"],
                "facts": [
                    {"type": "measurement", "value": "chest 92", "unit": "cm"},
                    {"type": "brand_size", "value": "M", "source": "derived", "explicit_permission": True},
                ],
            },
        )
        assert stored.status_code == 200, stored.text
        body = stored.json()
        assert body["scopes"] == ["shopping"]
        assert len(body["facts"]) == 2
        assert len(body["usable_for_shopping"]) == 2

        read = app.get("/api/v1/passport", params={"user_id": USER})
        assert read.status_code == 200
        assert {row["type"] for row in read.json()["facts"]} == {"measurement", "brand_size"}

        export = app.get("/api/v1/passport/export", params={"user_id": USER})
        assert export.status_code == 200
        payload = export.json()
        assert payload["schema"] == "shopping-passport/1"
        assert len(payload["fact_details"]) == 2

        receipt = app.delete("/api/v1/passport", params={"user_id": USER})
        assert receipt.status_code == 200
        assert receipt.json()["facts_deleted"] == 2
        assert receipt.json()["already_deleted"] is False

        after = app.get("/api/v1/passport", params={"user_id": USER}).json()
    assert after["facts"] == []


def test_revoking_a_scope_takes_the_facts_out_of_use_without_deleting_them() -> None:
    with client() as app:
        app.put(
            "/api/v1/passport",
            json={
                "user_id": USER,
                "grant_scopes": ["shopping"],
                "facts": [{"type": "measurement", "value": "chest 92", "unit": "cm"}],
            },
        )
        revoked = app.put("/api/v1/passport", json={"user_id": USER, "facts": [], "revoke_scopes": ["shopping"]})
        assert revoked.status_code == 200
        body = revoked.json()
    assert len(body["facts"]) == 1
    assert body["usable_for_shopping"] == []
    assert body["withheld"][0]["reason"] == "consent revoked or never granted"


def test_a_derived_fact_without_explicit_permission_is_refused_over_http() -> None:
    with client() as app:
        refused = app.put(
            "/api/v1/passport",
            json={
                "user_id": USER,
                "grant_scopes": ["shopping"],
                "facts": [{"type": "preferred_size", "value": "M", "source": "derived"}],
            },
        )
    assert refused.status_code == 403
    assert "explicit permission" in refused.json()["error"]["hint"]


def test_the_passport_routes_are_named_in_the_openapi_document() -> None:
    with client() as app:
        paths = app.get("/api/openapi.json").json()["paths"]
    assert {"/api/v1/passport", "/api/v1/passport/export"} <= set(paths)
    assert {"get", "put", "delete"} <= set(paths["/api/v1/passport"])
