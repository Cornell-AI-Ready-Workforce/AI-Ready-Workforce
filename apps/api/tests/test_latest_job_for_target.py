"""get_latest_job_for_target resolves the most recent job for a (target, type)
without needing the job id — the candidate debrief uses it to recover a session's
scoring-job state when the score_job_id query param was dropped (re-open,
bookmark, refresh), so a permanently-failed scoring run can't present as an
eternal 'in progress' spinner.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from helpers import ensure_task_family
from app.db.session import SessionLocal
from app.models.jobs import JobRunModel
from app.models.sessions import SessionModel
from app.services.jobs import get_latest_job_for_target
from app.services.org_directory import ensure_organization

_BASE = datetime(2026, 6, 21, 12, 0, 0, tzinfo=timezone.utc)


def _add_job(tenant_id, session_id, *, job_type, status, created_at):
    with SessionLocal() as db:
        db.add(
            JobRunModel(
                id=str(uuid4()),
                tenant_id=tenant_id,
                created_by="candidate-1",
                job_type=job_type,
                target_type="session",
                target_id=session_id,
                status=status,
                request_payload={},
                created_at=created_at,
                updated_at=created_at,
            )
        )
        db.commit()


def test_returns_latest_score_job_for_session(client):
    tenant = f"tenant_{uuid4().hex}"
    ensure_organization(tenant)
    session_id = str(uuid4())
    _add_job(tenant, session_id, job_type="score", status="failed_permanent", created_at=_BASE)
    _add_job(tenant, session_id, job_type="score", status="running", created_at=_BASE + timedelta(minutes=5))

    latest = get_latest_job_for_target(tenant, target_type="session", target_id=session_id, job_type="score")
    assert latest is not None
    assert latest.status == "running"  # the most recently created one


def test_assessment_latest_score_job_does_not_scan_other_sessions(client, monkeypatch):
    from app.services.assessment_runs import _latest_score_job_for_session
    from app.repositories.store import store

    session_id = uuid4()
    _add_job("tenant_a", str(session_id), job_type="score", status="failed_permanent", created_at=_BASE)
    _add_job("tenant_a", str(session_id), job_type="score", status="running", created_at=_BASE + timedelta(minutes=1))
    _add_job("tenant_a", str(uuid4()), job_type="score", status="completed", created_at=_BASE + timedelta(minutes=2))
    _add_job("tenant_a", str(session_id), job_type="export", status="completed", created_at=_BASE + timedelta(minutes=3))
    _add_job("tenant_b", str(session_id), job_type="score", status="completed", created_at=_BASE + timedelta(minutes=4))

    def reject_scan():
        raise AssertionError("score lookup must not scan all jobs")

    monkeypatch.setattr(store.job_runs, "values", reject_scan)
    latest = _latest_score_job_for_session(session_id=session_id, tenant_id="tenant_a")
    assert latest["status"] == "running"
    assert latest["target_id"] == str(session_id)
    assert _latest_score_job_for_session(session_id=uuid4(), tenant_id="tenant_a") is None


def test_filters_by_job_type(client):
    tenant = f"tenant_{uuid4().hex}"
    ensure_organization(tenant)
    session_id = str(uuid4())
    # A newer non-score job must not be returned when filtering for score.
    _add_job(tenant, session_id, job_type="score", status="failed_permanent", created_at=_BASE)
    _add_job(tenant, session_id, job_type="export", status="completed", created_at=_BASE + timedelta(minutes=5))

    latest = get_latest_job_for_target(tenant, target_type="session", target_id=session_id, job_type="score")
    assert latest is not None
    assert latest.status == "failed_permanent"


def test_returns_none_when_no_matching_job(client):
    tenant = f"tenant_{uuid4().hex}"
    ensure_organization(tenant)
    latest = get_latest_job_for_target(
        tenant, target_type="session", target_id=str(uuid4()), job_type="score"
    )
    assert latest is None


# ── GET /v1/sessions/{id}/scoring-job (candidate-authorized) ──────────────────
# candidate_headers is user_id="candidate_1", tenant_id="tenant_a".


def _seed_session(tenant_id, session_id, candidate_id):
    from session_instrument_fixtures import session_instrument_columns
    task_family_id = str(uuid4())
    ensure_task_family(task_family_id, tenant_id=tenant_id)
    with SessionLocal() as db:
        db.add(
            SessionModel(
                id=session_id,
                tenant_id=tenant_id,
                **session_instrument_columns(tenant_id),
                task_family_id=task_family_id,
                candidate_id=candidate_id,
                status="submitted",
                policy={},
                config_snapshot={},
                created_at=_BASE,
                updated_at=_BASE,
            )
        )
        db.commit()


def test_endpoint_returns_candidates_latest_score_job(client, candidate_headers):
    session_id = str(uuid4())
    _seed_session("tenant_a", session_id, "candidate_1")
    _add_job("tenant_a", session_id, job_type="score", status="failed_permanent", created_at=_BASE)

    resp = client.get(f"/v1/sessions/{session_id}/scoring-job", headers=candidate_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "failed_permanent"


def test_endpoint_404_when_session_has_no_score_job(client, candidate_headers):
    session_id = str(uuid4())
    _seed_session("tenant_a", session_id, "candidate_1")

    resp = client.get(f"/v1/sessions/{session_id}/scoring-job", headers=candidate_headers)
    assert resp.status_code == 404


def test_endpoint_hides_another_candidates_session(client, candidate_headers):
    session_id = str(uuid4())
    _seed_session("tenant_a", session_id, "someone_else")
    _add_job("tenant_a", session_id, job_type="score", status="failed_permanent", created_at=_BASE)

    resp = client.get(f"/v1/sessions/{session_id}/scoring-job", headers=candidate_headers)
    assert resp.status_code == 404
