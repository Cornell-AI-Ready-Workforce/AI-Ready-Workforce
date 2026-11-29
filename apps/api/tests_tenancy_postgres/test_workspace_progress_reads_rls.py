"""Progress reads under the non-owner role and its forced tenant policies."""

from uuid import uuid4

import pytest

from app.core.principal_context import PrincipalContext, with_principal
from app.projections import stream
from app.repositories import workspace_poll
from tests_tenancy_postgres.test_candidate_workspace_revision_retention import _seed_revision
from tests_tenancy_postgres.test_event_stream_append_only import _factory, _seed_session


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_progress_read_shapes_cannot_read_other_tenant(owner_engine, runtime_engine, monkeypatch):
    own_tenant = f"progress-own-{uuid4()}"
    target_tenant = f"progress-target-{uuid4()}"
    _seed_session(owner_engine, own_tenant)
    target = _seed_session(owner_engine, target_tenant)
    revision = _seed_revision(owner_engine, tenant_id=target_tenant, session_id=target)
    seed = {revision["revision_id"]: "sensitive revision body"}
    factory = _factory(runtime_engine)
    monkeypatch.setattr(stream, "get_session_for_tenant", lambda _: factory())

    def principal(tenant_id):
        return PrincipalContext(tenant_id=tenant_id, user_id="reader", actor_type="staff", roles=())

    with with_principal(principal(target_tenant)), factory() as db:
        assert stream.load_stream_slice(target, tenant_id=target_tenant, progress=True).session_id == target
        artifacts, revisions = workspace_poll.read_workspace_artifact_lineage(db, target, tenant_id=target_tenant)
        assert [artifact["artifact_id"] for artifact in artifacts] == [revision["artifact_id"]]
        assert set(revisions) == set(seed)
        assert workspace_poll.workspace_seed_matches(db, target, tenant_id=target_tenant, seeds=seed)

        # Even the owner principal's RLS access must also match the explicit tenant constraint.
        assert workspace_poll.read_workspace_artifact_lineage(db, target, tenant_id=own_tenant) == ([], {})
        assert not workspace_poll.workspace_seed_matches(db, target, tenant_id=own_tenant, seeds=seed)

    with with_principal(principal(own_tenant)), factory() as db:
        # The forged arguments match the target rows. The actual principal still governs RLS.
        with pytest.raises(stream.StreamSliceError, match="^session_not_found$"):
            stream.load_stream_slice(target, tenant_id=target_tenant, progress=True)
        assert workspace_poll.read_workspace_artifact_lineage(db, target, tenant_id=target_tenant) == ([], {})
        assert not workspace_poll.workspace_seed_matches(db, target, tenant_id=target_tenant, seeds=seed)
