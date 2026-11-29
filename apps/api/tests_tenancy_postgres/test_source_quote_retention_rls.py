"""Retention clears source quote text in the principal's tenant only, and raw exports carry the purged shape."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.core.principal_context import PrincipalContext, with_principal
from app.repositories.sql_store import SQLStore

from tests_tenancy_postgres.test_event_stream_append_only import _factory, _seed_session

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def _principal(tenant_id: str) -> PrincipalContext:
    return PrincipalContext(tenant_id=tenant_id, user_id="retention", actor_type="staff", roles=("admin",))


def _seed_quotes(owner_engine, tenant_id: str, session_id: str) -> dict[str, dict]:
    """A pending, a removed and a consumed context item, each with one source quote segment."""
    now = datetime.now(timezone.utc)
    message_id = str(uuid4())
    items = {state: {"context_item_id": str(uuid4()), "segment": {
        "quote": f"{state} quote", "quote_sha256": f"{index}" * 64, "quote_verified": state != "consumed"}}
        for index, state in enumerate(("pending", "removed", "consumed"), 1)}
    with with_principal(_principal(tenant_id)), _factory(owner_engine)() as db:
        db.execute(text(
            "INSERT INTO candidate_workspace_messages (message_id, tenant_id, session_id, role, body, metadata, seq, "
            "created_by_actor, created_at) VALUES (:id, :tenant, :session, 'candidate', 'Use this.', '{}'::json, 1, "
            "'candidate', :now)"), {"id": message_id, "tenant": tenant_id, "session": session_id, "now": now})
        for state, item in items.items():
            db.execute(text(
                "INSERT INTO candidate_workspace_context_items (tenant_id, context_item_id, session_id, "
                "created_by_subject, source_kind, source_id, source_revision_id, source_content_hash, segments, "
                "created_at, removed_at, consumed_by_request_message_id) VALUES (:tenant, :id, :session, 'cand', "
                "'artifact_revision', 'source', :revision, :hash, CAST(:segments AS JSON), :now, :removed, :consumed)"),
                {"tenant": tenant_id, "id": item["context_item_id"], "session": session_id, "revision": str(uuid4()),
                 "hash": "f" * 64, "segments": json.dumps([item["segment"]]), "now": now,
                 "removed": now if state == "removed" else None,
                 "consumed": message_id if state == "consumed" else None})
        db.commit()
    return items


def test_quote_purge_stays_in_tenant_and_exports_the_purged_shape(owner_engine, runtime_engine):
    from app.services.research_exports import _raw_records

    own_tenant, other_tenant = "tenant_quote_retention_own", "tenant_quote_retention_other"
    own_session, other_session = _seed_session(owner_engine, own_tenant), _seed_session(owner_engine, other_tenant)
    own = _seed_quotes(owner_engine, own_tenant, own_session)
    _seed_quotes(owner_engine, other_tenant, other_session)
    factory = _factory(runtime_engine)
    runtime_store = SQLStore(session_factory=factory, tenant_session_factory=factory)
    with with_principal(_principal(own_tenant)):
        # Forged arguments for the other tenant reach no row under this principal's RLS scope.
        assert runtime_store.purge_candidate_workspace_context_quotes(
            tenant_id=other_tenant, session_id=other_session) == []
        expected = sorted(item["context_item_id"] for item in own.values())
        assert runtime_store.purge_candidate_workspace_context_quotes(
            tenant_id=own_tenant, session_id=own_session, dry_run=True) == expected
        assert runtime_store.purge_candidate_workspace_context_quotes(
            tenant_id=own_tenant, session_id=own_session) == expected
        assert runtime_store.purge_candidate_workspace_context_quotes(
            tenant_id=own_tenant, session_id=own_session, dry_run=True) == []
        with factory() as db:
            exported = {row["context_item_id"]: row["segments"] for row in _raw_records(
                db, tenant_id=own_tenant, session_ids=[own_session])["workspace_context_items"]}
    assert exported == {item["context_item_id"]: [{**item["segment"], "quote": None}] for item in own.values()}
    with with_principal(_principal(other_tenant)), factory() as db:
        untouched = db.execute(text(
            "SELECT segments FROM candidate_workspace_context_items WHERE session_id = :session"),
            {"session": other_session}).scalars().all()
    assert sorted(segments[0]["quote"] for segments in untouched) == [
        "consumed quote", "pending quote", "removed quote"]
