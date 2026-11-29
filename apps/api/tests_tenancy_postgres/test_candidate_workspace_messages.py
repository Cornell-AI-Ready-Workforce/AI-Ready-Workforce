"""Message replay must not expose another tenant's or session's message."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from app.core.principal_context import PrincipalContext, with_principal
from app.repositories.sql_store import SQLStore
from tests_tenancy_postgres.test_event_stream_append_only import _factory, _seed_session


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


@pytest.mark.parametrize("other_tenant", [False, True], ids=["other-session", "other-tenant"])
def test_message_replay_is_scoped_to_tenant_and_session(owner_engine, runtime_engine, other_tenant):
    tenant_id = f"tenant_messages_{uuid4().hex[:8]}"
    target_tenant_id = f"tenant_messages_{uuid4().hex[:8]}" if other_tenant else tenant_id
    session_id = _seed_session(owner_engine, tenant_id)
    target_session_id = _seed_session(owner_engine, target_tenant_id)
    factory = _factory(runtime_engine)
    runtime_store = SQLStore(session_factory=factory, tenant_session_factory=factory)
    request = dict(
        session_id=target_session_id, message_id=str(uuid4()), role="candidate", body="Target message",
        metadata={}, created_by_actor="candidate", created_at=datetime.now(timezone.utc),
    )
    target_principal = PrincipalContext(
        tenant_id=target_tenant_id, user_id="cand", actor_type="candidate_session", roles=("candidate",),
    )
    with with_principal(target_principal):
        message = runtime_store.append_candidate_workspace_message(**request)
        events = runtime_store.session_events.get(target_session_id)

    with with_principal(PrincipalContext(
        tenant_id=tenant_id, user_id="cand", actor_type="candidate_session", roles=("candidate",),
    )):
        if other_tenant:
            with pytest.raises(RuntimeError, match="session_not_found"):
                runtime_store.append_candidate_workspace_message(**request)
        # A reused ID from another session must attempt an insert, never return its row.
        with pytest.raises(IntegrityError):
            runtime_store.append_candidate_workspace_message(**{**request, "session_id": session_id})
        own_request = {**request, "session_id": session_id, "message_id": str(uuid4()), "body": "Own message"}
        own_message = runtime_store.append_candidate_workspace_message(**own_request)
        assert runtime_store.append_candidate_workspace_message(**own_request) == own_message
        assert len(runtime_store.session_events.get(session_id)) == 1

    with with_principal(target_principal):
        assert runtime_store.candidate_workspace_messages[message["message_id"]] == message
        assert runtime_store.session_events.get(target_session_id) == events
