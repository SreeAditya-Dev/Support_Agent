"""Live smoke test: boot uvicorn, hit the real HTTP surface, shut down.

Runs against the database in `.env`, so unlike the pytest suite it *persists*
what it creates. It registers a throwaway organization (`Smoke Test <epoch>`)
with its owner, exercises the authenticated flow, then logs out. Delete the org
afterwards if you care about the row:

    DELETE FROM organizations WHERE slug LIKE 'smoke-test-%';

    cd backend
    .\\.venv\\Scripts\\python.exe scripts\\smoke.py
"""

from __future__ import annotations

import subprocess
import sys
import time
from datetime import UTC, datetime

import httpx

BASE = "http://127.0.0.1:8123"
PASSWORD = "smoke-test-password"


def main() -> int:
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--port",
            "8123",
            "--log-level",
            "warning",
        ],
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

        stamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
        email = f"smoke+{stamp}@triagedesk.test"

        with httpx.Client(base_url=BASE, timeout=60.0) as client:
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

            # ---- auth: register an org (owner) and prove the cookie works ----
            registered = client.post(
                "/api/v1/auth/register",
                json={
                    "org_name": f"Smoke Test {stamp}",
                    "email": email,
                    "password": PASSWORD,
                    "name": "Smoke Owner",
                },
            )
            print("POST /api/v1/auth/register  ->", registered.status_code)
            if registered.status_code != 201:
                print(registered.text)
                return 1
            me = client.get("/api/v1/me")
            print(
                "GET  /api/v1/me             ->",
                me.status_code,
                {
                    "email": me.json()["user"]["email"],
                    "role": me.json()["user"]["role"],
                    "org": me.json()["org"]["slug"],
                },
            )

            routed = client.post(
                "/api/v1/route/preview",
                json={
                    "subject": "Mera order double charge ho gaya",
                    "body": "I was charged twice for the same invoice, I want a refund",
                },
            )
            print("POST /api/v1/route/preview  ->", routed.status_code, routed.json()["team"])

            ticket = client.post(
                "/api/v1/tickets",
                json={"subject": "App crashes on upload", "body": "Getting a 500 error on upload"},
            )
            print("POST /api/v1/tickets        ->", ticket.status_code, ticket.json()["status"])

            ticket_id = ticket.json()["id"]
            rerouted = client.post(f"/api/v1/tickets/{ticket_id}/route")
            print(
                "POST /tickets/{id}/route    ->",
                rerouted.status_code,
                rerouted.json()["team"],
            )

            patched = client.patch(
                f"/api/v1/tickets/{ticket_id}",
                json={"status": "open", "priority": "high"},
            )
            print(
                "PATCH /tickets/{id}         ->",
                patched.status_code,
                patched.json()["status"],
                patched.json()["priority"],
            )

            reply = client.post(
                f"/api/v1/tickets/{ticket_id}/messages",
                json={"body": "Looking into the upload error."},
            )
            note = client.post(
                f"/api/v1/tickets/{ticket_id}/messages",
                json={"body": "Internal: check the S3 presign policy.", "is_internal": True},
            )
            print(
                "POST /tickets/{id}/messages ->",
                reply.status_code,
                note.status_code,
            )

            listing = client.get("/api/v1/tickets")
            print(
                "GET  /api/v1/tickets        ->",
                listing.status_code,
                f"{len(listing.json())} ticket(s)",
            )

            teams = client.get("/api/v1/teams")
            print(
                "GET  /api/v1/teams          ->",
                teams.status_code,
                f"{len(teams.json())} team(s)",
            )

            kb = client.post(
                "/api/v1/kb/documents",
                json={
                    "title": "Refund policy",
                    "content": (
                        "# Refunds\n\nDuplicate charges are refunded within 5 business days."
                    ),
                    "product": "triagedesk",
                },
            )
            print("POST /api/v1/kb/documents   ->", kb.status_code, kb.json()["chunk_count"])

            upload = client.post(
                "/api/v1/kb/documents/upload",
                files={
                    "file": (
                        "shipping.md",
                        b"# Shipping\n\nOrders ship within two business days.",
                        "text/markdown",
                    )
                },
            )
            print(
                "POST /kb/documents/upload   ->",
                upload.status_code,
                upload.json().get("source_type"),
            )

            listed = client.get("/api/v1/kb/documents")
            print(
                "GET  /api/v1/kb/documents   ->",
                listed.status_code,
                f"{len(listed.json())} document(s)",
            )

            reindexed = client.post(f"/api/v1/kb/documents/{kb.json()['document_id']}/reindex")
            print(
                "POST /kb/documents/{id}/reindex ->",
                reindexed.status_code,
                reindexed.json().get("chunk_count"),
            )

            search = client.post(
                "/api/v1/kb/search",
                json={"query": "duplicate charge refund", "top_k": 3},
            )
            print(
                "POST /api/v1/kb/search      ->",
                search.status_code,
                f"{len(search.json())} hit(s)",
            )

            # ---- logout invalidates the cookie from the client's side ----
            logged_out = client.post("/api/v1/auth/logout")
            after = client.get("/api/v1/me")
            print(
                "POST /auth/logout, GET /me  ->",
                logged_out.status_code,
                after.status_code,
            )
            if after.status_code != 401:
                print("cookie survived logout")
                return 1

        print()
        print(f"created org {email.split('@')[0]} (smoke-test-…) — safe to delete")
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
