"""WS19 P-3 — abandonment disposition at run close (D87).

Closing a run finalizes every started, in-flight session as a submission of
its last committed state (partial completion — the work is scored as-is).
Launched-but-never-started sessions stay untouched: with the run closed the
launch path refuses, so they are inert, and freezing them would mint empty
submissions and garbage score jobs.
"""

from __future__ import annotations

from error_log_helpers import SENTINEL, error_logs as error_logs

import pytest

from app.repositories.runtime import session_repository
from helpers import create_candidate_workspace_family


@pytest.fixture()
def run_with_participant(client, admin_headers, monkeypatch) -> dict:
    family = create_candidate_workspace_family()
    created = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Close-sweep run",
            "task_family_id": str(family.id),
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
            },
        },
    )
    assert created.status_code == 201, created.text
    participant = client.post(
        f"/v1/assessment-runs/{created.json()['id']}/participants",
        headers=admin_headers,
        json={
            "participant_label": "Sweep Candidate",
            "participant_email": "sweep-candidate@example.test",
        },
    )
    assert participant.status_code == 201, participant.text
    return {
        "run_id": created.json()["id"],
        "token": participant.json()["start_url"].split("token=", 1)[1],
    }


def _launch(client, token: str) -> dict:
    launched = client.post("/v1/assessment-launch", json={"token": token})
    assert launched.status_code == 201, launched.text
    body = launched.json()
    return {
        "session_id": body["session_id"],
        "headers": {"Authorization": f"Bearer {body['access_token']}"},
    }


def _start_clock(client, session: dict) -> None:
    acknowledged = client.post(
        f"/v1/sessions/{session['session_id']}/events",
        headers=session["headers"],
        json={
            "events": [
                {
                    "event_type": "candidate_preflight_acknowledged",
                    "payload": {
                    },
                },
                {
                    "event_type": "preflight_completed",
                    "payload": {"source": "cowork_preflight"},
                },
            ]
        },
    )
    assert acknowledged.status_code == 202, acknowledged.text


def _close(client, admin_headers, run_id: str) -> None:
    closed = client.patch(
        f"/v1/assessment-runs/{run_id}",
        headers=admin_headers,
        json={"status": "closed"},
    )
    assert closed.status_code == 200, closed.text
    assert closed.json()["status"] == "closed"


def test_close_finalizes_started_in_flight_session(
    client, admin_headers, run_with_participant
) -> None:
    session = _launch(client, run_with_participant["token"])
    _start_clock(client, session)
    message = client.post(
        f"/v1/sessions/{session['session_id']}/workspace/messages",
        headers=session["headers"],
        json={"body": "work in progress at close time"},
    )
    assert message.status_code == 201, message.text

    _close(client, admin_headers, run_with_participant["run_id"])

    stored = session_repository.get_session(session["session_id"])
    assert stored.status == "submitted"
    assert stored.submit_source == "run_close"
    submitted_payload = next(
        event["payload"]
        for event in session_repository.list_events(session["session_id"])
        if event.get("event_type") == "session_submitted"
    )
    assert submitted_payload["source"] == "run_closed_freeze"
    assert len(submitted_payload["workspace_deliverables"]) == 2
    from app.services.candidate_workspace import workspace_service

    for linked in submitted_payload["workspace_deliverables"]:
        revision = workspace_service.get_revision(linked["revision_id"])
        assert revision["revision_number"] == 1
        assert revision["content"] in stored.final_response

    from app.services.score_submission import get_submit_owned_live_score_job

    job = get_submit_owned_live_score_job(
        stored.tenant_id, session_id=str(session["session_id"])
    )
    assert job is not None


def test_close_leaves_never_started_session_untouched(
    client, admin_headers, run_with_participant
) -> None:
    session = _launch(client, run_with_participant["token"])
    # No preflight acknowledgement: the clock never started.

    _close(client, admin_headers, run_with_participant["run_id"])

    stored = session_repository.get_session(session["session_id"])
    assert stored.status != "submitted"
    events = [
        event.get("event_type")
        for event in session_repository.list_events(session["session_id"])
    ]
    assert "session_submitted" not in events

    relaunch = client.post(
        "/v1/assessment-launch", json={"token": run_with_participant["token"]}
    )
    assert relaunch.status_code == 409, relaunch.text


def test_second_close_is_a_no_op(
    client, admin_headers, run_with_participant
) -> None:
    session = _launch(client, run_with_participant["token"])
    _start_clock(client, session)

    _close(client, admin_headers, run_with_participant["run_id"])
    _close(client, admin_headers, run_with_participant["run_id"])

    events = [
        event.get("event_type")
        for event in session_repository.list_events(session["session_id"])
    ]
    assert events.count("session_submitted") == 1


@pytest.mark.parametrize("status, swept", [("scored", False), ("void", False), ("submitted", True)])
def test_close_sweeps_only_sessions_that_can_still_change(
    client, admin_headers, run_with_participant, monkeypatch, status, swept
) -> None:
    from sqlalchemy import update

    from app.db.session import SessionLocal
    from app.models.sessions import SessionModel
    from app.services import session_timebox

    session = _launch(client, run_with_participant["token"])
    with SessionLocal() as db:
        db.execute(update(SessionModel).where(SessionModel.id == session["session_id"]).values(status=status))
        db.commit()
    calls: list[str] = []
    monkeypatch.setattr(
        session_timebox, "finalize_session_for_run_close",
        lambda session_id, *, tenant_id: calls.append(session_id),
    )

    _close(client, admin_headers, run_with_participant["run_id"])

    assert calls == ([session["session_id"]] if swept else [])


def test_close_sweeps_a_session_that_the_status_read_misses(
    client, admin_headers, run_with_participant, monkeypatch
) -> None:
    from app.services import assessment_runs_lifecycle

    session = _launch(client, run_with_participant["token"])
    _start_clock(client, session)
    monkeypatch.setattr(assessment_runs_lifecycle, "session_gates", lambda *_: {})

    _close(client, admin_headers, run_with_participant["run_id"])

    assert session_repository.get_session(session["session_id"]).status == "submitted"


def test_failed_sweep_heals_on_repeat_close(
    client, admin_headers, run_with_participant, monkeypatch, error_logs
) -> None:
    """A finalization failure surfaces on close and the retry PATCH heals it."""
    session = _launch(client, run_with_participant["token"])
    _start_clock(client, session)

    from app.services import session_timebox

    real_finalize = session_timebox.finalize_session_for_run_close
    calls = {"count": 0}

    def flaky_finalize(session_id, *, tenant_id):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError(SENTINEL)
        return real_finalize(session_id, tenant_id=tenant_id)

    monkeypatch.setattr(
        session_timebox, "finalize_session_for_run_close", flaky_finalize
    )

    failed = client.patch(
        f"/v1/assessment-runs/{run_with_participant['run_id']}",
        headers=admin_headers,
        json={"status": "closed"},
    )
    assert failed.status_code == 500, failed.text

    healed = client.patch(
        f"/v1/assessment-runs/{run_with_participant['run_id']}",
        headers=admin_headers,
        json={"status": "closed"},
    )
    assert healed.status_code == 200, healed.text

    stored = session_repository.get_session(session["session_id"])
    assert stored.status == "submitted"
    error_logs("RuntimeError", frames=True)


def test_closed_run_refuses_candidate_mutations(
    client, admin_headers, run_with_participant, monkeypatch
) -> None:
    """Fail closed: even a session the sweep could not freeze refuses
    candidate mutations once its run is closed."""
    session = _launch(client, run_with_participant["token"])
    _start_clock(client, session)

    from app.services import session_timebox

    monkeypatch.setattr(
        session_timebox,
        "finalize_session_for_run_close",
        lambda session_id, *, tenant_id: None,
    )
    closed = client.patch(
        f"/v1/assessment-runs/{run_with_participant['run_id']}",
        headers=admin_headers,
        json={"status": "closed"},
    )
    assert closed.status_code == 200, closed.text

    stored = session_repository.get_session(session["session_id"])
    assert stored.status != "submitted"
    message = client.post(
        f"/v1/sessions/{session['session_id']}/workspace/messages",
        headers=session["headers"],
        json={"body": "typing into a closed run"},
    )
    assert message.status_code == 409, message.text


def test_predeadline_close_crash_defers_then_heals(
    client, admin_headers, run_with_participant, monkeypatch
) -> None:
    """An older build's run-close freeze that committed the status alone leaves no
    lifecycle events. An immediate retry PATCH refuses (deferred — the quiet
    period cannot yet rule out a normal submit mid-write); a retry past the
    boundary heals the events and side effects."""
    from datetime import datetime, timedelta, timezone

    from app.repositories import session_clock

    session = _launch(client, run_with_participant["token"])
    _start_clock(client, session)

    from session_fixture_writes import submit_like_an_older_build

    real_submit = session_repository.submit
    monkeypatch.setattr(session_repository, "submit", submit_like_an_older_build(real_submit))
    crashed = client.patch(
        f"/v1/assessment-runs/{run_with_participant['run_id']}",
        headers=admin_headers,
        json={"status": "closed"},
    )
    assert crashed.status_code == 500, crashed.text
    assert session_repository.get_session(session["session_id"]).status == "submitted"

    monkeypatch.setattr(session_repository, "submit", real_submit)
    # Immediately after the crash the freeze write is fresh: still deferred.
    deferred = client.patch(
        f"/v1/assessment-runs/{run_with_participant['run_id']}",
        headers=admin_headers,
        json={"status": "closed"},
    )
    assert deferred.status_code == 500, deferred.text
    assert not any(
        event.get("event_type") == "session_submitted"
        for event in session_repository.list_events(session["session_id"])
    )

    # Past the quiet boundary the retry PATCH heals.
    future = datetime.now(timezone.utc) + timedelta(seconds=120)
    monkeypatch.setattr(session_clock, "_now", lambda: future)
    healed = client.patch(
        f"/v1/assessment-runs/{run_with_participant['run_id']}",
        headers=admin_headers,
        json={"status": "closed"},
    )
    assert healed.status_code == 200, healed.text
    events = [
        event.get("event_type")
        for event in session_repository.list_events(session["session_id"])
    ]
    assert events.count("session_submitted") == 1
