"""Run the opt-in Postgres tests without fighting the shell.

`RUN_DB_TESTS=1` is easy to lose on Windows: `set RUN_DB_TESTS=1 && pytest`
does not carry the variable into the child process, and quoting the PowerShell
one-liner through cmd mangles it. This wrapper sets the variable in-process and
execs pytest, so the invocation is the same in cmd, PowerShell and CI.

Usage (from backend/):
    python scripts/run_db_tests.py                  # the two DB suites
    python scripts/run_db_tests.py -k analytics     # extra pytest args
    python scripts/run_db_tests.py tests/test_kb_db.py
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TARGETS = ["tests/test_analytics_db.py", "tests/test_api_db.py"]


def main(argv: list[str]) -> int:
    os.environ["RUN_DB_TESTS"] = "1"

    # Positional args replace the default targets; everything else is passed
    # through to pytest. Without this, `-k foo` would be read as a target.
    targets = [arg for arg in argv if not arg.startswith("-")]
    extra = [arg for arg in argv if arg.startswith("-")]
    command = [sys.executable, "-m", "pytest", *(targets or DEFAULT_TARGETS), "-q", *extra]

    return subprocess.run(command, cwd=BACKEND_ROOT, env=os.environ.copy()).returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
