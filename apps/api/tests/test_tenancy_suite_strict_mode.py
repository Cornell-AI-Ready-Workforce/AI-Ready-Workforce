"""The Postgres tenancy/RLS suite must not report a false green in CI.

Its session fixtures pytest.skip when Postgres is unreachable — convenient for
local dev (you forgot `make db-up`), but in CI a session-fixture skip cascades
to every RLS test, so an unreachable DB reports all-green-skipped instead of
failing. That hides a broken isolation gate (rule 6 — expose, don't hide).

Fix: when AIW_TENANCY_TEST_REQUIRE_DB is set (CI sets it), an unreachable
tenancy DB is a hard failure, not a skip. These tests drive one real harness
case as a subprocess against a guaranteed-dead host, so they need no live Postgres.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
_DEAD_DB_URL = "postgresql+psycopg://aiw:aiw@127.0.0.1:1/aiw"  # port 1 → refused


def _run_tenancy_suite(*, require_db: bool) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["AIW_TENANCY_TEST_ADMIN_URL"] = _DEAD_DB_URL
    if require_db:
        env["AIW_TENANCY_TEST_REQUIRE_DB"] = "1"
    else:
        env.pop("AIW_TENANCY_TEST_REQUIRE_DB", None)
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "apps/api/tests_tenancy_postgres/test_harness_smoke.py::test_alembic_migrates_from_empty",
            "-q",
            "-p",
            "no:cacheprovider",
        ],
        cwd=_REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )



def test_tenancy_suite_fails_loud_when_db_required_but_unreachable():
    result = _run_tenancy_suite(require_db=True)
    assert result.returncode != 0, (
        "strict mode must fail, not skip, when the tenancy DB is unreachable:\n"
        f"{result.stdout}\n{result.stderr}"
    )
    assert "AIW_TENANCY_TEST_REQUIRE_DB" in (result.stdout + result.stderr)
    assert "1 error" in result.stdout



def test_tenancy_suite_skips_when_db_optional_and_unreachable():
    result = _run_tenancy_suite(require_db=False)
    assert result.returncode == 0, (
        "without the strict flag a missing DB should skip (dev convenience), "
        f"not fail:\n{result.stdout}\n{result.stderr}"
    )
    assert "1 skipped" in result.stdout
