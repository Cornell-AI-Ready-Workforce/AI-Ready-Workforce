"""WS14 G-1 PostgreSQL RLS and tenant-reference integrity coverage."""

from __future__ import annotations

from datetime import datetime, timezone
import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import DBAPIError, IntegrityError


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]

_TENANT_TABLES = (
    "generator_conversations",
    "generator_idempotency_ledger",
)
_CONVERSATION_PACK_FK = "fk_generator_conversations_tenant_pack"


def _set_tenant(connection: Connection, tenant_id: str | None) -> None:
    connection.execute(
        text("SELECT set_config('app.current_tenant_id', :value, true)"),
        {"value": tenant_id or ""},
    )


def _insert_conversation(
    connection: Connection,
    *,
    row_id: str,
    tenant_id: str,
    business_context_pack_id: str | None = None,
) -> None:
    now = datetime.now(timezone.utc)
    connection.execute(
        text(
            """
            INSERT INTO generator_conversations (
                id, tenant_id, created_by, business_context_pack_id,
                status, turns, slots, created_at, updated_at
            ) VALUES (
                :id, :tenant_id, 'postgres-tenancy-test',
                :business_context_pack_id, 'collecting',
                '[]'::jsonb, '{}'::jsonb, :now, :now
            )
            """
        ),
        {
            "id": row_id,
            "tenant_id": tenant_id,
            "business_context_pack_id": business_context_pack_id,
            "now": now,
        },
    )


def _insert_ledger(
    connection: Connection,
    *,
    row_id: str,
    tenant_id: str,
) -> None:
    connection.execute(
        text(
            """
            INSERT INTO generator_idempotency_ledger (
                id, tenant_id, operation, key, fingerprint,
                job_id, result_ref, created_at
            ) VALUES (
                :id, :tenant_id, 'conversation_turn', :key,
                :fingerprint, NULL, :result_ref, :created_at
            )
            """
        ),
        {
            "id": row_id,
            "tenant_id": tenant_id,
            "key": f"key-{row_id}",
            "fingerprint": uuid4().hex + uuid4().hex,
            "result_ref": str(uuid4()),
            "created_at": datetime.now(timezone.utc),
        },
    )


def _insert_row(
    connection: Connection,
    *,
    table_name: str,
    row_id: str,
    tenant_id: str,
) -> None:
    if table_name == "generator_conversations":
        _insert_conversation(
            connection,
            row_id=row_id,
            tenant_id=tenant_id,
        )
        return
    if table_name == "generator_idempotency_ledger":
        _insert_ledger(
            connection,
            row_id=row_id,
            tenant_id=tenant_id,
        )
        return
    raise AssertionError(f"Unsupported tenant table fixture: {table_name}")


def _seed_row(
    owner_engine: Engine,
    *,
    table_name: str,
    tenant_id: str,
) -> str:
    row_id = str(uuid4())
    with owner_engine.connect() as connection, connection.begin():
        _set_tenant(connection, tenant_id)
        _insert_row(
            connection,
            table_name=table_name,
            row_id=row_id,
            tenant_id=tenant_id,
        )
    return row_id


@pytest.mark.parametrize("table_name", _TENANT_TABLES)
def test_generator_tables_have_forced_four_verb_rls(
    owner_engine: Engine,
    table_name: str,
) -> None:
    with owner_engine.connect() as connection:
        rls_state = connection.execute(
            text(
                """
                SELECT relrowsecurity, relforcerowsecurity
                FROM pg_class
                WHERE oid = CAST(:table_name AS regclass)
                """
            ),
            {"table_name": table_name},
        ).one()
        policies = set(
            connection.execute(
                text(
                    """
                    SELECT policyname
                    FROM pg_policies
                    WHERE schemaname = current_schema()
                      AND tablename = :table_name
                    """
                ),
                {"table_name": table_name},
            ).scalars()
        )

    assert tuple(rls_state) == (True, True)
    assert policies == {
        "tenant_select",
        "tenant_insert",
        "tenant_update",
        "tenant_delete",
    }


@pytest.mark.parametrize("table_name", _TENANT_TABLES)
def test_generator_tables_select_only_own_rows_and_fail_closed_without_guc(
    owner_engine: Engine,
    runtime_engine: Engine,
    table_name: str,
) -> None:
    suffix = uuid4().hex[:8]
    tenant_a = f"tenant_generator_select_a_{suffix}"
    tenant_b = f"tenant_generator_select_b_{suffix}"
    row_a = _seed_row(
        owner_engine,
        table_name=table_name,
        tenant_id=tenant_a,
    )
    row_b = _seed_row(
        owner_engine,
        table_name=table_name,
        tenant_id=tenant_b,
    )

    with runtime_engine.connect() as connection:
        with connection.begin():
            _set_tenant(connection, tenant_a)
            visible_ids = set(connection.execute(text(f'SELECT id FROM "{table_name}"')).scalars())
        with connection.begin():
            _set_tenant(connection, None)
            gucless_ids = connection.execute(text(f'SELECT id FROM "{table_name}"')).all()

    assert row_a in visible_ids
    assert row_b not in visible_ids
    assert gucless_ids == []


@pytest.mark.parametrize("table_name", _TENANT_TABLES)
def test_generator_tables_accept_own_insert_and_reject_foreign_insert(
    runtime_engine: Engine,
    table_name: str,
) -> None:
    suffix = uuid4().hex[:8]
    tenant_a = f"tenant_generator_insert_a_{suffix}"
    tenant_b = f"tenant_generator_insert_b_{suffix}"
    own_row = str(uuid4())
    foreign_row = str(uuid4())

    with runtime_engine.connect() as connection, connection.begin():
        _set_tenant(connection, tenant_a)
        _insert_row(
            connection,
            table_name=table_name,
            row_id=own_row,
            tenant_id=tenant_a,
        )

    with runtime_engine.connect() as connection, connection.begin():
        _set_tenant(connection, tenant_a)
        with pytest.raises(DBAPIError) as raised:
            _insert_row(
                connection,
                table_name=table_name,
                row_id=foreign_row,
                tenant_id=tenant_b,
            )

    assert getattr(raised.value.orig, "sqlstate", None) == "42501"
    assert f'row-level security policy for table "{table_name}"' in str(
        raised.value.orig
    )


@pytest.mark.parametrize("table_name", _TENANT_TABLES)
def test_generator_tables_update_only_own_rows_and_enforce_with_check(
    owner_engine: Engine,
    runtime_engine: Engine,
    table_name: str,
) -> None:
    suffix = uuid4().hex[:8]
    tenant_a = f"tenant_generator_update_a_{suffix}"
    tenant_b = f"tenant_generator_update_b_{suffix}"
    row_a = _seed_row(
        owner_engine,
        table_name=table_name,
        tenant_id=tenant_a,
    )
    row_b = _seed_row(
        owner_engine,
        table_name=table_name,
        tenant_id=tenant_b,
    )
    update_clause = "status = 'closed'" if table_name == "generator_conversations" else f"result_ref = '{uuid4()}'"

    with runtime_engine.connect() as connection, connection.begin():
        _set_tenant(connection, tenant_a)
        own_update = connection.execute(
            text(f'UPDATE "{table_name}" SET {update_clause} WHERE id = :row_id'),
            {"row_id": row_a},
        )
        foreign_update = connection.execute(
            text(f'UPDATE "{table_name}" SET {update_clause} WHERE id = :row_id'),
            {"row_id": row_b},
        )

    assert own_update.rowcount == 1
    assert foreign_update.rowcount == 0

    with runtime_engine.connect() as connection, connection.begin():
        _set_tenant(connection, tenant_a)
        with pytest.raises(DBAPIError) as raised:
            connection.execute(
                text(f'UPDATE "{table_name}" SET tenant_id = :tenant_b WHERE id = :row_id'),
                {"tenant_b": tenant_b, "row_id": row_a},
            )

    assert getattr(raised.value.orig, "sqlstate", None) == "42501"
    assert f'row-level security policy for table "{table_name}"' in str(
        raised.value.orig
    )


@pytest.mark.parametrize("table_name", _TENANT_TABLES)
def test_generator_tables_delete_only_own_rows(
    owner_engine: Engine,
    runtime_engine: Engine,
    table_name: str,
) -> None:
    suffix = uuid4().hex[:8]
    tenant_a = f"tenant_generator_delete_a_{suffix}"
    tenant_b = f"tenant_generator_delete_b_{suffix}"
    row_a = _seed_row(
        owner_engine,
        table_name=table_name,
        tenant_id=tenant_a,
    )
    row_b = _seed_row(
        owner_engine,
        table_name=table_name,
        tenant_id=tenant_b,
    )

    with runtime_engine.connect() as connection, connection.begin():
        _set_tenant(connection, tenant_a)
        foreign_delete = connection.execute(
            text(f'DELETE FROM "{table_name}" WHERE id = :row_id'),
            {"row_id": row_b},
        )
        own_delete = connection.execute(
            text(f'DELETE FROM "{table_name}" WHERE id = :row_id'),
            {"row_id": row_a},
        )

    assert foreign_delete.rowcount == 0
    assert own_delete.rowcount == 1


def _insert_business_context_pack(
    connection: Connection,
    *,
    pack_id: str,
    tenant_id: str,
    role_focus: str,
) -> None:
    now = datetime.now(timezone.utc)
    connection.execute(
        text(
            """
            INSERT INTO business_context_packs (
                id, tenant_id, name, role_focus, role_context,
                job_description, core_task_description, materials_hints,
                examples, constraints, field_provenance, status,
                created_at, updated_at
            ) VALUES (
                :id, :tenant_id, 'Generator tenancy pack', :role_focus,
                '{}'::json, 'Route and support incoming requests.',
                'Decide where each incoming request goes.',
                '[]'::json, '[]'::json, '{}'::json, '{}'::jsonb,
                'draft', :now, :now
            )
            """
        ),
        {
            "id": pack_id,
            "tenant_id": tenant_id,
            "role_focus": role_focus,
            "now": now,
        },
    )


def test_role_focus_preserves_free_text_beyond_legacy_varchar_limit(
    owner_engine: Engine,
) -> None:
    tenant_id = f"tenant_generator_role_focus_{uuid4().hex[:8]}"
    pack_id = str(uuid4())
    role_focus = (
        "Handle incoming requests, resolve unclear ownership, and preserve "
        "the operator's verbatim description across the full intake flow."
    )

    with owner_engine.connect() as connection, connection.begin():
        _set_tenant(connection, tenant_id)
        data_type = connection.execute(
            text(
                """
                SELECT data_type
                FROM information_schema.columns
                WHERE table_schema = current_schema()
                  AND table_name = 'business_context_packs'
                  AND column_name = 'role_focus'
                """
            )
        ).scalar_one()
        _insert_business_context_pack(
            connection,
            pack_id=pack_id,
            tenant_id=tenant_id,
            role_focus=role_focus,
        )
        stored_role_focus = connection.execute(
            text(
                """
                SELECT role_focus
                FROM business_context_packs
                WHERE id = :pack_id
                """
            ),
            {"pack_id": pack_id},
        ).scalar_one()

    assert data_type == "text"
    assert stored_role_focus == role_focus


def test_conversation_pack_fk_rejects_cross_tenant_reference_at_constraint(
    owner_engine: Engine,
    runtime_engine: Engine,
) -> None:
    suffix = uuid4().hex[:8]
    tenant_a = f"tenant_generator_fk_a_{suffix}"
    tenant_b = f"tenant_generator_fk_b_{suffix}"
    pack_id = str(uuid4())
    conversation_id = str(uuid4())

    with owner_engine.connect() as connection, connection.begin():
        _set_tenant(connection, tenant_a)
        _insert_business_context_pack(
            connection,
            pack_id=pack_id,
            tenant_id=tenant_a,
            role_focus="Request triage and support",
        )

    with runtime_engine.connect() as connection, connection.begin():
        _set_tenant(connection, tenant_b)
        with pytest.raises(IntegrityError) as raised:
            _insert_conversation(
                connection,
                row_id=conversation_id,
                tenant_id=tenant_b,
                business_context_pack_id=pack_id,
            )

    assert getattr(raised.value.orig, "sqlstate", None) == "23503"
    assert raised.value.orig.diag.constraint_name == _CONVERSATION_PACK_FK


def test_generator_write_endpoints_hide_foreign_conversation_under_rls(
    migrated_database_url: str,
    runtime_role_url: str,
) -> None:
    tenant_a = f"tenant_generator_endpoint_a_{uuid4().hex[:8]}"
    tenant_b = f"tenant_generator_endpoint_b_{uuid4().hex[:8]}"
    script = textwrap.dedent(
        f"""
        from fastapi.testclient import TestClient

        from tests_tenancy_postgres.staff_identity import provisioned_access_token
        from app.main import app
        from app.services.org_directory import ensure_organization

        ensure_organization({tenant_a!r})
        ensure_organization({tenant_b!r})
        client = TestClient(app)

        def headers(tenant_id: str) -> dict[str, str]:
            token = provisioned_access_token(
                role="admin",
                user_id=f"generator_admin_{{tenant_id}}",
                tenant_id=tenant_id,
            ).access_token
            return {{"Authorization": f"Bearer {{token}}"}}

        tenant_a_headers = headers({tenant_a!r})
        tenant_b_headers = headers({tenant_b!r})
        created = client.post(
            "/v1/generator-conversations",
            headers=tenant_a_headers,
            json={{}},
        )
        assert created.status_code == 201, created.text
        conversation_id = created.json()["id"]

        foreign_turn = client.post(
            f"/v1/generator-conversations/{{conversation_id}}/turns",
            headers={{
                **tenant_b_headers,
                "Idempotency-Key": "foreign-tenant-turn",
            }},
            json={{
                "slot_key": "role_focus",
                "use_default": True,
            }},
        )
        assert foreign_turn.status_code == 404, foreign_turn.text

        foreign_summarize = client.post(
            f"/v1/generator-conversations/{{conversation_id}}/summarize",
            headers=tenant_b_headers,
            json={{}},
        )
        assert foreign_summarize.status_code == 404, foreign_summarize.text

        owner_view = client.get(
            f"/v1/generator-conversations/{{conversation_id}}",
            headers=tenant_a_headers,
        )
        assert owner_view.status_code == 200, owner_view.text
        assert owner_view.json()["turns"] == []
        assert owner_view.json()["business_context_pack_id"] is None
        """
    )
    env = os.environ.copy()
    env.update(
        {
            "AIW_DATABASE_URL": runtime_role_url,
            "AIW_DATABASE_OWNER_URL": migrated_database_url,
            "AIW_BOOTSTRAP_AUTH_ENABLED": "false",
            "AIW_JWT_SIGNING_KEYS": ('{"v1":"tenancy-test-signing-key-00000000"}'),
            "AIW_MODEL_PROVIDER": "smoke",
            "AIW_LITELLM_BASE_URL": "https://litellm.local/v1",
            "AIW_LITELLM_API_KEY": "sk-tenancy-test",
            "PYTHONPATH": os.pathsep.join(
                part
                for part in (
                    "apps/api",
                    env.get("PYTHONPATH", ""),
                )
                if part
            ),
        }
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        cwd=os.getcwd(),
        env=env,
        check=False,
    )

    assert result.returncode == 0, (
        "generator write endpoint PostgreSQL isolation subprocess failed\n"
        f"stdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )


def test_concurrent_turn_endpoint_serializes_one_key_on_two_postgres_connections(
    migrated_database_url: str,
    runtime_role_url: str,
) -> None:
    tenant_id = f"tenant_generator_concurrent_{uuid4().hex[:8]}"
    script = textwrap.dedent(
        f"""
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier, Lock

        from fastapi.testclient import TestClient
        from sqlalchemy import event

        from tests_tenancy_postgres.staff_identity import provisioned_access_token
        from app.db.session import engine
        from app.main import app
        from app.services.org_directory import ensure_organization

        ensure_organization({tenant_id!r})
        token = provisioned_access_token(
            role="admin",
            user_id="generator_concurrent_admin",
            tenant_id={tenant_id!r},
        ).access_token
        headers = {{"Authorization": f"Bearer {{token}}"}}
        client = TestClient(app)
        created = client.post(
            "/v1/generator-conversations",
            headers=headers,
            json={{}},
        )
        assert created.status_code == 201, created.text
        conversation_id = created.json()["id"]

        insert_barrier = Barrier(2)
        connection_ids = set()
        connection_ids_lock = Lock()

        def synchronize_ledger_inserts(
            connection,
            _cursor,
            statement,
            _parameters,
            _context,
            _executemany,
        ):
            if "INSERT INTO generator_idempotency_ledger" not in statement:
                return
            with connection_ids_lock:
                connection_ids.add(id(connection.connection.driver_connection))
            insert_barrier.wait(timeout=10)

        def submit_once(_index):
            with TestClient(app) as worker_client:
                return worker_client.post(
                    f"/v1/generator-conversations/{{conversation_id}}/turns",
                    headers={{
                        **headers,
                        "Idempotency-Key": "postgres-concurrent-turn",
                    }},
                    json={{"content": "Concurrent Postgres turn"}},
                )

        event.listen(engine, "before_cursor_execute", synchronize_ledger_inserts)
        try:
            with ThreadPoolExecutor(max_workers=2) as executor:
                responses = list(executor.map(submit_once, range(2)))
        finally:
            event.remove(
                engine,
                "before_cursor_execute",
                synchronize_ledger_inserts,
            )

        assert [response.status_code for response in responses] == [201, 201], [
            response.text for response in responses
        ]
        assert len(connection_ids) == 2, connection_ids
        response_payloads = [response.json() for response in responses]
        assert [len(payload["turns"]) for payload in response_payloads] == [1, 1]
        assert response_payloads[0]["turns"][0]["id"] == response_payloads[1]["turns"][0]["id"]
        assert response_payloads[0] == response_payloads[1]

        refreshed = client.get(
            f"/v1/generator-conversations/{{conversation_id}}",
            headers=headers,
        )
        assert refreshed.status_code == 200, refreshed.text
        assert len(refreshed.json()["turns"]) == 1
        """
    )
    env = os.environ.copy()
    env.update(
        {
            "AIW_DATABASE_URL": runtime_role_url,
            "AIW_DATABASE_OWNER_URL": migrated_database_url,
            "AIW_BOOTSTRAP_AUTH_ENABLED": "false",
            "AIW_JWT_SIGNING_KEYS": ('{"v1":"tenancy-test-signing-key-00000000"}'),
            "AIW_MODEL_PROVIDER": "smoke",
            "AIW_LITELLM_BASE_URL": "https://litellm.local/v1",
            "AIW_LITELLM_API_KEY": "sk-tenancy-test",
            "PYTHONPATH": os.pathsep.join(
                part
                for part in (
                    "apps/api",
                    env.get("PYTHONPATH", ""),
                )
                if part
            ),
        }
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        cwd=os.getcwd(),
        env=env,
        check=False,
    )

    assert result.returncode == 0, (
        "generator concurrent endpoint PostgreSQL subprocess failed\n"
        f"stdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
