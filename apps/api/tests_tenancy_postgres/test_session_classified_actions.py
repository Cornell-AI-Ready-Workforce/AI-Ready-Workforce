from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests_tenancy_postgres.test_rls_isolation import _seed_session, _set_tenant

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_classification_rows_are_tenant_isolated(owner_engine, runtime_engine):
    session_a = _seed_session(owner_engine, "tenant_a")
    session_b = _seed_session(owner_engine, "tenant_b")
    insert = text("""
        INSERT INTO session_classified_actions
        (id, tenant_id, session_id, classifier_version, covered_from_position,
         covered_to_position, request_message_id, entry, rejection_reasons, created_at)
        VALUES (:id, :tenant, :session, '0.23.0:test', 1, 2, 'ask', '{}', '[]', :now)
    """)
    with runtime_engine.begin() as conn:
        _set_tenant(conn, "tenant_a")
        conn.execute(
            insert, dict(id=str(uuid4()), tenant="tenant_a", session=session_a, now=datetime.now(timezone.utc))
        )
        assert conn.execute(text("SELECT count(*) FROM session_classified_actions")).scalar_one() == 1
        flags = conn.execute(
            text("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname='session_classified_actions'")
        ).one()
        assert flags == (True, True)
    with runtime_engine.begin() as conn:
        _set_tenant(conn, "tenant_b")
        assert conn.execute(text("SELECT count(*) FROM session_classified_actions")).scalar_one() == 0
        assert conn.execute(text("UPDATE session_classified_actions SET request_message_id='changed'")).rowcount == 0
        assert conn.execute(text("DELETE FROM session_classified_actions")).rowcount == 0
    with runtime_engine.begin() as conn:
        _set_tenant(conn, None)
        assert conn.execute(text("SELECT count(*) FROM session_classified_actions")).scalar_one() == 0
    with pytest.raises(DBAPIError) as raised, runtime_engine.begin() as conn:
        _set_tenant(conn, "tenant_a")
        conn.execute(
            insert, dict(id=str(uuid4()), tenant="tenant_b", session=session_b, now=datetime.now(timezone.utc))
        )
    assert raised.value.orig.sqlstate == "42501"
    with pytest.raises(DBAPIError) as raised, runtime_engine.begin() as conn:
        _set_tenant(conn, "tenant_a")
        conn.execute(
            insert, dict(id=str(uuid4()), tenant="tenant_a", session=session_b, now=datetime.now(timezone.utc))
        )
    assert raised.value.orig.sqlstate == "23503"


def test_classification_pre_roll_sql_can_run_twice(owner_engine, runtime_engine):
    from pathlib import Path

    sql = (Path(__file__).resolve().parents[3] / "deploy/aws/one-shots/session-classified-actions.sql").read_text()
    sql = sql.replace("TO aiw_app;", f'TO "{runtime_engine.url.username}";')
    with owner_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.exec_driver_sql(sql)
        conn.exec_driver_sql(sql)
        assert conn.execute(
            text("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname='session_classified_actions'")
        ).one() == (True, True)
