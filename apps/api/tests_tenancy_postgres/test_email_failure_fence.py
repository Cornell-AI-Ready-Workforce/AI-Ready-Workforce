"""A reclaim cannot commit between the email handler's ownership check and its delivery-failure write.

Two real PostgreSQL connections: the stalled attempt pauses after its ownership check while it
holds the job row lock, before it locks the delivery row, and a second worker tries to reclaim the
expired lease.
"""

from datetime import datetime, timezone
import threading

import pytest
from sqlalchemy import text

from app.core.principal_context import with_principal
from app.services import email_deliveries, jobs, send_email_job
from app.services.assessment_invites import InviteDeliveryRetryableError
from app.services.job_dispatch import worker_principal_for_tenant
from .test_job_failure_sequence import runner as runner  # Shared PostgreSQL job fixture.

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_handler_failure_write_holds_the_job_until_it_commits(runner, monkeypatch):
    checked, resume = threading.Event(), threading.Event()
    errors: list[BaseException] = []
    original = email_deliveries.job_attempt_is_current

    def provider_down(**_kwargs):
        raise InviteDeliveryRetryableError("Resend connection failure", error_class="connection")

    def check_then_pause(db, **kwargs):
        with runner.owner.begin() as conn:  # The stalled attempt's lease runs out.
            conn.execute(text("UPDATE job_runs SET lease_expires_at = now() - interval '1 second' WHERE id = :id"),
                         {"id": runner.job_id})
        current = original(db, **kwargs)
        checked.set()
        resume.wait(10)
        return current

    def stalled_worker():
        try:
            jobs.process_jobs_once(worker_id="stalled-worker")
        except BaseException as exc:  # Surface the worker failure.
            errors.append(exc)

    monkeypatch.setattr(send_email_job, "begin_delivery_attempt", provider_down)
    monkeypatch.setattr(email_deliveries, "job_attempt_is_current", check_then_pause)
    thread = threading.Thread(target=stalled_worker)
    try:
        runner.seed("send_email")  # max_attempts=1: attempt 1's retryable failure is terminal.
        thread.start()
        assert checked.wait(10), "the delivery-failure write never checked ownership"
        with with_principal(worker_principal_for_tenant(runner.tenant)):
            reclaimed = jobs._claim_next_job(worker_id="reclaiming-worker", now=datetime.now(timezone.utc))
        resume.set()
        thread.join(10)
        assert not errors, errors

        job, _, delivery, attempts = runner.read()
        assert reclaimed is None, "a reclaim committed between the ownership check and the delivery-failure write"
        assert (job.status, delivery.status) == ("failed_permanent", "failed")
        assert [(row.attempt_no, row.status) for row in attempts] == [(1, "failed")]
    finally:
        resume.set()
        if thread.ident is not None:
            thread.join(10)
        with runner.owner.begin() as conn:
            for table in ("job_attempts", "email_deliveries", "job_runs"):
                conn.execute(text(f"DELETE FROM {table} WHERE tenant_id = :t"), {"t": runner.tenant})
