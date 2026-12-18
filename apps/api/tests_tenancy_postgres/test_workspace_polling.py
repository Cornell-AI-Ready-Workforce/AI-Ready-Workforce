"""Workspace validators and batched revisions obey forced RLS."""
import pytest
from uuid import uuid4
from sqlalchemy import text, update

from app.core.principal_context import PrincipalContext, with_principal
from app.repositories import workspace_poll
from app.models.workspace import CandidateWorkspaceToolInvocationModel
from app.models.events import EventLogModel
from tests_tenancy_postgres.test_candidate_workspace_revision_retention import _seed_revision
from tests_tenancy_postgres.test_event_stream_append_only import _factory, _seed_event, _seed_session

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_service_artifact_batch_read_is_principal_scoped(owner_engine, runtime_engine, monkeypatch):
    from app.services.candidate_workspace import workspace_service

    target, other = "tenant_artifact_batch_target", "tenant_artifact_batch_other"
    session_id = _seed_session(owner_engine, target)
    revision = _seed_revision(owner_engine, tenant_id=target, session_id=session_id)
    monkeypatch.setattr(workspace_poll, "get_session_for_current_tenant", lambda: _factory(runtime_engine)())
    with with_principal(PrincipalContext(tenant_id=target, user_id="cand", actor_type="candidate_session", roles=("candidate",))):
        artifacts = workspace_service.list_artifacts(session_id)
        assert len(artifacts) == 1
        assert artifacts[0]["latest_revision"]["revision_id"] == revision["revision_id"]
    with with_principal(PrincipalContext(tenant_id=other, user_id="cand", actor_type="candidate_session", roles=("candidate",))):
        assert workspace_service.list_artifacts(session_id) == []
    with with_principal(None):
        assert workspace_service.list_artifacts(session_id) == []


def test_stale_read_obeys_tenant_and_session_visibility(owner_engine, runtime_engine, monkeypatch):
    from app.models.sessions import SessionModel
    from app.providers.contracts import AssistantToolExchange
    from app.repositories.sql_store import SQLStore
    from app.services import candidate_workspace
    from app.services.assistant_file_reads import stale_read_context

    tenant = "tenant_stale_output"
    session_id = _seed_session(owner_engine, tenant)
    sibling = _seed_session(owner_engine, tenant)
    revision = _seed_revision(owner_engine, tenant_id=tenant, session_id=session_id)
    path = "outputs/candidate-memo.md"
    target = PrincipalContext(tenant_id=tenant, user_id="cand", actor_type="candidate_session", roles=("candidate",))
    other = PrincipalContext(tenant_id="another_tenant", user_id="cand", actor_type="candidate_session", roles=("candidate",))
    with with_principal(PrincipalContext(tenant_id=tenant, user_id="seed", actor_type="staff", roles=())):
        with _factory(owner_engine)() as db:
            db.execute(update(SessionModel).where(
                SessionModel.tenant_id == tenant, SessionModel.id == session_id,
            ).values(policy={"direct_edit_capability_version": "1.0"}))
            db.execute(
                text("UPDATE candidate_workspace_artifacts SET title = :path WHERE artifact_id = :id"),
                {"path": path, "id": revision["artifact_id"]},
            )
            db.commit()

    factory = _factory(runtime_engine)
    runtime_store = SQLStore(session_factory=factory, tenant_session_factory=factory)
    monkeypatch.setattr(workspace_poll, "get_session_for_current_tenant", factory)
    monkeypatch.setattr(candidate_workspace, "store", runtime_store)
    prior = revision["revision_id"]
    with with_principal(target):
        current = runtime_store.save_candidate_workspace_revision(
            tenant_id=tenant, candidate_id=target.user_id, session_id=session_id,
            artifact_id=revision["artifact_id"], base_revision_id=prior,
            base_content_hash=revision["content_hash"], content="private correction", client_save_id=str(uuid4()),
        )
    history = (
        AssistantToolExchange("one", "read", {"path": path}, {
            "artifact_id": revision["artifact_id"], "revision_id": prior, "content": "sensitive revision body",
            "path": path, "status": "candidate_owned",
        }),
        AssistantToolExchange("two", "write", {"files": [{"path": path, "base_revision_id": prior}]},
                              {"error_code": "stale_base_revision", "ok": False}),
    )

    def refresh(sid):
        return stale_read_context(
            {"session_id": sid, "message_id": "request"}, {prior: 1, "request": 2, current: 3},
            history, generic_v3=True,
        )

    with with_principal(target):
        fresh = refresh(session_id)
        assert fresh[-1].output["current_file"] == {
            "path": path, "revision_id": current, "content": "private correction",
        }
        assert "private correction" in fresh[-1].output["user_diff"]
        assert refresh(sibling) == history
    for principal in (other, None):
        with with_principal(principal):
            assert refresh(session_id) == history


def test_poll_reads_cannot_see_other_tenant_versions_or_artifacts(owner_engine, runtime_engine, monkeypatch):
    target = "tenant_poll_target"
    other = "tenant_poll_other"
    session_id = _seed_session(owner_engine, target)
    revision = _seed_revision(owner_engine, tenant_id=target, session_id=session_id)
    invocation_id = str(uuid4())
    with _factory(owner_engine)() as db:
        db.add(CandidateWorkspaceToolInvocationModel(
            invocation_id=invocation_id, tenant_id=target, session_id=session_id,
            assistant_turn_id=str(uuid4()), request_message_id=str(uuid4()),
            step_index=0, provider_tool_call_id="poll-version-test", tool_name="read",
            arguments={"path": "before"}, status="requested",
        ))
        db.commit()
    runtime_factory = _factory(runtime_engine)
    monkeypatch.setattr(workspace_poll, "get_session_for_tenant", lambda tenant_id: runtime_factory())
    with with_principal(PrincipalContext(tenant_id=target, user_id="cand", actor_type="candidate_session", roles=("candidate",))):
        version = workspace_poll.workspace_poll_version(session_id, tenant_id=target)
        artifacts = workspace_poll.list_workspace_artifacts(session_id, tenant_id=target)
        assert artifacts[0]["latest_revision"]["revision_id"] == revision["revision_id"]

    with with_principal(PrincipalContext(tenant_id=other, user_id="cand", actor_type="candidate_session", roles=("candidate",))):
        for claimed_tenant in (other, target):
            assert workspace_poll.list_workspace_artifacts(session_id, tenant_id=claimed_tenant) == []
            assert workspace_poll.workspace_poll_version(session_id, tenant_id=claimed_tenant) != version
        invisible_version = workspace_poll.workspace_poll_version(session_id, tenant_id=target)

    with _factory(owner_engine)() as db:
        db.execute(text("UPDATE candidate_workspace_artifacts SET title = 'Changed' WHERE artifact_id = :id"),
                   {"id": revision["artifact_id"]})
        db.commit()
    with with_principal(PrincipalContext(tenant_id=other, user_id="cand", actor_type="candidate_session", roles=("candidate",))):
        assert workspace_poll.workspace_poll_version(session_id, tenant_id=target) == invisible_version
    with with_principal(PrincipalContext(tenant_id=target, user_id="cand", actor_type="candidate_session", roles=("candidate",))):
        assert workspace_poll.workspace_poll_version(session_id, tenant_id=target) != version
        version = workspace_poll.workspace_poll_version(session_id, tenant_id=target)
    with _factory(owner_engine)() as db:
        db.execute(update(CandidateWorkspaceToolInvocationModel).where(
            CandidateWorkspaceToolInvocationModel.invocation_id == invocation_id,
        ).values(arguments={"path": "after"}))
        db.commit()
    with with_principal(PrincipalContext(tenant_id=other, user_id="cand", actor_type="candidate_session", roles=("candidate",))):
        assert workspace_poll.workspace_poll_version(session_id, tenant_id=target) == invisible_version
    with with_principal(PrincipalContext(tenant_id=target, user_id="cand", actor_type="candidate_session", roles=("candidate",))):
        assert workspace_poll.workspace_poll_version(session_id, tenant_id=target) != version


def test_preflight_exists_is_scoped_to_tenant_and_session(owner_engine, runtime_engine, monkeypatch):
    target, other = "tenant_preflight_target", "tenant_preflight_other"
    session_id = _seed_session(owner_engine, target)
    unacknowledged = _seed_session(owner_engine, target)
    event_id = _seed_event(owner_engine, target, session_id, 1)
    with _factory(owner_engine)() as db:
        db.execute(update(EventLogModel).where(EventLogModel.id == event_id).values(
            event_type="candidate_preflight_acknowledged",
        ))
        db.commit()
    monkeypatch.setattr(workspace_poll, "get_session_for_tenant", lambda tenant_id: _factory(runtime_engine)())
    with with_principal(PrincipalContext(tenant_id=target, user_id="cand", actor_type="candidate_session", roles=("candidate",))):
        assert workspace_poll.has_preflight_acknowledgement(session_id, tenant_id=target)
        assert not workspace_poll.has_preflight_acknowledgement(unacknowledged, tenant_id=target)
        assert not workspace_poll.has_preflight_acknowledgement(session_id, tenant_id=other)
    with with_principal(PrincipalContext(tenant_id=other, user_id="cand", actor_type="candidate_session", roles=("candidate",))):
        for claimed_tenant in (other, target):
            assert not workspace_poll.has_preflight_acknowledgement(session_id, tenant_id=claimed_tenant)
