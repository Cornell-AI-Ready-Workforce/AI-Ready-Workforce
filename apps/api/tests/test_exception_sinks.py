import asyncio
from threading import Event

import pytest
from starlette.requests import Request

from error_log_helpers import SENTINEL, error_logs as error_logs

from app import main
from app.workers import main as worker


def _fail(*args, **kwargs):
    raise RuntimeError("dimension_outputs_incomplete:" + SENTINEL)


def test_request_failure_logs_are_sanitized(error_logs):
    async def fail(request):
        _fail()

    request = Request({"type": "http", "method": "GET", "path": "/health", "headers": []})
    with pytest.raises(RuntimeError):
        asyncio.run(main.request_id_middleware(request, fail))
    error_logs("RuntimeError")


@pytest.mark.parametrize("sink", ["metrics", "autorevoke", "slot"])
def test_worker_failure_logs_are_sanitized(monkeypatch, error_logs, sink):
    if sink == "metrics":
        monkeypatch.setattr(worker, "emit_job_queue_slo_metrics", _fail)
        worker._emit_job_queue_metrics(None)
    elif sink == "autorevoke":
        monkeypatch.setattr(worker, "enqueue_assessment_autorevoke_jobs", _fail)
        worker._enqueue_assessment_autorevoke_jobs(60)
    else:
        monkeypatch.setattr(worker, "process_jobs_once", _fail)
        slot = worker._WorkerSlot(last_progress_at=0)
        worker._run_worker_slot(slot=slot, worker_id="sentinel-worker", poll_interval_seconds=1,
                                stop_event=Event())
        assert isinstance(slot.exception, RuntimeError)
    error_logs("RuntimeError", frames=sink != "slot")


def test_webhook_exception_details_are_sanitized(client, monkeypatch, error_logs):
    from app.api.v1.endpoints import webhooks
    from test_resend_webhooks import WEBHOOK_SECRET, _signed_webhook

    monkeypatch.setattr(webhooks.get_settings(), "resend_webhook_secret", WEBHOOK_SECRET)

    def fail(**kwargs):
        raise webhooks.UnsupportedResendEventType(SENTINEL)

    monkeypatch.setattr(webhooks, "parse_verified_resend_event", fail)
    body, headers = _signed_webhook(svix_id="msg_sentinel", event_type="email.delivered", provider_message_id="email_sentinel")
    response = client.post("/v1/webhooks/resend", content=body, headers=headers)
    assert response.status_code == 200
    assert SENTINEL not in response.text
    error_logs("UnsupportedResendEventType")


def test_batch_invite_and_failure_audit_logs_are_sanitized(client, admin_headers, monkeypatch, error_logs):
    from test_assessment_invite_delivery import (
        _configure_invites, _create_run_with_participants, _restore_invite_settings,
    )

    run, _, _ = _create_run_with_participants(client, admin_headers, [])
    monkeypatch.setattr("app.services.assessment_runs_invites._get_run_payload", _fail)
    monkeypatch.setattr("app.repositories.audit.audit", _fail)
    previous = _configure_invites()
    try:
        response = client.post(f"/v1/assessment-runs/{run['id']}/send-invites", headers=admin_headers)
    finally:
        _restore_invite_settings(previous)
    assert response.status_code == 503
    error_logs("assessment_invite_batch_failed: dimension_outputs_incomplete; error_class=RuntimeError", frames=True)
    error_logs("assessment_invite_batch_failure_audit_failed: dimension_outputs_incomplete; error_class=RuntimeError", frames=True)
