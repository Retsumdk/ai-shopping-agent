"""The app answers its health probes without a database, so a cold start is visible."""

from __future__ import annotations

from fastapi.testclient import TestClient

from shopping_agent import __version__
from shopping_agent.api.main import create_app


def test_healthz_is_ok_without_a_database() -> None:
    with TestClient(create_app()) as client:
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__, "stage": "m8"}


def test_versioned_healthz_is_ok() -> None:
    with TestClient(create_app()) as client:
        assert client.get("/api/v1/healthz").status_code == 200


def test_openapi_is_served_under_the_api_prefix() -> None:
    with TestClient(create_app()) as client:
        schema = client.get("/api/openapi.json")
    assert schema.status_code == 200
    assert schema.json()["info"]["title"] == "Shopping Agent API"


def test_unknown_route_is_a_404_not_a_crash() -> None:
    with TestClient(create_app()) as client:
        assert client.get("/api/v1/nonexistent").status_code == 404
