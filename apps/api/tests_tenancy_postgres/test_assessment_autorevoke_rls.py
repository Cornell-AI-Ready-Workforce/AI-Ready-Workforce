from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_autorevoke_cannot_read_or_revoke_another_tenant(
    migrated_database_url: str, runtime_role_url: str,
) -> None:
    tenant_a = f"tenant_autorevoke_a_{uuid4().hex[:8]}"
    tenant_b = f"tenant_autorevoke_b_{uuid4().hex[:8]}"
    script = textwrap.dedent(f"""
        from datetime import timedelta
        from uuid import UUID
        from fastapi import HTTPException
        from sqlalchemy import select
        from app.core.principal_context import with_principal
        from app.db.router import get_session_for_current_tenant
        from app.models.assessments import AssessmentParticipantModel
        from app.models.events import AuditLogModel
        from app.services import (
            assessment_runs,
            assessment_runs_access as run_access,
            assessment_runs_attempts as run_attempts,
            assessment_runs_lifecycle as run_lifecycle,
            assessment_runs_records as run_records,
        )
        from app.core import assessment_runs_common as run_common
        from app.services.assessment_autorevoke import autorevoke_current_tenant, sweep_expired_assessment_participants
        from app.services.job_dispatch import worker_principal_for_tenant
        from app.services.org_directory import ensure_organization
        from app.repositories.runtime import session_repository
        from app.schemas.contracts import AssessmentRunPolicy
        from helpers import create_two_attempt_candidate_workspace_family

        participants = {{}}
        second_attempts = {{}}
        for tenant_id in ({tenant_a!r}, {tenant_b!r}):
            ensure_organization(tenant_id)
            with with_principal(worker_principal_for_tenant(tenant_id)):
                family = create_two_attempt_candidate_workspace_family(tenant_id=tenant_id)
                run = run_lifecycle.create_assessment_run(
                    tenant_id=tenant_id, task_family_id=family.id, title="Autorevoke RLS",
                    created_by="worker", status_value="active", attempt_keys=None, policy=AssessmentRunPolicy(
                        condition_assignment="fixed", feedback_condition="ai_feedback",
                    ),
                )
                participant = run_lifecycle.create_assessment_participant(
                    tenant_id=tenant_id, run_id=run.id,
                    participant_label="Autorevoke RLS", participant_email="autorevoke@example.test",
                )
                launched, _ = run_lifecycle.launch_assessment_session(
                    token=participant.start_url.split("token=", 1)[1],
                )
                participants[tenant_id] = (run.id, participant.id, launched.session_id)
                with get_session_for_current_tenant() as db:
                    first = run_records._participant_payload_from_row(db.get(AssessmentParticipantModel, str(participant.id)))
                next_url, _, _ = run_attempts._ensure_next_assessment_attempt(
                    first, session_id=launched.session_id, tenant_id=tenant_id,
                )
                assert next_url is not None
                with get_session_for_current_tenant() as db:
                    second_attempts[tenant_id] = run_records._participant_payload_from_row(db.scalar(
                        select(AssessmentParticipantModel).where(AssessmentParticipantModel.source_session_id == str(launched.session_id))
                    ))

        now = run_common._now() + timedelta(hours=24)
        run_common._now = run_access._now = assessment_runs._now = lambda: now
        with with_principal(worker_principal_for_tenant({tenant_a!r})):
            with get_session_for_current_tenant() as db:
                visible = set(db.scalars(select(AssessmentParticipantModel.id)))
            assert str(participants[{tenant_a!r}][1]) in visible
            assert str(participants[{tenant_b!r}][1]) not in visible
            assert second_attempts[{tenant_a!r}]["id"] in visible
            assert second_attempts[{tenant_b!r}]["id"] not in visible
            try:
                run_access.assessment_journey_expired(second_attempts[{tenant_b!r}])
            except HTTPException as exc:
                assert exc.status_code == 409
            else:
                raise AssertionError("cross_tenant_task1_lookup_allowed")
            assert autorevoke_current_tenant(dry_run=True) == 2
            other_run, other_participant, other_session = participants[{tenant_b!r}]
            assert session_repository.get_session(other_session) is None
            try:
                assessment_runs.revoke_assessment_participant(
                    tenant_id={tenant_b!r}, run_id=other_run, participant_id=other_participant,
                    revoked_by_user_id="system:assessment_autorevoke", reason="autorevoke_24h",
                    only_if_expired=True,
                )
            except HTTPException as exc:
                assert exc.status_code == 404
            else:
                raise AssertionError("cross_tenant_revoke_allowed")
            assert autorevoke_current_tenant() == 2
            assert autorevoke_current_tenant() == 0

        with with_principal(worker_principal_for_tenant({tenant_b!r})):
            with get_session_for_current_tenant() as db:
                row = db.get(AssessmentParticipantModel, str(participants[{tenant_b!r}][1]))
                assert row.revoked_at is None
            assert session_repository.get_session(participants[{tenant_b!r}][2]).status == "active"
            with get_session_for_current_tenant() as db:
                assert db.get(AssessmentParticipantModel, second_attempts[{tenant_b!r}]["id"]).revoked_at is None

        # Other tenancy tests leave fixture rows in the shared database, so the
        # sweep keeps to this test's tenants after discovery has found both.
        from app.services import assessment_autorevoke
        discovered = assessment_autorevoke._organization_ids

        def _own_tenants():
            tenant_ids = discovered()
            assert {tenant_a!r} in tenant_ids and {tenant_b!r} in tenant_ids
            return [tenant_id for tenant_id in tenant_ids if tenant_id in ({tenant_a!r}, {tenant_b!r})]

        assessment_autorevoke._organization_ids = _own_tenants

        # Discovery must clear the caller principal, then enter each stored tenant.
        with with_principal(worker_principal_for_tenant({tenant_a!r})):
            assert sweep_expired_assessment_participants(dry_run=True) == 2
            assert sweep_expired_assessment_participants() == 2
            assert sweep_expired_assessment_participants() == 0
        for tenant_id in ({tenant_a!r}, {tenant_b!r}):
            with with_principal(worker_principal_for_tenant(tenant_id)):
                with get_session_for_current_tenant() as db:
                    assert db.get(AssessmentParticipantModel, second_attempts[tenant_id]["id"]).revoked_at is not None
                    audits = db.scalars(select(AuditLogModel).where(AuditLogModel.action == "revoke")).all()
                    assert len(audits) == 2
                    assert all(row.tenant_id == tenant_id and row.actor_role == "system" for row in audits)
                assert session_repository.get_session(participants[tenant_id][2]).status == "void"
    """)
    env = {
        **os.environ,
        "AIW_DATABASE_URL": runtime_role_url,
        "AIW_DATABASE_OWNER_URL": migrated_database_url,
        "AIW_BOOTSTRAP_AUTH_ENABLED": "false",
        "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
        "AIW_ASSESSMENT_TOKEN_SECRET": "a" * 64,
        "AIW_MODEL_PROVIDER": "smoke",
        "AIW_SESSION_EXECUTOR_BACKEND": "local_subprocess",
        "PYTHONPATH": os.pathsep.join(["apps/api", "apps/api/tests", os.environ.get("PYTHONPATH", "")]),
    }
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True)
    assert result.returncode == 0, f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
