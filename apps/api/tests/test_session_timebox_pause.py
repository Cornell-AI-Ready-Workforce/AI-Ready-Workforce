from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from app.events import SCHEMA_VERSION, EventValidationError, build_stream_events
from app.repositories import session_clock
from app.services import session_timebox
from app.services.candidate_session_access import require_candidate_session_mutable
from app.services.candidate_workspace_turn.lifecycle import (
    CandidateWorkspaceAssistantTurnError,
    _reject_start_if_other_turn_active,
)
from app.services.scoring import compute_objective_metrics

START = datetime(2026, 12, 13, tzinfo=timezone.utc)
SESSION = {"id": "example", "status": "active", "policy": {"time_limit_minutes": 5}}


def _event(kind, seconds):
    return {
        "event_type": kind, "occurred_at": (START + timedelta(seconds=seconds)).isoformat(),
        "schema_version": SCHEMA_VERSION, "trust_class": "server_authoritative",
        "actor": "system", "producer": "session_lifecycle",
        "payload": {"source": "preflight_accepted"} if kind == "session_started" else {},
    }


@pytest.mark.parametrize("kind", ["session_timebox_paused", "session_timebox_resumed"])
def test_only_lifecycle_records_clock_transitions(kind):
    with pytest.raises(EventValidationError):
        build_stream_events([{"event_type": kind}], producer="session_ingest")
    event, = build_stream_events([{"event_type": kind}], producer="session_lifecycle")
    assert event.actor == "system"
    assert event.payload == {}


def test_open_pause_stops_expiry_and_keeps_fractional_seconds(monkeypatch):
    events = [_event("session_started", 0), _event("session_timebox_paused", 20),
              _event("session_timebox_resumed", 90), _event("session_timebox_paused", 100.5)]
    monkeypatch.setattr(session_clock, "_now", lambda: START + timedelta(days=3))
    assert session_clock.session_deadline(SESSION, events=events) is None
    assert not session_clock.session_time_expired(SESSION, events=events)
    assert session_timebox.session_timebox_state(SESSION, events=events) == "paused"
    assert session_clock.session_remaining_seconds(SESSION, events=events) == 270


def test_stream_order_clamps_negative_pause_and_loads_clock_once(monkeypatch):
    events = [_event("session_started", 0), _event("session_timebox_paused", 20),
              _event("session_timebox_resumed", 19), _event("session_timebox_paused", 80),
              _event("session_timebox_resumed", 92)]
    reads = []
    monkeypatch.setattr(session_clock, "list_timebox_events", lambda key: reads.append(key) or events)
    assert session_clock.session_deadline(SESSION) == START + timedelta(seconds=312)
    assert reads == ["example"]
    monkeypatch.setattr(session_clock, "_now", lambda: START + timedelta(seconds=312))
    assert session_clock.mutation_refusal(SESSION, events=events) == "candidate_session_time_expired"


def test_paused_candidate_write_refused_before_run_check(monkeypatch):
    events = [_event("session_started", 0), _event("session_timebox_paused", 30)]
    monkeypatch.setattr(session_clock, "list_timebox_events", lambda key: events)
    with pytest.raises(HTTPException) as error:
        require_candidate_session_mutable(SESSION)
    assert error.value.status_code == 409
    assert error.value.detail == "candidate_session_paused"


def test_pause_wins_between_assistant_admission_and_start_append():
    guard = _reject_start_if_other_turn_active(turn_id="turn", request_message_id="request")
    with pytest.raises(CandidateWorkspaceAssistantTurnError, match="candidate_session_paused"):
        guard([_event("session_timebox_paused", 12)])


def test_first_action_excludes_only_pauses_before_it():
    events = [_event("session_started", 0), _event("session_timebox_paused", 10),
              _event("session_timebox_resumed", 50.5), _event("sql_query_run", 70),
              _event("session_timebox_paused", 71), _event("session_timebox_resumed", 90)]
    assert compute_objective_metrics(events)["time_to_first_action_ms"] == 29_500


def test_returning_through_study_entry_does_not_freeze_early(monkeypatch):
    from types import SimpleNamespace
    from uuid import uuid4

    session = SimpleNamespace(id=uuid4(), tenant_id="tenant", status="active")
    monkeypatch.setattr(session_clock.session_repository, "get_session", lambda key: session)
    monkeypatch.setattr(session_timebox, "session_timebox_state", lambda row: "paused")
    monkeypatch.setattr(session_timebox, "_unfinalizable", lambda row: False)
    monkeypatch.setattr(session_timebox, "_finalize_session", lambda row, **kwargs: row)
    assert session_timebox.freeze_expired_session_if_due(
        session.id, tenant_id="tenant", submit_source="autorevoke",
    ) is None
    assert session_timebox.freeze_expired_session_if_due(
        session.id, tenant_id="tenant", submit_source="autorevoke", journey_expired=True,
    ) is session


@pytest.mark.parametrize("endpoint", ["feedback", "appeal"])
def test_candidate_writes_outside_workspace_also_stop_at_pause(monkeypatch, endpoint):
    from types import SimpleNamespace
    from uuid import uuid4
    from app.api.v1.endpoints import appeals, assistant
    from app.schemas.sessions import Session

    user = SimpleNamespace(tenant_id="tenant", user_id="candidate")
    session = Session(tenant_id=user.tenant_id, candidate_id=user.user_id, task_family_id=uuid4(),
                      policy=SESSION["policy"], instrument_snapshot={"flow_config": {"scoring_protocol": "steps_v1"}})
    events = [_event("session_started", 0), _event("session_timebox_paused", 5)]
    monkeypatch.setattr(session_clock, "list_timebox_events", lambda key: events)
    monkeypatch.setattr(session_clock.session_repository, "get_session", lambda key: session)
    monkeypatch.setattr(assistant, "refuse_retired_session", lambda row: None)
    monkeypatch.setattr(assistant, "store", SimpleNamespace(assistant_feedback={}))
    monkeypatch.setattr(appeals, "store", SimpleNamespace(appeal_requests={}))
    monkeypatch.setattr(appeals, "audit", lambda *args: pytest.fail("appeal written during pause"))
    monkeypatch.setattr(assistant.session_digest_service, "refresh", lambda *a, **kw: pytest.fail("feedback written"))
    with pytest.raises(HTTPException) as error:
        if endpoint == "feedback":
            assistant.submit_assistant_feedback(session.id, assistant.AssistantFeedbackRequest(helpful=True), user)
        else:
            appeals.create_appeal(appeals.AppealCreateRequest(session_id=session.id, reason="test"), user)
    assert error.value.status_code == 409
    assert error.value.detail == "candidate_session_paused"
