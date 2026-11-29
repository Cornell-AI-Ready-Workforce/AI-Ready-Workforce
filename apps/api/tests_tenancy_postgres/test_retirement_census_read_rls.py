"""Retirement counts sum every registered tenant under forced RLS."""
from __future__ import annotations

from uuid import uuid4

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine, make_url

from tests.test_retirement_census_read import (
    ESTIMATE_TABLES, FILE, PREFIX, assert_counts, expected, job, score, session,
)
from tests.library_org_read_fixtures import LibrarySeed
from scripts.apply_schema_one_shot import ONE_SHOTS_DIR

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def _notices(conn: Connection, body: str) -> list[str]:
    # A savepoint keeps this test's owner-seeded rows visible to its runtime role, as in the model.
    received: list[str] = []

    def handler(diagnostic: psycopg.errors.Diagnostic) -> None:
        assert diagnostic.message_primary is not None
        received.append(diagnostic.message_primary)

    driver = conn.connection.driver_connection
    assert driver is not None
    driver.add_notice_handler(handler)
    try:
        with conn.begin_nested() as savepoint:
            driver.execute(body, prepare=False)
            savepoint.rollback()
    finally:
        driver.remove_notice_handler(handler)
    return received


def test_every_tenant_is_counted_and_no_binding_sees_zero(owner_engine: Engine, runtime_role_url: str) -> None:
    runtime_role = make_url(runtime_role_url).username
    body = (ONE_SHOTS_DIR / FILE).read_text().split("BEGIN;\n", 1)[1].rsplit("ROLLBACK;", 1)[0]
    body = body.replace("SET TRANSACTION READ ONLY;\n", "", 1)
    with owner_engine.connect() as conn, conn.begin() as transaction:
        # Exercise the historical one-shot at its declared head. This fixture rolls back the marker.
        conn.execute(text("UPDATE alembic_version SET version_num = '20261111_0001_judge_checkpoints'"))
        baseline = _notices(conn, body)
        for tenant in (uuid4().hex, uuid4().hex):
            seed = LibrarySeed(conn, tenant)
            rubric = seed.rubric_id
            args = (seed, tenant, seed.family_id, rubric)
            sid = session(*args)
            job(seed, tenant, run_code="moves_af_level_invalid", attempt_code="moves_" + uuid4().hex)
            score(seed, tenant, sid, rubric)
            score(seed, tenant, sid, rubric, mode="live", current=True, protocol="moves_v1")
            _, preview_sid = seed.participant(preview=True)
            conn.execute(text("""UPDATE sessions SET instrument_snapshot =
                (SELECT instrument_snapshot FROM sessions WHERE id = :source) WHERE id = :target"""),
                {"source": sid, "target": preview_sid})
            score(seed, tenant, preview_sid, rubric, mode="live", current=True, protocol="moves_v1")
            # Multiple registry entries must not multiply a tenant's totals.
            seed.public_profile(tenant)
        conn.execute(text("SELECT set_config('aiw.migration_tenant_id', :tenant, true)"), {"tenant": tenant})
        as_owner = _notices(conn, body)
        flags = text("""SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class
            WHERE oid IN ('sessions'::regclass, 'assessment_participants'::regclass,
                          'job_runs'::regclass, 'job_attempts'::regclass,
                          'score_runs'::regclass, 'score_results'::regclass) ORDER BY relname""")
        before = conn.execute(flags).all()
        assert len(before) == 6 and all(enabled and forced for _, enabled, forced in before)
        conn.exec_driver_sql(f'SET LOCAL ROLE "{runtime_role}"')
        assert conn.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")).one() == (
            False, False)
        conn.execute(text("SELECT set_config('app.current_tenant_id', '', true)"))
        for table in ESTIMATE_TABLES:
            assert conn.scalar(text(f"SELECT count(*) FROM {table}")) == 0
        # The exact census queries also return zero without a tenant binding, even with explicit tenant predicates.
        unbound = body.replace("set_config('app.current_tenant_id', tenant, true)",
                               "set_config('app.current_tenant_id', '', true)")
        assert unbound != body
        assert_counts(_notices(conn, unbound))
        as_runtime = _notices(conn, body)
        assert conn.execute(flags).all() == before
        # Roll back as the model does: committed seed tenants have no tenant config and break later tests.
        transaction.rollback()
    assert as_runtime == as_owner
    delta = {"deck_sessions non-preview active": 2, "deck_material_sessions non-preview active": 2,
             "deck_sessions preview scored": 2, "deck_material_sessions preview scored": 2,
             "job_runs moves_af_level_invalid": 2,
             "job_attempts other": 2, "lab_import_runs completed": 2, "served_moves_v1_results": 2}
    assert len(as_runtime) == len(baseline) == len(expected()) + len(ESTIMATE_TABLES)
    for old, new in zip(baseline[:-len(ESTIMATE_TABLES)], as_runtime[:-len(ESTIMATE_TABLES)], strict=True):
        old_label, old_count = old.removeprefix(PREFIX).rsplit(" ", 1)
        new_label, new_count = new.removeprefix(PREFIX).rsplit(" ", 1)
        assert old_label == new_label
        assert int(new_count) - int(old_count) == delta.get(old_label, 0)
