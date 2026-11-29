"""Checkpoint RLS under the runtime role, with successful owner writes as controls."""

import json
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests_tenancy_postgres.test_score_history_append_only import _seed_session, _insert_job_run, _insert_running_run

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]

INSERT = """INSERT INTO steps_judge_checkpoints
    (tenant_id, job_id, dimension, session_id, source_score_run_id, source_job_attempt,
     payload_version, binding_sha256, binding_manifest, payload_sha256, payload, created_at)
    VALUES (:tenant, :job, 'diligence', :session, :run, 1, 1, :sha,
            CAST(:manifest AS json), :sha, '{}'::json, :now)"""


def scoped(connection, tenant):
    connection.execute(text("SELECT set_config('app.current_tenant_id', :tenant, true)"), {"tenant": tenant})


def test_other_tenant_cannot_read_write_delete_or_reference_checkpoint(owner_engine, runtime_engine):
    tenants = ["checkpoint-a-" + uuid4().hex[:8], "checkpoint-b-" + uuid4().hex[:8]]
    rows = []
    for tenant in tenants:
        row = dict(tenant=tenant, session=str(uuid4()), job=str(uuid4()), run=str(uuid4()),
                   sha="a" * 64, manifest=json.dumps({"version": 1}), now=datetime.now(UTC))
        _seed_session(owner_engine, tenant, row["session"])
        _insert_job_run(owner_engine, tenant, row["job"], row["session"], attempt_count=1)
        _insert_running_run(owner_engine, tenant, row["session"], row["run"], job_id=row["job"], job_attempt=1)
        rows.append(row)
    first, other = rows
    with runtime_engine.begin() as connection:
        scoped(connection, first["tenant"])
        connection.execute(text(INSERT), first)
        assert connection.execute(text("SELECT dimension FROM steps_judge_checkpoints WHERE job_id=:job"), first).all() == [("diligence",)]
        assert connection.execute(text("UPDATE steps_judge_checkpoints SET payload_version=2 WHERE job_id=:job"), first).rowcount == 1
        assert connection.execute(text("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname='steps_judge_checkpoints'")).one() == (True, True)
    with runtime_engine.begin() as connection:
        scoped(connection, other["tenant"])
        assert connection.execute(text("SELECT * FROM steps_judge_checkpoints WHERE job_id=:job"), first).all() == []
        assert connection.execute(text("UPDATE steps_judge_checkpoints SET payload_version=3 WHERE job_id=:job"), first).rowcount == 0
        assert connection.execute(text("DELETE FROM steps_judge_checkpoints WHERE job_id=:job"), first).rowcount == 0
    with pytest.raises(DBAPIError) as refused:
        with runtime_engine.begin() as connection:
            scoped(connection, other["tenant"])
            connection.execute(text(INSERT), {**first, "job": other["job"]})
    assert refused.value.orig.sqlstate == "42501"
    with pytest.raises(DBAPIError) as refused:
        with runtime_engine.begin() as connection:
            scoped(connection, other["tenant"])
            connection.execute(text(INSERT), {**other, "session": first["session"], "run": first["run"]})
    assert refused.value.orig.sqlstate == "23503"
    with runtime_engine.begin() as connection:
        scoped(connection, other["tenant"])
        connection.execute(text(INSERT), other)
        assert connection.execute(text("DELETE FROM steps_judge_checkpoints WHERE job_id=:job"), other).rowcount == 1
    with owner_engine.begin() as connection:
        # Existing child-before-parent deletion removes private checkpoints through the job cascade.
        connection.execute(text("DELETE FROM job_runs WHERE id=:job"), first)
        assert connection.execute(text("SELECT count(*) FROM steps_judge_checkpoints WHERE job_id=:job"), first).scalar_one() == 0
        connection.execute(text("DELETE FROM score_runs WHERE id=:run"), first)
        assert connection.execute(text("DELETE FROM sessions WHERE id=:session"), first).rowcount == 1
