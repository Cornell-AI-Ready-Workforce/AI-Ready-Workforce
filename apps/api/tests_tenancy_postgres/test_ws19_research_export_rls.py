"""WS19 raw and derived research exports stay inside the requesting tenant."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest
from sqlalchemy import text


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


@pytest.mark.parametrize("operator", [False, True], ids=["tenant", "operator-status-download"])
def test_research_exports_hide_foreign_run_through_runtime_role(
    runtime_role_url: str, owner_engine, tmp_path, operator: bool,
) -> None:
    # Earlier suites leave claimable jobs for tenants without tenant_config; park them so this worker claims only this test's jobs.
    with owner_engine.begin() as conn:
        conn.execute(text(
            "UPDATE job_runs SET status = 'failed_permanent', lease_owner = NULL, lease_expires_at = NULL, "
            "next_attempt_at = NULL WHERE status IN ('pending', 'retrying', 'running')"
        ))
    tenant_a = f"tenant_research_export_a_{uuid4().hex[:8]}"
    tenant_b = f"tenant_research_export_b_{uuid4().hex[:8]}"
    script = textwrap.dedent(
        f"""
        import io
        import json
        from fastapi.testclient import TestClient
        from sqlalchemy import event, text
        from uuid import uuid4
        from zipfile import ZipFile

        from app.core.principal_context import PrincipalContext, get_current_principal, with_principal
        from tests_tenancy_postgres.staff_identity import provisioned_access_token
        from app.db.router import get_session_for_tenant
        from app.main import app
        from app.db.session import engine
        from app.services.jobs import process_jobs_once
        from research_export_helpers import export_job
        from app.models.assessments import (
            AssessmentParticipantModel,
        )
        from app.models.entities import (
            CalibrationAdjudicationModel,
            CalibrationCohortModel,
            CalibrationScoreModel,
            ScoreRunModel,
            SubmissionReviewModel,
        )
        from app.schemas.contracts import AssessmentRunPolicy
        from app.services.assessment_runs_lifecycle import create_assessment_run
        from app.services.org_directory import ensure_organization
        from app.repositories.runtime import session_repository
        from helpers import create_frozen_session

        tenant_a = {tenant_a!r}
        tenant_b = {tenant_b!r}
        client = TestClient(app)
        ensure_organization(tenant_a)
        ensure_organization(tenant_b)

        def headers(tenant_id: str) -> dict[str, str]:
            token = provisioned_access_token(
                role="admin",
                user_id="research_export_reader",
                tenant_id=tenant_id,
            ).access_token
            return {{"Authorization": f"Bearer {{token}}"}}

        def seed_run(tenant_id: str, private_marker: str) -> tuple[str, str]:
            with with_principal(
                PrincipalContext(
                    tenant_id=tenant_id,
                    user_id="research_export_seed",
                    actor_type="staff",
                    roles=("admin",),
                )
            ):
                participant_id = str(uuid4())
                session = create_frozen_session(
                    tenant_id=tenant_id,
                    candidate_id=f"candidate-{{private_marker}}",
                    status="scored",
                    final_response=f"final response {{private_marker}}",
                    policy={{
                        "assessment_mode": "assessment",
                        "role_context": {{"role": private_marker}},
                    }},
                )
                run = create_assessment_run(
                    tenant_id=tenant_id,
                    title=f"{{private_marker}} research export run",
                    status_value="active",
                    created_by="research_export_seed",
                    task_family_id=session.task_family_id,
                    attempt_keys=None,
                    policy=AssessmentRunPolicy(
                        condition_assignment="fixed",
                        feedback_condition="ai_feedback",
                    ),
                )
                with get_session_for_tenant(tenant_id) as db:
                    db.add(
                        AssessmentParticipantModel(
                            id=participant_id,
                            organization_id=tenant_id,
                            run_id=str(run.id),
                            task_family_id=str(session.task_family_id),
                            is_preview=False,
                            session_id=str(session.id),
                            participant_label="Synthetic research participant",
                            participant_email=f"{{private_marker}}@example.test",
                            launch_token_hash=uuid4().hex + uuid4().hex,
                            launch_metadata={{}},
                            attempt_group_id=participant_id,
                            attempt_index=1,
                            attempt_role="single",
                            source_pack_variant="single",
                        )
                    )
                    db.commit()
                    review_id = str(uuid4())
                    db.add(CalibrationCohortModel(
                        id=str(uuid4()), tenant_id=tenant_id, cohort_id=private_marker, label=private_marker,
                    ))
                    db.add(SubmissionReviewModel(
                        id=review_id, tenant_id=tenant_id, session_id=str(session.id), reviewer_id="fixture",
                        dimension_scores=[], composite_score=0.5,
                    ))
                    db.flush()
                    db.add(CalibrationScoreModel(
                        id=str(uuid4()), tenant_id=tenant_id, session_id=str(session.id), cohort_id=private_marker,
                        review_id=review_id, reviewer_id="fixture", dimension_scores=[], composite_score=0.5,
                    ))
                    db.add(CalibrationAdjudicationModel(
                        id=str(uuid4()), tenant_id=tenant_id, session_id=str(session.id), adjudicator_id="fixture",
                        classification="confirmed", dimension_scores=[], adjudicator_note=private_marker,
                        blind_review_ids=[review_id], instrument_hash="a" * 64, rubric_version="v1", model_id="test",
                    ))
                    db.add(ScoreRunModel(
                        id=str(uuid4()), tenant_id=tenant_id, session_id=str(session.id), scorer_version="v1",
                        rubric_record_id=str(uuid4()), rubric_version="v1",
                    ))
                    db.commit()
                    runtime_role = db.execute(
                        text(
                            "SELECT current_user, rolbypassrls "
                            "FROM pg_roles WHERE rolname = current_user"
                        )
                    ).one()
                assert runtime_role.current_user == "aiw_app_test"
                assert runtime_role.rolbypassrls is False
                session_repository.append_events(
                    session.id,
                    [{{
                        "event_type": "assistant_message",
                        "payload": {{"message": f"private event {{private_marker}}"}},
                    }}],
                    producer="assistant",
                )
                return str(run.id), str(session.id)

        def manifest_and_records(response, record_class: str):
            with ZipFile(io.BytesIO(response.content)) as archive:
                manifest = json.loads(archive.read("manifest.json"))
                for name in archive.namelist():
                    if name.startswith("records/"):
                        exported = archive.read(name).decode()
                        assert tenant_b not in exported
                        assert tenant_b_session not in exported
                        assert "tenant-b-private" not in exported
                rows = [
                    json.loads(line)
                    for line in archive.read(
                        f"records/{{record_class}}.jsonl"
                    ).decode().splitlines()
                    if line
                ]
            return manifest, rows

        tenant_a_run, tenant_a_session = seed_run(tenant_a, "tenant-a-private")
        tenant_b_run, tenant_b_session = seed_run(tenant_b, "tenant-b-private")

        worker_tenants = set()
        def capture_worker(_connection, _cursor, statement, _parameters, _context, _executemany):
            principal = get_current_principal()
            if "FROM sessions" in statement and isinstance(principal, PrincipalContext) and principal.actor_type == "worker":
                worker_tenants.add(principal.tenant_id)
        event.listen(engine, "before_cursor_execute", capture_worker)

        def download(kind):
            if not {operator!r}:
                return export_job(client, f"/v1/assessment-runs/{{tenant_a_run}}/research-export/{{kind}}", headers=headers(tenant_a))
            minted = client.post("/v1/auth/operator-token", json={{
                "email": "operator@cornell.edu", "password": "operator-password-test",
            }})
            assert minted.status_code == 201, minted.text
            operator_headers = {{"Authorization": f"Bearer {{minted.json()['access_token']}}"}}
            base = f"/v1/operator/organizations/{{tenant_a}}/assessment-runs/{{tenant_a_run}}/research-export"
            accepted = client.post(f"{{base}}/{{kind}}", headers=operator_headers)
            assert accepted.status_code == 202, accepted.text
            job_id = accepted.json()["job_id"]
            job_url = f"{{base}}/jobs/{{job_id}}"
            assert client.get(job_url, headers=operator_headers).json()["status"] == "pending"
            for _ in range(100):
                if client.get(job_url, headers=operator_headers).json()["status"] == "completed":
                    break
                assert process_jobs_once(worker_id="runtime-role-research-export")
            assert client.get(job_url, headers=operator_headers).json()["status"] == "completed"
            for suffix in ("", "/download"):
                foreign = job_url.replace(f"organizations/{{tenant_a}}", f"organizations/{{tenant_b}}")
                assert client.get(foreign + suffix, headers=operator_headers).status_code == 404
                tenant_url = f"/v1/assessment-runs/{{tenant_a_run}}/research-export/jobs/{{job_id}}"
                assert client.get(tenant_url + suffix, headers=headers(tenant_b)).status_code == 404
            return client.get(f"{{job_url}}/download", headers=operator_headers)

        raw = download("raw")
        derived = download("derived")
        assert worker_tenants == {{tenant_a}}, worker_tenants

        assert raw.status_code == 200, raw.text
        raw_manifest, raw_sessions = manifest_and_records(raw, "sessions")
        _raw_manifest, raw_events = manifest_and_records(raw, "events")
        assert [row["id"] for row in raw_sessions] == [tenant_a_session]
        assert [row["session_id"] for row in raw_manifest["sessions"]] == [
            tenant_a_session
        ]
        raw_records = json.dumps([*raw_sessions, *raw_events])
        assert tenant_b_session not in raw_records
        assert "tenant-b-private" not in raw_records

        assert derived.status_code == 200, derived.text
        derived_manifest, contexts = manifest_and_records(
            derived,
            "participant_context",
        )
        assert [row["session_id"] for row in contexts] == [tenant_a_session]
        assert contexts[0]["role_context"]["role"] == "tenant-a-private"
        assert [row["session_id"] for row in derived_manifest["sessions"]] == [
            tenant_a_session
        ]
        derived_records = json.dumps(contexts)
        assert tenant_b_session not in derived_records
        assert "tenant-b-private" not in derived_records
        for name in ("score_runs", "calibration_scores", "calibration_adjudications"):
            _, rows = manifest_and_records(derived, name)
            assert len(rows) == 1
            assert rows[0]["session_id"] == tenant_a_session
            assert rows[0]["tenant_id"] == tenant_a
            assert "tenant-b-private" not in json.dumps(rows)

        foreign_base = f"/v1/assessment-runs/{{tenant_b_run}}/research-export"
        accepted = client.post(f"{{foreign_base}}/raw", headers=headers(tenant_b))
        assert accepted.status_code == 202, accepted.text
        foreign_job_url = f"{{foreign_base}}/jobs/{{accepted.json()['job_id']}}"
        assert client.get(foreign_job_url, headers=headers(tenant_b)).status_code == 200
        assert client.get(f"{{foreign_job_url}}/download", headers=headers(tenant_b)).status_code == 409
        for suffix in ("", "/download"):
            foreign_job = client.get(foreign_job_url + suffix, headers=headers(tenant_a))
            assert foreign_job.status_code == 404, foreign_job.text
            forged_run = foreign_job_url.replace(tenant_b_run, tenant_a_run)
            assert client.get(forged_run + suffix, headers=headers(tenant_a)).status_code == 404

        for export_kind in ("raw", "derived"):
            foreign = client.post(
                f"/v1/assessment-runs/{{tenant_b_run}}/research-export/"
                f"{{export_kind}}",
                headers=headers(tenant_a),
            )
            assert foreign.status_code == 404, foreign.text
        """
    )
    env = os.environ.copy()
    env.update(
        {
            "AIW_DATABASE_URL": runtime_role_url,
            "AIW_OBJECT_STORAGE_BACKEND": "local",
            "AIW_OBJECT_STORAGE_LOCAL_ROOT": str(tmp_path),
            "AIW_PLATFORM_OPERATOR_EMAILS": '["operator@cornell.edu"]',
            "AIW_PLATFORM_OPERATOR_PASSWORD": "operator-password-test",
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
        "Research export HTTP PostgreSQL isolation subprocess failed\n"
        f"stdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
