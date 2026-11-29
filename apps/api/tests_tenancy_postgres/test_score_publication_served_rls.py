"""The served-feedback lookup of score publication stays inside the session's tenant under forced RLS.

The case under principal B that asks for tenant A pins the lookup's own tenant predicate: forced RLS binds the
connection to B, so B's served event is visible, and only the predicate keeps it out of tenant A's answer.
"""
from __future__ import annotations

from datetime import datetime, timezone
import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.rubric_backfill_fixtures import Seed

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def _seed(conn, home: str, other: str) -> dict[str, str]:
    """A tenant-A session with a report on a completed current run, and a served event for it under tenant B."""
    seed = Seed(conn)
    seed.org(home), seed.org(other)
    for tenant in (home, other):
        conn.execute(text("""INSERT INTO tenant_configs (tenant_id, branding, ai_policy, review_policy, sso_config,
            integration_config, created_at, updated_at) VALUES (:tenant, '{}'::json, '{}'::json, '{}'::json,
            '{}'::json, '{}'::json, now(), now())"""), {"tenant": tenant})
    rubric_id = seed.rubric()
    family_id = seed.family(home, rubric_id)
    session_id = seed.session(home, family_id, rubric_id)
    rows = {"session": session_id, "family": family_id, "rubric": rubric_id, "run": str(uuid4()),
            "result": str(uuid4()), "event": str(uuid4())}
    values = {**rows, "home": home, "other": other, "now": datetime.now(timezone.utc)}
    conn.execute(text("""INSERT INTO score_runs (id, tenant_id, session_id, scorer_version, rubric_record_id,
        rubric_version, status, is_current, created_at) VALUES (:run, :home, :session, 's1', 'r', '1.0', 'completed',
        true, :now)"""), values)
    conn.execute(text("""INSERT INTO score_results (id, tenant_id, session_id, score_run_id, objective_metrics,
        dimension_scores, confidence, needs_human_review, scorer_version, rubric_version, task_family_version, model_id,
        trigger_codes, trigger_impacts, scored_at, llm_traces, dimension_evidence, scoring_protocol) VALUES (:result,
        :home, :session, :run, '{}'::json, '{}'::json, 1, false, 's1', '1.0', '1', 'm', '[]'::json, '[]'::json, :now,
        '[]'::json, '{}'::json, 'steps_v1')"""), values)
    conn.execute(text("""INSERT INTO reports (session_id, tenant_id, score_result_id, payload, created_at, updated_at)
        VALUES (:session, :home, :result, CAST(:payload AS json), :now, :now)"""),
        {**values, "payload": f'{{"score_result": {{"id": "{rows["result"]}"}}}}'})
    # The (tenant_id, session_id) foreign key forbids this row; replica mode skips that check, so the row stands in
    # for a foreign tenant's event under the same session id.
    conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
    conn.execute(text("""INSERT INTO event_logs (id, tenant_id, session_id, event_type, payload, created_at,
        stream_position, occurred_at, schema_version, actor, producer_event_id) VALUES (:event, :other, :session,
        'feedback_instance_served', '{}'::json, :now, 1, :now, '1', 'system', :event)"""), values)
    return rows


def _clean(conn, home: str, other: str, rows: dict[str, str]) -> None:
    # Replica mode skips the append-only triggers of the event and score tables.
    conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
    for table, key in (("event_logs", "event"), ("reports", "session"), ("score_results", "result"),
                       ("score_runs", "run")):
        column = "session_id" if table == "reports" else "id"
        conn.execute(text(f"DELETE FROM {table} WHERE {column} = :id"), {"id": rows[key]})
    conn.execute(text("DELETE FROM sessions WHERE id = :id"), {"id": rows["session"]})
    conn.execute(text("DELETE FROM task_families WHERE id = :id"), {"id": rows["family"]})
    conn.execute(text("DELETE FROM case_specs WHERE tenant_id = :home"), {"home": home})
    conn.execute(text("DELETE FROM rubrics WHERE id = :id"), {"id": rows["rubric"]})
    conn.execute(text("DELETE FROM tenant_configs WHERE tenant_id IN (:home, :other)"), {"home": home, "other": other})
    conn.execute(text("DELETE FROM organizations WHERE id IN (:home, :other)"), {"home": home, "other": other})


def test_a_served_event_under_another_tenant_does_not_publish_the_session(
    migrated_database_url: str, runtime_role_url: str
) -> None:
    home, other = (f"tenant_publication_{uuid4().hex[:8]}" for _ in range(2))
    owner = create_engine(migrated_database_url)
    rows: dict[str, str] = {}
    try:
        with owner.begin() as conn:
            rows = _seed(conn, home, other)
        script = textwrap.dedent(f"""
            from uuid import UUID

            from sqlalchemy import text

            from app.core.principal_context import PrincipalContext, with_principal
            from app.db.router import get_session_for_tenant
            from app.repositories.runtime import session_repository
            from app.services.score_publication import feedback_served, session_score_publication

            session_id = UUID({rows["session"]!r})

            def principal(tenant):
                return with_principal(PrincipalContext(tenant_id=tenant, user_id="publication", actor_type="staff",
                                                       roles=("admin",)))

            with principal({home!r}):
                with get_session_for_tenant({home!r}) as db:
                    assert db.scalar(text("SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user")) is False
                    # The report is visible in its tenant; get_report would also parse a full payload.
                    assert db.scalar(text("SELECT count(*) FROM reports WHERE session_id = :id"),
                                     {{"id": str(session_id)}}) == 1
                session = session_repository.get_session(session_id)
                assert feedback_served(tenant_id={home!r}, session_id=session_id) is False
                publication = session_score_publication(session, score_available=True, feedback_condition="ai_feedback",
                                                        attempt_index=1, job_status=None)
                assert publication.feedback == "unpublished" and not publication.candidate_ready
            # The control: the event is visible in its own tenant, so the answers here are not vacuous.
            with principal({other!r}):
                assert feedback_served(tenant_id={other!r}, session_id=session_id) is True
                # The connection is bound to B and sees B's event; the predicate keeps it out of tenant A's answer.
                assert feedback_served(tenant_id={home!r}, session_id=session_id) is False
        """)
        env = os.environ.copy()
        env.update({
            "AIW_DATABASE_URL": runtime_role_url,
            "AIW_DATABASE_OWNER_URL": migrated_database_url,
            "AIW_BOOTSTRAP_AUTH_ENABLED": "false",
            "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
            "AIW_MODEL_PROVIDER": "smoke",
            "AIW_LITELLM_BASE_URL": "https://litellm.local/v1",
            "AIW_LITELLM_API_KEY": "sk-tenancy-test",
            "PYTHONPATH": os.pathsep.join(part for part in ("apps/api", "apps/api/tests", env.get("PYTHONPATH", ""))
                                          if part),
        })
        result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, cwd=os.getcwd(),
                                env=env, check=False)
        assert result.returncode == 0, f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    finally:
        if rows:
            with owner.begin() as conn:
                _clean(conn, home, other, rows)
        owner.dispose()
