"""Selection writes must recheck the session within the principal's RLS scope."""

import pytest

from app.core.principal_context import PrincipalContext, with_principal
from app.repositories.sql_store import SQLStore
from app.repositories.sqlalchemy_repositories import SQLAlchemySessionRepository
from app.services import cowork_brief
from app.core.workspace_errors import WorkspaceConflictError
from tests_tenancy_postgres.test_event_stream_append_only import _factory, _seed_session


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_selection_write_rechecks_tenant_under_session_lock(owner_engine, runtime_engine, monkeypatch):
    target_tenant = "tenant_selection_target"
    other_tenant = "tenant_selection_other"
    session_id = _seed_session(owner_engine, target_tenant)
    factory = _factory(runtime_engine)
    repository = SQLAlchemySessionRepository(SQLStore(session_factory=factory, tenant_session_factory=factory))
    monkeypatch.setattr(cowork_brief, "session_repository", repository)
    # Reach the locked write after progress was already read by an admitted request.
    monkeypatch.setattr(cowork_brief, "cowork_deliverable_progress", lambda *a, **k: [{
        "key": "action_plan", "selected_artifact_id": None, "eligible_artifact_ids": [],
    }])
    with with_principal(PrincipalContext(
        tenant_id=other_tenant, user_id="cand", actor_type="candidate_session", roles=("candidate",),
    )):
        for claimed_tenant in (other_tenant, target_tenant):
            with pytest.raises(WorkspaceConflictError, match="^session_not_found$"):
                cowork_brief.select_cowork_deliverable_artifact(
                    {}, session_id=session_id, tenant_id=claimed_tenant,
                    deliverable_key="action_plan", artifact_id=None,
                )

    with with_principal(PrincipalContext(
        tenant_id=target_tenant, user_id="cand", actor_type="candidate_session", roles=("candidate",),
    )):
        assert repository.list_events(session_id) == []
        cowork_brief.select_cowork_deliverable_artifact(
            {}, session_id=session_id, tenant_id=target_tenant,
            deliverable_key="action_plan", artifact_id=None,
        )
        events = repository.list_events(session_id)
        assert len(events) == 1
        assert events[0]["event_type"] == "workspace_deliverable_selection_changed"
        assert events[0]["payload"]["artifact_id"] is None
