"""A completion that waits for a concurrent claim must see the new lease."""

from __future__ import annotations

import secrets
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.services import job_dispatch

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def _insert(conn, tenant, status, lease_owner=None, lease_expires_at=None):
    job_id = str(uuid4())
    now = datetime.now(timezone.utc)
    conn.execute(text(
        "INSERT INTO job_runs (id, tenant_id, created_by, job_type, target_type, target_id, status,"
        " request_payload, attempt_count, max_attempts, created_at, updated_at, lease_owner, lease_expires_at)"
        " VALUES (:id, :t, 'seed', 'generate', 'probe', 'probe', :s, '{}'::json, 1, 3, :now, :now, :o, :l)"
    ), {"id": job_id, "t": tenant, "s": status, "now": now, "o": lease_owner, "l": lease_expires_at})
    return job_id


@pytest.fixture(params=("migrated", "baseline"))
def summary_trigger(owner_engine, request):
    if request.param == "migrated":
        yield request.param
        return
    scripts = ScriptDirectory(str(Path(__file__).resolve().parents[1] / "alembic"))
    baseline = scripts.get_revision("20260811_0001").module
    with owner_engine.begin() as conn:
        migrated = conn.scalar(text("SELECT pg_get_functiondef('refresh_job_dispatch_summary()'::regprocedure)"))
        conn.exec_driver_sql(baseline._INCREMENTAL_TRIGGER_FN)
    try:
        yield request.param
    finally:
        with owner_engine.begin() as conn:
            conn.exec_driver_sql(migrated)


def test_concurrent_complete_and_claim_keep_the_tenant_due(owner_engine: Engine, monkeypatch, summary_trigger):
    tenant = f"tenant_race_{secrets.token_hex(4)}"
    now = datetime.now(timezone.utc)
    with owner_engine.begin() as conn:
        running_x = _insert(conn, tenant, "running", "w1", now + timedelta(minutes=5))
        pending_y = _insert(conn, tenant, "pending")
    # Y's worker dies before its first renewal: its lease is already due.
    y_lease = now - timedelta(seconds=1)

    claim = complete = claim_tx = thread = None
    try:
        claim = owner_engine.connect()
        claim_tx = claim.begin()
        claim_pid = claim.scalar(text("SELECT pg_backend_pid()"))
        claim.execute(text(
            "UPDATE job_runs SET status='running', lease_owner='w2', lease_expires_at=:l, attempt_count=2 WHERE id=:id"
        ), {"l": y_lease, "id": pending_y})  # trigger upserts the summary and holds its row lock

        complete = owner_engine.connect()
        complete_pid = complete.execute(text("SELECT pg_backend_pid()")).scalar_one()
        complete.commit()
        errors: list[BaseException] = []

        def finish_x():
            try:
                with complete.begin():
                    complete.exec_driver_sql("SET LOCAL statement_timeout = '10s'")
                    complete.execute(text(
                        "UPDATE job_runs SET status='completed', lease_owner=NULL, lease_expires_at=NULL WHERE id=:id"
                    ), {"id": running_x})
            except BaseException as exc:
                errors.append(exc)

        thread = threading.Thread(target=finish_x)
        thread.start()
        with owner_engine.connect() as probe:
            deadline = time.monotonic() + 5
            while probe.execute(text(
                "SELECT :claim_pid = ANY(pg_blocking_pids(:complete_pid))"
            ), {"claim_pid": claim_pid, "complete_pid": complete_pid}).scalar() is not True:
                assert time.monotonic() < deadline, "completion never waited on the summary row lock"
                time.sleep(0.02)
        claim_tx.commit()
        thread.join(10)
        assert not thread.is_alive(), "completion did not finish after the claim committed"
        assert not errors, errors

        monkeypatch.setattr(job_dispatch, "SessionLocal", sessionmaker(bind=owner_engine))
        monkeypatch.setattr(job_dispatch, "store", SimpleNamespace(tenant_databases={}))  # Summary path only.
        with owner_engine.begin() as conn:
            due = conn.execute(text(
                "SELECT count(*) FROM job_runs WHERE tenant_id=:t AND status='running' AND lease_expires_at <= now()"
            ), {"t": tenant}).scalar_one()
            summary = conn.execute(text(
                "SELECT pending_count, running_count, earliest_lease_expires_at "
                "FROM job_dispatch_summary WHERE tenant_id = :t"
            ), {"t": tenant}).one()
        assert due == 1
        # A stale NULL on the baseline would hide the due lease from the dispatcher.
        assert summary == (0, 1, y_lease if summary_trigger == "migrated" else None)
        assert (tenant in job_dispatch.list_tenants_with_pending_jobs(limit=None)) == (summary_trigger == "migrated")
    finally:
        # Release the summary lock first, so a blocked completion can finish before the connections close.
        if claim_tx is not None and claim_tx.is_active:
            claim_tx.rollback()
        if thread is not None:
            thread.join(10)
        for connection in (claim, complete):
            if connection is not None:
                connection.close()
        with owner_engine.begin() as conn:
            conn.execute(text("DELETE FROM job_runs WHERE tenant_id=:t"), {"t": tenant})
