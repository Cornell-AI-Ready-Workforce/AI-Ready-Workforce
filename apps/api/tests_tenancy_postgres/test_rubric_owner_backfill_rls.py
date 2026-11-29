"""The rubric owner one-shots give the same result as a role that forced RLS binds and as a superuser.

Each test runs in one owner transaction that ends in ROLLBACK, so no seeded row outlives it.
"""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import bindparam, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import DBAPIError

from tests.rubric_backfill_fixtures import Seed

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]
ONE_SHOTS = Path(__file__).resolve().parents[3] / "deploy/aws/one-shots"


def _body(name: str) -> str:
    """The statements between BEGIN and the closing COMMIT or ROLLBACK."""
    sql = (ONE_SHOTS / name).read_text().split("BEGIN;\n", 1)[1]
    return sql.rsplit("ROLLBACK;" if "ROLLBACK;" in sql else "COMMIT;", 1)[0]


def _notices(conn, sql: str) -> list[str]:
    received: list[str] = []

    def handler(diagnostic) -> None:
        received.append(diagnostic.message_primary)

    driver = conn.connection.driver_connection
    driver.add_notice_handler(handler)
    try:
        conn.exec_driver_sql(sql)
    finally:
        driver.remove_notice_handler(handler)
    return received


def _sections(lines: list[str], rubric_ids) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current = None
    for line in lines:
        if line.startswith("rubric-global-read: rubric "):
            current = line.split()[2]
        elif not line.startswith("rubric-global-read:   tenant "):
            current = None
        if current in rubric_ids:
            sections.setdefault(current, []).append(line)
    return sections


def test_global_read_matches_between_a_role_under_forced_rls_and_a_superuser(
    owner_engine: Engine, runtime_role_url: str
) -> None:
    runtime_role = make_url(runtime_role_url).username
    tenant_a, tenant_b = sorted(f"tenant_rubric_read_{uuid4().hex[:8]}" for _ in range(2))
    with owner_engine.connect() as conn:
        with conn.begin() as transaction:
            seed = Seed(conn)
            seed.org(tenant_a), seed.org(tenant_b)
            shared, single, none = (seed.rubric() for _ in range(3))
            family_a = seed.family(tenant_a, shared)
            family_b = seed.family(tenant_b, seed.rubric(tenant_b), [shared, single])
            session = seed.session(tenant_b, family_b, single)
            seed.score_run(tenant_b, session, single)
            seed.memory_chunk(tenant_b, seed.memory_entry(tenant_b, single), single)
            seed.job(tenant_b, "pending", single)
            seed.job(tenant_b, "completed", single, in_result=True)
            seed.revision(tenant_b, family_b, single)

            as_superuser = _notices(conn, _body("rubric-global-read.sql"))
            conn.exec_driver_sql(f'SET LOCAL ROLE "{runtime_role}"')
            assert conn.scalar(text("SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user")) is False
            as_runtime = _notices(conn, _body("rubric-global-read.sql"))
            transaction.rollback()

    assert as_runtime == as_superuser
    empty = "sessions 0; score_runs 0; memory_entries 0; memory_chunks 0; scenario_revisions 0; jobs open 0; jobs closed 0"
    family = f"published/active; {empty}"
    assert _sections(as_runtime, {shared, single, none}) == {
        shared: [f"rubric-global-read: rubric {shared} version 1.0; analytics_score_completions 0",
                 f"rubric-global-read:   tenant {tenant_a}: families {family_a} {family}",
                 f"rubric-global-read:   tenant {tenant_b}: families {family_b} {family}"],
        single: [f"rubric-global-read: rubric {single} version 1.0; analytics_score_completions 0",
                 f"rubric-global-read:   tenant {tenant_b}: families {family_b} published/active; sessions 1; "
                 "score_runs 1; memory_entries 1; memory_chunks 1; scenario_revisions 1; jobs open 1; jobs closed 1"],
        none: [f"rubric-global-read: rubric {none} version 1.0; analytics_score_completions 0"],
    }
    assert as_runtime[-1].startswith("rubric-global-read: ") and " global rubrics; by family: " in as_runtime[-1]


def _baseline_rubric_policies(conn) -> None:
    """Production runs the backfill before 20261110_0001_rubric_writes; restore that revision's write policies."""
    path = Path(__file__).resolve().parents[1] / "alembic/versions/20261110_0001_rubric_writes.py"
    spec = importlib.util.spec_from_file_location("rubric_writes_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    baseline = migration._OWNED_OR_GLOBAL
    conn.exec_driver_sql(f'ALTER POLICY "rubric_tenant_insert" ON "rubrics" WITH CHECK ({baseline})')
    conn.exec_driver_sql(f'ALTER POLICY "rubric_tenant_update" ON "rubrics" USING ({baseline}) WITH CHECK ({baseline})')
    conn.exec_driver_sql(f'ALTER POLICY "rubric_tenant_delete" ON "rubrics" USING ({baseline})')
    conn.exec_driver_sql("UPDATE alembic_version SET version_num = '20261107_0001_thought_heading'")


def _own_task_families(conn, role: str) -> None:
    """The one-shot role owns task_families and RLS binds it; give the runtime role that ownership in this transaction."""
    conn.exec_driver_sql(f'ALTER TABLE "task_families" OWNER TO "{role}"')


def _refusal(conn, sql: str) -> str:
    """The server's error message; the DBAPIError text also quotes the SQL, which holds every message literal."""
    with pytest.raises(DBAPIError) as raised, conn.begin_nested():
        conn.exec_driver_sql(sql)
    return raised.value.orig.diag.message_primary


def _forced(conn) -> bool:
    return conn.scalar(text("SELECT relforcerowsecurity FROM pg_class WHERE oid = 'public.task_families'::regclass"))


def test_backfill_reowns_a_rubric_as_a_role_under_forced_rls(owner_engine: Engine, runtime_role_url: str) -> None:
    runtime_role = make_url(runtime_role_url).username
    tenant_a, tenant_b = sorted(f"tenant_rubric_backfill_{uuid4().hex[:8]}" for _ in range(2))
    with owner_engine.connect() as conn:
        with conn.begin() as transaction:
            _baseline_rubric_policies(conn)
            _own_task_families(conn, runtime_role)
            seed = Seed(conn)
            seed.org(tenant_a), seed.org(tenant_b)
            single, session_only, none = (seed.rubric() for _ in range(3))
            seed.family(tenant_a, single)
            seed.session(tenant_b, seed.family(tenant_b, seed.rubric(tenant_b)), session_only)

            conn.exec_driver_sql(f'SET LOCAL ROLE "{runtime_role}"')
            assert conn.scalar(text("SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user")) is False
            lines = _notices(conn, _body("rubric-owner-backfill.sql"))
            conn.exec_driver_sql("RESET ROLE")
            forced = _forced(conn)
            owners = dict(conn.execute(text("SELECT id, owner_tenant_id FROM rubrics WHERE id IN :ids").bindparams(
                bindparam("ids", expanding=True)), {"ids": [single, session_only, none]}).all())
            transaction.rollback()

    assert f"rubric-owner-backfill: rubric {single} -> {tenant_a}" in lines
    assert not any(rubric in line for line in lines for rubric in (session_only, none))
    assert lines[-1].startswith("rubric-owner-backfill: ") and " rubrics changed, " in lines[-1]
    assert owners == {single: tenant_a, session_only: None, none: None}
    assert forced


def test_backfill_refuses_when_the_write_policies_hide_global_rubrics(
    owner_engine: Engine, runtime_role_url: str
) -> None:
    # Under the 20261110_0001_rubric_writes policies, no tenant setting may lock a global rubric.
    runtime_role = make_url(runtime_role_url).username
    tenant = f"tenant_rubric_backfill_{uuid4().hex[:8]}"
    with owner_engine.connect() as conn:
        with conn.begin() as transaction:
            conn.exec_driver_sql("UPDATE alembic_version SET version_num = '20261107_0001_thought_heading'")
            seed = Seed(conn)
            seed.org(tenant)
            rubric = seed.rubric()
            seed.family(tenant, rubric)
            _own_task_families(conn, runtime_role)
            conn.exec_driver_sql(f'SET LOCAL ROLE "{runtime_role}"')
            refusal = _refusal(conn, _body("rubric-owner-backfill.sql"))
            conn.exec_driver_sql("RESET ROLE")
            owner = conn.scalar(text("SELECT owner_tenant_id FROM rubrics WHERE id = :id"), {"id": rubric})
            forced = _forced(conn)
            transaction.rollback()

    assert re.fullmatch(r"rubric-owner-backfill: locked 0 of \d+ global rubrics; nothing changed", refusal)
    assert owner is None
    assert forced


def test_backfill_refuses_a_role_that_does_not_own_task_families(owner_engine: Engine, runtime_role_url: str) -> None:
    # A role that RLS binds and that does not own the table would see only its own tenant's families.
    runtime_role = make_url(runtime_role_url).username
    tenant = f"tenant_rubric_backfill_{uuid4().hex[:8]}"
    with owner_engine.connect() as conn:
        with conn.begin() as transaction:
            _baseline_rubric_policies(conn)
            seed = Seed(conn)
            seed.org(tenant)
            rubric = seed.rubric()
            seed.family(tenant, rubric)
            conn.exec_driver_sql(f'SET LOCAL ROLE "{runtime_role}"')
            refusal = _refusal(conn, _body("rubric-owner-backfill.sql"))
            conn.exec_driver_sql("RESET ROLE")
            owner = conn.scalar(text("SELECT owner_tenant_id FROM rubrics WHERE id = :id"), {"id": rubric})
            forced = _forced(conn)
            transaction.rollback()

    assert refusal == "rubric-owner-backfill: the role does not own task_families; nothing changed"
    assert owner is None
    assert forced
