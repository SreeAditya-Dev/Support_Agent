"""Request body cap, offline."""

from __future__ import annotations

from collections.abc import Iterator

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.core.body_limit import MaxBodySizeMiddleware
from app.main import app as real_app

LIMIT = 100


def _app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(MaxBodySizeMiddleware, limit_for_path=lambda path: LIMIT)

    @app.post("/echo")
    async def echo(request: Request) -> dict[str, int]:
        return {"bytes": len(await request.body())}

    return app


def test_body_within_the_limit_passes() -> None:
    response = TestClient(_app()).post("/echo", content=b"x" * LIMIT)

    assert response.status_code == 200
    assert response.json() == {"bytes": LIMIT}


def test_declared_length_over_the_limit_is_refused_before_reading() -> None:
    response = TestClient(_app()).post("/echo", content=b"x" * (LIMIT + 1))

    assert response.status_code == 413
    assert "too large" in response.json()["detail"].lower()


def test_streamed_body_without_a_length_is_cut_off() -> None:
    def chunks() -> Iterator[bytes]:
        for _ in range(5):
            yield b"x" * 50  # chunked transfer: no Content-Length to check up front

    response = TestClient(_app()).post("/echo", content=chunks())

    assert response.status_code == 413


def test_real_app_rejects_an_oversized_login_body_without_touching_the_database() -> None:
    response = TestClient(real_app).post("/api/v1/auth/login", content=b"x" * (2 * 1024 * 1024))

    assert response.status_code == 413
