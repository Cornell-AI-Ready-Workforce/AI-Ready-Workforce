"""An output_transaction_v1 save cannot reach another tenant's revision, even with forged arguments,
and the snapshot read that picks a new .html file's format sees only the principal's tenant."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import update

from app.core.principal_context import PrincipalContext, with_principal
from app.models.sessions import SessionModel
from app.repositories import session_reads
from app.repositories.sql_store import SQLStore
from app.repositories.sql_store_domains.workspace_errors import CandidateWorkspaceSaveError

from tests_tenancy_postgres.test_candidate_workspace_revision_retention import _seed_revision
from tests_tenancy_postgres.test_event_stream_append_only import _factory, _seed_session

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_output_transaction_refuses_cross_tenant_revision(owner_engine, runtime_engine):
    target_tenant, own_tenant = "tenant_output_target", "tenant_output_candidate"
    target_session = _seed_session(owner_engine, target_tenant)
    _seed_session(owner_engine, own_tenant)
    target = _seed_revision(owner_engine, tenant_id=target_tenant, session_id=target_session)
    factory = _factory(runtime_engine)
    runtime_store = SQLStore(session_factory=factory, tenant_session_factory=factory)
    candidate = PrincipalContext(tenant_id=own_tenant, user_id="cand", actor_type="candidate_session",
                                 roles=("candidate",))
    with with_principal(candidate):
        assert runtime_store.list_candidate_workspace_artifact_revisions(target["artifact_id"]) == []
        # The second attempt forges the target tenant; only the principal's RLS scope can refuse it.
        for tenant_id in (own_tenant, target_tenant):
            with pytest.raises(CandidateWorkspaceSaveError, match="session_not_found"):
                runtime_store.save_candidate_workspace_revision(
                    tenant_id=tenant_id, candidate_id=candidate.user_id, session_id=target_session,
                    artifact_id=target["artifact_id"], base_revision_id=target["revision_id"],
                    base_content_hash=None, content=None, client_save_id=str(uuid4()),
                    output_ops=[{"kind": "set_text", "id": "title", "expected_text": "", "html": "Forged"}],
                )


def test_output_snapshot_read_denies_another_tenants_session(owner_engine, runtime_engine, monkeypatch):
    target_tenant, own_tenant = "tenant_output_snapshot_target", "tenant_output_snapshot_candidate"
    session_id = _seed_session(owner_engine, target_tenant)
    with _factory(owner_engine)() as db:
        db.execute(update(SessionModel).where(SessionModel.id == session_id).values(instrument_snapshot={"probe": target_tenant}))
        db.commit()
    monkeypatch.setattr(session_reads, "get_session_for_current_tenant", _factory(runtime_engine))
    with with_principal(PrincipalContext(target_tenant, "cand", "candidate_session", ("candidate",))):
        assert session_reads.get_current_instrument_snapshot(session_id) == {"probe": target_tenant}
    with with_principal(PrincipalContext(own_tenant, "cand", "candidate_session", ("candidate",))):
        assert session_reads.get_current_instrument_snapshot(session_id) is None
