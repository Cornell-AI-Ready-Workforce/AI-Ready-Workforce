from datetime import datetime, timedelta, timezone

from helpers import create_validated_case
from test_steps_transport import at_once, body
from test_steps_transport import gateways as gateways, open_transport as open_transport
from test_workers_main import run_progress_clock as run_progress_clock

from app.core.config import Settings
from app.db.session import SessionLocal
from app.models.jobs import JobRunModel
from app.repositories.store import store
from app.services.workers import touch_worker_heartbeat
from app.providers.llm_call_context import current_llm_progress


def test_steps_call_progress_keeps_a_long_running_workers_liveness_file_fresh(
    run_progress_clock,
    gateways,
    open_transport,
):
    steps = None
    gateway = gateways(at_once(200))

    def call():
        nonlocal steps
        if steps is None:
            steps = open_transport(gateway, current_llm_progress.get())
        assert steps.send(body()).status == 200

    assert run_progress_clock([(500, [0]), (1000, [0]), (1500, [0])], call=call) == [
        (0, 0, True),
        (500, 500, True),
        (1000, 1000, True),
        (1500, 1500, True),
    ]


def _create_generate_job(client, admin_headers) -> str:
    case = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "worker health",
            "scenario": "health checks",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": [],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["copilot"],
        },
    )
    assert case.status_code == 201
    case_id = case.json()["id"]
    submit = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "worker-health-generate-1"},
    )
    assert submit.status_code == 202
    return submit.json()["job_id"]


def test_litellm_dotenv_loading_is_disabled_in_the_test_process():
    """litellm's import-time load_dotenv() pulled the repo root ``.env`` (and
    ``apps/api/.env``) into the pytest process, so AIW_* defaults asserted by
    tests silently tracked local dev overrides (e.g. the lease test below).
    The conftests pin LITELLM_MODE=PRODUCTION before any app import, which is
    litellm's documented switch for skipping dotenv loading entirely."""
    import os

    import litellm

    assert os.environ.get("LITELLM_MODE") == "PRODUCTION"
    # litellm caches the mode at import time; asserting the cached value proves
    # the conftest set it BEFORE litellm was first imported (i.e. dotenv never
    # ran), not merely that the env var is set now.
    assert litellm.litellm_mode == "PRODUCTION"


def test_worker_liveness_default_outlives_generate_handler(
    monkeypatch,
):
    monkeypatch.delenv(
        "AIW_GENERATION_REQUEST_TIMEOUT_SECONDS",
        raising=False,
    )
    monkeypatch.delenv(
        "AIW_WORKER_HEARTBEAT_FILE_STALE_AFTER_SECONDS",
        raising=False,
    )

    settings = Settings()

    assert settings.generation_request_timeout_seconds == 270.0
    assert settings.worker_heartbeat_file_stale_after_seconds == 600.0
    assert (
        settings.worker_heartbeat_file_stale_after_seconds
        > 2 * settings.generation_request_timeout_seconds
    )


def test_jobs_stale_leases_endpoint_returns_expired_running_jobs(client, admin_headers):
    job_id = _create_generate_job(client, admin_headers)

    with SessionLocal() as db:
        row = db.get(JobRunModel, job_id)
        assert row is not None
        row.status = "running"
        row.lease_owner = "worker-stale"
        row.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=30)
        db.commit()

    response = client.get("/v1/jobs/stale-leases", headers=admin_headers)
    assert response.status_code == 200
    items = response.json()["items"]
    stale = [item for item in items if item["job_id"] == job_id]
    assert stale
    assert stale[0]["status"] == "running"
    assert stale[0]["lease_owner"] == "worker-stale"


def test_worker_health_endpoint_reports_overall_health(client, admin_headers):
    response = client.get("/v1/workers/health", headers=admin_headers)
    assert response.status_code == 200
    payload = response.json()
    assert payload["overall_status"] in {"ok", "degraded"}
    assert "workers" in payload
    assert "stale_leases" in payload


def test_worker_health_allows_historical_stale_rows_when_active_worker_exists(client, admin_headers):
    stale_time = datetime.now(timezone.utc) - timedelta(hours=1)
    store.worker_heartbeats["worker-old"] = {
        "worker_id": "worker-old",
        "last_seen_at": stale_time.isoformat(),
        "last_job_id": None,
    }
    touch_worker_heartbeat("worker-fresh")

    response = client.get("/v1/workers/health", headers=admin_headers)
    assert response.status_code == 200
    payload = response.json()
    assert payload["stale_leases"] == 0
    assert any(item["worker_id"] == "worker-fresh" and item["status"] == "ok" for item in payload["workers"])
    assert any(item["worker_id"] == "worker-old" and item["status"] == "stale" for item in payload["workers"])
    assert payload["overall_status"] == "ok"


def test_worker_health_ignores_expired_lease_owned_by_active_worker(client, admin_headers):
    job_id = _create_generate_job(client, admin_headers)
    owner = "worker-active"
    touch_worker_heartbeat(owner)

    with SessionLocal() as db:
        row = db.get(JobRunModel, job_id)
        assert row is not None
        row.status = "running"
        row.lease_owner = owner
        row.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=30)
        db.commit()

    response = client.get("/v1/workers/health", headers=admin_headers)
    assert response.status_code == 200
    payload = response.json()
    assert payload["stale_leases"] == 0
    assert payload["overall_status"] == "ok"


def test_worker_health_ignores_expired_lease_owned_by_recent_worker(client, admin_headers):
    job_id = _create_generate_job(client, admin_headers)
    owner = "worker-recent"
    recent_time = datetime.now(timezone.utc) - timedelta(seconds=90)
    store.worker_heartbeats[owner] = {
        "worker_id": owner,
        "last_seen_at": recent_time.isoformat(),
        "last_job_id": None,
    }

    with SessionLocal() as db:
        row = db.get(JobRunModel, job_id)
        assert row is not None
        row.status = "running"
        row.lease_owner = owner
        row.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=30)
        db.commit()

    response = client.get("/v1/workers/health", headers=admin_headers)
    assert response.status_code == 200
    payload = response.json()
    assert payload["stale_leases"] == 0
    assert payload["overall_status"] == "ok"


def test_worker_health_prunes_ancient_stale_rows(client, admin_headers):
    ancient_time = datetime.now(timezone.utc) - timedelta(days=3)
    store.worker_heartbeats["worker-ancient"] = {
        "worker_id": "worker-ancient",
        "last_seen_at": ancient_time.isoformat(),
        "last_job_id": None,
    }

    response = client.get("/v1/workers/health", headers=admin_headers)
    assert response.status_code == 200
    payload = response.json()

    assert payload["overall_status"] == "degraded"
    assert payload["workers"] == []
    assert store.worker_heartbeats.get("worker-ancient") is None
