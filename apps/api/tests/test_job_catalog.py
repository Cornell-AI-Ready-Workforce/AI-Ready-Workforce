"""Exercise catalog dispatch and late provider lookup without a database."""

from dataclasses import replace
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.services import jobs, score_job_lifecycle


def test_dispatch_uses_replaced_catalog_entry(monkeypatch):
    spec = jobs.JOB_TYPES["score"]
    job = SimpleNamespace(job_type="score")
    monkeypatch.setitem(jobs.JOB_TYPES, "score", replace(spec, run=lambda value: {"job": value}))
    assert jobs._execute_job(job) == {"job": job}


@pytest.mark.parametrize("name,module,method", [
    ("annotate_segments", "session_segments", "classify_session_segments"),
])
def test_handlers_resolve_evaluator_at_call_time(name, module, method, monkeypatch):
    from importlib import import_module

    scope = import_module(f"app.services.{module}")
    monkeypatch.setattr(scope, method, lambda job, provider_factory: {"provider": provider_factory()})
    for value in (object(), object()):
        monkeypatch.setattr(jobs, "get_evaluator_provider", lambda **kwargs: (value, kwargs))
        assert jobs._execute_job(SimpleNamespace(job_type=name, tenant_id="tenant")) == {
            "provider": (value, {"tenant_id": "tenant"})
        }


def test_unknown_type_still_refuses_execution():
    with pytest.raises(RuntimeError, match="^unsupported_job_type$"):
        jobs._execute_job(SimpleNamespace(job_type="unknown"))


def test_invalid_score_stage_still_refuses_before_database_access():
    with pytest.raises(ValueError, match="^score_job_stage_invalid$"):
        score_job_lifecycle._persist_score_job_stage(SimpleNamespace(job_type="score"), "invalid")


@pytest.mark.parametrize("superseded", (False, True))
@pytest.mark.parametrize("has_diagnostics", (False, True))
def test_runner_passes_failure_diagnostics_to_callback_and_log(monkeypatch, superseded, has_diagnostics):
    from app.services import job_dispatch
    from app.services.job_types import JobFailureDiagnostics

    job = SimpleNamespace(
        id="job", tenant_id="tenant", job_type="memory_reindex", created_by="worker",
        trace_parent=None, request_payload={}, status="running", attempt_count=1, max_attempts=1,
    )
    attempt = SimpleNamespace(attempt_no=1)
    db = MagicMock()
    db.__enter__.return_value = db
    db.get.side_effect = lambda model, _: job if model is jobs.JobRunModel else attempt
    monkeypatch.setattr(jobs, "get_session_for_tenant", lambda _: db)
    monkeypatch.setattr(job_dispatch, "list_tenants_with_pending_jobs", lambda: ["tenant"])
    monkeypatch.setattr(jobs, "_claim_next_job", lambda **kwargs: ("tenant", "job", "attempt"))
    monkeypatch.setattr(jobs, "_worker_still_owns_job", lambda *args, **kwargs: not superseded)
    monkeypatch.setattr(jobs, "get_request_id", lambda: "fallback-request")
    supplied = JobFailureDiagnostics(request_id="request", delivery_id="delivery")
    received = []
    logs = []
    monkeypatch.setattr(jobs.logger, "info", logs.append)

    def fail(_job):
        raise RuntimeError("unexpected")

    def before_write(_job, _exc, _code, _detail, _terminal, diagnostics):
        received.append(diagnostics)

    monkeypatch.setitem(jobs.JOB_TYPES, job.job_type, replace(
        jobs.JOB_TYPES[job.job_type], run=fail, before_failure_write=before_write,
        record_failure_diagnostics=(lambda *_args: supplied) if has_diagnostics else None,
    ))
    assert jobs.process_jobs_once(heartbeat_interval_seconds=60)
    expected = supplied if has_diagnostics else JobFailureDiagnostics()
    assert received == ([] if superseded else [expected])
    if has_diagnostics and not superseded:
        assert received[0] is supplied
    logged = json.loads(logs[-1])
    assert logged["event"] == ("job_write_skipped_superseded" if superseded else "job_failed_permanent")
    assert logged["request_id"] == ("request" if has_diagnostics else "fallback-request")
    if has_diagnostics:
        assert logged["delivery_id"] == "delivery"
    else:
        assert "delivery_id" not in logged
    assert db.commit.call_count == (0 if superseded else 1)


@pytest.mark.parametrize("outcome", ("completed", "superseded", "commit_failed", "ack_lost"))
def test_research_export_finalization_callback_order(monkeypatch, outcome):
    from app.services import job_dispatch, research_export_adapter, research_export_jobs

    job = SimpleNamespace(
        id="job", tenant_id="tenant", job_type="research_export", created_by="worker",
        trace_parent=None, request_payload={}, status="running", attempt_count=1, max_attempts=1,
        result_payload=None, error_code=None, error_detail=None,
    )
    attempt = SimpleNamespace(attempt_no=1, status="running")
    result = {"uri": "s3://private/export.zip"}
    sequence = []
    db = MagicMock()
    db.__enter__.return_value = db
    db.get.side_effect = lambda model, _: job if model is jobs.JobRunModel else attempt
    db.rollback.side_effect = lambda: sequence.append("rollback")
    monkeypatch.setattr(jobs, "get_session_for_tenant", lambda _: db)
    monkeypatch.setattr(job_dispatch, "list_tenants_with_pending_jobs", lambda: ["tenant"])
    monkeypatch.setattr(jobs, "_claim_next_job", lambda **kwargs: ("tenant", "job", "attempt"))
    monkeypatch.setattr(jobs, "_JobLeaseHeartbeat", MagicMock())
    monkeypatch.setattr(research_export_jobs, "build_research_export_job", lambda _: result)
    events = []
    monkeypatch.setattr(jobs.logger, "info", lambda message: events.append(json.loads(message)["event"]))

    def owns(*args, **kwargs):
        sequence.append("ownership")
        return outcome != "superseded"

    def audit(session, row, payload):
        assert session is db and row is job and payload is result
        assert job.status == attempt.status == "running"
        assert job.result_payload is None and job.error_code is None
        sequence.append("audit")

    def cleanup(**kwargs):
        assert kwargs == {"tenant_id": "tenant", "job_id": "job", "uri": result["uri"]}
        assert sequence[-1] == "rollback"
        sequence.append("cleanup")
        return outcome == "ack_lost"

    def commit():
        sequence.append("commit")
        if job.status == "completed":
            assert job.result_payload is result and attempt.status == "completed"
            if outcome in {"commit_failed", "ack_lost"}:
                raise RuntimeError("commit unavailable")

    monkeypatch.setattr(jobs, "_worker_still_owns_job", owns)
    monkeypatch.setattr(research_export_jobs, "audit_research_export_job", audit)
    monkeypatch.setattr(research_export_adapter, "_cleanup_research_export_result", cleanup)
    db.commit.side_effect = commit
    assert jobs.process_jobs_once()
    assert sequence == {
        "completed": ["rollback", "ownership", "audit", "commit"],
        "superseded": ["rollback", "ownership", "rollback", "cleanup"],
        "commit_failed": ["rollback", "ownership", "audit", "commit", "rollback", "cleanup", "ownership", "commit"],
        "ack_lost": ["rollback", "ownership", "audit", "commit", "rollback", "cleanup"],
    }[outcome]
    assert events[-1] == {
        "completed": "job_completed", "superseded": "job_write_skipped_superseded",
        "commit_failed": "job_failed_permanent", "ack_lost": "job_completion_ack_lost",
    }[outcome]
    assert job.status == {
        "completed": "completed", "superseded": "running", "commit_failed": "failed_permanent", "ack_lost": "completed",
    }[outcome]
