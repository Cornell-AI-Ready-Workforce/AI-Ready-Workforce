from contextlib import contextmanager
from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy.dialects import postgresql

from app.db.session import SessionLocal
from app.models.assessments import AssessmentParticipantModel
from app.services import (
    assessment_runs,
    assessment_runs_lifecycle as run_lifecycle,
    assessment_runs_assignment as assignment,
    assessment_runs_records as run_records,
)
from helpers import create_two_attempt_candidate_workspace_family


RUN_ID = UUID("10000000-0000-0000-0000-000000000001")
PARTICIPANT_ID = UUID("20000000-0000-0000-0000-000000000001")


def test_closed_randomized_run_launch_leaves_participant_unassigned(
    client,
    admin_headers,
) -> None:
    family = create_two_attempt_candidate_workspace_family()
    run_response = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Closed randomized launch",
            "task_family_id": str(family.id),
            "policy": {"condition_assignment": "randomized"},
        },
    )
    assert run_response.status_code == 201, run_response.text
    run = run_response.json()
    participant_response = client.post(
        f"/v1/assessment-runs/{run['id']}/participants",
        headers=admin_headers,
        json={
            "participant_label": "Closed Run Candidate",
            "participant_email": "closed-randomized@example.test",
        },
    )
    assert participant_response.status_code == 201, participant_response.text
    participant = participant_response.json()
    closed = client.patch(
        f"/v1/assessment-runs/{run['id']}",
        headers=admin_headers,
        json={"status": "closed"},
    )
    assert closed.status_code == 200, closed.text

    token = participant["start_url"].split("token=", 1)[1]
    launch = client.post("/v1/assessment-launch", json={"token": token})

    assert launch.status_code == 409, launch.text
    assert launch.json()["detail"] == "assessment run is closed"
    with SessionLocal() as db:
        participant_row = db.get(AssessmentParticipantModel, participant["id"])
        assert participant_row is not None
        assert participant_row.feedback_condition is None


class _ExecuteResult:
    def __init__(self, *, rows=(), rowcount=0):
        self._rows = rows
        self.rowcount = rowcount

    def all(self):
        return list(self._rows)


class _SpySession:
    bind = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

    def __init__(self, events):
        self.events = events

    def execute(self, statement, params=None):
        sql = str(statement.compile(dialect=postgresql.dialect()))
        self.events.append(("execute", self, sql, params))
        if sql.lstrip().startswith("SELECT"):
            return _ExecuteResult(rows=[(str(PARTICIPANT_ID), None)])
        if sql.lstrip().startswith("UPDATE"):
            return _ExecuteResult(rowcount=1)
        raise AssertionError(sql)

    def commit(self):
        self.events.append(("commit", self))


def test_randomized_launch_reads_and_writes_assignment_on_one_connection(
    monkeypatch,
) -> None:
    events = []
    db = _SpySession(events)

    @contextmanager
    def spy_session():
        events.append(("enter", db))
        yield db
        events.append(("exit", db))

    participant = {
        "id": str(PARTICIPANT_ID),
        "organization_id": "tenant_a",
        "run_id": str(RUN_ID),
        "is_preview": False,
        "session_id": None,
        "source_session_id": None,
        "launch_expires_at": "9999-01-01T00:00:00+00:00",
        "launch_metadata": {"candidate_id": "candidate_a"},
    }
    monkeypatch.setattr(
        run_lifecycle,
        "_find_participant_by_token",
        lambda _token: participant,
    )
    monkeypatch.setattr(
        run_lifecycle,
        "_resolve_current_attempt_participant",
        lambda payload, **_kwargs: payload,
    )
    monkeypatch.setattr(
        run_records,
        "_get_run_payload",
        lambda *_args, **_kwargs: {
            "id": str(RUN_ID),
            "task_family_id": str(RUN_ID),
            "status": "active",
            "policy": {"condition_assignment": "randomized"},
        },
    )
    monkeypatch.setattr(
        assessment_runs.case_repository,
        "get_family_content",
        # A retired protocol (L541) or a family without a scoring unit cannot launch.
        lambda *_args, **_kwargs: SimpleNamespace(
            family=SimpleNamespace(flow_config=SimpleNamespace(scoring_protocol="steps_v1"), scoring_unit=object())
        ),
    )
    monkeypatch.setattr(
        assessment_runs,
        "_run_attempt_keys",
        # A single-task run assigns ai_feedback without a draw (L550).
        lambda _run_payload: ["task_1", "task_2"],
    )
    # The draw reads the frozen snapshot's scoring protocol, so the snapshot is built first.
    monkeypatch.setattr(
        assessment_runs,
        "build_instrument_snapshot",
        lambda *_args, **_kwargs: {"flow_config": {}},
    )
    monkeypatch.setattr(
        assessment_runs,
        "frozen_instrument_workspace_seed_plan",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        assessment_runs,
        "compute_cowork_brief_from_snapshot",
        lambda _snapshot: None,
    )
    monkeypatch.setattr(
        assignment,
        "get_session_for_current_tenant",
        spy_session,
    )
    monkeypatch.setattr(
        assignment.secrets,
        "choice",
        lambda _options: "self_reflection",
    )

    class LaunchReached(Exception):
        pass

    assigned_feedback_condition = assessment_runs._assigned_feedback_condition

    def observe_assigned_feedback_condition(**kwargs):
        feedback_condition = assigned_feedback_condition(**kwargs)
        events.append(("launch", feedback_condition))
        raise LaunchReached

    monkeypatch.setattr(
        assessment_runs,
        "_assigned_feedback_condition",
        observe_assigned_feedback_condition,
    )

    with pytest.raises(LaunchReached):
        run_lifecycle.launch_assessment_session(token="synthetic-token")

    executed = [event for event in events if event[0] == "execute"]
    assert not any("pg_advisory_xact_lock" in event[2] for event in executed)
    assert len({id(event[1]) for event in executed}) == 1
    select_index = next(
        index
        for index, event in enumerate(events)
        if event[0] == "execute" and event[2].lstrip().startswith("SELECT") and "assessment_participants" in event[2]
    )
    write_index = next(
        index
        for index, event in enumerate(events)
        if event[0] == "execute" and event[2].lstrip().startswith("UPDATE") and "assessment_participants" in event[2]
    )
    commit_index = next(index for index, event in enumerate(events) if event[0] == "commit")
    enter_index = next(index for index, event in enumerate(events) if event[0] == "enter")
    exit_index = next(index for index, event in enumerate(events) if event[0] == "exit")
    launch_index = next(index for index, event in enumerate(events) if event[0] == "launch")
    assert sum(event[0] == "enter" for event in events) == 1
    assert sum(event[0] == "exit" for event in events) == 1
    assert sum(event[0] == "commit" for event in events) == 1
    assert enter_index < select_index < write_index < commit_index < exit_index < launch_index
    assert events[write_index + 1][0] == "commit"
    assert events[launch_index] == ("launch", "self_reflection")


def test_null_launch_expiry_shows_as_expired_like_launch_treats_it() -> None:
    participant = {
        "id": str(PARTICIPANT_ID),
        "run_id": str(RUN_ID),
        "session_id": None,
        "launch_expires_at": None,
        "launch_metadata": {},
    }

    assert assessment_runs._launch_lifecycle_fields(participant, run_closed=False) == (
        "expired",
        "link_expired",
        "assessment link expired",
    )
    assert assessment_runs._participant_status(participant) == "link_expired"
