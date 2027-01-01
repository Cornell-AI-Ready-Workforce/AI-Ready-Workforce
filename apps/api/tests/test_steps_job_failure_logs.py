"""Retained steps codes in worker logs, without changing persisted failure policy."""

from dataclasses import replace
import json

import pytest
from test_job_error_details import _job

from app.db.session import SessionLocal
from app.models.jobs import JobRunModel
from app.providers.llm_call_context import JobRuntimeExceeded
from app.services import jobs


PRIVATE = "PRIVATE_CANDIDATE_CONTENT person@example.test"


# Keep the steps prefix and each non-steps category through the shared worker path.
LOG_CODES = (
    "steps_score_record_required", "served_flag_invalid", "scoring_version_label_invalid",
    "score_attempt_superseded", "job_ownership_lost",
)


# The code allowlist is independent of exception classification and retry budget.
@pytest.mark.parametrize(
    "code,error_type,max_attempts",
    [
        *[pytest.param(code, RuntimeError, 2, id=f"2-RuntimeError-{code}") for code in LOG_CODES],
        *[
            pytest.param(
                "steps_score_record_required",
                error_type,
                attempts,
                id=f"{attempts}-{error_type.__name__}-steps_score_record_required",
            )
            for error_type, attempts in ((RuntimeError, 1), (ValueError, 1), (ValueError, 2))
        ],
    ],
)
def test_steps_failure_logs_retain_codes_without_changing_policy(
    code,
    error_type,
    max_attempts,
    client,
    admin_headers,
    monkeypatch,
    caplog,
):
    job_id = _job("score")
    with SessionLocal.begin() as db:
        db.get(JobRunModel, job_id).max_attempts = max_attempts

    def fail(_job):
        raise error_type(f"{code}:{PRIVATE}")

    monkeypatch.setitem(jobs.JOB_TYPES, "score", replace(jobs.JOB_TYPES["score"], run=fail))
    monkeypatch.setattr(jobs.logger, "disabled", False)
    caplog.set_level("INFO", logger="aiw.jobs")
    assert jobs.process_jobs_once()
    (logged,) = [json.loads(row.message) for row in caplog.records
                 if row.name == "aiw.jobs" and json.loads(row.message)["event"] in
                 {"job_retry_scheduled", "job_failed_permanent"}]
    expected_status = "failed_permanent" if error_type is ValueError or max_attempts == 1 else "retrying"
    assert logged["event"] == ("job_failed_permanent" if expected_status == "failed_permanent" else "job_retry_scheduled")
    assert logged["error_code"] == code
    assert logged["error_detail"] is None
    payload = client.get(f"/v1/jobs/{job_id}", headers=admin_headers).json()
    assert payload["status"] == expected_status
    assert payload["error_code"] == ("validation_error" if error_type is ValueError else "internal_error")
    assert PRIVATE not in caplog.text


@pytest.mark.parametrize("message,expected", [
    ("steps_judge_failed:description:read_timeout,discernment:transport", "steps_judge_failed:description:read_timeout,discernment:transport"),
    ("steps_cards_call_failed:description:rate_limited", "steps_cards_call_failed:description:rate_limited"),
    ("steps_cards_call_failed:review:read_timeout", "steps_cards_call_failed:review:read_timeout"),
    ("steps_judge_failed:review:read_timeout", None),
    (f"steps_cards_call_failed:review:transport:{PRIVATE}", None),
    (f"steps_judge_failed:description:{PRIVATE}", None),
    (f"steps_judge_failed:{PRIVATE}:read_timeout", None),
    (f"steps_cards_call_failed:description:transport:{PRIVATE}", None),
])
def test_steps_failure_logs_keep_only_known_dimensions_and_failure_kinds(message, expected, client, monkeypatch, caplog):
    _job("score")

    def fail(_job):
        raise RuntimeError(message)

    monkeypatch.setitem(jobs.JOB_TYPES, "score", replace(jobs.JOB_TYPES["score"], run=fail))
    monkeypatch.setattr(jobs.logger, "disabled", False)
    caplog.set_level("INFO", logger="aiw.jobs")
    assert jobs.process_jobs_once()
    logged = next(json.loads(row.message) for row in caplog.records
                  if row.name == "aiw.jobs" and json.loads(row.message)["event"] == "job_retry_scheduled")
    assert logged["error_code"] == message.partition(":")[0]
    assert logged["error_detail"] == expected
    assert PRIVATE not in caplog.text


@pytest.mark.parametrize("error,expected_code", [
    (JobRuntimeExceeded("job_runtime_exceeded"), "job_runtime_exceeded"),
    (RuntimeError(PRIVATE), "internal_error"),
])
def test_runtime_and_unknown_score_failures_keep_their_policy_and_hide_text(error, expected_code, client, monkeypatch, caplog):
    _job("score")

    def fail(_job):
        raise error

    monkeypatch.setitem(jobs.JOB_TYPES, "score", replace(jobs.JOB_TYPES["score"], run=fail))
    monkeypatch.setattr(jobs.logger, "disabled", False)
    caplog.set_level("INFO", logger="aiw.jobs")
    assert jobs.process_jobs_once()
    logged = next(json.loads(row.message) for row in caplog.records
                  if row.name == "aiw.jobs" and json.loads(row.message)["event"] == "job_retry_scheduled")
    assert logged["error_code"] == expected_code
    assert logged["error_detail"] is None
    assert PRIVATE not in caplog.text
