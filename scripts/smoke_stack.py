"""One-command full-stack smoke test.

Boots the API (:8000) and the built web app (:3000), then proves the Week 1–2
wiring end to end: CORS, cookie authentication, routing preview, persisted
tickets, and one KB paste ingest + hybrid search.

Every ticket / route / KB endpoint now requires a session (httpOnly
`td_session` cookie or a Bearer token), so this run **creates a throwaway
organization** in the database configured by `.env`:

    org   "Smoke Stack <epoch>"
    owner "smoke-stack+<epoch>@triagedesk.test"

Like `backend/scripts/smoke.py`, that row persists. Delete it afterwards if you
care:

    DELETE FROM organizations WHERE slug LIKE 'smoke-stack-%';

The script force-kills whatever listens on :3000/:8000 before and after the run,
so do not run it while other servers on those ports matter. It expects
`backend/.venv` and runs `npm run start`, so `npm run build` in `frontend/` must
be current.

Run from the repo root:

    backend\\.venv\\Scripts\\python.exe scripts\\smoke_stack.py
"""

from __future__ import annotations

import re
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO / "backend"
FRONTEND_DIR = REPO / "frontend"
VENV_PY = BACKEND_DIR / ".venv" / "Scripts" / "python.exe"

BACKEND = "http://127.0.0.1:8000"
FRONTEND = "http://127.0.0.1:3000"
WEB_ORIGIN = "http://localhost:3000"

PASSWORD = "smoke-stack-password"


def pids_on(port: int) -> list[int]:
    out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True, check=False).stdout
    pids: set[int] = set()
    for line in out.splitlines():
        if "LISTENING" not in line:
            continue
        match = re.search(r":(\d+)\s+\S+\s+LISTENING\s+(\d+)", line)
        if match and int(match.group(1)) == port:
            pids.add(int(match.group(2)))
    return sorted(pids)


def free_port(port: int, label: str) -> None:
    for pid in pids_on(port):
        print(f"  freeing {label} :{port} (pid {pid})")
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, check=False
        )
    time.sleep(0.8)


def wait_for(url: str, timeout: float) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if httpx.get(url, timeout=2.0).status_code < 500:
                return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def payload(response: httpx.Response) -> dict:
    try:
        body = response.json()
    except Exception:
        return {}
    return body if isinstance(body, dict) else {}


def main() -> int:
    if not VENV_PY.exists():
        print(f"missing venv python: {VENV_PY}")
        return 1

    print("cleanup")
    free_port(3000, "web")
    free_port(8000, "api")

    api = subprocess.Popen(
        [str(VENV_PY), "-m", "uvicorn", "app.main:app", "--port", "8000", "--log-level", "warning"],
        cwd=BACKEND_DIR,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    web = subprocess.Popen(
        "npm run start",
        cwd=FRONTEND_DIR,
        shell=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    try:
        if not wait_for(f"{BACKEND}/api/v1/health", 45):
            print("FAIL api did not start")
            return 1
        print("api  :8000 up")

        if not wait_for(f"{FRONTEND}/", 90):
            print("FAIL web did not start (did you run `npm run build`?)")
            return 1
        print("web  :3000 up")

        page = httpx.get(f"{FRONTEND}/", timeout=30.0)
        login_page = httpx.get(f"{FRONTEND}/login", timeout=30.0)

        stamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S")

        # Cookie jar persists between calls, which is exactly what the browser does.
        with httpx.Client(base_url=BACKEND, timeout=60.0) as client:
            preflight = client.request(
                "OPTIONS",
                "/api/v1/route/preview",
                headers={
                    "Origin": WEB_ORIGIN,
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "content-type",
                },
            )

            registered = client.post(
                "/api/v1/auth/register",
                json={
                    "org_name": f"Smoke Stack {stamp}",
                    "email": f"smoke-stack+{stamp}@triagedesk.test",
                    "password": PASSWORD,
                    "name": "Smoke Stack Owner",
                },
            )
            print("POST /api/v1/auth/register  ->", registered.status_code)
            if registered.status_code != 201:
                print(registered.text)
                return 1

            me = client.get("/api/v1/me")
            me_body = payload(me)
            print(
                "GET  /api/v1/me             ->",
                me.status_code,
                {
                    "email": me_body.get("user", {}).get("email"),
                    "role": me_body.get("user", {}).get("role"),
                    "org": me_body.get("org", {}).get("slug"),
                },
            )

            routed = client.post(
                "/api/v1/route/preview",
                headers={"Origin": WEB_ORIGIN},
                json={"subject": "Charged twice", "body": "Two charges on my invoice"},
            )
            routed_body = payload(routed)
            print("POST /api/v1/route/preview  ->", routed.status_code, routed_body.get("team"))

            created = client.post(
                "/api/v1/tickets",
                json={
                    "subject": "Smoke stack ticket",
                    "body": "Created by scripts/smoke_stack.py through the cookie session.",
                    "channel": "web",
                },
            )
            created_body = payload(created)
            print(
                "POST /api/v1/tickets        ->",
                created.status_code,
                created_body.get("status"),
            )

            listing = client.get("/api/v1/tickets")
            listed = listing.json() if listing.status_code == 200 else []
            listed_ids = {row.get("id") for row in listed if isinstance(row, dict)}
            print(
                "GET  /api/v1/tickets        ->",
                listing.status_code,
                f"{len(listed)} ticket(s)",
            )

            # Week 3: `/route/preview` above is stateless by design, so this is
            # the call that actually writes a `routing_decisions` row.
            created_id = created_body.get("id")
            ticket_route = client.post(f"/api/v1/tickets/{created_id}/route")
            ticket_route_body = payload(ticket_route)
            print(
                "POST /tickets/{id}/route    ->",
                ticket_route.status_code,
                ticket_route_body.get("decision"),
                ticket_route_body.get("team"),
            )

            # Week 4: an org with an empty knowledge base must refuse, not
            # hallucinate. This assertion holds for every provider because the
            # pipeline short-circuits before the generator is ever called.
            empty_kb = client.post(f"/api/v1/tickets/{created_id}/suggestions", json={})
            empty_kb_body = payload(empty_kb)
            print(
                "POST /tickets/{id}/suggestions (empty KB) ->",
                empty_kb.status_code,
                empty_kb_body.get("status"),
                f"answer={empty_kb_body.get('answer')!r}",
            )

            # Week 2: one paste ingest + one hybrid search through the same
            # owner cookie session. Both persist rows in the configured DB.
            kb_ingest = client.post(
                "/api/v1/kb/documents",
                json={
                    "title": "Smoke stack refund policy",
                    "content": (
                        "# Refunds\n\nDuplicate charges are refunded within three "
                        "business days once the billing team confirms the duplicate "
                        "payment. Contact billing with the invoice number.\n"
                    ),
                    "product": "smoke",
                    "locale": "en",
                },
            )
            kb_ingest_body = payload(kb_ingest)
            print(
                "POST /api/v1/kb/documents   ->",
                kb_ingest.status_code,
                f"{kb_ingest_body.get('chunk_count')} chunk(s)",
            )

            kb_search = client.post(
                "/api/v1/kb/search",
                json={"query": "duplicate charge refund", "top_k": 5},
            )
            kb_hits = (
                kb_search.json() if kb_search.status_code == 200 else []
            )
            if not isinstance(kb_hits, list):
                kb_hits = []
            print(
                "POST /api/v1/kb/search      ->",
                kb_search.status_code,
                f"{len(kb_hits)} hit(s)",
            )

            # Week 4: with the KB populated the pipeline can actually answer. The
            # status is provider-dependent — the fake generator is canned, so the
            # honest assertion is that the endpoint persists a suggestion and the
            # ticket detail carries both drafts. A refusal is a legitimate
            # outcome, so it must not fail the run.
            kb_suggestion = client.post(f"/api/v1/tickets/{created_id}/suggestions", json={})
            kb_suggestion_body = payload(kb_suggestion)
            print(
                "POST /tickets/{id}/suggestions (with KB) ->",
                kb_suggestion.status_code,
                kb_suggestion_body.get("status"),
            )

            detail = client.get(f"/api/v1/tickets/{created_id}")
            detail_body = payload(detail)
            detail_suggestions = detail_body.get("suggestions") or []
            print(
                "GET  /tickets/{id}          ->",
                detail.status_code,
                f"{len(detail_suggestions)} suggestion(s)",
            )

            # Week 3: the ticket routed above wrote a routing decision, so the
            # analytics endpoint must see exactly one decision in this org.
            analytics = client.get("/api/v1/analytics/routing")
            analytics_body = payload(analytics)
            analytics_bands = analytics_body.get("bands") or {}
            print(
                "GET  /api/v1/analytics/routing ->",
                analytics.status_code,
                f"{analytics_body.get('total')} decision(s)",
                analytics_bands,
            )

            logged_out = client.post("/api/v1/auth/logout")
            after_logout = client.get("/api/v1/me")
            print(
                "POST /auth/logout, GET /me  ->",
                logged_out.status_code,
                after_logout.status_code,
            )

        checks = {
            "page renders": page.status_code == 200 and "TriageDesk" in page.text,
            "login page renders": login_page.status_code == 200
            and "Sign in" in login_page.text
            and "TriageDesk" in login_page.text,
            "api url baked into bundle": any(
                "localhost:8000" in chunk.read_text(encoding="utf-8", errors="ignore")
                for chunk in (FRONTEND_DIR / ".next" / "static" / "chunks").rglob("*.js")
            ),
            "CORS allows web origin": preflight.headers.get("access-control-allow-origin")
            == WEB_ORIGIN,
            "register creates a session": registered.status_code == 201
            and me.status_code == 200
            and me_body.get("user", {}).get("role") == "owner",
            "routing returns billing": routed.status_code == 200
            and routed_body.get("team") == "billing",
            "ticket created and listed": created.status_code == 201
            and created_body.get("id") in listed_ids,
            "ticket routes into a band": ticket_route.status_code == 200
            and ticket_route_body.get("decision") in {"auto", "review", "human"},
            "kb ingest creates chunks": kb_ingest.status_code in (200, 201)
            and kb_ingest_body.get("chunk_count", 0) >= 1
            and kb_ingest_body.get("status") == "ready",
            "kb search returns hits": kb_search.status_code == 200
            and len(kb_hits) >= 1,
            "empty KB refuses to answer": empty_kb.status_code == 201
            and empty_kb_body.get("status") == "escalated"
            and empty_kb_body.get("answer") is None,
            "suggestion generation returns a row": kb_suggestion.status_code == 201
            and kb_suggestion_body.get("status")
            in {"pending", "escalated", "rejected", "accepted"},
            "ticket detail carries suggestions": detail.status_code == 200
            and len(detail_suggestions) >= 2,
            "analytics sees the routing decision": analytics.status_code == 200
            and analytics_body.get("total") == 1
            and sum(analytics_bands.values()) == 1,
            "logout clears the session": logged_out.status_code == 204
            and after_logout.status_code == 401,
        }

        for label, ok in checks.items():
            print(f"  {'OK  ' if ok else 'FAIL'} {label}")
        print(f"  routing detail: {routed_body}")

        ok = all(checks.values())
        print(
            f"  created org smoke-stack-... ({stamp}) - safe to delete "
            "(DELETE FROM organizations WHERE slug LIKE 'smoke-stack-%';)"
        )
        print("STACK_OK" if ok else "STACK_FAIL")
        return 0 if ok else 1
    finally:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(web.pid)], capture_output=True, check=False)
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(api.pid)], capture_output=True, check=False)
        time.sleep(0.5)
        free_port(3000, "web")
        free_port(8000, "api")


if __name__ == "__main__":
    sys.exit(main())
