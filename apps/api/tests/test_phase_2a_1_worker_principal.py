"""Phase 2A.1 step 4 — worker dispatch sets PrincipalContext from job.tenant_id.

The worker runs outside the FastAPI request context, so the auth_middleware
never fires. The job dispatcher must explicitly populate the principal
contextvar (with actor_type="worker") before invoking _execute_job, and
reset it on completion or failure.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.core.principal_context import PrincipalContext, get_current_principal
from app.db.session import SessionLocal
from app.models.jobs import JobRunModel
from app.services.jobs import _execute_job_with_principal


def _make_job_row(tenant_id: str = "tenant_a", job_type: str = "generate") -> JobRunModel:
    job_id = str(uuid4())
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        row = JobRunModel(
            id=job_id,
            tenant_id=tenant_id,
            created_by="test_actor",
            job_type=job_type,
            target_type="probe",
            target_id="probe",
            status="running",
            request_payload={},
            result_payload=None,
            error_code=None,
            error_detail=None,
            attempt_count=1,
            max_attempts=3,
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        # Detach for use after the session closes.
        db.expunge(row)
        return row


def test_worker_dispatch_sets_principal_to_job_tenant(client) -> None:
    """The wrapper sets PrincipalContext to the job's tenant during dispatch."""
    job = _make_job_row(tenant_id="tenant_alpha")

    seen: list[PrincipalContext | None] = []

    def fake_execute(j: JobRunModel) -> dict:
        seen.append(get_current_principal())
        return {"ok": True}

    result = _execute_job_with_principal(job, executor=fake_execute)
    assert result == {"ok": True}
    assert seen and seen[0] is not None
    assert seen[0].tenant_id == "tenant_alpha"
    assert seen[0].actor_type == "worker"
    assert seen[0].user_id == "test_actor"


def test_worker_dispatch_resets_principal_on_normal_exit(client) -> None:
    job = _make_job_row(tenant_id="tenant_alpha")
    before = get_current_principal()
    _execute_job_with_principal(job, executor=lambda j: {})
    assert get_current_principal() == before


def test_worker_dispatch_resets_principal_on_exception(client) -> None:
    job = _make_job_row(tenant_id="tenant_alpha")
    before = get_current_principal()
    with pytest.raises(RuntimeError):
        _execute_job_with_principal(job, executor=_raise_boom)
    assert get_current_principal() == before


def _raise_boom(job: JobRunModel) -> dict:
    raise RuntimeError("boom")


def test_worker_dispatch_principal_is_isolated_from_request_principal(client) -> None:
    """A request-flow principal set elsewhere does not bleed into worker dispatch."""
    from app.core.principal_context import set_current_principal, reset_current_principal

    other = PrincipalContext(
        tenant_id="other_tenant", user_id="someone", actor_type="staff", roles=("admin",)
    )
    token = set_current_principal(other)
    try:
        job = _make_job_row(tenant_id="tenant_alpha")
        seen: list[PrincipalContext | None] = []
        _execute_job_with_principal(job, executor=lambda j: seen.append(get_current_principal()) or {})
        # Inside the wrapper, the principal must reflect the JOB's tenant,
        # not the ambient principal.
        assert seen[0] is not None
        assert seen[0].tenant_id == "tenant_alpha"
        assert seen[0].actor_type == "worker"
        # After the wrapper exits but before reset, the ambient principal is
        # restored to ``other`` (the wrapper's `with_principal` ran reset on its
        # own token).
        assert get_current_principal() == other
    finally:
        reset_current_principal(token)
