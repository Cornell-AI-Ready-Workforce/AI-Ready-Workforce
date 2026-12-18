"""Conditional workspace reads authorize without loading the frozen snapshot."""
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException, Request, Response

from app.api.polling import poll_etag
from app.api.workspace_progress_poll import _etag
from app.api.v1.endpoints import candidate_workspace as endpoint, session_access
from app.core.security import UserContext
from app.repositories.session_reads import SessionAccess

# The freeze skips a session frozen on a retired protocol (item 41); these sessions are on the live one.
LIVE_SNAPSHOT = {"flow_config": {"scoring_protocol": "steps_v1"}}


@pytest.fixture
def access(monkeypatch):
    session_id = uuid4()
    user = UserContext(role="candidate", user_id="candidate_a", organization_id="tenant_a", org_slug="tenant-a")
    session = SessionAccess(id=session_id, tenant_id="tenant_a", candidate_id="candidate_a", status="active", policy={},
                            scoring_protocol="steps_v1")
    monkeypatch.setattr(session_access, "get_session_access", lambda sid: session)
    monkeypatch.setattr(endpoint, "workspace_poll_version", lambda *args, **kwargs: "version")
    checked = []
    monkeypatch.setattr(session_access, "require_candidate_session_accessible", lambda row: checked.append(row))
    def unexpected(*args, **kwargs):
        pytest.fail("conditional access loaded the full session")
    monkeypatch.setattr(session_access.session_repository, "get_session", unexpected)
    return session_id, user, session, checked


@pytest.mark.parametrize("route,handler", [
    ("artifacts", endpoint.list_workspace_artifacts),
    ("conversation", endpoint.get_workspace_conversation),
    ("progress", endpoint.get_workspace_progress),
])
def test_304_runs_access_guard_without_snapshot(access, route, handler):
    session_id, user, _, checked = access
    tag = _etag("version", session_id, user, "-", "-", "running") if route == "progress" else poll_etag("version", session_id, user, route)
    response = handler(session_id, Request({"type": "http", "headers": [(b"if-none-match", tag.encode())]}), Response(), user)
    assert response.status_code == 304
    assert len(checked) == 1


@pytest.mark.parametrize("route,handler", [
    ("artifacts", endpoint.list_workspace_artifacts),
    ("conversation", endpoint.get_workspace_conversation),
    ("progress", endpoint.get_workspace_progress),
])
@pytest.mark.parametrize("validator", ["", '"stale"'])
def test_200_reads_full_session_once_without_light_read(access, monkeypatch, route, handler, validator):
    from app import projections
    from app.schemas.sessions import Session

    session_id, user, session, checked = access
    full = Session(**session.model_dump(), task_family_id=uuid4(), instrument_snapshot={"flow_config": {}})
    reads = []
    monkeypatch.setattr(session_access, "get_session_access", lambda sid: reads.append("access") or session)
    monkeypatch.setattr(session_access.session_repository, "get_session", lambda sid: reads.append("full") or full)
    monkeypatch.setattr(session_access, "require_instrument_snapshot", lambda snapshot: snapshot)
    monkeypatch.setattr(endpoint, "read_workspace_artifacts", lambda *args, **kwargs: [])
    conversation = {"items": [], "active_turn": None, "expiry": None, "live_progress": None}
    monkeypatch.setattr(endpoint.workspace_service, "conversation_items", lambda *args, **kwargs: conversation)
    monkeypatch.setattr(endpoint.session_repository, "list_events", lambda sid: [])
    monkeypatch.setattr(projections, "load_stream_slice", lambda *args, **kwargs: SimpleNamespace(events=[]))
    monkeypatch.setattr(projections, "session_progress", lambda *args, **kwargs: [])
    request = Request({"type": "http", "headers": [(b"if-none-match", validator.encode())]})
    response = handler(session_id, request, Response(), user)
    assert not isinstance(response, Response)
    assert reads == ["full"]
    assert len(checked) == 1


@pytest.mark.parametrize("role,user_id,tenant,status", [
    ("candidate", "other", "tenant_a", 404),
    ("candidate", "candidate_a", "other", 404),
    ("admin", "staff", "tenant_a", 403),
])
def test_light_access_still_rejects_unauthorized_principals(access, role, user_id, tenant, status):
    session_id, _, _, _ = access
    user = UserContext(role=role, user_id=user_id, organization_id=tenant, org_slug=tenant)
    with pytest.raises(HTTPException) as raised:
        session_access.get_session_for_access(session_id, user, access_only=True, allow_reviewer=False)
    assert raised.value.status_code == status


def test_200_still_validates_snapshot(access, monkeypatch):
    session_id, user, session, _ = access
    monkeypatch.setattr(session_access.session_repository, "get_session", lambda sid: SimpleNamespace(
        **session.model_dump(), instrument_snapshot={}, model_dump=lambda **kwargs: session.model_dump(mode="json")))
    with pytest.raises(HTTPException) as raised:
        endpoint.list_workspace_artifacts(session_id, Request({"type": "http", "headers": []}), Response(), user)
    assert raised.value.status_code == 409


def test_light_access_keeps_revocation_side_effects(access, monkeypatch):
    session_id, user, _, _ = access
    checked = []
    def revoked(session):
        checked.append(session["id"])
        raise HTTPException(410, "revoked")
    monkeypatch.setattr(session_access, "require_candidate_session_accessible", revoked)
    tag = poll_etag("version", session_id, user, "artifacts")
    with pytest.raises(HTTPException) as raised:
        endpoint.list_workspace_artifacts(session_id, Request({"type": "http", "headers": [(b"if-none-match", tag.encode())]}), Response(), user)
    assert raised.value.status_code == 410
    assert checked == [str(session_id)]


def test_freeze_reuses_scored_access_without_loading_full_session(access):
    from app.services.session_timebox import freeze_expired_session_if_due

    session_id, _, session, _ = access
    session.status = "scored"
    assert freeze_expired_session_if_due(session_id, tenant_id="tenant_a", session=session) is None


def test_unexpired_access_does_not_load_full_session(access, monkeypatch):
    from app.services import session_timebox

    session_id, _, session, _ = access
    monkeypatch.setattr(session_timebox.session_clock, "session_time_expired", lambda row: False)
    assert session_timebox.freeze_expired_session_if_due(session_id, tenant_id="tenant_a", session=session) is None


def test_due_access_rechecks_full_session_before_finalization(access, monkeypatch):
    from app.services import session_timebox

    session_id, _, session, _ = access
    full = SimpleNamespace(id=session_id, tenant_id="tenant_a", status="active", instrument_snapshot=LIVE_SNAPSHOT)
    reads = []
    monkeypatch.setattr(session_timebox.session_clock, "session_time_expired", lambda row: True)
    monkeypatch.setattr(session_timebox.session_repository, "get_session", lambda sid: reads.append(sid) or full)
    monkeypatch.setattr(session_timebox, "session_timebox_state", lambda row: "expired")
    finalized = []
    monkeypatch.setattr(session_timebox, "_finalize_session", lambda row, **kwargs: finalized.append(row) or full)
    result = session_timebox.freeze_expired_session_if_due(session_id, tenant_id="tenant_a", session=session)
    assert reads == [session_id]
    assert finalized == [full]
    assert result is full


def test_submitted_access_keeps_interrupted_freeze_reconciliation(access, monkeypatch):
    from app.services import session_timebox

    session_id, _, session, _ = access
    session.status = "submitted"
    full = SimpleNamespace(id=session_id, tenant_id="tenant_a", status="submitted", instrument_snapshot=LIVE_SNAPSHOT)
    monkeypatch.setattr(session_timebox.session_repository, "get_session", lambda sid: full)
    reconciled = []
    monkeypatch.setattr(session_timebox, "_reconcile_interrupted_freeze", lambda row, **kwargs: reconciled.append(row))
    assert session_timebox.freeze_expired_session_if_due(session_id, tenant_id="tenant_a", session=session) is None
    assert reconciled == [full]
