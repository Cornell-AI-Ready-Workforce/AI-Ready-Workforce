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


@pytest.mark.parametrize("resumed_at,next_action,expected_ms", [
    (50, 70, 30_000),
    (50, 50, 10_000),
    (50, None, None),
    (None, None, None),
])
def test_artifact_open_during_pause_is_not_the_first_action(resumed_at, next_action, expected_ms):
    from app.events.scoring_evidence import scoring_evidence_projection

    events = [_event("session_started", 0), _event("session_timebox_paused", 10)]
    if resumed_at is not None:
        events.append(_event("session_timebox_resumed", resumed_at))
    # An open can reach the stream after resume even though its timestamp falls inside the pause.
    events.append({**_event("workspace_artifact_opened", 20), "producer": "candidate_workspace", "actor": "candidate"})
    if next_action is not None:
        events.append({**_event("artifact_revision_saved", next_action), "producer": "candidate_workspace",
                       "actor": "candidate"})
    evidence = scoring_evidence_projection(events)
    assert evidence[1]["event_type"] == "workspace_artifact_opened"
    assert compute_objective_metrics(evidence, clock_events=events)["time_to_first_action_ms"] == expected_ms


def test_returning_through_study_entry_does_not_freeze_early(monkeypatch):
    from types import SimpleNamespace
    from uuid import uuid4

    session = SimpleNamespace(id=uuid4(), tenant_id="tenant", status="active", policy=SESSION["policy"])
    monkeypatch.setattr(session_clock.session_repository, "get_session", lambda key: session)
    events = [_event("session_started", 0), _event("session_timebox_paused", 10)]
    monkeypatch.setattr(session_clock, "list_timebox_events", lambda key: events)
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


@pytest.mark.parametrize("entry", ["study", "access", "resume_before_lock", "expired_access"])
def test_journey_limit_submits_started_work(monkeypatch, entry):
    from types import SimpleNamespace
    from uuid import uuid4

    from app.models.assessments import AssessmentParticipantModel
    from app.repositories.session_writes import SessionTransition
    from app.schemas.sessions import Session
    from app.services import assessment_runs_access as access, session_finalization

    session = Session(tenant_id="tenant", candidate_id="owner", task_family_id=uuid4(),
                      policy={"time_limit_minutes": 60},
                      instrument_snapshot={"flow_config": {"scoring_protocol": "steps_v1"}})
    participant = {"session_id": str(session.id), "organization_id": session.tenant_id,
                   "run_id": str(uuid4()), "launched_at": START}
    now = START + timedelta(hours=24)
    events = [_event("session_started", 0)]
    resume = _event("session_timebox_resumed", 23 * 3600 + 50 * 60)
    if entry != "expired_access":
        events.append(_event("session_timebox_paused", 20 * 60))
        if entry != "resume_before_lock":
            events.append(resume)
    monkeypatch.setattr(access, "_now", lambda: now)
    monkeypatch.setattr(session_clock, "_now", lambda: now)
    monkeypatch.setattr(session_clock, "list_timebox_events", lambda key: list(events))
    repository = session_clock.session_repository
    monkeypatch.setattr(repository, "get_session", lambda key: session)
    monkeypatch.setattr(session_timebox, "_run_freeze_side_effects", lambda *args, **kwargs: None)
    monkeypatch.setattr(session_finalization, "list_timebox_events", lambda key, db: list(events))
    monkeypatch.setattr(session_finalization, "mirror_submission", lambda *args, **kwargs: None)
    written = []

    def append(db, key, batch, **kwargs):
        written.extend(event.event_type for event in batch)
        return len(batch)

    def submit(key, *, effects, values, **kwargs):
        if entry == "resume_before_lock":
            events.append(resume)
        db = SimpleNamespace(scalar=lambda query: AssessmentParticipantModel(**participant))
        effects(db, SimpleNamespace(scoring_protocol="steps_v1"))
        session.status = "submitted"
        session.submit_source = values["submit_source"]
        return SessionTransition(applied=True, status=session.status)

    monkeypatch.setattr(repository, "submit", submit)
    monkeypatch.setattr(session_finalization.store.session_events, "append_batch_in", append)
    if entry.endswith("access"):
        access.require_assessment_participant_accessible(participant)
    else:
        access.freeze_before_autorevoke(participant)
    assert session.status == "submitted"
    assert session.submit_source == "autorevoke"
    assert written.count("session_submitted") == 1
    assert "session_voided" not in written
    assert ("session_time_expired" in written) == (entry == "expired_access")


def test_artifact_read_already_paused_returns_the_artifact_without_an_open(monkeypatch):
    from uuid import uuid4

    from app.api.v1.endpoints import candidate_workspace as endpoint
    from app.core.security import UserContext

    session_id, artifact_id = uuid4(), uuid4()
    events = [_event("session_started", 0), _event("session_timebox_paused", 8)]
    monkeypatch.setattr(session_clock.session_repository, "append_events",
                        lambda *args, **kwargs: pytest.fail("unexpected open during pause"))
    user = UserContext(role="candidate", user_id="owner", organization_id="tenant_a", org_slug="tenant-a")
    session = {**SESSION, "id": str(session_id)}
    artifact = {"artifact_id": str(artifact_id), "tenant_id": user.tenant_id, "session_id": str(session_id),
                "title": "memo.md", "artifact_type": "document", "status": "draft",
                "created_by_actor": "candidate", "created_at": START, "updated_at": START}
    monkeypatch.setattr(session_clock, "_now", lambda: START + timedelta(seconds=9))
    monkeypatch.setattr(session_clock.session_repository, "list_events", lambda key: events)
    monkeypatch.setattr(endpoint, "get_session_for_access", lambda *args: session)
    monkeypatch.setattr(endpoint.workspace_service, "get_artifact", lambda key: artifact)
    result = endpoint.get_workspace_artifact(session_id, artifact_id, user=user)
    assert result.artifact_id == str(artifact_id)


@pytest.mark.parametrize("operation", ["transcribed", "failed"])
def test_pause_commits_before_dictation_append(monkeypatch, operation):
    from uuid import uuid4

    from app.services import workspace_dictation as dictation

    session_id = uuid4()
    writes = []

    def append(key, batch, *, guard=None, **kwargs):
        if guard:
            guard([_event("session_started", 0), _event("session_timebox_paused", 10)])
        writes.extend(batch)

    monkeypatch.setattr(session_clock.session_repository, "append_events", append)

    def transcribe(*args, **kwargs):
        if operation == "failed":
            raise RuntimeError("provider unavailable")
        return {"transcript_text": "example"}

    monkeypatch.setattr(dictation, "_create_recording", lambda **kwargs: False)
    monkeypatch.setattr(dictation, "_update_recording", lambda **kwargs: False)
    monkeypatch.setattr(dictation, "transcribe_oral_response", transcribe)
    with pytest.raises(HTTPException) as error:
        dictation.transcribe_workspace_dictation(
            tenant_id="tenant_a", session_id=str(session_id), audio_bytes=b"audio",
            media_type="audio/webm", duration_ms=200, raw_content_retained=False,
        )
    assert error.value.status_code == 409
    assert error.value.detail == "candidate_session_paused"
    assert writes == []


def test_dry_run_counts_only_never_started_timer_as_revoked(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from uuid import uuid4

    from app.core.principal_context import PrincipalContext, with_principal
    from app.schemas.sessions import Session
    from app.services import assessment_autorevoke as sweep, assessment_runs_access as access

    now = START + timedelta(hours=24)
    sessions = [Session(tenant_id="tenant", candidate_id=str(uuid4()), task_family_id=uuid4(),
                        policy={"time_limit_minutes": 60},
                        instrument_snapshot={"flow_config": {"scoring_protocol": "steps_v1"}}) for _ in range(2)]
    rows = [{"session_id": str(s.id), "organization_id": s.tenant_id, "id": str(uuid4()),
             "run_id": str(uuid4()), "launched_at": START} for s in sessions]
    streams = {
        str(sessions[0].id): [],
        str(sessions[1].id): [_event("session_started", 0), _event("session_timebox_paused", 1200),
                              _event("session_timebox_resumed", 85800)],
    }
    monkeypatch.setattr(access, "_now", lambda: now)
    monkeypatch.setattr(session_clock, "_now", lambda: now)
    monkeypatch.setattr(sweep, "get_session_for_current_tenant", lambda: nullcontext(SimpleNamespace(scalars=lambda q: rows)))
    monkeypatch.setattr(sweep, "_participant_payload_from_row", lambda row: row)
    monkeypatch.setattr(session_clock.session_repository, "get_session", {s.id: s for s in sessions}.get)
    monkeypatch.setattr(session_clock.session_repository, "list_events", lambda key: streams[str(key)])
    with with_principal(PrincipalContext(tenant_id="tenant", user_id="system", actor_type="worker")):
        assert sweep.autorevoke_current_tenant(dry_run=True) == 1


@pytest.mark.parametrize("role", ["admin", "hiring_manager", "hiring_specialist"])
def test_staff_progress_keeps_full_minutes_until_tour_cap(monkeypatch, role):
    from types import SimpleNamespace
    from uuid import uuid4

    from fastapi import Request, Response
    from app import projections
    from app.api.v1.endpoints import candidate_workspace as endpoint
    from app.core.security import UserContext

    started = START
    now = started + timedelta(seconds=30)
    monkeypatch.setattr("app.services.candidate_workspace._now_utc", lambda: now)
    monkeypatch.setattr(session_clock, "_now", lambda: now)
    session_id = uuid4()
    user = UserContext(role=role, user_id="staff", organization_id="tenant_a", org_slug="tenant-a")
    session = {
        "id": str(session_id), "tenant_id": user.tenant_id, "candidate_id": "owner", "status": "active",
        "task_family_id": str(uuid4()), "policy": {"time_limit_minutes": 30},
        "_instrument_snapshot": {"flow_config": {}},
    }
    events = [_event("session_started", 0), _event("session_timebox_tour_deferred", 0)]
    monkeypatch.setattr(endpoint, "workspace_poll_version", lambda *a, **kw: "stable")
    monkeypatch.setattr(endpoint, "get_session_for_access", lambda *a, **kw: session)
    monkeypatch.setattr(projections, "load_stream_slice", lambda *a, **kw: SimpleNamespace(events=events))
    monkeypatch.setattr(projections, "session_progress", lambda *a, **kw: [])
    response = Response()
    during = endpoint.get_workspace_progress(session_id, Request({"type": "http", "headers": []}), response, user)
    expected = {"steps": [], "deliverables": [], "timebox_state": "running", "time_remaining_minutes": 30,
                "timebox_deadline_at": None, "timebox_remaining_seconds": None}
    assert during.model_dump() == expected
    now = started + timedelta(minutes=4, seconds=1)
    request = Request({"type": "http", "headers": [(b"if-none-match", response.headers["etag"].encode())]})
    after = endpoint.get_workspace_progress(session_id, request, Response(), user)
    assert after.model_dump() == {
        **expected, "time_remaining_minutes": 29, "timebox_remaining_seconds": 1739,
        "timebox_deadline_at": started + timedelta(minutes=33),
    }
