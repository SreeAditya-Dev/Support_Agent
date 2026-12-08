from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health() -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["app"] == "TriageDesk"


def test_providers_endpoint() -> None:
    response = client.get("/api/v1/providers")
    assert response.status_code == 200
    assert set(response.json()) == {"decision", "embedding", "generation"}


def test_root() -> None:
    assert client.get("/").status_code == 200
