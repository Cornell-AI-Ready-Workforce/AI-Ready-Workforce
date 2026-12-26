from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import Request, Response

from app import projections
from app.api.v1.endpoints import candidate_workspace as endpoint
from app.core.security import UserContext, issue_access_token
from app.events.envelope import SCHEMA_VERSION
from app.services import session_timebox
from app.repositories import session_clock
from app.services.candidate_workspace import workspace_service
from app.repositories.runtime import session_repository
from app.services.org_directory import ensure_organization
from app.repositories.store import store
from test_candidate_workspace_api import _artifact, _assistant_turn_event, _post_message, _session


@pytest.mark.parametrize("session_status", ["active", "ready", "in_progress"])
@pytest.mark.parametrize("validator", ["etag", "*"])
def test_expired_mutable_progress_retries_freeze_before_conditional_response(monkeypatch, session_status, validator):
    now = datetime(2026, 10, 20, 12, tzinfo=timezone.utc)
    clock = [now]
    monkeypatch.setattr("app.services.candidate_workspace._now_utc", lambda: clock[0])
    monkeypatch.setattr(session_clock, "_now", lambda: clock[0])
    session_id = uuid4()
    user = UserContext(role="candidate", user_id="candidate_1", organization_id="tenant_a", org_slug="tenant-a")
    session = {
        "id": str(session_id), "tenant_id": "tenant_a", "candidate_id": "candidate_1", "status": session_status,
        "task_family_id": str(uuid4()), "policy": {"time_limit_minutes": 30},
        "_instrument_snapshot": {"flow_config": {}}, "updated_at": now.isoformat(),
    }
    events = [{"event_type": "session_started", "occurred_at": now - timedelta(minutes=40),
               "schema_version": SCHEMA_VERSION, "trust_class": "server_authoritative",
               "producer": "session_lifecycle", "actor": "system", "payload": {"source": "preflight_accepted"}}]
    freeze_calls = []
    # A concurrent workspace revision can defeat finalization's status write.
    monkeypatch.setattr(session_timebox, "freeze_expired_session_if_due",
                        lambda *a, **kw: freeze_calls.append(1) or None)
    monkeypatch.setattr(endpoint, "workspace_poll_version", lambda *a, **kw: "version")
    monkeypatch.setattr(endpoint, "get_session_for_access", lambda *a, **kw: session)
    monkeypatch.setattr(projections, "load_stream_slice", lambda *a, **kw: SimpleNamespace(events=events))
    monkeypatch.setattr(projections, "session_progress", lambda *a, **kw: [])

    def request(tag=""):
        return Request({"type": "http", "headers": [(b"if-none-match", tag.encode())]})

    response = Response()
    first = endpoint.get_workspace_progress(session_id, request(), response, user)
    assert first.timebox_state == "expired"
    assert len(freeze_calls) == 1
    clock[0] += timedelta(hours=6)
    tag = response.headers["etag"] if validator == "etag" else "*"
    second = endpoint.get_workspace_progress(session_id, request(tag), Response(), user)
    # The freeze reruns; an unchanged result then answers 304 with the rebuilt tag, as on base.
    assert len(freeze_calls) == 2
    assert second.status_code == 304
    assert second.headers["etag"] == response.headers["etag"]
    assert second.headers["cache-control"] == "private, no-cache"


@pytest.mark.parametrize("endpoint", ["artifacts", "conversation", "progress"])
def test_poll_etag_preserves_body_and_tracks_messages_and_revisions(client, candidate_headers, endpoint, monkeypatch):
    from app import projections
    from app.api.v1.endpoints import candidate_workspace

    session_id = _session()
    artifact = _artifact(session_id)
    url = f"/v1/sessions/{session_id}/workspace/{endpoint}"
    first = client.get(url, headers=candidate_headers)
    assert first.status_code == 200
    tag = first.headers["etag"]
    assert tag.startswith('"') and tag.endswith('"')
    def reject_body_build(*args, **kwargs):
        raise AssertionError("an unchanged poll must not build the full response")

    with monkeypatch.context() as patch:
        owner, method = {
            "artifacts": (candidate_workspace, "read_workspace_artifacts"),
            "conversation": (workspace_service, "conversation_items"),
            "progress": (projections, "session_progress"),
        }[endpoint]
        patch.setattr(owner, method, reject_body_build)
        unchanged = client.get(url, headers={**candidate_headers, "If-None-Match": tag})
    assert unchanged.status_code == 304
    assert unchanged.content == b""
    assert unchanged.headers["etag"] == tag
    unmatched = client.get(url, headers={**candidate_headers, "If-None-Match": '"old"'})
    assert unmatched.json() == first.json()
    for change in ("message", "revision"):
        if change == "message":
            workspace_service.append_message(
                session_id=session_id, role="candidate", body="Test message", created_by_actor="candidate",
            )
        else:
            workspace_service.append_revision(
                artifact_id=artifact["artifact_id"], base_revision_id=artifact["latest_revision_id"],
                content="After", created_by_actor="system",
            )
        changed = client.get(url, headers={**candidate_headers, "If-None-Match": tag})
        if endpoint == "artifacts" and change == "message":
            # A message changes no file, so the poll must not resend the file bodies.
            assert changed.status_code == 304
            continue
        assert changed.status_code == 200, changed.text
        assert changed.headers["etag"] != tag
        assert changed.json() == client.get(url, headers=candidate_headers).json()
        tag = changed.headers["etag"]
    # GET uses weak comparison, including an If-None-Match list.
    assert client.get(url, headers={**candidate_headers, "If-None-Match": f'"old", W/{tag}'}).status_code == 304
    assert client.get(url, headers={**candidate_headers, "If-None-Match": "*"}).status_code == 304


@pytest.mark.parametrize("endpoint", ["artifacts", "conversation", "progress"])
def test_poll_etag_does_not_bypass_tenant_or_candidate_access(client, candidate_headers, endpoint):
    session_id = _session()
    url = f"/v1/sessions/{session_id}/workspace/{endpoint}"
    tag = client.get(url, headers=candidate_headers).headers["etag"]
    for tenant, candidate in (("tenant_b", "candidate_1"), ("tenant_a", "candidate_2")):
        ensure_organization(tenant)
        token = issue_access_token(role="candidate", user_id=candidate, organization_id=tenant).access_token
        response = client.get(url, headers={"Authorization": f"Bearer {token}", "If-None-Match": tag})
        assert response.status_code == 404
        assert "etag" not in response.headers
    session = session_repository.get_session(session_id)
    session_repository.save_session(session.model_copy(update={"status": "void"}))
    assert client.get(url, headers={**candidate_headers, "If-None-Match": tag}).status_code == 410


def test_artifact_etag_changes_after_content_purge(client, candidate_headers):
    session_id = _session()
    artifact = _artifact(session_id)
    url = f"/v1/sessions/{session_id}/workspace/artifacts"
    tag = client.get(url, headers=candidate_headers).headers["etag"]
    revision_id = artifact["latest_revision_id"]
    revision = store.candidate_workspace_artifact_revisions[revision_id]
    store.candidate_workspace_artifact_revisions[revision_id] = {
        **revision, "content": None, "content_purged_at": datetime.now(timezone.utc),
    }
    response = client.get(url, headers={**candidate_headers, "If-None-Match": tag})
    assert response.status_code == 200
    assert response.headers["etag"] != tag
    assert response.json()["items"][0]["latest_revision"]["content"] is None


def test_progress_etag_tracks_clock_without_new_evidence(client, candidate_headers, monkeypatch):
    now = datetime.now(timezone.utc)
    clock = [now]
    monkeypatch.setattr("app.services.candidate_workspace._now_utc", lambda: clock[0])
    monkeypatch.setattr("app.repositories.session_clock._now", lambda: clock[0])
    session_id = _session(policy={"time_limit_minutes": 30})
    session_repository.append_events(session_id, [{
        "event_type": "session_started", "payload": {"source": "preflight_accepted"}, "occurred_at": now,
    }], producer="session_lifecycle")
    url = f"/v1/sessions/{session_id}/workspace/progress"
    first = client.get(url, headers=candidate_headers)
    clock[0] += timedelta(seconds=61)
    response = client.get(url, headers={**candidate_headers, "If-None-Match": first.headers["etag"]})
    assert response.status_code == 200
    assert response.headers["etag"] != first.headers["etag"]
    assert response.json()["time_remaining_minutes"] == 29


def test_conversation_etag_expires_active_turn_without_new_events(client, candidate_headers, monkeypatch):
    from app.api import workspace_conversation_poll

    now = datetime.now(timezone.utc)
    clock = [now]

    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0].astimezone(tz)

    monkeypatch.setattr("app.services.candidate_workspace_turn.lifecycle._now_utc", lambda: clock[0])
    monkeypatch.setattr(workspace_conversation_poll, "datetime", FrozenDatetime)
    session_id = _session()
    request_message_id = _post_message(client, candidate_headers, session_id, "Revise the memo.")
    session_repository.append_events(session_id, [{
        **_assistant_turn_event("assistant_turn_started", "turn-orphaned", request_message_id),
        "occurred_at": now - timedelta(seconds=899),
    }], producer="assistant")
    before_events = session_repository.list_events(session_id)
    url = f"/v1/sessions/{session_id}/workspace/conversation"
    first = client.get(url, headers=candidate_headers)
    assert first.status_code == 200, first.text
    assert first.json()["active_turn"]["assistant_turn_id"] == "turn-orphaned"

    def reject_body_build(*args, **kwargs):
        raise AssertionError("an unchanged active poll must not build the full response")

    with monkeypatch.context() as patch:
        patch.setattr(workspace_service, "conversation_items", reject_body_build)
        for validator in (first.headers["etag"], f'"old", W/{first.headers["etag"]}'):
            unchanged = client.get(url, headers={**candidate_headers, "If-None-Match": validator})
            assert unchanged.status_code == 304
            assert unchanged.content == b""
            assert unchanged.headers["etag"] == first.headers["etag"]
    assert session_repository.list_events(session_id) == before_events

    message_id = _post_message(client, candidate_headers, session_id, "Revise the memo.")
    before_events = session_repository.list_events(session_id)
    changed = client.get(url, headers={**candidate_headers, "If-None-Match": first.headers["etag"]})
    assert changed.status_code == 200, changed.text
    assert changed.json()["active_turn"] == first.json()["active_turn"]
    assert changed.json()["items"][-1]["message"]["message_id"] == message_id
    assert changed.headers["etag"] != first.headers["etag"]

    tag_hash, expiry = changed.headers["etag"].removesuffix('"').split(";expires=")
    assert datetime.fromisoformat(expiry) == now + timedelta(seconds=1)
    for forged_expiry in (
        (now + timedelta(minutes=15)).isoformat(),
        now.replace(tzinfo=None).isoformat(),
        "invalid",
    ):
        forged = f'{tag_hash};expires={forged_expiry}"'
        rejected = client.get(url, headers={**candidate_headers, "If-None-Match": forged})
        assert rejected.status_code == 200, rejected.text
        assert rejected.json() == changed.json()
        assert rejected.headers["etag"] == changed.headers["etag"]

    clock[0] += timedelta(seconds=1)
    expired = client.get(url, headers={**candidate_headers, "If-None-Match": changed.headers["etag"]})
    assert expired.status_code == 200, expired.text
    assert expired.json()["active_turn"] is None
    failure = expired.json()["items"][-1]
    assert failure["kind"] == "assistant_failure"
    assert failure["error_code"] == "assistant_turn_orphaned"
    assert failure["can_retry"] is True
    assert expired.headers["etag"] != first.headers["etag"]
    settled = client.get(url, headers={**candidate_headers, "If-None-Match": expired.headers["etag"]})
    assert settled.status_code == 200
    assert settled.json() == expired.json()
    assert client.get(url, headers={**candidate_headers, "If-None-Match": settled.headers["etag"]}).status_code == 304
    assert len(session_repository.list_events(session_id)) == len(before_events) + 1


@pytest.mark.parametrize("endpoint", ["artifacts", "conversation"])
def test_concurrent_write_cannot_validate_an_older_body(client, candidate_headers, monkeypatch, endpoint):
    from app.api.v1.endpoints import candidate_workspace

    session_id = _session()
    artifact = _artifact(session_id)
    if endpoint == "conversation":
        request_message_id = _post_message(client, candidate_headers, session_id, "Revise the memo.")
        session_repository.append_events(session_id, [
            _assistant_turn_event("assistant_turn_started", "turn-concurrent", request_message_id),
        ], producer="assistant")
    owner, method = (
        (candidate_workspace, "read_workspace_artifacts") if endpoint == "artifacts"
        else (workspace_service, "conversation_items")
    )
    original = getattr(owner, method)

    def read_then_update(*args, **kwargs):
        result = original(*args, **kwargs)
        workspace_service.append_revision(
            artifact_id=artifact["artifact_id"], base_revision_id=artifact["latest_revision_id"],
            content="Concurrent update", created_by_actor="system",
        )
        return result

    monkeypatch.setattr(owner, method, read_then_update)
    url = f"/v1/sessions/{session_id}/workspace/{endpoint}"
    first = client.get(url, headers=candidate_headers)
    assert first.status_code == 200, first.text
    if endpoint == "artifacts":
        assert first.json()["items"][0]["latest_revision"]["content"] == "Before"
    else:
        assert first.json()["active_turn"]["assistant_turn_id"] == "turn-concurrent"
        assert ";expires=" not in first.headers["etag"]
    monkeypatch.setattr(owner, method, original)
    response = client.get(url, headers={**candidate_headers, "If-None-Match": first.headers["etag"]})
    assert response.status_code == 200
    if endpoint == "artifacts":
        assert response.json()["items"][0]["latest_revision"]["content"] == "Concurrent update"
    else:
        assert ";expires=" in response.headers["etag"]


@pytest.mark.parametrize("clock_mode", ["unlimited", "running", "tour", "deadline", "submitted", "paused"])
def test_progress_etag_expires_at_clock_boundaries(monkeypatch, clock_mode):
    now = datetime(2026, 10, 20, 12, tzinfo=timezone.utc)
    clock = [now]
    monkeypatch.setattr("app.services.candidate_workspace._now_utc", lambda: clock[0])
    monkeypatch.setattr(session_clock, "_now", lambda: clock[0])
    monkeypatch.setattr(session_clock, "_persist_timebox_anchor", lambda *a, **kw: kw["anchor_at"])
    session_id = uuid4()
    user = UserContext(role="candidate", user_id="candidate_1", organization_id="tenant_a", org_slug="tenant-a")
    session = {
        "id": str(session_id), "tenant_id": "tenant_a", "candidate_id": "candidate_1", "status": "active",
        "task_family_id": str(uuid4()), "policy": {} if clock_mode == "unlimited" else {"time_limit_minutes": 30},
        "_instrument_snapshot": {"flow_config": {}}, "updated_at": now,
    }
    started_at = now - timedelta(minutes=30) if clock_mode == "submitted" else now
    if clock_mode == "deadline":
        started_at = now - timedelta(minutes=30) + timedelta(seconds=1)
    events = [{"event_type": "session_started", "occurred_at": started_at,
               "schema_version": SCHEMA_VERSION, "trust_class": "server_authoritative",
               "producer": "session_lifecycle", "actor": "system", "payload": {"source": "preflight_accepted"}}]
    if clock_mode == "paused":
        events.append({"event_type": "session_timebox_paused", "occurred_at": now, "payload": {}})
    if clock_mode == "tour":
        events.append({"event_type": "session_timebox_tour_deferred", "payload": {}})
    if clock_mode == "submitted":
        session["status"] = "submitted"

        def reconcile_freeze(*args, **kwargs):
            if clock[0] >= now + timedelta(seconds=60):
                events.append({"event_type": "session_submitted", "payload": {}})

        monkeypatch.setattr(session_timebox, "freeze_expired_session_if_due", reconcile_freeze)
    if clock_mode == "deadline":
        monkeypatch.setattr(session_timebox, "freeze_expired_session_if_due", lambda *a, **kw: None)
    monkeypatch.setattr(endpoint, "workspace_poll_version", lambda *a, **kw: f"version-{len(events)}")
    monkeypatch.setattr(endpoint, "get_session_for_access", lambda *a, **kw: session)
    monkeypatch.setattr(projections, "load_stream_slice", lambda *a, **kw: SimpleNamespace(events=events))
    monkeypatch.setattr(projections, "session_progress", lambda *a, **kw: [])

    def request(tag=""):
        return Request({"type": "http", "headers": [(b"if-none-match", tag.encode())]})

    response = Response()
    first = endpoint.get_workspace_progress(session_id, request(), response, user)
    tag = response.headers["etag"]
    forged = tag.partition(";clock=")[0] + f';clock=2999-01-01T00:00:00+00:00;-;{first.timebox_state}"'
    assert not isinstance(endpoint.get_workspace_progress(session_id, request(forged), Response(), user), Response)

    def reject_events(*args, **kwargs):
        raise AssertionError("304 loaded the session event stream")

    with monkeypatch.context() as patch:
        patch.setattr(projections, "load_stream_slice", reject_events)
        unchanged = endpoint.get_workspace_progress(session_id, request(f'"old", W/{tag}'), Response(), user)
    assert unchanged.status_code == 304
    if clock_mode == "paused":
        assert first.timebox_state == "paused"
        assert first.timebox_deadline_at is None
        assert first.timebox_remaining_seconds == 1800
        clock[0] += timedelta(hours=5)
        assert endpoint.get_workspace_progress(session_id, request(tag), Response(), user).status_code == 304
        events.append({"event_type": "session_timebox_resumed", "occurred_at": clock[0], "payload": {}})
        resumed = endpoint.get_workspace_progress(session_id, request(tag), Response(), user)
        assert resumed.timebox_state == "running"
        assert resumed.timebox_deadline_at == clock[0] + timedelta(minutes=30)
        return
    if clock_mode == "unlimited":
        return
    # Advance to the exact boundary, without changing the session fingerprint.
    clock[0] += timedelta(seconds={"running": 60, "tour": 180, "deadline": 1, "submitted": 60}[clock_mode])
    changed = endpoint.get_workspace_progress(session_id, request(tag), Response(), user)
    assert not isinstance(changed, Response)
    if clock_mode == "deadline":
        assert first.timebox_state == "running"
        assert changed.timebox_state == "expired"
    if clock_mode == "submitted":
        assert changed.timebox_state == "expired"
        assert sum(event["event_type"] == "session_submitted" for event in events) == 1
        return
    assert (changed.time_remaining_minutes, changed.timebox_deadline_at, changed.timebox_state) != (
        first.time_remaining_minutes, first.timebox_deadline_at, first.timebox_state,
    )
