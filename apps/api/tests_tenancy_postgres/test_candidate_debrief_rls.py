"""Candidate debrief fields stay unreachable across tenant principals."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_candidate_debrief_http_endpoint_is_cross_tenant_invisible(
    runtime_role_url: str,
    owner_engine,
) -> None:
    # The subprocess below runs a real job worker that discovers work from the
    # shared dispatch summary. Under randomized ordering, other tests may have
    # left queued jobs for tenants this subprocess cannot resolve, so retire
    # them first (an UPDATE, so the summary triggers rebalance and no FK from
    # job_attempts/email_deliveries is disturbed) — this test asserts on
    # exactly its own debrief job.
    from sqlalchemy import text

    with owner_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE job_runs SET status = 'failed_permanent', "
                "error_code = 'tenancy_suite_retired', completed_at = now(), "
                "lease_owner = NULL, lease_expires_at = NULL, next_attempt_at = NULL "
                "WHERE status IN ('pending', 'retrying', 'running')"
            )
        )

    tenant_a = f"tenant_debrief_a_{uuid4().hex[:8]}"
    tenant_b = f"tenant_debrief_b_{uuid4().hex[:8]}"
    script = textwrap.dedent(
        f"""
        from fastapi.testclient import TestClient
        from pathlib import Path
        from uuid import uuid4
        from sqlalchemy import text

        from app.core.config import get_settings
        from app.core.principal_context import PrincipalContext, with_principal
        from tests_tenancy_postgres.staff_identity import provisioned_access_token
        from app.main import app
        from app.services.org_directory import ensure_organization
        from app.services.candidate_workspace import workspace_service
        from app.repositories.store import store
        from app.repositories.runtime import session_repository
        from app.repositories.sql_store_domains.workspace_errors import CandidateWorkspaceSaveError
        from helpers import create_candidate_workspace_family
        from session_fixture_writes import save_session_in_status
        from steps_served import serve_steps

        tenant_a = {tenant_a!r}
        tenant_b = {tenant_b!r}
        client = TestClient(app)
        ensure_organization(tenant_a)
        ensure_organization(tenant_b)

        def token_headers(tenant_id: str, user_id: str, role: str) -> dict[str, str]:
            token = provisioned_access_token(
                role=role,
                user_id=user_id,
                tenant_id=tenant_id,
            ).access_token
            return {{"Authorization": f"Bearer {{token}}"}}

        admin_user = "debrief_admin"
        with with_principal(
            PrincipalContext(
                tenant_id=tenant_a,
                user_id=admin_user,
                actor_type="staff",
                roles=("admin",),
            )
        ):
            family = create_candidate_workspace_family(tenant_id=tenant_a)

        admin_headers = token_headers(tenant_a, admin_user, "admin")
        run = client.post(
            "/v1/assessment-runs",
            headers=admin_headers,
            json={{
                "title": "Candidate debrief RLS regression",
                "task_family_id": str(family.id),
                "policy": {{
                    "condition_assignment": "fixed",
                    "feedback_condition": "ai_feedback",
                }},
            }},
        )
        assert run.status_code == 201, run.text
        participant = client.post(
            f"/v1/assessment-runs/{{run.json()['id']}}/participants",
            headers=admin_headers,
            json={{
                "participant_label": "Tenant A Candidate",
                "participant_email": "tenant-a-candidate@example.test",
            }},
        )
        assert participant.status_code == 201, participant.text
        launch_token = participant.json()["start_url"].split("token=", 1)[1]
        launch = client.post("/v1/assessment-launch", json={{"token": launch_token}})
        assert launch.status_code == 201, launch.text
        session_id = launch.json()["session_id"]
        candidate_id = launch.json()["candidate_id"]

        with with_principal(
            PrincipalContext(
                tenant_id=tenant_a,
                user_id="score_seed",
                actor_type="worker",
                roles=("worker",),
            )
        ):
            with store._tenant_session_factory() as db:
                role = db.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")).one()
                assert not role.rolsuper and not role.rolbypassrls
            session_row = store.sessions[session_id]
            store.sessions[session_id] = {{**session_row, 'status': 'active', 'policy': {{
                **session_row['policy'], 'direct_edit_capability_version': '1.0',
            }}}}
            deck = workspace_service.create_artifact(
                session_id=session_id, artifact_type='html', title='Deck',
                content=Path('apps/api/fixtures/deck_v1/template.html').read_text(), created_by_actor='system',
                metadata={{'content_mode': 'deck_html_v1', 'path': 'outputs/deck.html'}},
            )
            save_request = dict(
                tenant_id=tenant_a, session_id=session_id, candidate_id=candidate_id,
                artifact_id=deck['artifact_id'], base_revision_id=deck['latest_revision_id'],
                base_content_hash=deck['latest_revision']['content_hash'], content=None, client_save_id=str(uuid4()),
                deck_ops=[{{'kind': 'set_text', 'id': 's1-title', 'html': 'Submitted deck evidence', 'expected_text': ''}}],
            )
            saved_id = store.save_candidate_workspace_revision(**save_request)
            saved = store.candidate_workspace_artifact_revisions[saved_id]
            assert 'Submitted deck evidence' in saved['content']
            session_repository.append_events(session_id, [{{
                'event_type': 'session_submitted', 'payload': {{'source': 'candidate_submit', 'workspace_deliverables': [{{
                    'deliverable_key': 'workforce_plan', 'artifact_id': deck['artifact_id'],
                    'revision_id': saved_id, 'content_hash': saved['content_hash'],
                }}]}},
            }}], producer='session_lifecycle')
            serve_steps(session_id, tenant_id=tenant_a)

        with with_principal(PrincipalContext(
            tenant_id=tenant_a, user_id=candidate_id, actor_type='candidate_session', roles=('candidate',),
        )):
            revisions = store.list_candidate_workspace_artifact_revisions(deck['artifact_id'])
            assert any(row['revision_id'] == saved_id and 'Submitted deck evidence' in row['content'] for row in revisions)

        with with_principal(PrincipalContext(
            tenant_id=tenant_b, user_id=candidate_id, actor_type='candidate_session', roles=('candidate',),
        )):
            assert store.list_candidate_workspace_artifact_revisions(deck['artifact_id']) == []
            for claimed_tenant in (tenant_a, tenant_b):
                try:
                    store.save_candidate_workspace_revision(**{{**save_request, 'tenant_id': claimed_tenant,
                        'base_revision_id': saved_id, 'base_content_hash': saved['content_hash'],
                        'client_save_id': str(uuid4())}})
                except CandidateWorkspaceSaveError as exc:
                    assert str(exc) == 'session_not_found', str(exc)
                else:
                    raise AssertionError('Cross-tenant deck save succeeded')

        with with_principal(PrincipalContext(
            tenant_id=tenant_a, user_id=candidate_id, actor_type='candidate_session', roles=('candidate',),
        )):
            row = session_repository.get_session(session_id)
            save_session_in_status(row.model_copy(update={{"status": "scored"}}))
            session_repository.append_events(session_id, [{{
                "event_type": "self_assessment_submitted", "payload": {{"rating": 3, "comment": None}},
            }}], producer="session_ingest", unique_event_types=frozenset({{"self_assessment_submitted"}}))

        tenant_a_response = client.get(
            f"/v1/assessment-sessions/{{session_id}}/debrief",
            headers=token_headers(tenant_a, candidate_id, "candidate"),
        )
        assert tenant_a_response.status_code == 200, tenant_a_response.text
        tenant_a_payload = tenant_a_response.json()
        assert tenant_a_payload["overall_score"] == 0.7
        assert tenant_a_payload["feedback_instance_id"] is not None

        tenant_b_response = client.get(
            f"/v1/assessment-sessions/{{session_id}}/debrief",
            headers=token_headers(tenant_b, candidate_id, "candidate"),
        )
        assert tenant_b_response.status_code == 404, tenant_b_response.text
        assert "overall_score" not in tenant_b_response.text
        assert "fluency_sections" not in tenant_b_response.text
        assert "Tenant A Candidate" not in tenant_b_response.text

        employer_report = client.get(
            f"/v1/employer/reports/{{session_id}}", headers=admin_headers,
        )
        assert employer_report.status_code == 200, employer_report.text
        submitted_deck, = employer_report.json()['deliverables']
        assert submitted_deck['content_html'] == saved['content']
        assert submitted_deck['content_markdown'].startswith('## Slide 1: Submitted deck evidence')
        assert submitted_deck['deck_unrenderable'] is False
        foreign_report = client.get(
            f"/v1/employer/reports/{{session_id}}",
            headers=token_headers(tenant_b, "foreign_reviewer", "hiring_specialist"),
        )
        assert foreign_report.status_code == 404, foreign_report.text
        assert "deliverables" not in foreign_report.json()
        """
    )
    env = os.environ.copy()
    env.update(
        {
            "AIW_DATABASE_URL": runtime_role_url,
            "AIW_BOOTSTRAP_AUTH_ENABLED": "false",
            "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
            "AIW_MODEL_PROVIDER": "smoke",
            "AIW_LITELLM_BASE_URL": "https://litellm.local/v1",
            "AIW_LITELLM_API_KEY": "sk-tenancy-test",
            "AIW_SESSION_EXECUTOR_BACKEND": "local_subprocess",
            "PYTHONPATH": os.pathsep.join(
                part
                for part in (
                    "apps/api",
                    "apps/api/tests",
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
        "candidate debrief HTTP PostgreSQL isolation subprocess failed\n"
        f"stdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
