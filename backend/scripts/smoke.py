"""Live smoke test: boot uvicorn, hit the real HTTP surface, shut down."""

from __future__ import annotations

import subprocess
import sys
import time

import httpx

BASE = "http://127.0.0.1:8123"


def main() -> int:
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--port", "8123", "--log-level", "warning"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        deadline = time.time() + 25
        while time.time() < deadline:
            try:
                httpx.get(f"{BASE}/api/v1/health", timeout=1.0)
                break
            except Exception:
                time.sleep(0.4)
        else:
            print("server did not start")
            return 1

        with httpx.Client(base_url=BASE, timeout=30.0) as client:
            print("GET  /                      ->", client.get("/").json())
            print("GET  /api/v1/health         ->", client.get("/api/v1/health").json())
            print("GET  /api/v1/providers      ->", client.get("/api/v1/providers").json())

            infra_response = client.get("/api/v1/health/infra")
            infra = infra_response.json()
            print(
                "GET  /api/v1/health/infra   ->",
                infra_response.status_code,
                {
                    "database": infra["database"].get("ok"),
                    "pgvector": infra["database"].get("pgvector"),
                    "db_ms": infra["database"].get("latency_ms"),
                    "cache": infra["cache"].get("ok"),
                    "cache_ms": infra["cache"].get("latency_ms"),
                },
            )

            routed = client.post(
                "/api/v1/route/preview",
                json={
                    "subject": "Mera order double charge ho gaya",
                    "body": "I was charged twice for the same invoice, I want a refund",
                },
            )
            print("POST /api/v1/route/preview  ->", routed.status_code, routed.json())

            ticket = client.post(
                "/api/v1/tickets",
                json={"subject": "App crashes on upload", "body": "Getting a 500 error on upload"},
            )
            print("POST /api/v1/tickets        ->", ticket.status_code, ticket.json()["status"])

            ticket_id = ticket.json()["id"]
            rerouted = client.post(f"/api/v1/tickets/{ticket_id}/route")
            print("POST /tickets/{id}/route    ->", rerouted.status_code, rerouted.json()["team"])

            kb = client.post(
                "/api/v1/kb/documents",
                json={
                    "title": "Refund policy",
                    "content": "# Refunds\n\nDuplicate charges are refunded within 5 business days.",
                },
            )
            print("POST /api/v1/kb/documents   ->", kb.status_code, kb.json())

            search = client.post(
                "/api/v1/kb/search",
                json={"query": "duplicate charge refund", "top_k": 3},
            )
            hits = search.json()
            print("POST /api/v1/kb/search      ->", search.status_code, f"{len(hits)} hit(s)")

        print("SMOKE_OK")
        return 0
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()


if __name__ == "__main__":
    raise SystemExit(main())
