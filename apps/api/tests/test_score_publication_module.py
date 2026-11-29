"""The one derivation of score publication over every input combination (B-R3 U2)."""

from __future__ import annotations

import itertools

import pytest

from app.services.score_publication import feedback_required, score_publication

JOB_STATUSES = {None: "idle", "completed": "idle", "pending": "active", "running": "active", "retrying": "active",
                "failed_permanent": "failed"}


# Job status is independent of the feedback truth table.
@pytest.mark.parametrize("available,served,required,job_status", [
    *[(available, served, required, None)
      for available, served, required in itertools.product([False, True], repeat=3)],
    *[(True, False, True, status) for status in JOB_STATUSES if status is not None],
])
def test_each_combination_derives_three_states(available, served, required, job_status):
    state = score_publication(score_available=available, served=served, required=required, job_status=job_status)
    assert state.score_available is available
    assert state.feedback == ("published" if served else "unpublished" if required else "not_required")
    assert state.job == JOB_STATUSES[job_status]
    # Candidates read a score only when it is available and its feedback is served or needs no serve.
    assert state.candidate_ready is (available and (served or not required))


@pytest.mark.parametrize("condition,attempt,required", [
    ("self_reflection", 1, False), ("self_reflection", 2, True), ("ai_feedback", 1, True),
    ("ai_feedback_chat", 1, True), ("ai_feedback", None, True),
])
def test_only_a_self_reflection_task1_needs_no_served_feedback(condition, attempt, required):
    assert feedback_required(feedback_condition=condition, attempt_index=attempt) is required
