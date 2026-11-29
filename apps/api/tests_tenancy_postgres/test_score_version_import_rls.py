"""The operator score-version import reads and writes only the target organization's sessions."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.models.assessments import AssessmentParticipantModel
from app.models.entities import ScoreResultModel, ScoreRunModel
from tests.retired_rows import MOVES
from tests.steps_unit import envelope
from tests_tenancy_postgres.test_score_history_append_only import _seed_session


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def _served_session(owner_engine, tenant_id: str) -> tuple[str, str]:
    """A non-preview Task 1 session with a served moves_v1 run; returns (session_id, family_id)."""
    session_id, run_id = str(uuid4()), str(uuid4())
    _seed_session(owner_engine, tenant_id, session_id)
    with sessionmaker(bind=owner_engine)() as db:
        family_id = db.execute(
            text("SELECT task_family_id FROM sessions WHERE id = :id"), {"id": session_id}
        ).scalar_one()
        # The import reads the session's label from the whole snapshot envelope (steps_binding.session_version_label).
        db.execute(
            text("UPDATE sessions SET instrument_snapshot = (instrument_snapshot::jsonb || cast(:keys AS jsonb))::json "
                 "WHERE id = :id"),
            {"keys": json.dumps(envelope({})), "id": session_id},
        )
        db.add(
            AssessmentParticipantModel(
                id=str(uuid4()),
                organization_id=tenant_id,
                task_family_id=family_id,
                session_id=session_id,
                participant_label="Synthetic participant",
                participant_email=f"{session_id}@example.test",
                launch_token_hash=uuid4().hex + uuid4().hex,
                launch_metadata={},
                attempt_index=1,
            )
        )
        db.add(
            ScoreRunModel(
                id=run_id,
                tenant_id=tenant_id,
                session_id=session_id,
                scorer_version="1.11.0",
                rubric_record_id="served-rubric",
                rubric_version="moves",
                status="completed",
                is_current=True,
            )
        )
        db.flush()
        db.add(
            ScoreResultModel(
                id=str(uuid4()),
                tenant_id=tenant_id,
                session_id=session_id,
                score_run_id=run_id,
                objective_metrics={},
                dimension_scores={},
                scoring_protocol=MOVES,
                confidence=0.0,
                needs_human_review=False,
                scorer_version="1.11.0",
                rubric_version="moves",
                task_family_version="2.0.0",
                model_id="m",
                llm_traces=[],
                dimension_evidence={},
                trigger_codes=[],
                trigger_impacts=[],
            )
        )
        db.commit()
    return session_id, family_id


def _visible_runs(runtime_engine, tenant_id: str, session_id: str) -> list[tuple[str, bool]]:
    with runtime_engine.begin() as conn:
        conn.execute(text("SELECT set_config('app.current_tenant_id', :tenant, true)"), {"tenant": tenant_id})
        return [
            tuple(row)
            for row in conn.execute(
                text("SELECT mode, is_current FROM score_runs WHERE session_id = :id ORDER BY is_current DESC"),
                {"id": session_id},
            )
        ]


def test_score_version_import_refuses_a_foreign_session_through_runtime_role(
    runtime_role_url: str,
    owner_engine,
    runtime_engine,
) -> None:
    tenant_a = f"tenant_versions_a_{uuid4().hex[:8]}"
    tenant_b = f"tenant_versions_b_{uuid4().hex[:8]}"
    own_id, own_family = _served_session(owner_engine, tenant_a)
    foreign_id, foreign_family = _served_session(owner_engine, tenant_b)
    script = textwrap.dedent(
        f"""
        from fastapi.testclient import TestClient
        from sqlalchemy import event
        from sqlalchemy.engine import Engine

        from app.main import app
        from app.services.org_directory import ensure_organization
        from test_score_version_import import bundle, entry

        tenant_a, tenant_b = {tenant_a!r}, {tenant_b!r}
        statements = []
        event.listen(Engine, "before_cursor_execute", lambda conn, cursor, sql, *rest: statements.append(sql))
        def session_locks():
            return [sql for sql in statements if "FOR UPDATE" in sql and "FROM sessions" in sql]
        ensure_organization(tenant_a)
        ensure_organization(tenant_b)
        client = TestClient(app)
        minted = client.post("/v1/auth/operator-token", json={{
            "email": "operator@cornell.edu", "password": "operator-password-test",
        }})
        assert minted.status_code == 201, minted.text
        headers = {{"Authorization": f"Bearer {{minted.json()['access_token']}}"}}
        path = f"/v1/operator/organizations/{{tenant_a}}/score-versions/import"
        foreign = bundle([entry({foreign_id!r})], [{foreign_family!r}])
        statements.clear()
        dry = client.post(path, params={{"dry_run": True}}, json=foreign, headers=headers)
        assert session_locks() == [], statements
        assert dry.status_code == 200, dry.text
        assert dry.json()["sessions"][0]["code"] == "score_version_session_not_found", dry.text
        refused = client.post(path, params={{"dry_run": False}}, json=foreign, headers=headers)
        assert refused.status_code == 409, refused.text
        statements.clear()
        own = client.post(path, params={{"dry_run": False}}, json=bundle([entry({own_id!r})], [{own_family!r}]),
                          headers=headers)
        # A real run locks the chunk's session rows in session id order.
        locks = session_locks()
        assert len(locks) == 1 and "ORDER BY sessions.id" in locks[0], statements
        assert own.status_code == 200, own.text
        assert own.json()["counts"]["new"] == 1, own.text
        """
    )
    env = os.environ.copy()
    env.update(
        {
            "AIW_DATABASE_URL": runtime_role_url,
            "AIW_PLATFORM_OPERATOR_EMAILS": '["operator@cornell.edu"]',
            "AIW_PLATFORM_OPERATOR_PASSWORD": "operator-password-test",
            "AIW_BOOTSTRAP_AUTH_ENABLED": "false",
            "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
            "AIW_MODEL_PROVIDER": "smoke",
            "AIW_LITELLM_BASE_URL": "https://litellm.local/v1",
            "AIW_LITELLM_API_KEY": "sk-tenancy-test",
            "PYTHONPATH": os.pathsep.join(
                part for part in ("apps/api", "apps/api/tests", env.get("PYTHONPATH", "")) if part
            ),
        }
    )
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, cwd=os.getcwd(), env=env, check=False
    )
    assert result.returncode == 0, (
        f"Score-version import isolation subprocess failed\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )

    assert _visible_runs(runtime_engine, tenant_b, foreign_id) == [("live", True)]
    assert _visible_runs(runtime_engine, tenant_a, own_id) == [("live", True), ("lab_import", False)]
    assert _visible_runs(runtime_engine, tenant_b, own_id) == []
