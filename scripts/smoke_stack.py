"""One-command full-stack smoke test.

Boots the API (:8000) and the built web app (:3000), asserts the wiring, then
frees both ports. Requires `npm run build` in `frontend/` at least once.

Run from the repo root:

    backend\\.venv\\Scripts\\python.exe scripts\\smoke_stack.py
"""

from __future__ import annotations

import re
import subprocess
import sys
import time
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO / "backend"
FRONTEND_DIR = REPO / "frontend"
VENV_PY = BACKEND_DIR / ".venv" / "Scripts" / "python.exe"

BACKEND = "http://127.0.0.1:8000"
FRONTEND = "http://127.0.0.1:3000"
WEB_ORIGIN = "http://localhost:3000"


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
        preflight = httpx.request(
            "OPTIONS",
            f"{BACKEND}/api/v1/route/preview",
            headers={
                "Origin": WEB_ORIGIN,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
            timeout=15.0,
        )
        routed = httpx.post(
            f"{BACKEND}/api/v1/route/preview",
            headers={"Origin": WEB_ORIGIN},
            json={"subject": "Charged twice", "body": "Two charges on my invoice"},
            timeout=15.0,
        ).json()

        checks = {
            "page renders": page.status_code == 200 and "TriageDesk" in page.text,
            "intake form present": "New ticket" in page.text,
            "api url baked into bundle": "localhost:8000" in page.text
            or any(
                "localhost:8000" in chunk.read_text(encoding="utf-8", errors="ignore")
                for chunk in (FRONTEND_DIR / ".next" / "static" / "chunks" / "app").glob("page-*.js")
            ),
            "CORS allows web origin": preflight.headers.get("access-control-allow-origin")
            == WEB_ORIGIN,
            "routing returns billing": routed.get("team") == "billing",
        }

        for label, ok in checks.items():
            print(f"  {'OK  ' if ok else 'FAIL'} {label}")
        print(f"  routing detail: {routed}")

        ok = all(checks.values())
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
