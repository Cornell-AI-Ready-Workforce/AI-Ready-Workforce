from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests_tenancy_postgres.test_rls_isolation import _seed_session, _set_tenant

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_segment_rows_force_tenant_isolation(owner_engine, runtime_engine):
    session_a = _seed_session(owner_engine, "tenant_a")
    session_b = _seed_session(owner_engine, "tenant_b")
    insert = text("""
        INSERT INTO session_segments
        (tenant_id, session_id, message_id, segment_index, classifier_version,
         span_text, span_start, span_end, function, attributes, created_at)
        VALUES (:tenant, :session, 'ask', 0, 'test', 'Check it.', 0, 9, 'Instruct', '{}', :now)
    """)
    with runtime_engine.begin() as conn:
        _set_tenant(conn, "tenant_a")
        conn.execute(insert, dict(tenant="tenant_a", session=session_a, now=datetime.now(timezone.utc)))
        assert conn.execute(text("SELECT count(*) FROM session_segments")).scalar_one() == 1
        assert conn.execute(text("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname='session_segments'")).one() == (True, True)
    for tenant in ("tenant_b", None):
        with runtime_engine.begin() as conn:
            _set_tenant(conn, tenant)
            assert conn.execute(text("SELECT count(*) FROM session_segments")).scalar_one() == 0
            assert conn.execute(text("DELETE FROM session_segments")).rowcount == 0
    with pytest.raises(DBAPIError) as denied, runtime_engine.begin() as conn:
        _set_tenant(conn, "tenant_a")
        conn.execute(insert, dict(tenant="tenant_b", session=session_b, now=datetime.now(timezone.utc)))
    assert denied.value.orig.sqlstate == "42501"
    with pytest.raises(DBAPIError) as denied, runtime_engine.begin() as conn:
        _set_tenant(conn, "tenant_a")
        conn.execute(insert, dict(tenant="tenant_a", session=session_b, now=datetime.now(timezone.utc)))
    assert denied.value.orig.sqlstate == "23503"
