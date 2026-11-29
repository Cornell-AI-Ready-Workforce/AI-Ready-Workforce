"""Phase 1.5 — Postgres RLS isolation smoke tests.

Verifies that with RLS enabled and FORCED on every TENANT_OWNED table:

1. SELECT under app.current_tenant_id='tenant_a' returns only tenant_a rows.
2. INSERT for the wrong tenant_id is rejected by the WITH CHECK policy.
3. UPDATE / DELETE on another tenant's row is silently filtered (zero
   rowcount) — RLS hides the row from the runtime role's view.
4. Missing GUC fails closed: a connection that does not set
   app.current_tenant_id sees zero rows.

The tests run as the ``aiw_app_test`` runtime role (no BYPASSRLS,
no superuser) so that RLS is actually exercised.
"""

from __future__ import annotations

from tests_tenancy_postgres.session_rows import insert_session

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def _set_tenant(conn, tenant_id: str | None) -> None:
    conn.execute(
        text("SELECT set_config('app.current_tenant_id', :v, true)"),
        {"v": tenant_id or ""},
    )


def _seed_session(owner_engine: Engine, tenant_id: str) -> str:
    """Seed a sessions row using the owner role (also subject to FORCE RLS).

    Owner sets the GUC too — FORCE ROW LEVEL SECURITY makes the table
    owner subject to policies during normal queries.
    """
    session_id = str(uuid4())
    case_id = str(uuid4())
    task_family_id = str(uuid4())
    now = datetime.now(timezone.utc)
    with owner_engine.connect() as conn, conn.begin():
        _set_tenant(conn, tenant_id)
        conn.execute(
            text(
                """
                INSERT INTO case_specs (
                    id, tenant_id, title, scenario, artifacts, metrics,
                    allowed_tools, simulator_block_ids, simulator_tool_ids,
                    status, version, assessment_format, datasets, parts,
                    blueprint_summary, blueprint_validation, created_at, updated_at
                ) VALUES (
                    :id, :tenant_id, 'RLS Seed Case', 'Seed scenario',
                    '[]'::json, '[]'::json, '[]'::json, '[]'::json, '[]'::json,
                    'draft', 'v1', 'analysis_simulation', '[]'::json, '[]'::json,
                    '{}'::json, '{}'::json, :now, :now
                )
                """
            ),
            {"id": case_id, "tenant_id": tenant_id, "now": now},
        )
        conn.execute(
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
        insert_session(conn, session_id=session_id, tenant_id=tenant_id,
                       task_family_id=task_family_id, case_id=case_id, now=now, candidate_id='cand_seed', status='active')
    return session_id


def _seed_rubric(owner_engine: Engine, owner_tenant_id: str | None) -> str:
    rubric_id = str(uuid4())
    with owner_engine.connect() as conn, conn.begin():
        conn.execute(
            text(
                """
                INSERT INTO rubrics (
                    id, owner_tenant_id, dimensions, failure_modes, version
                ) VALUES (
                    :id, :owner_tenant_id, '[]'::json, '[]'::json, '1.0'
                )
                """
            ),
            {
                "id": rubric_id,
                "owner_tenant_id": owner_tenant_id,
            },
        )
    return rubric_id


def test_select_only_returns_rows_for_current_tenant(owner_engine: Engine, runtime_engine: Engine) -> None:
    sid_a = _seed_session(owner_engine, "tenant_a")
    sid_b = _seed_session(owner_engine, "tenant_b")

    with runtime_engine.connect() as conn:
        with conn.begin():
            _set_tenant(conn, "tenant_a")
            ids = [
                row[0]
                for row in conn.execute(text("SELECT id FROM sessions")).all()
            ]
        assert sid_a in ids
        assert sid_b not in ids

        with conn.begin():
            _set_tenant(conn, "tenant_b")
            ids = [
                row[0]
                for row in conn.execute(text("SELECT id FROM sessions")).all()
            ]
        assert sid_b in ids
        assert sid_a not in ids


def test_missing_tenant_guc_fails_closed(owner_engine: Engine, runtime_engine: Engine) -> None:
    _seed_session(owner_engine, "tenant_a")

    with runtime_engine.connect() as conn, conn.begin():
        # Deliberately do not set app.current_tenant_id.
        rows = conn.execute(text("SELECT id FROM sessions")).all()
        assert rows == []


def test_insert_with_wrong_tenant_is_rejected(owner_engine: Engine, runtime_engine: Engine) -> None:
    """WITH CHECK on the INSERT policy must reject rows whose tenant_id
    does not match the current GUC."""
    bad_id = str(uuid4())
    now = datetime.now(timezone.utc)
    with runtime_engine.connect() as conn, conn.begin():
        _set_tenant(conn, "tenant_a")
        with pytest.raises(DBAPIError) as raised:
            insert_session(conn, session_id=bad_id, tenant_id="tenant_b",
                           task_family_id='tf', case_id="tf", now=now, candidate_id='cand', status='active')

    assert getattr(raised.value.orig, "sqlstate", None) == "42501"
    assert 'row-level security policy for table "sessions"' in str(raised.value.orig)


def test_update_on_other_tenants_row_affects_zero_rows(
    owner_engine: Engine, runtime_engine: Engine
) -> None:
    """RLS hides another tenant's row from the runtime UPDATE — it cannot
    see the row, so the UPDATE matches nothing."""
    sid_b = _seed_session(owner_engine, "tenant_b")

    with runtime_engine.connect() as conn, conn.begin():
        _set_tenant(conn, "tenant_a")
        result = conn.execute(
            text("UPDATE sessions SET status = 'tampered' WHERE id = :id"),
            {"id": sid_b},
        )
        assert result.rowcount == 0


def test_delete_on_other_tenants_row_affects_zero_rows(
    owner_engine: Engine, runtime_engine: Engine
) -> None:
    sid_b = _seed_session(owner_engine, "tenant_b")

    with runtime_engine.connect() as conn, conn.begin():
        _set_tenant(conn, "tenant_a")
        result = conn.execute(text("DELETE FROM sessions WHERE id = :id"), {"id": sid_b})
        assert result.rowcount == 0


def test_candidate_workspace_tool_invocations_enforce_all_tenant_policies(
    owner_engine: Engine,
    runtime_engine: Engine,
) -> None:
    session_a = _seed_session(owner_engine, "tenant_a")
    session_b = _seed_session(owner_engine, "tenant_b")
    invocation_a = str(uuid4())
    invocation_b = str(uuid4())
    now = datetime.now(timezone.utc)

    def _insert(conn, *, invocation_id: str, tenant_id: str, session_id: str) -> None:
        conn.execute(
            text(
                """
                INSERT INTO candidate_workspace_tool_invocations (
                    invocation_id, tenant_id, session_id, assistant_turn_id,
                    request_message_id, step_index, provider_tool_call_id,
                    tool_name, arguments, status, created_at, updated_at
                ) VALUES (
                    :invocation_id, :tenant_id, :session_id,
                    :assistant_turn_id, :request_message_id, 0,
                    :provider_tool_call_id, 'read', '{}'::json, 'requested',
                    :now, :now
                )
                """
            ),
            {
                "invocation_id": invocation_id,
                "tenant_id": tenant_id,
                "session_id": session_id,
                "assistant_turn_id": str(uuid4()),
                "request_message_id": str(uuid4()),
                "provider_tool_call_id": str(uuid4()),
                "now": now,
            },
        )

    with owner_engine.connect() as conn, conn.begin():
        rls_state = conn.execute(
            text(
                "SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
                "WHERE oid = 'candidate_workspace_tool_invocations'::regclass"
            )
        ).one()
        assert tuple(rls_state) == (True, True)
        _set_tenant(conn, "tenant_a")
        _insert(
            conn,
            invocation_id=invocation_a,
            tenant_id="tenant_a",
            session_id=session_a,
        )
        _set_tenant(conn, "tenant_b")
        _insert(
            conn,
            invocation_id=invocation_b,
            tenant_id="tenant_b",
            session_id=session_b,
        )

    with runtime_engine.connect() as conn, conn.begin():
        _set_tenant(conn, "tenant_a")
        visible = set(
            conn.execute(
                text(
                    "SELECT invocation_id FROM candidate_workspace_tool_invocations "
                    "WHERE invocation_id IN (:a, :b)"
                ),
                {"a": invocation_a, "b": invocation_b},
            ).scalars()
        )
        own_update = conn.execute(
            text(
                "UPDATE candidate_workspace_tool_invocations "
                "SET tool_name = 'grep' WHERE invocation_id = :id"
            ),
            {"id": invocation_a},
        )
        cross_update = conn.execute(
            text(
                "UPDATE candidate_workspace_tool_invocations "
                "SET tool_name = 'tampered' WHERE invocation_id = :id"
            ),
            {"id": invocation_b},
        )
        cross_delete = conn.execute(
            text(
                "DELETE FROM candidate_workspace_tool_invocations "
                "WHERE invocation_id = :id"
            ),
            {"id": invocation_b},
        )
        own_insert = str(uuid4())
        _insert(
            conn,
            invocation_id=own_insert,
            tenant_id="tenant_a",
            session_id=session_a,
        )
        own_delete = conn.execute(
            text(
                "DELETE FROM candidate_workspace_tool_invocations "
                "WHERE invocation_id = :id"
            ),
            {"id": own_insert},
        )

    assert visible == {invocation_a}
    assert own_update.rowcount == 1
    assert cross_update.rowcount == 0
    assert cross_delete.rowcount == 0
    assert own_delete.rowcount == 1

    with runtime_engine.connect() as conn, conn.begin():
        _set_tenant(conn, "tenant_a")
        with pytest.raises(DBAPIError) as raised:
            _insert(
                conn,
                invocation_id=str(uuid4()),
                tenant_id="tenant_b",
                session_id=session_b,
            )

    assert getattr(raised.value.orig, "sqlstate", None) == "42501"
    assert (
        'row-level security policy for table "candidate_workspace_tool_invocations"'
        in str(raised.value.orig)
    )


def test_tenant_private_rubrics_are_owner_visible_and_writable_only(
    owner_engine: Engine, runtime_engine: Engine
) -> None:
    rubric_a = _seed_rubric(owner_engine, "tenant_a")
    rubric_b = _seed_rubric(owner_engine, "tenant_b")

    with runtime_engine.connect() as conn, conn.begin():
        _set_tenant(conn, "tenant_a")
        visible_ids = {
            row[0]
            for row in conn.execute(
                text("SELECT id FROM rubrics WHERE id IN (:rubric_a, :rubric_b)"),
                {"rubric_a": rubric_a, "rubric_b": rubric_b},
            ).all()
        }
        assert visible_ids == {rubric_a}

        own_update = conn.execute(
            text("UPDATE rubrics SET version = '1.1' WHERE id = :id"),
            {"id": rubric_a},
        )
        cross_tenant_update = conn.execute(
            text("UPDATE rubrics SET version = 'tampered' WHERE id = :id"),
            {"id": rubric_b},
        )
        cross_tenant_delete = conn.execute(
            text("DELETE FROM rubrics WHERE id = :id"),
            {"id": rubric_b},
        )
        assert own_update.rowcount == 1
        assert cross_tenant_update.rowcount == 0
        assert cross_tenant_delete.rowcount == 0

    with runtime_engine.connect() as conn, conn.begin():
        _set_tenant(conn, "tenant_a")
        with pytest.raises(DBAPIError) as raised:
            conn.execute(
                text(
                    """
                    INSERT INTO rubrics (
                        id, owner_tenant_id, dimensions, failure_modes, version
                    ) VALUES (
                        :id, 'tenant_b', '[]'::json, '[]'::json, '1.0'
                    )
                    """
                ),
                {"id": str(uuid4())},
            )

    assert getattr(raised.value.orig, "sqlstate", None) == "42501"
    assert 'row-level security policy for table "rubrics"' in str(raised.value.orig)


def test_global_rubric_rows_are_not_tenant_writable_and_gucless_writes_fail_closed(
    owner_engine: Engine, runtime_engine: Engine
) -> None:
    # Owner-NULL (global) rubric rows are readable by every tenant and writable
    # by none (20261110_0001_rubric_writes).
    global_rubric = _seed_rubric(owner_engine, None)

    with runtime_engine.connect() as conn, conn.begin():
        _set_tenant(conn, "tenant_a")
        shared_update = conn.execute(
            text("UPDATE rubrics SET version = '1.1' WHERE id = :id"),
            {"id": global_rubric},
        )
        assert shared_update.rowcount == 0

    # Fail-closed WRITE without a verified GUC: zero rows touched.
    with runtime_engine.connect() as conn, conn.begin():
        gucless_update = conn.execute(
            text("UPDATE rubrics SET version = '9.9' WHERE id = :id"),
            {"id": global_rubric},
        )
        assert gucless_update.rowcount == 0


def test_global_rubrics_remain_readable_to_every_tenant(
    owner_engine: Engine, runtime_engine: Engine
) -> None:
    global_rubric = _seed_rubric(owner_engine, None)
    private_rubric = _seed_rubric(owner_engine, "tenant_a")

    def _visible(tenant_id: str | None) -> set[str]:
        with runtime_engine.connect() as conn, conn.begin():
            _set_tenant(conn, tenant_id)
            return {
                row[0]
                for row in conn.execute(
                    text("SELECT id FROM rubrics WHERE id IN (:global_id, :private_id)"),
                    {"global_id": global_rubric, "private_id": private_rubric},
                ).all()
            }

    assert _visible("tenant_a") == {global_rubric, private_rubric}
    assert _visible("tenant_b") == {global_rubric}
    assert _visible(None) == set()


def test_audit_logs_are_rls_protected(owner_engine: Engine, runtime_engine: Engine) -> None:
    """Belt-and-suspenders: audit_logs is one of the most sensitive
    TENANT_OWNED tables; verify RLS hides cross-tenant entries."""
    now = datetime.now(timezone.utc)
    with owner_engine.connect() as conn, conn.begin():
        _set_tenant(conn, "tenant_a")
        conn.execute(
            text(
                """
                INSERT INTO audit_logs (
                    id, tenant_id, actor_role, action, resource_type,
                    resource_id, metadata, prev_hash, entry_hash, created_at
                ) VALUES (
                    :id, 'tenant_a', 'admin', 'test_event', 'auth',
                    'r1', '{}'::json, 'GENESIS', 'h_a', :now
                )
                """
            ),
            {"id": str(uuid4()), "now": now},
        )

    with runtime_engine.connect() as conn, conn.begin():
        _set_tenant(conn, "tenant_b")
        rows = conn.execute(text("SELECT count(*) FROM audit_logs")).scalar()
        assert rows == 0


def test_business_context_pack_intake_fields_are_rls_protected(
    owner_engine: Engine, runtime_engine: Engine
) -> None:
    """WS6 employer-intake fields live on business_context_packs, which must
    stay TENANT_OWNED and fail closed under Postgres RLS."""
    now = datetime.now(timezone.utc)

    def _seed_pack(tenant_id: str, name: str) -> str:
        pack_id = str(uuid4())
        with owner_engine.connect() as conn, conn.begin():
            _set_tenant(conn, tenant_id)
            conn.execute(
                text(
                    """
                    INSERT INTO business_context_packs (
                        id, tenant_id, name, role_focus, role_context,
                        job_description, core_task_description,
                        materials_hints, examples, constraints,
                        field_provenance, status, created_at, updated_at
                    ) VALUES (
                        :id, :tenant_id, :name, 'operations_manager',
                        '{"onet_soc_code":"11-1021.00"}'::json,
                        'Manage support escalations.',
                        'Review the core-task escalation queue.',
                        '[{"name":"queue_snapshot.csv","hint":"queue_snapshot.csv"},{"name":"policy.md","hint":"policy.md"}]'::json,
                        '[]'::json, '{}'::json, '{}'::jsonb,
                        'draft', :now, :now
                    )
                    """
                ),
                {"id": pack_id, "tenant_id": tenant_id, "name": name, "now": now},
            )
        return pack_id

    pack_a = _seed_pack("tenant_a", "Tenant A intake")
    pack_b = _seed_pack("tenant_b", "Tenant B intake")

    with runtime_engine.connect() as conn:
        with conn.begin():
            _set_tenant(conn, "tenant_a")
            rows = conn.execute(
                text(
                    """
                    SELECT id, core_task_description, materials_hints
                    FROM business_context_packs
                    ORDER BY name
                    """
                )
            ).all()
        assert rows == [
            (
                pack_a,
                "Review the core-task escalation queue.",
                [
                    {
                        "name": "queue_snapshot.csv",
                        "hint": "queue_snapshot.csv",
                    },
                    {"name": "policy.md", "hint": "policy.md"},
                ],
            )
        ]
        assert pack_b not in [row[0] for row in rows]

        with conn.begin():
            _set_tenant(conn, None)
            count = conn.execute(text("SELECT count(*) FROM business_context_packs")).scalar()
        assert count == 0

        with conn.begin():
            _set_tenant(conn, "tenant_a")
            with pytest.raises(DBAPIError) as raised:
                conn.execute(
                    text(
                        """
                        INSERT INTO business_context_packs (
                            id, tenant_id, name, role_focus, role_context,
                            job_description, core_task_description,
                            materials_hints, examples, constraints,
                            field_provenance, status, created_at, updated_at
                        ) VALUES (
                            :id, 'tenant_b', 'Wrong tenant intake',
                            'operations_manager', '{}'::json,
                            'Cross-tenant insert.', 'Cross-tenant work.',
                            '[]'::json, '[]'::json, '{}'::json,
                            '{}'::jsonb, 'draft', :now, :now
                        )
                        """
                    ),
                    {"id": str(uuid4()), "now": now},
                )

        assert getattr(raised.value.orig, "sqlstate", None) == "42501"
        assert 'row-level security policy for table "business_context_packs"' in str(
            raised.value.orig
        )


def test_candidate_workspace_messages_are_rls_protected(
    owner_engine: Engine, runtime_engine: Engine
) -> None:
    """The WS8a message-thread table is TENANT_OWNED; verify RLS hides
    cross-tenant thread rows and the missing GUC fails closed."""
    sid_a = _seed_session(owner_engine, "tenant_a")
    sid_b = _seed_session(owner_engine, "tenant_b")
    now = datetime.now(timezone.utc)

    def _seed_message(tenant_id: str, session_id: str, body: str) -> str:
        message_id = str(uuid4())
        with owner_engine.connect() as conn, conn.begin():
            _set_tenant(conn, tenant_id)
            conn.execute(
                text(
                    """
                    INSERT INTO candidate_workspace_messages (
                        message_id, tenant_id, session_id, role, body,
                        metadata, seq, created_by_actor, created_at
                    ) VALUES (
                        :id, :tenant_id, :session_id, 'candidate', :body,
                        '{}'::json, 1, 'candidate', :now
                    )
                    """
                ),
                {"id": message_id, "tenant_id": tenant_id, "session_id": session_id, "body": body, "now": now},
            )
        return message_id

    mid_a = _seed_message("tenant_a", sid_a, "tenant_a thread")
    _seed_message("tenant_b", sid_b, "tenant_b thread")

    with runtime_engine.connect() as conn:
        with conn.begin():
            _set_tenant(conn, "tenant_a")
            ids = [
                row[0]
                for row in conn.execute(
                    text("SELECT message_id FROM candidate_workspace_messages")
                ).all()
            ]
        assert ids == [mid_a]

        with conn.begin():
            # Missing GUC fails closed.
            _set_tenant(conn, None)
            rows = conn.execute(
                text("SELECT count(*) FROM candidate_workspace_messages")
            ).scalar()
            assert rows == 0


def test_candidate_workspace_context_items_are_rls_protected(
    owner_engine: Engine, runtime_engine: Engine
) -> None:
    sid_a = _seed_session(owner_engine, "tenant_a")
    sid_b = _seed_session(owner_engine, "tenant_b")
    now = datetime.now(timezone.utc)

    def _seed_context(tenant_id: str, session_id: str) -> str:
        context_item_id = str(uuid4())
        with owner_engine.connect() as conn, conn.begin():
            _set_tenant(conn, tenant_id)
            conn.execute(
                text(
                    """
                    INSERT INTO candidate_workspace_context_items (
                        tenant_id, context_item_id, session_id,
                        created_by_subject, source_kind, source_id,
                        source_revision_id, source_content_hash, segments,
                        created_at, removed_at,
                        consumed_by_request_message_id
                    ) VALUES (
                        :tenant_id, :context_item_id, :session_id,
                        'candidate-rls', 'assistant_message', :source_id,
                        NULL, :content_hash, :segments,
                        :now, NULL, NULL
                    )
                    """
                ),
                {
                    "tenant_id": tenant_id,
                    "context_item_id": context_item_id,
                    "session_id": session_id,
                    "source_id": str(uuid4()),
                    "content_hash": "a" * 64,
                    "segments": "[]",
                    "now": now,
                },
            )
        return context_item_id

    context_a = _seed_context("tenant_a", sid_a)
    _seed_context("tenant_b", sid_b)

    with runtime_engine.connect() as conn:
        with conn.begin():
            _set_tenant(conn, "tenant_a")
            ids = [
                row[0]
                for row in conn.execute(
                    text(
                        "SELECT context_item_id "
                        "FROM candidate_workspace_context_items"
                    )
                ).all()
            ]
        assert ids == [context_a]

        with conn.begin():
            _set_tenant(conn, None)
            count = conn.execute(
                text("SELECT count(*) FROM candidate_workspace_context_items")
            ).scalar()
        assert count == 0

        with conn.begin():
            _set_tenant(conn, "tenant_a")
            with pytest.raises(DBAPIError) as raised:
                conn.execute(
                    text(
                        """
                        INSERT INTO candidate_workspace_context_items (
                            tenant_id, context_item_id, session_id,
                            created_by_subject, source_kind, source_id,
                            source_revision_id, source_content_hash, segments,
                            created_at, removed_at,
                            consumed_by_request_message_id
                        ) VALUES (
                            'tenant_b', :context_item_id, :session_id,
                            'candidate-rls', 'assistant_message', :source_id,
                            NULL, :content_hash, '[]'::json,
                            :now, NULL, NULL
                        )
                        """
                    ),
                    {
                        "context_item_id": str(uuid4()),
                        "session_id": sid_b,
                        "source_id": str(uuid4()),
                        "content_hash": "b" * 64,
                        "now": now,
                    },
                )

        assert getattr(raised.value.orig, "sqlstate", None) == "42501"


def test_llm_call_records_are_rls_protected(
    owner_engine: Engine, runtime_engine: Engine
) -> None:
    """Raw provider response bodies are candidate-derived content; RLS must
    hide cross-tenant rows and fail closed without a tenant GUC."""
    sid_a = _seed_session(owner_engine, "tenant_a")
    sid_b = _seed_session(owner_engine, "tenant_b")
    now = datetime.now(timezone.utc)

    def _seed_call_record(tenant_id: str, session_id: str, raw_body: str) -> str:
        record_id = str(uuid4())
        score_run_id = str(uuid4())
        with owner_engine.connect() as conn, conn.begin():
            _set_tenant(conn, tenant_id)
            conn.execute(
                text(
                    """
                    INSERT INTO score_runs (
                        id, tenant_id, session_id, scorer_version,
                        rubric_record_id, rubric_version, rubric_owner_tenant_id,
                        status, is_current, created_at
                    ) VALUES (
                        :id, :tenant_id, :session_id, '0.2.0',
                        'r1', '1.0', :tenant_id,
                        'completed', false, :now
                    )
                    """
                ),
                {
                    "id": score_run_id,
                    "tenant_id": tenant_id,
                    "session_id": session_id,
                    "now": now,
                },
            )
            conn.execute(
                text(
                    """
                    INSERT INTO llm_call_records (
                        id, tenant_id, agent_type, provider, model_id_called,
                        model_id_served, purpose, session_id, job_id, case_id,
                        case_version, rubric_version, scorer_version,
                        prompt_pack_version, request_fingerprint,
                        request_params, score_run_id, raw_response_body,
                        latency_ms, prompt_tokens, completion_tokens,
                        total_tokens, created_at
                    ) VALUES (
                        :id, :tenant_id, 'evaluator', 'litellm',
                        'anthropic/claude-opus-4-6',
                        'bedrock/global.anthropic.claude-opus-4-6-v1',
                        'score_dimension', :session_id, 'job-1', null,
                        null, 'rubric-v1', '0.2.0', null,
                        'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
                        '{}'::json, :score_run_id, :raw_body, 100, 10, 5, 15, :now
                    )
                    """
                ),
                {
                    "id": record_id,
                    "tenant_id": tenant_id,
                    "session_id": session_id,
                    "score_run_id": score_run_id,
                    "raw_body": raw_body,
                    "now": now,
                },
            )
        return record_id

    rid_a = _seed_call_record("tenant_a", sid_a, '{"key":"delegation","score":4}')
    _seed_call_record("tenant_b", sid_b, '{"key":"delegation","score":1}')

    with runtime_engine.connect() as conn:
        with conn.begin():
            _set_tenant(conn, "tenant_a")
            rows = conn.execute(
                text("SELECT id, raw_response_body FROM llm_call_records")
            ).all()
        assert rows == [(rid_a, '{"key":"delegation","score":4}')]

        with conn.begin():
            _set_tenant(conn, None)
            rows = conn.execute(text("SELECT count(*) FROM llm_call_records")).scalar()
            assert rows == 0
