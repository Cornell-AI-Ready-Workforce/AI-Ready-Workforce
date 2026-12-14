from contextlib import nullcontext
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_user_context
from app.api.v1.router import api_router
from app.core.security import UserContext
from app.events import build_stream_events
from app.repositories import session_clock
from app.repositories.runtime import session_repository
from app.schemas.sessions import Session


@pytest.fixture()
def attempt(monkeypatch):
    from app.db import router
    from app.repositories import session_reads, timebox_events
    from app.repositories.store import store

    app = FastAPI()
    app.include_router(api_router)
    user = UserContext(role="candidate", user_id="owner", organization_id="tenant_a", org_slug="tenant-a")
    app.dependency_overrides[get_user_context] = lambda: user
    session = Session(tenant_id=user.tenant_id, task_family_id=uuid4(), candidate_id=user.user_id,
                      policy={"time_limit_minutes": 3}, instrument_snapshot={"flow_config": {"scoring_protocol": "steps_v1"}})
    clock = [datetime(2026, 12, 13, tzinfo=timezone.utc)]
    events = [asdict(event) for event in build_stream_events([{
        "event_type": "session_started", "occurred_at": clock[0], "payload": {"source": "preflight_accepted"},
    }], producer="session_lifecycle")]
    db = Mock()

    def append(connection, key, batch):
        assert connection is db and str(key) == str(session.id)
        events.extend(asdict(event) for event in batch)
        return len(batch)

    monkeypatch.setattr(session_clock, "_now", lambda: clock[0])
    monkeypatch.setattr(session_repository, "get_session", lambda key: session)
    monkeypatch.setattr(router, "get_session_for_current_tenant", lambda: nullcontext(db))
    monkeypatch.setattr(session_reads, "lock_session", lambda connection, tenant, key: session)
    monkeypatch.setattr(timebox_events, "list_timebox_events", lambda key, **kwargs: list(events))
    monkeypatch.setattr(store.session_events, "append_batch_in", append)
    client = TestClient(app)

    def post(action):
        return client.post(f"/v1/sessions/{session.id}/timebox/{action}")

    return post, session, events, clock


def test_pause_resume_preserves_time_and_numbers_each_pair_once(attempt):
    post, session, events, clock = attempt
    clock[0] += timedelta(seconds=61)
    paused = post("pause")
    assert paused.status_code == 200
    assert paused.json() == {"timebox_state": "paused", "timebox_deadline_at": None,
                             "timebox_remaining_seconds": 119, "time_remaining_minutes": 2}
    clock[0] += timedelta(days=2)
    assert post("pause").json() == paused.json()
    resumed = post("resume")
    assert resumed.status_code == 200
    assert resumed.json()["timebox_state"] == "running"
    assert resumed.json()["timebox_remaining_seconds"] == 119
    assert datetime.fromisoformat(resumed.json()["timebox_deadline_at"]) == clock[0] + timedelta(seconds=119)
    assert post("resume").json() == resumed.json()
    assert post("pause").status_code == 200
    assert post("resume").status_code == 200
    assert [event["producer_event_id"] for event in events[1:]] == [
        f"session-timebox-{kind}:{session.id}:{n}" for n in (1, 2) for kind in ("paused", "resumed")
    ]
    assert all(event["producer"] == "session_lifecycle" and event["payload"] == {} for event in events[1:])


@pytest.mark.parametrize("action,case,code", [
    ("pause", "closed", "candidate_workspace_mutation_closed"),
    ("resume", "closed", "candidate_workspace_mutation_closed"),
    ("pause", "deferred", "attempt_not_running"),
    ("pause", "deadline", "candidate_session_time_expired"),
    ("pause", "busy", "assistant_turn_in_progress"),
])
def test_transition_refusals_leave_stream_intact(attempt, action, case, code):
    post, session, events, clock = attempt
    if case == "closed":
        session.status = "submitted"
    elif case == "deferred":
        events.append({"event_type": "session_timebox_tour_deferred"})
    elif case == "deadline":
        clock[0] += timedelta(minutes=3)
    elif case == "busy":
        events.append({"event_type": "assistant_turn_started", "payload": {"assistant_turn_id": "turn"}})
    before = list(events)
    response = post(action)
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == code
    assert events == before


@pytest.mark.parametrize("field,value,status", [("tenant_id", "tenant_b", 404), ("candidate_id", "other", 403)])
def test_only_owner_can_change_clock(attempt, field, value, status):
    post, session, events, clock = attempt
    setattr(session, field, value)
    for action in ("pause", "resume"):
        assert post(action).status_code == status
    assert len(events) == 1


@pytest.mark.parametrize("code", [
    "candidate_session_paused", "candidate_session_submit_paused", "candidate_session_time_expired",
    "candidate_workspace_mutation_closed", "attempt_not_running", "assistant_turn_in_progress",
])
def test_conflict_code_survives_the_candidate_proxy_boundary(code):
    from fastapi import Request
    from app.main import _error_payload

    request = Request({"type": "http", "headers": []})
    payload = _error_payload(request=request, status_code=409, detail=code)
    assert payload["error_code"] == code
