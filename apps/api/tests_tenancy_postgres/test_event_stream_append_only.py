"""WS10 A2 criterion 3 — DB-enforced append-only on event_logs.

Under the non-owner runtime role, `event_logs` is append-only: `UPDATE`/`DELETE`
fail with an explicit permission error (grant revoked in provisioning, mirrored
by the harness), same-tenant and cross-tenant; `INSERT` (append) and
tenant-scoped `SELECT` still work and RLS isolation holds on the envelope
columns. Migration 0067 drops the `tenant_update`/`tenant_delete` RLS policies.
A retained-content table (`llm_call_records`) keeps `UPDATE`, so the append-only
retention purge (append the fact, clear referenced bodies) still functions.
"""

from __future__ import annotations

from tests_tenancy_postgres.session_rows import insert_session

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import sessionmaker

from app.core.principal_context import PrincipalContext, with_principal
from app.db.session import register_principal_session_listener


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def _factory(engine: Engine) -> sessionmaker:
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    register_principal_session_listener(factory)
    return factory


def _seed_session(owner_engine: Engine, tenant_id: str) -> str:
    session_id = str(uuid4())
    case_id = str(uuid4())
    task_family_id = str(uuid4())
    now = datetime.now(timezone.utc)
    factory = _factory(owner_engine)
    with with_principal(PrincipalContext(tenant_id=tenant_id, user_id="seed", actor_type="staff", roles=())):
        with factory() as db:
            db.execute(
                text(
                    """
                    INSERT INTO case_specs (
                        id, tenant_id, title, scenario, artifacts, metrics,
                        allowed_tools, simulator_block_ids, simulator_tool_ids,
                        status, version, assessment_format, datasets, parts,
                        blueprint_summary, blueprint_validation, created_at, updated_at
                    ) VALUES (
                        :id, :tenant_id, 'Append-only Seed', 'Seed scenario',
                        '[]'::json, '[]'::json, '[]'::json, '[]'::json, '[]'::json,
                        'draft', 'v1', 'analysis_simulation', '[]'::json, '[]'::json,
                        '{}'::json, '{}'::json, :now, :now
                    )
                    """
                ),
                {"id": case_id, "tenant_id": tenant_id, "now": now},
            )
            db.execute(
                text(
                    """
                    INSERT INTO task_families (
                        id, tenant_id, case_id, variants, rubric_id, status,
                        template_lifecycle_status, version, generation_diagnostics,
                        scoring_config, validity_review, governance_policy
                    ) VALUES (
                        :id, :tenant_id, :case_id, '[]'::json, 'rubric_seed',
                        'published', 'active', 1, '{}'::json, '{}'::json,
                        '{}'::json, '{}'::json
                    )
                    """
                ),
                {"id": task_family_id, "tenant_id": tenant_id, "case_id": case_id},
            )
            insert_session(db, session_id=session_id, tenant_id=tenant_id,
                           task_family_id=task_family_id, case_id=case_id, now=now)
            db.commit()
    return session_id


def _seed_event(owner_engine: Engine, tenant_id: str, session_id: str, position: int) -> str:
    event_id = str(uuid4())
    now = datetime.now(timezone.utc)
    factory = _factory(owner_engine)
    with with_principal(PrincipalContext(tenant_id=tenant_id, user_id="seed", actor_type="staff", roles=())):
        with factory() as db:
            db.execute(
                text(
                    """
                    INSERT INTO event_logs (
                        id, tenant_id, session_id, event_type, payload, created_at,
                        stream_position, occurred_at, schema_version, actor, producer_event_id
                    ) VALUES (
                        :id, :tenant_id, :sid, 'session_started', '{}'::json, :now,
                        :position, :now, '0.3.0', 'system', :producer_event_id
                    )
                    """
                ),
                {
                    "id": event_id,
                    "tenant_id": tenant_id,
                    "sid": session_id,
                    "now": now,
                    "position": position,
                    "producer_event_id": uuid4().hex,
                },
            )
            db.commit()
    return event_id


def _seed_llm_call(owner_engine: Engine, tenant_id: str, session_id: str) -> str:
    record_id = str(uuid4())
    now = datetime.now(timezone.utc)
    factory = _factory(owner_engine)
    with with_principal(PrincipalContext(tenant_id=tenant_id, user_id="seed", actor_type="staff", roles=())):
        with factory() as db:
            db.execute(
                text(
                    """
                    INSERT INTO llm_call_records (
                        id, tenant_id, agent_type, provider, model_id_called,
                        model_id_served, purpose, session_id,
                        request_fingerprint, request_params, raw_response_body,
                        latency_ms, created_at
                    ) VALUES (
                        :id, :tenant_id, 'evaluator', 'litellm', 'anthropic/claude',
                        'bedrock/claude', 'score_dimension', :sid,
                        '9999999999999999999999999999999999999999999999999999999999999999',
                        '{}'::json, 'sensitive body', 10, :now
                    )
                    """
                ),
                {"id": record_id, "tenant_id": tenant_id, "sid": session_id, "now": now},
            )
            db.commit()
    return record_id


def test_runtime_role_cannot_update_or_delete_event_logs_same_tenant(
    owner_engine: Engine, runtime_engine: Engine
) -> None:
    session_id = _seed_session(owner_engine, "tenant_ao_a")
    event_id = _seed_event(owner_engine, "tenant_ao_a", session_id, position=1)

    factory = _factory(runtime_engine)
    with with_principal(PrincipalContext(tenant_id="tenant_ao_a", user_id="rt", actor_type="worker", roles=("worker",))):
        with factory() as db:
            with pytest.raises(ProgrammingError) as update_exc:
                db.execute(
                    text("UPDATE event_logs SET event_type = 'tampered' WHERE id = :id"),
                    {"id": event_id},
                )
                db.commit()
        assert "permission denied" in str(update_exc.value).lower()

    with with_principal(PrincipalContext(tenant_id="tenant_ao_a", user_id="rt", actor_type="worker", roles=("worker",))):
        with factory() as db:
            with pytest.raises(ProgrammingError) as delete_exc:
                db.execute(text("DELETE FROM event_logs WHERE id = :id"), {"id": event_id})
                db.commit()
        assert "permission denied" in str(delete_exc.value).lower()

    # The row is untouched — owner can still read it verbatim.
    ofactory = _factory(owner_engine)
    with with_principal(PrincipalContext(tenant_id="tenant_ao_a", user_id="seed", actor_type="staff", roles=())):
        with ofactory() as db:
            row = db.execute(
                text("SELECT event_type FROM event_logs WHERE id = :id"), {"id": event_id}
            ).one()
    assert row.event_type == "session_started"


def test_runtime_role_cannot_update_or_delete_event_logs_cross_tenant(
    owner_engine: Engine, runtime_engine: Engine
) -> None:
    session_a = _seed_session(owner_engine, "tenant_ao_x")
    event_a = _seed_event(owner_engine, "tenant_ao_x", session_a, position=1)

    factory = _factory(runtime_engine)
    # A runtime session scoped to tenant_y attempting to touch tenant_x's row.
    with with_principal(PrincipalContext(tenant_id="tenant_ao_y", user_id="rt", actor_type="worker", roles=("worker",))):
        with factory() as db:
            with pytest.raises(ProgrammingError) as update_exc:
                db.execute(
                    text("UPDATE event_logs SET event_type = 'tampered' WHERE id = :id"),
                    {"id": event_a},
                )
                db.commit()
        assert "permission denied" in str(update_exc.value).lower()

    with with_principal(PrincipalContext(tenant_id="tenant_ao_y", user_id="rt", actor_type="worker", roles=("worker",))):
        with factory() as db:
            with pytest.raises(ProgrammingError) as delete_exc:
                db.execute(text("DELETE FROM event_logs WHERE id = :id"), {"id": event_a})
                db.commit()
        assert "permission denied" in str(delete_exc.value).lower()


def test_runtime_role_can_append_and_read_event_logs_under_rls(
    owner_engine: Engine, runtime_engine: Engine
) -> None:
    session_id = _seed_session(owner_engine, "tenant_ao_ins")
    _seed_event(owner_engine, "tenant_ao_ins", session_id, position=1)

    factory = _factory(runtime_engine)
    appended_id = str(uuid4())
    now = datetime.now(timezone.utc)
    with with_principal(PrincipalContext(tenant_id="tenant_ao_ins", user_id="rt", actor_type="worker", roles=("worker",))):
        with factory() as db:
            db.execute(
                text(
                    """
                    INSERT INTO event_logs (
                        id, tenant_id, session_id, event_type, payload, created_at,
                        stream_position, occurred_at, schema_version, actor, producer_event_id
                    ) VALUES (
                        :id, :tenant_id, :sid, 'raw_content_purged', '{}'::json, :now,
                        2, :now, '0.3.0', 'system', :producer_event_id
                    )
                    """
                ),
                {
                    "id": appended_id,
                    "tenant_id": "tenant_ao_ins",
                    "sid": session_id,
                    "now": now,
                    "producer_event_id": uuid4().hex,
                },
            )
            db.commit()

    # SELECT under RLS: current tenant sees both rows with intact envelope columns.
    with with_principal(PrincipalContext(tenant_id="tenant_ao_ins", user_id="rt", actor_type="worker", roles=("worker",))):
        with factory() as db:
            rows = db.execute(
                text(
                    "SELECT event_type, stream_position, actor, producer_event_id "
                    "FROM event_logs WHERE session_id = :sid ORDER BY stream_position"
                ),
                {"sid": session_id},
            ).all()
    assert [r.event_type for r in rows] == ["session_started", "raw_content_purged"]
    assert [r.stream_position for r in rows] == [1, 2]
    assert all(r.actor == "system" and r.producer_event_id for r in rows)

    # A runtime session scoped to a different tenant sees none of these rows.
    with with_principal(PrincipalContext(tenant_id="tenant_ao_other", user_id="rt", actor_type="worker", roles=("worker",))):
        with factory() as db:
            visible = db.execute(
                text("SELECT count(*) AS n FROM event_logs WHERE session_id = :sid"),
                {"sid": session_id},
            ).scalar_one()
    assert visible == 0


def test_owner_role_can_still_delete_event_logs_for_withdrawal(owner_engine: Engine) -> None:
    """IRB-withdrawal escape hatch: append-only binds the runtime role, not the owner.

    Participant withdrawal is an owner/admin-privileged whole-session deletion; the
    capstone revocation must not foreclose it. The owner bypasses RLS and retains DML.
    """
    session_id = _seed_session(owner_engine, "tenant_ao_wd")
    event_id = _seed_event(owner_engine, "tenant_ao_wd", session_id, position=1)

    factory = _factory(owner_engine)
    with with_principal(PrincipalContext(tenant_id="tenant_ao_wd", user_id="admin", actor_type="staff", roles=("admin",))):
        with factory() as db:
            db.execute(text("DELETE FROM event_logs WHERE id = :id"), {"id": event_id})
            db.commit()
            remaining = db.execute(
                text("SELECT count(*) FROM event_logs WHERE id = :id"), {"id": event_id}
            ).scalar_one()
    assert remaining == 0


def test_event_logs_update_delete_policies_are_dropped(owner_engine: Engine) -> None:
    with owner_engine.connect() as conn:
        policies = {
            row.policyname
            for row in conn.execute(
                text("SELECT policyname FROM pg_policies WHERE tablename = 'event_logs'")
            )
        }
    assert "tenant_select" in policies
    assert "tenant_insert" in policies
    assert "tenant_update" not in policies
    assert "tenant_delete" not in policies


def test_runtime_role_can_still_clear_retained_llm_bodies(
    owner_engine: Engine, runtime_engine: Engine
) -> None:
    """Positive control: retention's body-clear (UPDATE llm_call_records) still works."""
    session_id = _seed_session(owner_engine, "tenant_ao_llm")
    record_id = _seed_llm_call(owner_engine, "tenant_ao_llm", session_id)

    factory = _factory(runtime_engine)
    now = datetime.now(timezone.utc)
    with with_principal(PrincipalContext(tenant_id="tenant_ao_llm", user_id="rt", actor_type="worker", roles=("worker",))):
        with factory() as db:
            db.execute(
                text(
                    "UPDATE llm_call_records SET raw_response_body = '', raw_body_purged_at = :now "
                    "WHERE id = :id"
                ),
                {"id": record_id, "now": now},
            )
            db.commit()

    ofactory = _factory(owner_engine)
    with with_principal(PrincipalContext(tenant_id="tenant_ao_llm", user_id="seed", actor_type="staff", roles=())):
        with ofactory() as db:
            row = db.execute(
                text("SELECT raw_response_body, raw_body_purged_at FROM llm_call_records WHERE id = :id"),
                {"id": record_id},
            ).one()
    assert row.raw_response_body == ""
    assert row.raw_body_purged_at is not None
