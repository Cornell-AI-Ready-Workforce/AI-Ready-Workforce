"""The failed write of a score run after its finalize committed (B-R1; synthetic data only)."""

from __future__ import annotations

import pytest
from sqlalchemy.exc import OperationalError

from app.repositories.runtime import scoring_repository, session_repository
from app.services import score_job
from app.services.score_run import get_current_score_run
import test_steps_score_job as base
from test_score_results_columns import running_job
from test_steps_score_job import _served
from test_steps_score_job_attempts import _set_attempt

steps = base.steps  # The pair fixture of test_steps_score_job.


def _lose_the_commit_acknowledgement(monkeypatch):
    """The finalize commits, then the connection drops before the client reads the reply."""
    real = scoring_repository.finalize_score_attempt

    def finalize(**kwargs):
        real(**kwargs)
        raise OperationalError("COMMIT", None, Exception("server closed the connection unexpectedly"))

    monkeypatch.setattr(scoring_repository, "finalize_score_attempt", finalize)
    return real


def test_a_lost_finalize_acknowledgement_keeps_the_completed_run_serving(steps, monkeypatch):
    pair = steps()
    job = running_job(session_repository.get_session(pair["t1"]))
    _lose_the_commit_acknowledgement(monkeypatch)
    with pytest.raises(OperationalError):
        score_job._handle_score_session(job)
    current = get_current_score_run(tenant_id="tenant_a", session_id=str(pair["t1"]))
    assert (current["status"], current["job_id"], current["job_attempt"]) == ("completed", job.id, 1)
    assert str(scoring_repository.get_report(pair["t1"]).score_result.score_run_id) == current["id"]


def test_the_next_attempt_after_a_lost_acknowledgement_completes_the_session(steps, monkeypatch):
    pair = steps()
    job = running_job(session_repository.get_session(pair["t1"]))
    real = _lose_the_commit_acknowledgement(monkeypatch)
    with pytest.raises(OperationalError):
        score_job._handle_score_session(job)
    monkeypatch.setattr(scoring_repository, "finalize_score_attempt", real)
    score_job._handle_score_session(_set_attempt(job.id, 2))
    assert session_repository.get_session(pair["t1"]).status == "scored"
    current = get_current_score_run(tenant_id="tenant_a", session_id=str(pair["t1"]))
    assert current["status"] == "completed" and _served(pair["t1"])[0]["score_run_id"] == current["id"]
    assert str(scoring_repository.get_report(pair["t1"]).score_result.score_run_id) == current["id"]
