"""One job per idempotency key: concurrent submissions share one job (P0-7, item 33)."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.core.security import UserContext
from app.db.router import get_session_for_tenant
from app.models.jobs import JobRunModel
from app.services import jobs
from app.services.idempotency import get_cached

USER = UserContext(role="admin", user_id="admin_1", organization_id="tenant_a", org_slug="tenant-a")


def _submit(key, target_id):
    return jobs.submit_job(
        job_type="export", target_type="session", target_id=target_id, user=USER,
        request_payload={"session_id": str(target_id)}, idempotency_key=key,
    )


def _jobs_with_key(key):
    with get_session_for_tenant("tenant_a") as db:
        return list(db.scalars(select(JobRunModel.id).where(JobRunModel.idempotency_key == key)))


def test_concurrent_submissions_with_one_key_create_one_job(client, monkeypatch):
    barrier = Barrier(2)

    def read_then_wait(scope, key):
        cached = get_cached(scope, key)
        # Both submissions pass the cache read before either inserts.
        barrier.wait(timeout=10)
        return cached

    monkeypatch.setattr(jobs, "get_cached", read_then_wait)
    key, target_id = f"concurrent-{uuid4()}", uuid4()
    with ThreadPoolExecutor(max_workers=2) as executor:
        receipts = list(executor.map(lambda _: _submit(key, target_id), range(2)))

    assert _jobs_with_key(key) == [str(receipts[0].job_id)]
    with get_session_for_tenant("tenant_a") as db:
        # The ORM wrote JSON null for an unset result; the Core insert keeps that, not SQL NULL.
        assert db.execute(text(
            "SELECT result_payload IS NOT NULL, json_typeof(result_payload) FROM job_runs WHERE id = :id"),
            {"id": str(receipts[0].job_id)}).one() == (True, "null")
    assert receipts[0] == receipts[1]
    assert receipts[0].status == "pending"
    monkeypatch.undo()
    assert _submit(key, target_id) == receipts[0]


def test_unrelated_integrity_error_still_raises(client, monkeypatch):
    first = _submit(f"first-{uuid4()}", uuid4())
    monkeypatch.setattr(jobs, "uuid4", lambda: first.job_id)
    key = f"second-{uuid4()}"

    with pytest.raises(IntegrityError, match="job_runs_pkey"):
        _submit(key, uuid4())
    assert _jobs_with_key(key) == []


def test_rows_without_a_key_are_not_constrained(client):
    ids = [str(uuid4()), str(uuid4())]
    with get_session_for_tenant("tenant_a") as db:
        for job_id in ids:
            db.add(JobRunModel(
                id=job_id, tenant_id="tenant_a", created_by="admin_1", job_type="export",
                target_type="session", target_id=job_id, status="pending", request_payload={},
                idempotency_scope="tenant_a:export", idempotency_key=None,
            ))
        db.commit()
        assert set(db.scalars(select(JobRunModel.id).where(JobRunModel.id.in_(ids)))) == set(ids)
