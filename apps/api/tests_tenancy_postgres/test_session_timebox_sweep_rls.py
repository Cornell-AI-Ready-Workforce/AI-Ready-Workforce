from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_timebox_sweep_cannot_read_or_submit_another_tenant(
    migrated_database_url: str, runtime_role_url: str,
) -> None:
    tenant_a = f"tenant_timebox_a_{uuid4().hex[:8]}"
    tenant_b = f"tenant_timebox_b_{uuid4().hex[:8]}"
    script = textwrap.dedent(f"""
        from datetime import datetime, timedelta, timezone
        from sqlalchemy import select
        from app.core.principal_context import with_principal
        from app.db.router import get_session_for_current_tenant
        from app.models.sessions import SessionModel
        from app.services import session_timebox, session_timebox_sweep
        from app.services.job_dispatch import worker_principal_for_tenant
        from app.services.org_directory import ensure_organization
        from app.repositories.runtime import session_repository
        from helpers import create_frozen_session

        sessions = {{}}
        for tenant_id in ({tenant_a!r}, {tenant_b!r}):
            ensure_organization(tenant_id)
            with with_principal(worker_principal_for_tenant(tenant_id)):
                session = create_frozen_session(
                    tenant_id=tenant_id, status="active", policy={{"time_limit_minutes": 1}},
                )
                sessions[tenant_id] = session.id
                session_repository.append_events(session.id, [{{
                    "event_type": "session_started", "payload": {{"source": "preflight_accepted"}},
                    "occurred_at": datetime.now(timezone.utc) - timedelta(minutes=10),
                }}], producer="session_lifecycle")

        visited = []
        freeze = session_timebox_sweep.freeze_expired_session_if_due
        def tracked_freeze(session_id, **kwargs):
            visited.append(str(session_id))
            return freeze(session_id, **kwargs)
        session_timebox_sweep.freeze_expired_session_if_due = tracked_freeze

        with with_principal(worker_principal_for_tenant({tenant_a!r})):
            with get_session_for_current_tenant() as db:
                visible = set(db.scalars(select(SessionModel.id)))
            assert str(sessions[{tenant_a!r}]) in visible
            assert str(sessions[{tenant_b!r}]) not in visible
            assert session_repository.get_session(sessions[{tenant_b!r}]) is None
            assert session_timebox_sweep.sweep_current_tenant()["submitted"] == 1
            assert session_timebox_sweep.sweep_current_tenant()["submitted"] == 0
            assert set(visited) == {{str(sessions[{tenant_a!r}])}}
            assert session_repository.get_session(sessions[{tenant_a!r}]).submit_source == "timebox"
            assert session_timebox.freeze_expired_session_if_due(
                sessions[{tenant_b!r}], tenant_id={tenant_b!r},
            ) is None

        with with_principal(worker_principal_for_tenant({tenant_b!r})):
            other = session_repository.get_session(sessions[{tenant_b!r}])
            assert other.status == "active"
            assert other.submit_source is None
            assert not any(e["event_type"] == "session_submitted" for e in session_repository.list_events(other.id))
            assert session_timebox_sweep.sweep_current_tenant()["submitted"] == 1
            assert session_repository.get_session(other.id).submit_source == "timebox"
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
