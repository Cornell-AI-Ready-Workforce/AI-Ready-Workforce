"""Phase 2A.3 — NOT NULL contract + composite FK + partial-index assertions.

These tests are the schema-side proof that the baseline contract is present:

* tenant_id is NOT NULL on every expand-phase table — direct INSERT
  with NULL raises NotNullViolation.
* Composite FKs prevent cross-tenant child rows — INSERT into a child
  with the wrong tenant_id raises ForeignKeyViolation.
* Partial unique index on score_runs enforces "exactly one is_current per
  (tenant, session)".
"""

from __future__ import annotations

from tests_tenancy_postgres.session_rows import insert_session

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.core.principal_context import PrincipalContext, with_principal
from app.db.session import register_principal_session_listener
from app.services.platform_templates import DATA_ANALYST_TEMPLATE_ID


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
                        :id, :tenant_id, 'Contract Seed Case', 'Seed scenario',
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


def test_tenant_id_is_not_null_on_event_logs(owner_engine: Engine) -> None:
    factory = _factory(owner_engine)
    with with_principal(PrincipalContext(tenant_id="tenant_x", user_id="s", actor_type="staff", roles=())):
        with factory() as db:
            with pytest.raises(IntegrityError):
                db.execute(
                    text(
                        "INSERT INTO event_logs (id, tenant_id, session_id, event_type, payload, created_at) "
                        "VALUES (:id, NULL, :sid, 'x', '{}'::json, NOW())"
                    ),
                    {"id": str(uuid4()), "sid": str(uuid4())},
                )
                db.commit()


def test_composite_fk_blocks_cross_tenant_event_log(owner_engine: Engine) -> None:
    """Insert event_log with the wrong tenant_id for an existing session — refused by FK."""
    sid_a = _seed_session(owner_engine, "tenant_fk_a")
    factory = _factory(owner_engine)
    with with_principal(
        PrincipalContext(tenant_id="tenant_fk_b", user_id="s", actor_type="staff", roles=())
    ):
        with factory() as db:
            with pytest.raises(IntegrityError):
                db.execute(
                    text(
                        "INSERT INTO event_logs (id, tenant_id, session_id, event_type, payload, created_at) "
                        "VALUES (:id, 'tenant_fk_b', :sid, 'x', '{}'::json, NOW())"
                    ),
                    {"id": str(uuid4()), "sid": sid_a},
                )
                db.commit()


def test_score_runs_partial_unique_index_enforces_single_current(owner_engine: Engine) -> None:
    """Two is_current=true rows for the same (tenant, session) → IntegrityError."""
    tenant = f"tenant_curr_{uuid4().hex[:6]}"
    sid = _seed_session(owner_engine, tenant)
    factory = _factory(owner_engine)
    now = datetime.now(timezone.utc)

    insert_sql = text(
        """
        INSERT INTO score_runs (
            id, tenant_id, session_id, scorer_version,
            rubric_record_id, rubric_version, rubric_owner_tenant_id,
            status, is_current, created_at
        ) VALUES (
            :id, :tenant, :sid, '0.2.0',
            :rub, '1.0', :tenant, 'completed', :is_current, :now
        )
        """
    )

    with with_principal(PrincipalContext(tenant_id=tenant, user_id="s", actor_type="staff", roles=())):
        with factory() as db:
            db.execute(
                insert_sql,
                {
                    "id": str(uuid4()),
                    "tenant": tenant,
                    "sid": sid,
                    "rub": str(uuid4()),
                    "is_current": True,
                    "now": now,
                },
            )
            db.commit()

        duplicate_run = {
            "id": str(uuid4()),
            "tenant": tenant,
            "sid": sid,
            "rub": str(uuid4()),
            "is_current": True,
            "now": now,
        }
        with factory() as db:
            with pytest.raises(IntegrityError) as raised:
                db.execute(
                    insert_sql,
                    duplicate_run,
                )
                db.commit()

    assert getattr(raised.value.orig, "sqlstate", None) == "23505"
    assert raised.value.orig.diag.constraint_name == "uq_score_runs_current_per_session"


def test_score_runs_assessment_template_id_round_trips_platform_template_id(
    owner_engine: Engine,
) -> None:
    tenant = f"tenant_prompt_{uuid4().hex[:6]}"
    session_id = _seed_session(owner_engine, tenant)
    score_run_id = str(uuid4())
    factory = _factory(owner_engine)

    with with_principal(
        PrincipalContext(tenant_id=tenant, user_id="s", actor_type="staff", roles=())
    ):
        with factory() as db:
            db.execute(
                text(
                    """
                    INSERT INTO score_runs (
                        id, tenant_id, session_id, scorer_version,
                        rubric_record_id, rubric_version, rubric_owner_tenant_id,
                        assessment_template_id, status, is_current, created_at
                    ) VALUES (
                        :id, :tenant, :session_id, '0.2.0',
                        :rubric_id, 'fixture-v2', :tenant,
                        :assessment_template_id, 'completed', true, NOW()
                    )
                    """
                ),
                {
                    "id": score_run_id,
                    "tenant": tenant,
                    "session_id": session_id,
                    "rubric_id": str(uuid4()),
                    "assessment_template_id": DATA_ANALYST_TEMPLATE_ID,
                },
            )
            db.commit()

        with factory() as db:
            stored_assessment_template_id = db.execute(
                text(
                    "SELECT assessment_template_id FROM score_runs "
                    "WHERE tenant_id = :tenant AND id = :id"
                ),
                {"tenant": tenant, "id": score_run_id},
            ).scalar_one()

    assert stored_assessment_template_id == DATA_ANALYST_TEMPLATE_ID
