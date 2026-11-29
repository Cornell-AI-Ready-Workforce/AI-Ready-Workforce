"""The purge's chat text clear reaches only the principal's tenant under forced RLS as the runtime role."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.core.principal_context import PrincipalContext, with_principal
from app.repositories.raw_content_clears import purge_feedback_chat_text

from tests_tenancy_postgres.test_event_stream_append_only import _factory, _seed_session

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def _principal(tenant_id: str) -> PrincipalContext:
    return PrincipalContext(tenant_id=tenant_id, user_id="retention", actor_type="staff", roles=("admin",))


def _seed_chat(owner_engine, tenant_id: str, session_id: str) -> None:
    with with_principal(_principal(tenant_id)), _factory(owner_engine)() as db:
        for role in ("candidate", "assistant"):
            db.execute(text(
                "INSERT INTO feedback_chat_messages (id, tenant_id, session_id, role, text, created_at, status) "
                "VALUES (:id, :tenant, :session, :role, :body, :now, 'delivered')"),
                {"id": str(uuid4()), "tenant": tenant_id, "session": session_id, "role": role,
                 "body": f"{tenant_id} {role} text", "now": datetime.now(timezone.utc)})
        db.commit()


def _texts(factory, tenant_id: str, session_id: str) -> list[str]:
    with with_principal(_principal(tenant_id)), factory() as db:
        return sorted(db.execute(text("SELECT text FROM feedback_chat_messages WHERE session_id = :session"),
                                 {"session": session_id}).scalars())


def test_chat_text_purge_stays_in_the_principal_tenant(owner_engine, runtime_engine):
    own_tenant, other_tenant = "tenant_chat_purge_own", "tenant_chat_purge_other"
    own_session, other_session = _seed_session(owner_engine, own_tenant), _seed_session(owner_engine, other_tenant)
    _seed_chat(owner_engine, own_tenant, own_session)
    _seed_chat(owner_engine, other_tenant, other_session)
    factory = _factory(runtime_engine)
    with with_principal(_principal(own_tenant)), factory() as db:
        # Forged arguments for the other tenant reach no row under this principal's RLS scope.
        assert purge_feedback_chat_text(db, tenant_id=other_tenant, session_id=other_session, dry_run=True) == 0
        assert purge_feedback_chat_text(db, tenant_id=other_tenant, session_id=other_session) == 0
        assert purge_feedback_chat_text(db, tenant_id=own_tenant, session_id=own_session, dry_run=True) == 2
        assert purge_feedback_chat_text(db, tenant_id=own_tenant, session_id=own_session) == 2
        assert purge_feedback_chat_text(db, tenant_id=own_tenant, session_id=own_session, dry_run=True) == 0
        db.commit()
    assert _texts(factory, own_tenant, own_session) == ["", ""]
    assert _texts(factory, other_tenant, other_session) == [
        f"{other_tenant} assistant text", f"{other_tenant} candidate text"]
