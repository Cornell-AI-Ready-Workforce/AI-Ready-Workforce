"""A-S1, B-S1: one function changes sessions.status; other writers write only their own columns."""

from uuid import UUID, uuid4

import pytest

from app.api.v1.endpoints import sessions as sessions_endpoint
from app.db.router import get_session_for_tenant
from app.repositories import sqlalchemy_repositories
from app.repositories.runtime import session_repository
from app.repositories.session_writes import SessionTransition, transition_session_status
from app.repositories.store import store
from app.services import assessment_runs
from helpers import create_frozen_session
from test_admin_policies import _expire_session
from test_slide_defense_submission import _create_submitted_slide_deliverable, _setup_slide_defense_session


def _stored(session):
    return session_repository.get_session(session.id)


def _transition(session, from_statuses, to_status, **values):
    with store.sessions._session_factory() as db:
        transition = transition_session_status(
            db, session_id=str(session.id), tenant_id=session.tenant_id, from_statuses=from_statuses,
            to_status=to_status, values=values,
        )
        db.commit()
    return transition


@pytest.mark.parametrize(("source", "target"), [
    ("active", "submitted"), ("ready", "submitted"), ("in_progress", "submitted"),
    ("active", "void"), ("ready", "void"), ("in_progress", "void"),
    ("submitted", "scored"), ("submitted", "void"), ("scored", "void"),
])
def test_each_declared_edge_applies(client, source, target) -> None:
    session = create_frozen_session(candidate_id=f"edge_{source}_{target}", status=source)

    transition = _transition(session, {source}, target, final_response="kept")

    assert (transition.applied, transition.status) == (True, target)
    assert (_stored(session).status, _stored(session).final_response) == (target, "kept")


def test_a_transition_from_a_status_the_row_left_is_refused(client) -> None:
    session = create_frozen_session(candidate_id="edge_refused", status="submitted", final_response="frozen")

    transition = _transition(session, {"active"}, "void", final_response=None)

    assert (transition.applied, transition.status) == (False, "submitted")
    assert (_stored(session).status, _stored(session).final_response) == ("submitted", "frozen")


@pytest.mark.parametrize(("source", "target"), [("void", "active"), ("submitted", "active"), ("scored", "submitted")])
def test_an_undeclared_edge_raises_before_any_write(client, source, target) -> None:
    session = create_frozen_session(candidate_id=f"edge_undeclared_{source}", status=source)

    with pytest.raises(ValueError, match="session_status_edge_undeclared"):
        _transition(session, {source}, target)
    assert _stored(session).status == source


def test_a_stale_mode_write_keeps_a_submitted_status(client, admin_headers) -> None:
    session = create_frozen_session(candidate_id="stale_mode", status="active")
    stale = _stored(session)
    session_repository.save_session(stale.model_copy(update={"status": "submitted", "final_response": "frozen"}))

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sessions_endpoint, "_get_session_for_tenant", lambda *_: stale)
        response = client.post(f"/v1/sessions/{session.id}/mode", headers=admin_headers, json={"mode": "practice"})

    assert response.status_code == 200, response.text
    stored = _stored(session)
    assert (stored.status, stored.final_response) == ("submitted", "frozen")
    assert stored.policy["assistant_mode"] == "practice"


def test_a_notice_acknowledgement_keeps_a_status_committed_after_its_read(client, candidate_headers) -> None:
    session = create_frozen_session(candidate_id="candidate_1", status="active")

    def submit_concurrently(*_args, **_kwargs):
        session_repository.save_session(_stored(session).model_copy(update={"status": "submitted"}))

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sessions_endpoint, "require_assessment_preflight_for_events", submit_concurrently)
        response = client.post(
            f"/v1/sessions/{session.id}/events", headers=candidate_headers,
            json={"events": [{"event_type": "notice_acknowledged", "payload": {}}]},
        )

    assert response.status_code == 202, response.text
    stored = _stored(session)
    assert stored.status == "submitted"
    assert stored.notice_delivered_at is not None


def test_a_manual_revoke_cannot_restore_a_cleared_final_response(client) -> None:
    # Finalize scored the session and cleared final_response after the revoke read it.
    session = create_frozen_session(candidate_id="revoke_race", status="submitted", final_response="raw text")
    stale = _stored(session)
    session_repository.save_session(stale.model_copy(update={"status": "scored", "final_response": None}))
    participant = {"id": str(uuid4()), "session_id": str(session.id), "revoked_by_user_id": "staff_1"}

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(assessment_runs.session_repository, "get_session", lambda *_: stale)
        with get_session_for_tenant(session.tenant_id) as db:
            assessment_runs._ensure_revoked_session_projection(db, participant, tenant_id=session.tenant_id)
            db.commit()

    stored = _stored(session)
    assert (stored.status, stored.final_response) == ("void", None)


@pytest.mark.parametrize(("concurrent_status", "code", "detail"), [
    ("submitted", 409, "candidate_session_mutation_closed"),
    ("void", 410, "assessment participant access was revoked"),
])
def test_a_submit_that_loses_its_transition_is_refused(
    client, candidate_headers, concurrent_status, code, detail,
) -> None:
    session = create_frozen_session(candidate_id="candidate_1", status="active")

    def commit_concurrently(_session):
        session_repository.save_session(_stored(session).model_copy(update={"status": concurrent_status}))
        return None

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sessions_endpoint, "oral_requirements_error", commit_concurrently)
        response = client.post(f"/v1/sessions/{session.id}/submit", headers=candidate_headers,
                               json={"final_response": "late text"})

    assert (response.status_code, response.json()["detail"]) == (code, detail)
    stored = _stored(session)
    assert (stored.status, stored.final_response) == (concurrent_status, None)
    assert not any(event["event_type"] == "session_submitted" for event in session_repository.list_events(session.id))


@pytest.mark.parametrize(("source", "target", "response"), [("active", "submitted", "frozen"), ("submitted", "scored", None)])
def test_a_stale_purge_keeps_the_committed_status_and_policy(client, admin_headers, source, target, response) -> None:
    policy = {"raw_content_opt_in": True, "retention_ttl_days": 1}
    session = create_frozen_session(candidate_id=f"stale_purge_{target}", status=source, final_response="raw", policy=policy)
    _expire_session(str(session.id))
    stale = _stored(session)
    session_repository.save_session(stale.model_copy(update={
        "status": target, "final_response": response, "policy": {**policy, "assistant_mode": "practice"}}))

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(session_repository, "list_sessions", lambda *_: [stale])
        purge = client.post("/v1/admin/policies/purge-expired", headers=admin_headers, json={})

    assert purge.status_code == 200, purge.text
    stored = _stored(session)
    assert (stored.status, stored.final_response, stored.policy.get("assistant_mode")) == (target, None, "practice")


def test_a_void_over_a_void_row_restores_no_content(client) -> None:
    # Revoke A read the submitted row; finalize cleared final_response; a second void writer committed void.
    session = create_frozen_session(candidate_id="void_over_void", status="submitted", final_response="raw text")
    stale = _stored(session)
    session_repository.save_session(stale.model_copy(update={"status": "scored", "final_response": None}))
    session_repository.save_session(_stored(session).model_copy(update={"status": "void"}))

    session_repository.save_session(stale.model_copy(update={"status": "void"}))

    assert (_stored(session).status, _stored(session).final_response) == ("void", None)


def test_a_void_that_its_transition_refuses_raises(client) -> None:
    session = create_frozen_session(candidate_id="void_refused", status="active")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sqlalchemy_repositories, "transition_session_status",
                      lambda *_args, **_kwargs: SessionTransition(applied=False, status="submitted"))
        with pytest.raises(ValueError, match="session_status_transition_refused"):
            session_repository.save_session(_stored(session).model_copy(update={"status": "void"}))


def test_a_revoke_voids_a_legacy_completed_session(client) -> None:
    session = create_frozen_session(candidate_id="legacy_completed", status="completed", final_response="raw")
    participant = {"id": str(uuid4()), "session_id": str(session.id), "revoked_by_user_id": "staff_1"}

    with get_session_for_tenant(session.tenant_id) as db:
        assert assessment_runs._ensure_revoked_session_projection(db, participant, tenant_id=session.tenant_id) is True
        db.commit()

    assert (_stored(session).status, _stored(session).final_response) == ("void", "raw")


def test_a_submit_keeps_a_mode_committed_after_its_read(client, admin_headers, reviewer_headers, candidate_headers) -> None:
    session_id = _setup_slide_defense_session(client, admin_headers, reviewer_headers)
    deliverable_id = _create_submitted_slide_deliverable(client, candidate_headers, session_id)
    real_build = sessions_endpoint.build_defense_session

    def build_after_a_mode_change(existing):
        session_repository.set_policy_value(existing.id, tenant_id=existing.tenant_id, key="assistant_mode", value="practice")
        return real_build(existing)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sessions_endpoint, "build_defense_session", build_after_a_mode_change)
        response = client.post(f"/v1/sessions/{session_id}/submit", headers=candidate_headers,
                               json={"primary_deliverable_id": deliverable_id})

    assert response.status_code == 200, response.text
    policy = session_repository.get_session(UUID(session_id)).policy
    assert (policy["assistant_mode"], policy["primary_deliverable_id"]) == ("practice", deliverable_id)
