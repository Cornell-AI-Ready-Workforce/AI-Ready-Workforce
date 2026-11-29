"""score-publication-read.sql counts the same as a role that forced RLS binds and as a superuser.

The test runs in one owner transaction that ends in ROLLBACK, so no seeded row outlives it.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import re
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine, make_url

from tests.rubric_backfill_fixtures import Seed

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]
ONE_SHOT = Path(__file__).resolve().parents[3] / "deploy/aws/one-shots/score-publication-read.sql"
COUNTS = re.compile(r"no served feedback (\d+); required (\d+),")


def _unserved(conn, seed: Seed, tenant: str, job_status: str) -> list[str]:
    """A session whose report is on a completed current run, with no served feedback and one score job.

    A smaller seed than PublicationSeed in tests/test_score_publication_read.py on purpose: this suite imports
    tests as a package, and that module imports its fixtures by bare name.
    """
    rubric_id = seed.rubric()
    session_id = seed.session(tenant, seed.family(tenant, rubric_id), rubric_id)
    run_id, result_id, job_id, now = str(uuid4()), str(uuid4()), str(uuid4()), datetime.now(timezone.utc)
    values = {"session": session_id, "tenant": tenant, "run": run_id, "result": result_id, "job": job_id,
              "status": job_status, "now": now}
    conn.execute(text("""INSERT INTO job_runs (id, tenant_id, created_by, job_type, target_type, target_id, status,
        request_payload, created_at, updated_at) VALUES (:job, :tenant, 'staff', 'score', 'session', :session, :status,
        '{}'::json, :now, :now)"""), values)
    conn.execute(text("""INSERT INTO score_runs (id, tenant_id, session_id, scorer_version, rubric_record_id,
        rubric_version, status, is_current, created_at, job_id) VALUES (:run, :tenant, :session, 's1', 'r', '1.0',
        'completed', true, :now, :job)"""), values)
    conn.execute(text("""INSERT INTO score_results (id, tenant_id, session_id, score_run_id, objective_metrics,
        dimension_scores, confidence, needs_human_review, scorer_version, rubric_version, task_family_version, model_id,
        trigger_codes, trigger_impacts, scored_at, llm_traces, dimension_evidence, scoring_protocol) VALUES (:result,
        :tenant, :session, :run, '{}'::json, '{}'::json, 1, false, 's1', '1.0', '1', 'm', '[]'::json, '[]'::json, :now,
        '[]'::json, '{}'::json, 'steps_v1')"""), values)
    conn.execute(text("""INSERT INTO reports (session_id, tenant_id, score_result_id, payload, created_at, updated_at)
        VALUES (:session, :tenant, :result, CAST(:payload AS json), :now, :now)"""),
        {**values, "payload": f'{{"score_result": {{"id": "{result_id}"}}}}'})
    return [session_id, run_id, result_id, job_id]


def _run(conn, body: str) -> list[str]:
    """Run the body in a savepoint and roll it back; return its NOTICE lines."""
    received: list[str] = []

    def handler(diagnostic) -> None:
        received.append(diagnostic.message_primary)

    driver = conn.connection.driver_connection
    driver.add_notice_handler(handler)
    savepoint = conn.begin_nested()
    try:
        conn.exec_driver_sql(body)
    finally:
        savepoint.rollback()
        driver.remove_notice_handler(handler)
    return received


def _counts(lines: list[str]) -> tuple[int, ...]:
    """(no served feedback, required, failed_permanent score jobs, registered tenants)."""
    match = COUNTS.search(lines[0])
    assert match is not None
    failed = next(line for line in lines if " score jobs failed_permanent " in line).rsplit(" ", 1)[1]
    tenants = lines[-1].split(": ", 1)[1].split(" ", 1)[0]
    return int(match[1]), int(match[2]), int(failed), int(tenants)


def test_one_shot_matches_under_forced_rls_and_leaves_a_tenant_no_registry_names(
    owner_engine: Engine, runtime_role_url: str
) -> None:
    runtime_role = make_url(runtime_role_url).username
    tenant_a, tenant_b, outside = (f"tenant_publication_{uuid4().hex[:8]}" for _ in range(3))
    # Without SET TRANSACTION READ ONLY: the owner transaction seeds rows after the baseline run.
    body = ONE_SHOT.read_text().split("BEGIN;\n", 1)[1].rsplit("ROLLBACK;", 1)[0]
    body = body.replace("SET TRANSACTION READ ONLY;\n", "", 1)
    with owner_engine.connect() as conn:
        with conn.begin() as transaction:
            baseline = _counts(_run(conn, body))
            seed = Seed(conn)
            seed.org(tenant_a)
            ids = _unserved(conn, seed, tenant_a, "failed_permanent")
            # tenant_b has jobs only: job_dispatch_summary names it.
            ids += _unserved(conn, seed, tenant_b, "completed")
            # The documented limit: a tenant that no registry names is not reached and not counted.
            ids += _unserved(conn, seed, outside, "failed_permanent")
            conn.execute(text("DELETE FROM job_dispatch_summary WHERE tenant_id = :t"), {"t": outside})

            as_superuser = _run(conn, body)
            conn.exec_driver_sql(f'SET LOCAL ROLE "{runtime_role}"')
            assert conn.scalar(text("SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user")) is False
            as_runtime = _run(conn, body)
            transaction.rollback()

    assert as_runtime == as_superuser
    assert [after - before for before, after in zip(baseline, _counts(as_runtime))] == [2, 2, 1, 2]
    assert not [line for line in as_runtime if any(value in line for value in (tenant_a, tenant_b, outside, *ids))]
