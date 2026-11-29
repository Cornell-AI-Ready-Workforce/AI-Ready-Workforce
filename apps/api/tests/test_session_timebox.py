"""WS19 P-2 — server-authoritative attempt timebox.

At the administered duration (session policy ``time_limit_minutes``, anchored
at bounded tour termination for fresh Attempt 1 and ``session_started`` for
other sessions), mutations stop and the next read freezes the saved state.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.events.envelope import SCHEMA_VERSION
from app.services import session_timebox
from app.repositories import session_clock
from app.repositories.runtime import session_repository
from helpers import (
    create_candidate_workspace_family,
    create_two_attempt_candidate_workspace_family,
)


@pytest.fixture()
def launched_workspace_session(client, admin_headers, monkeypatch, request) -> dict:
    feedback_condition = getattr(request, "param", "ai_feedback")
    family = (
        create_two_attempt_candidate_workspace_family()
        if feedback_condition == "self_reflection"
        else create_candidate_workspace_family()
    )
    # The helper family carries no governance policy; the timebox flows from
    # governance duration_minutes into session policy at launch.
    from app.repositories.runtime import case_repository

    case_repository.save_task_family(
        family.model_copy(
            update={
                "governance_policy": {
                    **(family.governance_policy or {}),
                    "duration_minutes": 45,
                }
            }
        )
    )
    created = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Timebox run",
            "task_family_id": str(family.id),
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": feedback_condition,
            },
        },
    )
    assert created.status_code == 201, created.text
    participant = client.post(
        f"/v1/assessment-runs/{created.json()['id']}/participants",
        headers=admin_headers,
        json={
            "participant_label": "Timebox Candidate",
            "participant_email": "timebox-candidate@example.test",
        },
    )
    assert participant.status_code == 201, participant.text
    token = participant.json()["start_url"].split("token=", 1)[1]
    launched = client.post("/v1/assessment-launch", json={"token": token})
    assert launched.status_code == 201, launched.text
    body = launched.json()
    candidate_headers = {"Authorization": f"Bearer {body['access_token']}"}
    acknowledged = client.post(
        f"/v1/sessions/{body['session_id']}/events",
        headers=candidate_headers,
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
    return {"session_id": body["session_id"], "headers": candidate_headers}


def _expire(monkeypatch, *, hours: float = 12.0) -> None:
    future = datetime.now(timezone.utc) + timedelta(hours=hours)
    monkeypatch.setattr(session_clock, "_now", lambda: future)


@pytest.fixture()
def empty_slot(client, launched_workspace_session) -> dict:
    session_id = launched_workspace_session["session_id"]
    headers = launched_workspace_session["headers"]
    progress = client.get(
        f"/v1/sessions/{session_id}/workspace/progress", headers=headers
    )
    assert progress.status_code == 200, progress.text
    row = progress.json()["deliverables"][0]
    assert row["selected_artifact_id"] in row["eligible_artifact_ids"]
    cleared = client.put(
        f"/v1/sessions/{session_id}/workspace/deliverables/{row['key']}/selection",
        headers=headers, json={"artifact_id": None},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["selected_artifact_id"] is None
    return row


def test_empty_attempt_marker_keeps_legacy_persisted_value() -> None:
    assert session_timebox.EMPTY_ATTEMPT_FINAL_RESPONSE == (
        "[Attempt ended before any deliverable was committed.]"
    )


def test_deadline_none_without_time_limit() -> None:
    class FakeSession:
        policy: dict = {}
        id = "s-1"

    assert session_clock.session_deadline(FakeSession()) is None


def _event_occurred_at(session_id: str, event_type: str) -> datetime:
    event = next(
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"] == event_type
    )
    occurred_at = event["occurred_at"]
    return (
        occurred_at
        if isinstance(occurred_at, datetime)
        else datetime.fromisoformat(occurred_at)
    )


def _terminate_tour(
    client,
    launched_workspace_session: dict,
    *,
    reason: str = "completed",
):
    session_id = launched_workspace_session["session_id"]
    response = client.post(
        f"/v1/sessions/{session_id}/events",
        headers=launched_workspace_session["headers"],
        json={
            "events": [
                {
                    "event_type": "cowork_tour_terminated",
                    "payload": {"reason": reason},
                }
            ]
        },
    )
    assert response.status_code == 202, response.text
    return response


def test_tour_completed_anchors_attempt_clock_at_server_receipt(
    client, launched_workspace_session, monkeypatch
) -> None:
    session_id = launched_workspace_session["session_id"]
    ready_at = _event_occurred_at(session_id, "session_started")
    completed_at = ready_at + timedelta(seconds=75)
    monkeypatch.setattr(session_clock, "_now", lambda: completed_at)

    _terminate_tour(client, launched_workspace_session, reason="completed")

    session = session_repository.get_session(session_id)
    assert session_clock.session_deadline(session) == completed_at + timedelta(
        minutes=45
    )
    started = next(
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "session_timebox_started"
    )
    assert _event_occurred_at(session_id, "session_timebox_started") == completed_at
    assert started["actor"] == "system"
    assert started["trust_class"] == "server_authoritative"
    assert started["payload"]["source"] == "tour_completed"


def test_tour_skip_anchors_attempt_clock_at_server_receipt(
    client, launched_workspace_session, monkeypatch
) -> None:
    session_id = launched_workspace_session["session_id"]
    ready_at = _event_occurred_at(session_id, "session_started")
    skipped_at = ready_at + timedelta(seconds=20)
    monkeypatch.setattr(session_clock, "_now", lambda: skipped_at)

    _terminate_tour(client, launched_workspace_session, reason="skipped")

    session = session_repository.get_session(session_id)
    assert session_clock.session_deadline(session) == skipped_at + timedelta(
        minutes=45
    )
    started = next(
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "session_timebox_started"
    )
    assert started["payload"]["source"] == "tour_skipped"


def test_workspace_progress_deadline_is_null_while_tour_timebox_is_deferred(
    client, launched_workspace_session
) -> None:
    session_id = launched_workspace_session["session_id"]

    progress = client.get(
        f"/v1/sessions/{session_id}/workspace/progress",
        headers=launched_workspace_session["headers"],
    )

    assert progress.status_code == 200, progress.text
    assert progress.json()["timebox_deadline_at"] is None


def test_workspace_progress_deadline_uses_tour_termination_anchor(
    client, launched_workspace_session, monkeypatch
) -> None:
    session_id = launched_workspace_session["session_id"]
    ready_at = _event_occurred_at(session_id, "session_started")
    anchored_at = ready_at + timedelta(seconds=75)
    monkeypatch.setattr(session_clock, "_now", lambda: anchored_at)

    _terminate_tour(client, launched_workspace_session)
    progress = client.get(
        f"/v1/sessions/{session_id}/workspace/progress",
        headers=launched_workspace_session["headers"],
    )

    assert progress.status_code == 200, progress.text
    assert datetime.fromisoformat(progress.json()["timebox_deadline_at"]) == (
        anchored_at + timedelta(minutes=45)
    )


def test_tour_hard_cap_anchors_attempt_clock_once_at_three_minutes(
    launched_workspace_session, monkeypatch
) -> None:
    session_id = launched_workspace_session["session_id"]
    ready_at = _event_occurred_at(session_id, "session_started")
    cap_at = ready_at + timedelta(
        seconds=session_clock.TIMEBOX_TOUR_HARD_CAP_SECONDS
    )
    monkeypatch.setattr(
        session_clock, "_now", lambda: cap_at - timedelta(seconds=1)
    )
    session = session_repository.get_session(session_id)
    assert session_clock.session_deadline(session) is None
    assert not any(
        event["event_type"] == "session_timebox_started"
        for event in session_repository.list_events(session_id)
    )

    monkeypatch.setattr(session_clock, "_now", lambda: cap_at)

    first_deadline = session_clock.session_deadline(session)

    assert first_deadline == cap_at + timedelta(minutes=45)
    started = [
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "session_timebox_started"
    ]
    assert len(started) == 1
    assert _event_occurred_at(session_id, "session_timebox_started") == cap_at
    assert started[0]["payload"]["source"] == "tour_hard_cap"

    monkeypatch.setattr(
        session_clock, "_now", lambda: cap_at + timedelta(minutes=5)
    )
    assert session_clock.session_deadline(session) == first_deadline
    assert sum(
        event["event_type"] == "session_timebox_started"
        for event in session_repository.list_events(session_id)
    ) == 1


def test_attempt_two_keeps_session_started_anchor(monkeypatch) -> None:
    started_at = datetime(2026, 8, 25, 12, 0, tzinfo=timezone.utc)

    class FakeSession:
        id = "attempt-2"
        policy = {
            "time_limit_minutes": 30,
            "workspace_runtime": "candidate_workspace",
            "attempt_role": "final_memo",
        }

    monkeypatch.setattr(session_clock, "list_timebox_events",
        lambda _session_id: [
            {
                "event_type": "session_started",
                "occurred_at": started_at,
                "payload": {"source": "preflight_accepted"},
                "schema_version": SCHEMA_VERSION,
                "trust_class": "server_authoritative",
                "producer": "session_lifecycle",
                "actor": "system",
            }
        ],
    )

    assert session_timebox.should_defer_timebox_until_tour(FakeSession()) is False
    assert session_clock.session_deadline(FakeSession()) == started_at + timedelta(
        minutes=30
    )


def test_resumed_session_keeps_existing_session_started_anchor(monkeypatch) -> None:
    started_at = datetime(2026, 8, 25, 12, 0, tzinfo=timezone.utc)

    class FakeSession:
        id = "resumed-attempt-1"
        policy = {
            "time_limit_minutes": 30,
            "workspace_runtime": "candidate_workspace",
            "attempt_role": "baseline_evidence",
        }

    monkeypatch.setattr(session_clock, "list_timebox_events",
        lambda _session_id: [
            {
                "event_type": "session_started",
                "occurred_at": started_at,
                "payload": {"source": "preflight_accepted"},
                "schema_version": SCHEMA_VERSION,
                "trust_class": "server_authoritative",
                "producer": "session_lifecycle",
                "actor": "system",
            },
            {
                "event_type": "message_created",
                "occurred_at": started_at + timedelta(minutes=1),
                "payload": {},
            },
        ],
    )

    assert session_clock.session_deadline(FakeSession()) == started_at + timedelta(
        minutes=30
    )


def test_mutations_refuse_after_deadline(
    client, launched_workspace_session, monkeypatch
) -> None:
    session_id = launched_workspace_session["session_id"]
    headers = launched_workspace_session["headers"]

    before = client.post(
        f"/v1/sessions/{session_id}/workspace/messages",
        headers=headers,
        json={"body": "still inside the window"},
    )
    assert before.status_code == 201, before.text

    _expire(monkeypatch)
    after = client.post(
        f"/v1/sessions/{session_id}/workspace/messages",
        headers=headers,
        json={"body": "one second too late"},
    )
    assert after.status_code == 409, after.text
    assert "candidate_session_time_expired" in after.text


def test_candidate_read_freezes_expired_session_as_submission(
    client, launched_workspace_session, monkeypatch
) -> None:
    session_id = launched_workspace_session["session_id"]
    headers = launched_workspace_session["headers"]

    deadline = _deadline(client, launched_workspace_session)
    monkeypatch.setattr(session_clock, "_now", lambda: deadline + timedelta(seconds=1))
    read = client.get(f"/v1/sessions/{session_id}", headers=headers)
    assert read.status_code == 200, read.text
    assert read.json()["status"] == "submitted"
    assert read.json()["timebox_state"] == "expired"

    events = [
        event.get("event_type")
        for event in session_repository.list_events(session_id)
    ]
    assert "session_time_expired" in events
    assert "session_submitted" in events

    submitted_payload = next(
        event["payload"]
        for event in session_repository.list_events(session_id)
        if event.get("event_type") == "session_submitted"
    )
    assert submitted_payload["source"] == "time_expired_freeze"
    from app.services.score_submission import get_submit_owned_live_score_job

    session = session_repository.get_session(session_id)
    assert session.submit_source == "timebox"
    assert get_submit_owned_live_score_job(session.tenant_id, session_id=session_id) is not None


def test_debrief_read_freezes_expired_session(
    client, launched_workspace_session, monkeypatch
) -> None:
    session_id = launched_workspace_session["session_id"]
    headers = launched_workspace_session["headers"]

    deadline = _deadline(client, launched_workspace_session)
    monkeypatch.setattr(session_clock, "_now", lambda: deadline + timedelta(seconds=1))
    response = client.get(
        f"/v1/assessment-sessions/{session_id}/debrief", headers=headers
    )

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "Assessment feedback is not ready yet."
    session = session_repository.get_session(session_id)
    assert session.status == "submitted"
    from app.services.score_submission import get_submit_owned_live_score_job

    assert get_submit_owned_live_score_job(
        session.tenant_id, session_id=str(session_id)
    ) is not None


def test_scoring_job_read_freezes_expired_session(
    client, admin_headers, launched_workspace_session, monkeypatch
) -> None:
    session_id = launched_workspace_session["session_id"]
    candidate_headers = launched_workspace_session["headers"]

    deadline = _deadline(client, launched_workspace_session)
    monkeypatch.setattr(session_clock, "_now", lambda: deadline + timedelta(seconds=1))
    staff_response = client.get(
        f"/v1/sessions/{session_id}/scoring-job", headers=admin_headers
    )
    assert staff_response.status_code == 404, staff_response.text
    assert session_repository.get_session(session_id).status == "active"

    candidate_response = client.get(
        f"/v1/sessions/{session_id}/scoring-job", headers=candidate_headers
    )

    assert candidate_response.status_code == 200, candidate_response.text
    session = session_repository.get_session(session_id)
    assert session.status == "submitted"
    from app.services.score_submission import get_submit_owned_live_score_job

    job = get_submit_owned_live_score_job(
        session.tenant_id, session_id=str(session_id)
    )
    assert job is not None
    assert candidate_response.json()["job_id"] == str(job.job_id)


@pytest.mark.parametrize(
    "launched_workspace_session", ["self_reflection"], indirect=True
)
def test_self_reflection_read_freezes_expired_session(
    client, launched_workspace_session, monkeypatch
) -> None:
    session_id = launched_workspace_session["session_id"]
    headers = launched_workspace_session["headers"]

    _expire(monkeypatch)
    response = client.get(
        f"/v1/assessment-sessions/{session_id}/self-reflection", headers=headers
    )

    assert response.status_code == 200, response.text
    assert response.json()["feedback_condition"] == "self_reflection"
    assert response.json()["recorded"] is False
    session = session_repository.get_session(session_id)
    assert session.status == "submitted"
    from app.services.score_submission import get_submit_owned_live_score_job

    assert get_submit_owned_live_score_job(
        session.tenant_id, session_id=str(session_id)
    ) is not None


def test_freeze_is_idempotent(
    client, launched_workspace_session, monkeypatch
) -> None:
    session_id = launched_workspace_session["session_id"]
    headers = launched_workspace_session["headers"]

    _expire(monkeypatch)
    first = client.get(f"/v1/sessions/{session_id}", headers=headers)
    assert first.status_code == 200
    second = client.get(f"/v1/sessions/{session_id}", headers=headers)
    assert second.status_code == 200
    assert second.json()["status"] == "submitted"

    events = [
        event.get("event_type")
        for event in session_repository.list_events(session_id)
    ]
    assert events.count("session_time_expired") == 1
    assert events.count("session_submitted") == 1

    from app.services.jobs import get_jobs_for_tenant
    assert sum(job.target_id == session_id for job in get_jobs_for_tenant(session_repository.get_session(session_id).tenant_id, job_type="score")) == 1


@pytest.mark.parametrize("selection_error", ["duplicate", "lineage"])
def test_deadline_freeze_preserves_selection_error_handling(
    client, launched_workspace_session, monkeypatch, selection_error
) -> None:
    from app.services import cowork_brief
    from app.services.candidate_workspace import workspace_service
    from app.services.score_submission import get_submit_owned_live_score_job
    from app.repositories.store import store

    session_id = launched_workspace_session["session_id"]
    deadline = _deadline(client, launched_workspace_session)
    session = session_repository.get_session(session_id)
    if selection_error == "duplicate":
        artifact = workspace_service.create_artifact(
            session_id=session_id, artifact_type="document", title="Shared deliverable",
            content="Candidate work.", created_by_actor="candidate",
        )
        # Replay discards duplicate links; supply its output as in the submit regression.
        monkeypatch.setattr(cowork_brief, "_selection_projection", lambda _: {
            key: cowork_brief._WorkspaceDeliverableSelection(artifact["artifact_id"], "candidate")
            for key in ("action_plan", "stakeholder_note")
        })
        error_code = "candidate_workspace_deliverable_duplicate"
    else:
        artifact = next(
            artifact for artifact in workspace_service.list_artifacts(session_id)
            if artifact["status"] == "active"
        )
        stored = store.candidate_workspace_artifacts[artifact["artifact_id"]]
        store.candidate_workspace_artifacts[artifact["artifact_id"]] = {
            **stored, "latest_revision_id": "missing-seed-revision",
        }
        error_code = "candidate_workspace_artifact_lineage_corrupt"
    with pytest.raises(cowork_brief.CoworkSubmissionGateError) as exc_info:
        cowork_brief.select_cowork_submission_deliverables(
            session.instrument_snapshot, session_id=session_id, tenant_id=session.tenant_id,
        )
    assert exc_info.value.code == error_code
    events_before = session_repository.list_events(session_id)
    monkeypatch.setattr(session_clock, "_now", lambda: deadline)
    if selection_error == "lineage":
        with pytest.raises(cowork_brief.CoworkSubmissionGateError) as exc_info:
            session_timebox.freeze_expired_session_if_due(session_id, tenant_id=session.tenant_id)
        assert exc_info.value.code == error_code
        assert session_repository.get_session(session_id).status == "active"
        assert session_repository.list_events(session_id) == events_before
        assert get_submit_owned_live_score_job(session.tenant_id, session_id=session_id) is None
    else:
        # The base freeze accepts the snapshot; duplicate rejection belongs to Submit.
        frozen = session_timebox.freeze_expired_session_if_due(session_id, tenant_id=session.tenant_id)
        assert frozen is not None
        assert frozen.status == "submitted"
        submitted = next(
            event for event in session_repository.list_events(session_id)
            if event["event_type"] == "session_submitted"
        )
        assert [row["artifact_id"] for row in submitted["payload"]["workspace_deliverables"]] == [
            artifact["artifact_id"], artifact["artifact_id"],
        ]


@pytest.mark.parametrize("slot_state", ["empty", "ineligible"])
def test_freeze_scores_partial_work(
    client, launched_workspace_session, empty_slot, monkeypatch, slot_state
) -> None:
    """The first deadline read submits the saved eligible files once."""
    session_id = launched_workspace_session["session_id"]
    headers = launched_workspace_session["headers"]

    from app.repositories.store import store

    if slot_state == "ineligible":
        selected = client.put(
            f"/v1/sessions/{session_id}/workspace/deliverables/{empty_slot['key']}/selection",
            headers=headers, json={"artifact_id": empty_slot["selected_artifact_id"]},
        )
        assert selected.status_code == 200, selected.text
        artifact_id = empty_slot["selected_artifact_id"]
        artifact = store.candidate_workspace_artifacts[artifact_id]
        store.candidate_workspace_artifacts[artifact_id] = {**artifact, "status": "archived"}
    deadline = _deadline(client, launched_workspace_session)
    monkeypatch.setattr(session_clock, "_now", lambda: deadline)
    read = client.get(f"/v1/sessions/{session_id}", headers=headers)
    assert read.status_code == 200
    assert read.json()["status"] == "submitted"
    assert read.json()["timebox_state"] == "expired"

    from app.services.score_submission import get_submit_owned_live_score_job

    session = session_repository.get_session(session_id)
    job = get_submit_owned_live_score_job(
        session.tenant_id, session_id=str(session_id)
    )
    assert job is not None

    assert client.get(f"/v1/sessions/{session_id}", headers=headers).status_code == 200
    events = session_repository.list_events(session_id)
    submitted = [event for event in events if event["event_type"] == "session_submitted"]
    assert len(submitted) == 1
    assert submitted[0]["payload"]["source"] == "time_expired_freeze"
    assert [item["deliverable_key"] for item in submitted[0]["payload"]["workspace_deliverables"]] == [
        "stakeholder_note"
    ]
    progress = client.get(f"/v1/sessions/{session_id}/workspace/progress", headers=headers)
    assert progress.status_code == 200, progress.text
    row = next(row for row in progress.json()["deliverables"] if row["key"] == empty_slot["key"])
    assert row["selected_artifact_id"] == (
        None if slot_state == "empty" else empty_slot["selected_artifact_id"]
    )
    assert row["selected_artifact_id"] not in row["eligible_artifact_ids"]


def test_unexpired_session_reads_and_mutates_normally(
    client, launched_workspace_session
) -> None:
    session_id = launched_workspace_session["session_id"]
    headers = launched_workspace_session["headers"]

    read = client.get(f"/v1/sessions/{session_id}", headers=headers)
    assert read.status_code == 200
    assert read.json()["status"] != "submitted"

    message = client.post(
        f"/v1/sessions/{session_id}/workspace/messages",
        headers=headers,
        json={"body": "clock still running"},
    )
    assert message.status_code == 201, message.text


def _deadline(client, launched_workspace_session: dict) -> datetime:
    _terminate_tour(client, launched_workspace_session)
    session_id = launched_workspace_session["session_id"]
    session = session_repository.get_session(session_id)
    deadline = session_clock.session_deadline(session)
    assert deadline is not None
    return deadline


def test_candidate_payload_exposes_deadline_and_running_state(
    client, launched_workspace_session, monkeypatch
) -> None:
    session_id = launched_workspace_session["session_id"]
    headers = launched_workspace_session["headers"]
    deadline = _deadline(client, launched_workspace_session)

    monkeypatch.setattr(
        session_clock, "_now", lambda: deadline - timedelta(seconds=1)
    )
    read = client.get(f"/v1/sessions/{session_id}", headers=headers)

    assert read.status_code == 200, read.text
    assert datetime.fromisoformat(read.json()["timebox_deadline_at"]) == deadline
    assert read.json()["timebox_state"] == "running"


def test_running_timebox_state_adds_no_database_reads(
    client, launched_workspace_session, monkeypatch
) -> None:
    from sqlalchemy import event
    from app.db.session import engine

    deadline = _deadline(client, launched_workspace_session)
    session = session_repository.get_session(launched_workspace_session["session_id"])
    events = session_repository.list_events(str(session.id))
    queries = []

    def record_query(_conn, _cursor, statement, _parameters, _context, _executemany):
        queries.append(statement)

    monkeypatch.setattr(session_clock, "_now", lambda: deadline - timedelta(seconds=1))
    event.listen(engine, "before_cursor_execute", record_query)
    try:
        assert session_timebox.session_timebox_state(session, events=events) == "running"
        assert session_clock.session_time_expired(session, events=events) is False
        assert queries == []
    finally:
        event.remove(engine, "before_cursor_execute", record_query)


@pytest.mark.parametrize("shape", ["linked", "empty", "ineligible", "non_workspace"])
def test_timebox_state_at_deadline_boundaries(
    client, launched_workspace_session, monkeypatch, shape
) -> None:
    from app.repositories.store import store

    session_id = launched_workspace_session["session_id"]
    headers = launched_workspace_session["headers"]
    progress = client.get(f"/v1/sessions/{session_id}/workspace/progress", headers=headers)
    assert progress.status_code == 200, progress.text
    row = progress.json()["deliverables"][0]
    if shape == "empty":
        cleared = client.put(
            f"/v1/sessions/{session_id}/workspace/deliverables/{row['key']}/selection",
            headers=headers, json={"artifact_id": None},
        )
        assert cleared.status_code == 200, cleared.text
    elif shape == "ineligible":
        artifact_id = row["selected_artifact_id"]
        artifact = store.candidate_workspace_artifacts[artifact_id]
        store.candidate_workspace_artifacts[artifact_id] = {**artifact, "status": "archived"}
    deadline = _deadline(client, launched_workspace_session)
    session = session_repository.get_session(session_id)
    events = session_repository.list_events(session_id)
    if shape == "non_workspace":
        session = session.model_copy(update={"policy": {"time_limit_minutes": 45}, "instrument_snapshot": {}})
    for seconds, expected in ((-1, "running"), (0, "expired"), (1, "expired")):
        monkeypatch.setattr(session_clock, "_now", lambda: deadline + timedelta(seconds=seconds))
        assert session_timebox.session_timebox_state(session, events=events) == expected


@pytest.mark.parametrize("seconds_after_deadline", [0, 1])
def test_selection_rechecks_deadline_at_event_write(
    client, launched_workspace_session, empty_slot, monkeypatch,
    seconds_after_deadline,
) -> None:
    session_id = launched_workspace_session["session_id"]
    headers = launched_workspace_session["headers"]
    deadline = _deadline(client, launched_workspace_session)
    monkeypatch.setattr(session_clock, "_now", lambda: deadline - timedelta(seconds=1))
    events_before = session_repository.list_events(session_id)
    original_append = session_repository.append_events

    def advance_before_append(session_id, events, **kwargs):
        if any(event["event_type"] == "workspace_deliverable_selection_changed" for event in events):
            monkeypatch.setattr(
                session_clock, "_now", lambda: deadline + timedelta(seconds=seconds_after_deadline),
            )
        return original_append(session_id, events, **kwargs)

    monkeypatch.setattr(session_repository, "append_events", advance_before_append)
    response = client.put(
        f"/v1/sessions/{session_id}/workspace/deliverables/{empty_slot['key']}/selection",
        headers=headers, json={"artifact_id": empty_slot["selected_artifact_id"]},
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "candidate_session_time_expired"
    assert session_repository.list_events(session_id) == events_before


def test_empty_slot_link_and_submit_refuse_after_deadline(
    client, launched_workspace_session, empty_slot, monkeypatch
) -> None:
    session_id = launched_workspace_session["session_id"]
    headers = launched_workspace_session["headers"]
    progress = client.get(
        f"/v1/sessions/{session_id}/workspace/progress", headers=headers
    )
    assert progress.status_code == 200, progress.text
    row = progress.json()["deliverables"][0]
    deadline = _deadline(client, launched_workspace_session)
    monkeypatch.setattr(
        session_clock,
        "_now",
        lambda: deadline + timedelta(seconds=1),
    )

    selected = client.put(
        f"/v1/sessions/{session_id}/workspace/deliverables/"
        f"{row['key']}/selection",
        headers=headers,
        json={"artifact_id": row["eligible_artifact_ids"][0]},
    )
    submitted = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=headers,
        json={"final_response": "too late"},
    )

    assert selected.status_code == 409, selected.text
    assert "candidate_session_time_expired" in selected.text
    assert submitted.status_code == 409, submitted.text
    assert "candidate_session_time_expired" in submitted.text


def test_exact_deadline_boundary(
    client, launched_workspace_session, monkeypatch
) -> None:
    session_id = launched_workspace_session["session_id"]
    headers = launched_workspace_session["headers"]
    deadline = _deadline(client, launched_workspace_session)

    monkeypatch.setattr(
        session_clock, "_now", lambda: deadline - timedelta(seconds=1)
    )
    inside = client.post(
        f"/v1/sessions/{session_id}/workspace/messages",
        headers=headers,
        json={"body": "one second before the deadline"},
    )
    assert inside.status_code == 201, inside.text

    monkeypatch.setattr(session_clock, "_now", lambda: deadline)
    at_deadline = client.post(
        f"/v1/sessions/{session_id}/workspace/messages",
        headers=headers,
        json={"body": "exactly at the deadline"},
    )
    assert at_deadline.status_code == 409, at_deadline.text
    assert "candidate_session_time_expired" in at_deadline.text
    assert session_timebox.session_timebox_state(
        session_repository.get_session(session_id)
    ) == "expired"


def test_empty_freeze_submits_the_empty_attempt_marker(
    client, launched_workspace_session, monkeypatch
) -> None:
    """An empty attempt submits with the empty-attempt marker; the retired scorer refuses its score job."""
    session_id = launched_workspace_session["session_id"]
    headers = launched_workspace_session["headers"]

    progress = client.get(f"/v1/sessions/{session_id}/workspace/progress", headers=headers)
    assert progress.status_code == 200, progress.text
    for row in progress.json()["deliverables"]:
        cleared = client.put(
            f"/v1/sessions/{session_id}/workspace/deliverables/{row['key']}/selection",
            headers=headers, json={"artifact_id": None},
        )
        assert cleared.status_code == 200, cleared.text

    deadline = _deadline(client, launched_workspace_session)
    monkeypatch.setattr(session_clock, "_now", lambda: deadline)
    read = client.get(f"/v1/sessions/{session_id}", headers=headers)
    assert read.status_code == 200
    assert read.json()["status"] == "submitted"

    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.jobs import JobRunModel
    from app.services.jobs import process_jobs_until_empty

    with SessionLocal() as db:
        queued = db.scalars(select(JobRunModel).where(
            JobRunModel.target_id == session_id,
            JobRunModel.job_type.in_(["score", "annotate_segments"]),
        ).order_by(JobRunModel.created_at)).all()
        assert [job.job_type for job in queued] == ["score", "annotate_segments"]
    assert client.get(f"/v1/sessions/{session_id}", headers=headers).status_code == 200
    with SessionLocal() as db:
        assert len(db.scalars(select(JobRunModel).where(
            JobRunModel.target_id == session_id, JobRunModel.job_type == "annotate_segments",
        )).all()) == 1

    process_jobs_until_empty()
    session = session_repository.get_session(session_id)
    assert session.status == "submitted"
    assert session.final_response == session_timebox.EMPTY_ATTEMPT_FINAL_RESPONSE


def test_progress_poll_triggers_freeze(
    client, launched_workspace_session, empty_slot, monkeypatch
) -> None:
    session_id = launched_workspace_session["session_id"]
    headers = launched_workspace_session["headers"]

    deadline = _deadline(client, launched_workspace_session)
    monkeypatch.setattr(session_clock, "_now", lambda: deadline - timedelta(seconds=1))
    before = client.get(f"/v1/sessions/{session_id}/workspace/progress", headers=headers)
    assert before.status_code == 200, before.text
    assert before.json()["timebox_state"] == "running"
    conditional = {**headers, "If-None-Match": before.headers["etag"]}
    assert client.get(
        f"/v1/sessions/{session_id}/workspace/progress", headers=conditional,
    ).status_code == 304
    monkeypatch.setattr(session_clock, "_now", lambda: deadline)
    progress = client.get(
        f"/v1/sessions/{session_id}/workspace/progress", headers=conditional,
    )
    assert progress.headers["etag"] != before.headers["etag"]
    assert progress.status_code == 200, progress.text
    assert progress.json()["timebox_state"] == "expired"
    unchanged = client.get(
        f"/v1/sessions/{session_id}/workspace/progress",
        headers={**headers, "If-None-Match": progress.headers["etag"]},
    )
    assert unchanged.status_code == 304
    assert unchanged.content == b""
    session = session_repository.get_session(session_id)
    assert session.status == "submitted"
    from app.services.score_submission import get_submit_owned_live_score_job

    assert get_submit_owned_live_score_job(session.tenant_id, session_id=session_id) is not None


def test_artifact_open_after_deadline_appends_no_evidence(
    client, launched_workspace_session, monkeypatch
) -> None:
    session_id = launched_workspace_session["session_id"]
    headers = launched_workspace_session["headers"]

    artifacts = client.get(
        f"/v1/sessions/{session_id}/workspace/artifacts", headers=headers
    )
    assert artifacts.status_code == 200, artifacts.text
    artifact_id = artifacts.json()["items"][0]["artifact_id"]

    _expire(monkeypatch)
    before = [
        event
        for event in session_repository.list_events(session_id)
        if event.get("event_type") == "workspace_artifact_opened"
    ]
    opened = client.get(
        f"/v1/sessions/{session_id}/workspace/artifacts/{artifact_id}",
        headers=headers,
    )
    assert opened.status_code == 200, opened.text
    after = [
        event
        for event in session_repository.list_events(session_id)
        if event.get("event_type") == "workspace_artifact_opened"
    ]
    assert len(after) == len(before)


@pytest.mark.parametrize("mutation", ["link", "submit"])
def test_full_slots_refuse_mutations_at_deadline_before_read_freezes(
    client, launched_workspace_session, monkeypatch, mutation
) -> None:
    session_id = launched_workspace_session["session_id"]
    headers = launched_workspace_session["headers"]
    from app.services.workers import touch_worker_heartbeat

    touch_worker_heartbeat("timebox-full-test-worker")
    progress = client.get(f"/v1/sessions/{session_id}/workspace/progress", headers=headers)
    assert progress.status_code == 200, progress.text
    row = progress.json()["deliverables"][0]
    deadline = _deadline(client, launched_workspace_session)
    events_before = session_repository.list_events(session_id)
    monkeypatch.setattr(session_clock, "_now", lambda: deadline + timedelta(seconds=1))

    if mutation == "link":
        response = client.put(
            f"/v1/sessions/{session_id}/workspace/deliverables/{row['key']}/selection",
            headers=headers, json={"artifact_id": row["selected_artifact_id"]},
        )
    else:
        response = client.post(
            f"/v1/sessions/{session_id}/submit", headers=headers,
            json={"final_response": "too late"},
        )
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "candidate_session_time_expired"
    assert session_repository.list_events(session_id) == events_before
    assert session_repository.get_session(session_id).status == "active"
    read = client.get(f"/v1/sessions/{session_id}", headers=headers)
    assert read.status_code == 200, read.text
    assert read.json()["status"] == "submitted"


@pytest.mark.parametrize("winner", ["freeze", "submit"])
def test_submit_races_deadline_freeze_with_same_files(
    client, launched_workspace_session, monkeypatch, winner
) -> None:
    from app.services.workers import touch_worker_heartbeat

    session_id = launched_workspace_session["session_id"]
    headers = launched_workspace_session["headers"]
    touch_worker_heartbeat("timebox-race-test-worker")
    deadline = _deadline(client, launched_workspace_session)
    monkeypatch.setattr(session_clock, "_now", lambda: deadline - timedelta(seconds=1))
    original_submit = session_repository.submit
    won = {}
    freeze_values = []

    def race_before_submit(submit_id, **submit_args):
        # Submit was admitted before 00:00; both writers now reach the real CAS.
        monkeypatch.setattr(session_clock, "_now", lambda: deadline)

        def submit_freeze(freeze_id, **freeze_args):
            freeze_values.append(freeze_args["values"])
            assert submit_args | (d := dict(values=0, read=0, built=0, effects=0)) == freeze_args | d
            assert freeze_args["values"]["final_response"] == submit_args["built"]["final_response"]
            if winner == "submit":
                won["submit"] = original_submit(submit_id, **submit_args)
            won["freeze"] = original_submit(freeze_id, **freeze_args)
            return won["freeze"]

        with monkeypatch.context() as patch:
            patch.setattr(session_repository, "submit", submit_freeze)
            frozen = session_timebox.freeze_expired_session_if_due(
                session_id, tenant_id=submit_args["tenant_id"],
            )
        assert len(freeze_values) == 1
        assert (frozen is not None) == (winner == "freeze")
        if winner == "freeze":
            won["submit"] = original_submit(submit_id, **submit_args)
        return won["submit"]

    with monkeypatch.context() as patch:
        patch.setattr(session_repository, "submit", race_before_submit)
        submitted = client.post(
            f"/v1/sessions/{session_id}/submit", headers=headers,
            json={"final_response": "Client text must not replace frozen files."},
        )
    assert submitted.status_code == (409 if winner == "freeze" else 200), submitted.text
    if winner == "freeze":
        assert submitted.json()["detail"] == "candidate_session_mutation_closed"
    assert {key: value.applied for key, value in won.items()} == {"submit": winner == "submit", "freeze": winner == "freeze"}
    stored = session_repository.get_session(session_id)
    assert stored.status == "submitted"
    assert stored.final_response == freeze_values[0]["final_response"]
    assert stored.submit_source == ("timebox" if winner == "freeze" else "participant")
    submitted_events = [
        event for event in session_repository.list_events(session_id)
        if event["event_type"] == "session_submitted"
    ]
    assert len(submitted_events) == 1
    assert submitted_events[0]["payload"]["source"] == (
        "time_expired_freeze" if winner == "freeze" else "candidate_submit"
    )
    frozen_files = submitted_events[0]["payload"]["workspace_deliverables"]
    assert len(frozen_files) == 2
    # A later Submit cannot replace the winning snapshot or add another event.
    submitted = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=headers,
        json={"final_response": "late submit racing the freeze"},
    )
    assert submitted.status_code == 409, submitted.text
    assert "candidate_session_time_expired" in submitted.text
    session = session_repository.get_session(session_id)
    assert session.final_response == stored.final_response

    events = [
        event.get("event_type")
        for event in session_repository.list_events(session_id)
    ]
    assert events.count("session_submitted") == 1


def test_workspace_reads_refuse_before_preflight(
    client, admin_headers, monkeypatch
) -> None:
    """Assessment task materials stay sealed until acknowledgement starts
    the clock — a raw API client cannot read with the clock stalled."""
    family = create_candidate_workspace_family()
    created = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Sealed run",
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
            "participant_label": "Sealed Candidate",
            "participant_email": "sealed-candidate@example.test",
        },
    )
    assert participant.status_code == 201, participant.text
    token = participant.json()["start_url"].split("token=", 1)[1]
    launched = client.post("/v1/assessment-launch", json={"token": token})
    assert launched.status_code == 201, launched.text
    headers = {"Authorization": f"Bearer {launched.json()['access_token']}"}
    session_id = launched.json()["session_id"]

    for path in ("workspace/artifacts", "workspace/messages", "workspace/progress"):
        sealed = client.get(f"/v1/sessions/{session_id}/{path}", headers=headers)
        assert sealed.status_code == 409, f"{path}: {sealed.text}"
        assert "candidate_preflight_required" in sealed.text


def test_workspace_seal_covers_all_candidate_reads(
    client, admin_headers, monkeypatch
) -> None:
    family = create_candidate_workspace_family()
    created = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Seal matrix run",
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
            "participant_label": "Seal Matrix Candidate",
            "participant_email": "seal-matrix@example.test",
        },
    )
    assert participant.status_code == 201, participant.text
    token = participant.json()["start_url"].split("token=", 1)[1]
    launched = client.post("/v1/assessment-launch", json={"token": token})
    assert launched.status_code == 201, launched.text
    headers = {"Authorization": f"Bearer {launched.json()['access_token']}"}
    session_id = launched.json()["session_id"]

    sealed_paths = (
        "workspace/artifacts",
        "workspace/messages",
        "workspace/progress",
        "workspace/conversation",
        "workspace/runtime-profile",
    )
    for path in sealed_paths:
        sealed = client.get(f"/v1/sessions/{session_id}/{path}", headers=headers)
        assert sealed.status_code == 409, f"{path}: {sealed.text}"
        assert "candidate_preflight_required" in sealed.text


def test_interrupted_freeze_heals_on_later_read(
    client, launched_workspace_session, monkeypatch
) -> None:
    """An older build's freeze that committed the status alone is healed by a
    later candidate read (quiet-period reconciler)."""
    from session_fixture_writes import submit_like_an_older_build

    session_id = launched_workspace_session["session_id"]
    headers = launched_workspace_session["headers"]

    _expire(monkeypatch)
    real_submit = session_repository.submit
    monkeypatch.setattr(session_repository, "submit", submit_like_an_older_build(real_submit))
    with pytest.raises(RuntimeError, match="injected_crash_after_status_write"):
        client.get(f"/v1/sessions/{session_id}", headers=headers)

    session = session_repository.get_session(session_id)
    assert session.status == "submitted"
    assert not any(
        event.get("event_type") == "session_submitted"
        for event in session_repository.list_events(session_id)
    )

    monkeypatch.setattr(session_repository, "submit", real_submit)
    # Inside the quiet period the reconciler stays silent (a normal submit
    # mid-write must never be mistaken for a crashed freeze) …
    quiet = client.get(f"/v1/sessions/{session_id}", headers=headers)
    assert quiet.status_code == 200, quiet.text
    assert not any(
        event.get("event_type") == "session_submitted"
        for event in session_repository.list_events(session_id)
    )
    # … and past it, the crashed freeze heals.
    _expire(monkeypatch, hours=13)
    healed = client.get(f"/v1/sessions/{session_id}", headers=headers)
    assert healed.status_code == 200, healed.text

    events = [
        event.get("event_type")
        for event in session_repository.list_events(session_id)
    ]
    assert events.count("session_submitted") == 1
    assert events.count("session_time_expired") == 1

    from app.services.score_submission import get_submit_owned_live_score_job

    session = session_repository.get_session(session_id)
    job = get_submit_owned_live_score_job(
        session.tenant_id, session_id=str(session_id)
    )
    assert job is not None


def test_lost_event_append_skips_analytics_emit(
    client, launched_workspace_session, monkeypatch
) -> None:
    """A finalizer whose lifecycle batch was fully deduplicated (a concurrent
    writer won the append) must not re-emit the analytics event."""
    session_id = launched_workspace_session["session_id"]
    headers = launched_workspace_session["headers"]

    emits: list[str] = []
    from app.services import analytics_events

    monkeypatch.setattr(
        analytics_events,
        "emit_session_submitted",
        lambda session: emits.append(str(session.id)),
    )

    _expire(monkeypatch)
    first = client.get(f"/v1/sessions/{session_id}", headers=headers)
    assert first.status_code == 200
    assert len(emits) == 1

    # Replaying the finalizer tail against the already-frozen session (the
    # lost-race shape): every event dedups, so no second emit.
    from app.services.cowork_brief import select_cowork_submission_snapshot

    session = session_repository.get_session(session_id)
    events_before = session_repository.list_events(session_id)
    session_timebox._append_freeze_events_and_side_effects(
        session,
        tenant_id=session.tenant_id,
        source="time_expired_freeze",
        submission_text=session.final_response,
        final_response=session.final_response,
        selected=select_cowork_submission_snapshot(
            session.instrument_snapshot,
            session_id=session_id,
            tenant_id=session.tenant_id,
        ),
    )
    assert len(emits) == 1
    assert session_repository.list_events(session_id) == events_before
