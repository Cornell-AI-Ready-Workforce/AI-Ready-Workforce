"""Healthy sessions answer the same on all four surfaces before and after the publication state (B-R3 U4)."""

from __future__ import annotations

import pytest

from app.db.session import SessionLocal
from app.models.jobs import JobRunModel
from app.repositories.runtime import session_repository
from app.services import score_job
import test_steps_score_job as base
from session_fixture_writes import save_session_in_status
from test_score_results_columns import running_job
from test_score_publication_state import _surfaces

steps = base.steps  # The pair fixture of test_steps_score_job.

NOT_READY = "409 Assessment feedback is not ready yet."


def _fail(job):
    with SessionLocal.begin() as db:
        db.get(JobRunModel, job.id).status = "failed_permanent"


HEALTHY = {
    "not_scored": ("ai_feedback", {"participant_list": "active", "debrief": NOT_READY,
                                   "self_reflection": "409 session_not_submitted", "cohort": "active"}),
    "scoring": ("ai_feedback", {"participant_list": "submitted", "debrief": NOT_READY,
                                "self_reflection": "pending", "cohort": "submitted"}),
    "scored_and_served": ("ai_feedback", {"participant_list": "scored", "debrief": "409 self_assessment_required",
                                          "self_reflection": "ready", "cohort": "scored"}),
    "failed_with_no_report": ("ai_feedback", {"participant_list": "submitted", "debrief": NOT_READY,
                                              "self_reflection": "failed", "cohort": "submitted"}),
    "self_reflection_scored": ("self_reflection", {"participant_list": "scored", "debrief": "409 feedback_withheld",
                                                   "self_reflection": "ready", "cohort": "scored"}),
}


@pytest.mark.parametrize("state", list(HEALTHY))
def test_a_healthy_session_answers_the_same_on_every_surface(steps, state):
    condition, expected = HEALTHY[state]
    pair = steps(condition)
    session = session_repository.get_session(pair["t1"])
    if state == "not_scored":
        save_session_in_status(session.model_copy(update={"status": "active"}))
    else:
        job = running_job(session)
        if state in {"scored_and_served", "self_reflection_scored"}:
            score_job._handle_score_session(job)
        elif state == "failed_with_no_report":
            _fail(job)
    assert _surfaces(pair["run"], pair["t1"]) == expected
