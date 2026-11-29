"""Rubric writes require the owning tenant; every tenant still reads global rubrics.

A global rubric has ``owner_tenant_id`` NULL. Cross-tenant update and delete of a
tenant-owned rubric are covered in ``test_rls_isolation.py``.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from app.models.instruments import RubricModel
from app.repositories.sql_store_domains.maps import SQLRowMap
from tests_tenancy_postgres.test_rls_isolation import _seed_rubric, _seed_session, _set_tenant


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]

_INSERT = (
    "INSERT INTO rubrics (id, owner_tenant_id, dimensions, failure_modes, version) "
    "VALUES (:id, :owner, '[]'::json, '[]'::json, '1.0')"
)


def _row(owner_engine: Engine, rubric_id: str) -> tuple[str | None, str]:
    with owner_engine.connect() as conn:
        return tuple(conn.execute(
            text("SELECT owner_tenant_id, version FROM rubrics WHERE id = :id"), {"id": rubric_id},
        ).one())


@pytest.fixture()
def global_rubric(owner_engine: Engine) -> Iterator[str]:
    # A committed global rubric would outlive this file; later tests read every rubric.
    rubric_id = _seed_rubric(owner_engine, None)
    yield rubric_id
    with owner_engine.begin() as conn:
        conn.execute(text("DELETE FROM rubrics WHERE id = :id"), {"id": rubric_id})


def test_tenant_cannot_insert_a_rubric_without_an_owner(runtime_engine: Engine) -> None:
    with runtime_engine.connect() as conn, conn.begin():
        _set_tenant(conn, "tenant_a")
        with pytest.raises(DBAPIError) as raised:
            conn.execute(text(_INSERT), {"id": str(uuid4()), "owner": None})

    assert getattr(raised.value.orig, "sqlstate", None) == "42501"
    assert 'row-level security policy for table "rubrics"' in str(raised.value.orig)


def test_tenant_cannot_update_reown_or_delete_a_global_rubric(
    owner_engine: Engine, runtime_engine: Engine, global_rubric: str
) -> None:

    with runtime_engine.connect() as conn, conn.begin():
        _set_tenant(conn, "tenant_a")
        updated = conn.execute(text("UPDATE rubrics SET version = '1.1' WHERE id = :id"), {"id": global_rubric})
        reowned = conn.execute(
            text("UPDATE rubrics SET owner_tenant_id = 'tenant_a' WHERE id = :id"), {"id": global_rubric}
        )
        deleted = conn.execute(text("DELETE FROM rubrics WHERE id = :id"), {"id": global_rubric})
        assert (updated.rowcount, reowned.rowcount, deleted.rowcount) == (0, 0, 0)

    assert _row(owner_engine, global_rubric) == (None, "1.0")


@pytest.mark.parametrize("new_owner", [None, "tenant_b"])
def test_tenant_cannot_reown_its_own_rubric(
    owner_engine: Engine, runtime_engine: Engine, new_owner: str | None
) -> None:
    own_rubric = _seed_rubric(owner_engine, "tenant_a")

    with runtime_engine.connect() as conn, conn.begin():
        _set_tenant(conn, "tenant_a")
        with pytest.raises(DBAPIError) as raised:
            conn.execute(text("UPDATE rubrics SET owner_tenant_id = :owner WHERE id = :id"),
                         {"owner": new_owner, "id": own_rubric})

    assert getattr(raised.value.orig, "sqlstate", None) == "42501"
    assert _row(owner_engine, own_rubric) == ("tenant_a", "1.0")


def test_tenant_reads_a_global_rubric_and_writes_its_own(
    owner_engine: Engine, runtime_engine: Engine, global_rubric: str
) -> None:
    own_rubric = str(uuid4())

    with runtime_engine.connect() as conn, conn.begin():
        _set_tenant(conn, "tenant_a")
        assert conn.scalar(text("SELECT id FROM rubrics WHERE id = :id"), {"id": global_rubric}) == global_rubric
        conn.execute(text(_INSERT), {"id": own_rubric, "owner": "tenant_a"})
        updated = conn.execute(text("UPDATE rubrics SET version = '1.1' WHERE id = :id"), {"id": own_rubric})
        assert updated.rowcount == 1
    assert _row(owner_engine, own_rubric) == ("tenant_a", "1.1")

    with runtime_engine.connect() as conn, conn.begin():
        _set_tenant(conn, "tenant_a")
        deleted = conn.execute(text("DELETE FROM rubrics WHERE id = :id"), {"id": own_rubric})
        assert deleted.rowcount == 1


def test_row_map_write_to_a_global_rubric_raises_and_keeps_the_row(
    owner_engine: Engine, runtime_engine: Engine, global_rubric: str
) -> None:
    # Family activation and scenario push write the family rubric through
    # SQLRowMap.set_in_session, which selects by id and then updates the row.
    rubrics = SQLRowMap(session_factory=None, model_cls=RubricModel, key_attr="id", uuid_keys=True)
    payload = {"id": global_rubric, "dimensions": [], "failure_modes": [], "version": "2.0",
               "owner_tenant_id": "tenant_a"}

    with Session(runtime_engine) as db:
        _set_tenant(db, "tenant_a")
        with pytest.raises(StaleDataError):
            rubrics.set_in_session(db, global_rubric, payload)
        db.rollback()

    assert _row(owner_engine, global_rubric) == (None, "1.0")


def test_one_shot_guard_counts_as_a_role_under_forced_rls(
    owner_engine: Engine, runtime_engine: Engine, global_rubric: str
) -> None:
    # Production applies one-shots as a role that RLS binds; no count may read 0 for lack of a tenant.
    tenant = f"tenant_rubric_guard_{uuid4().hex[:8]}"
    script = (Path(__file__).resolve().parents[3] / "deploy/aws/one-shots/rubric-write-policies.sql").read_text()
    guard = next(block for block in script.split("END $$;") if "owner_tenant_id IS NULL" in block) + "END $$;"
    notices: list[str] = []
    try:
        _seed_session(owner_engine, tenant)
        with owner_engine.begin() as conn:
            conn.execute(text("INSERT INTO organizations (id, slug, name, kind, created_at, updated_at) "
                              "VALUES (:t, :t, :t, 'employer', now(), now())"), {"t": tenant})
            conn.execute(text("UPDATE task_families SET rubric_id = :r WHERE tenant_id = :t"),
                         {"r": global_rubric, "t": tenant})
            rubrics = conn.scalar(text("SELECT count(*) FROM rubrics WHERE owner_tenant_id IS NULL"))
            families = conn.scalar(text(
                "SELECT count(*) FROM task_families f JOIN organizations o ON o.id = f.tenant_id WHERE f.rubric_id IN "
                "(SELECT id FROM rubrics WHERE owner_tenant_id IS NULL) OR EXISTS (SELECT 1 FROM json_array_elements("
                "CASE WHEN json_typeof(f.flow_config->'attempts') = 'array' THEN f.flow_config->'attempts' "
                "ELSE '[]'::json END) a WHERE a->>'rubric_id' IN (SELECT id FROM rubrics WHERE owner_tenant_id IS NULL))"))
        with runtime_engine.connect() as conn:
            conn.connection.driver_connection.add_notice_handler(lambda d: notices.append(d.message_primary))
            with pytest.raises(DBAPIError) as raised:
                conn.exec_driver_sql(guard.strip())
    finally:
        # An organizations row without a tenant config breaks later tests that walk every organization.
        with owner_engine.begin() as conn:
            _set_tenant(conn, tenant)
            for table in ("sessions", "task_families", "case_specs"):
                conn.execute(text(f"DELETE FROM {table} WHERE tenant_id = :t"), {"t": tenant})
            conn.execute(text("DELETE FROM organizations WHERE id = :t"), {"t": tenant})
    assert families >= 1
    assert notices == [f"rubric-write-policies: {rubrics} rubrics have owner_tenant_id NULL"]
    assert (f"rubric-write-policies: {families} task families reference one of {rubrics} rubrics with "
            "owner_tenant_id NULL; nothing changed") in str(raised.value.orig)
