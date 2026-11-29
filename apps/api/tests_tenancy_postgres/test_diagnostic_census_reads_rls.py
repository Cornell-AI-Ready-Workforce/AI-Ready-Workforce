"""Both diagnostic reads bind each tenant and cannot resolve a foreign revision."""

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url

from tests.diagnostic_census_fixtures import DiagnosticSeed, assert_private, body_notices, edit_group
from tests.latency_census_fixtures import line

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


@pytest.mark.parametrize("filename", ["edit-failure-census-read.sql", "assistant-cache-census-read.sql"])
def test_owner_and_forced_rls_counts_match_and_unbound_rows_disappear(owner_engine, runtime_role_url, filename):
    tenant_a, tenant_b = ("reads_" + uuid4().hex[:12] for _ in range(2))
    runtime_role = make_url(runtime_role_url).username
    prefix = filename.removesuffix(".sql") + ": "
    with owner_engine.connect() as conn, conn.begin() as transaction:
        seed = DiagnosticSeed(conn)
        own, foreign = seed.session_for(tenant_a), seed.session_for(tenant_b)
        base = seed.artifact(tenant_b, foreign, format="document_v1")
        seed.invocation(
            tenant_a,
            own,
            seed.identity(),
            0,
            arguments={
                "changes": [
                    {"path": "private path", "base_revision_id": base, "old_text": "not present", "new_text": "new"}
                ]
            },
            error="artifact_path_not_found",
        )
        seed.observed_call(tenant_a, own, seed.identity(), cached=0)
        seed.observed_call(tenant_b, foreign, seed.identity(), cached=10)
        protected = [
            "candidate_workspace_tool_invocations",
            "candidate_workspace_artifact_revisions",
            "candidate_workspace_artifacts",
            "llm_call_records",
        ]
        flags = text(
            "SELECT relname,relrowsecurity,relforcerowsecurity FROM pg_class "
            "WHERE relname=ANY(:tables) ORDER BY relname"
        )
        before = conn.execute(flags, {"tables": protected}).all()
        assert len(before) == 4 and all(enabled and forced for _, enabled, forced in before)
        owner = body_notices(conn, filename)
        conn.exec_driver_sql(f'SET LOCAL ROLE "{runtime_role}"')
        assert conn.execute(text("SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user")).one() == (
            False,
            False,
        )
        unbound = body_notices(conn, filename, bind=False)
        assert not any(
            "section=mutation " in value or "section=outcome " in value or "section=q" in value for value in unbound
        )
        bound = body_notices(conn, filename)
        assert bound == owner
        assert conn.execute(flags, {"tables": protected}).all() == before
        transaction.rollback()
    if filename.startswith("edit"):
        assert (
            line(
                tenant_a,
                "mutation",
                edit_group(error="artifact_path_not_found", format="unresolved", status="other"),
                "invocations",
                1,
                prefix=prefix,
            )
            in bound
        )
    else:
        assert line(tenant_a, "q0_role", "system", "calls", 1, prefix=prefix) in bound
        assert line(tenant_b, "q0_role", "system", "calls", 1, prefix=prefix) in bound
    assert_private(bound, prefix, seed)
