from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import jwt

from app.core.config import get_settings
from app.repositories.store import store
from helpers import create_frozen_session


def _create_participant(client, admin_headers, *, email: str) -> tuple[dict, str]:
    seeded = create_frozen_session()
    run_response = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Candidate token exchange test",
            "task_family_id": str(seeded.task_family_id),
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
            },
        },
    )
    assert run_response.status_code == 201
    run = run_response.json()
    participant_response = client.post(
        f"/v1/assessment-runs/{run['id']}/participants",
        headers=admin_headers,
        json={
            "participant_label": "Candidate token test",
            "participant_email": email,
        },
    )
    assert participant_response.status_code == 201
    participant = participant_response.json()
    token = participant["start_url"].split("token=", 1)[1]
    return participant, token


def _decode_access_token(raw_token: str) -> dict:
    settings = get_settings()
    headers = jwt.get_unverified_header(raw_token)
    return jwt.decode(
        raw_token,
        settings.jwt_signing_keys[headers["kid"]],
        algorithms=["HS256"],
        issuer=settings.jwt_issuer,
        audience=settings.jwt_audience,
    )


def _production_runtime_env() -> dict[str, str]:
    return {
        "AIW_RUNTIME_ENV": "production",
        "AIW_DATABASE_URL": "postgresql+psycopg://aiw_app:s@db.example/aiw",
        "AIW_DEPLOY_TIER": "dedicated",
        "AIW_DEDICATED_TENANT_ID": "tenant_a",
        "AIW_DEDICATED_TENANT_SLUG": "tenant-a",
        "AIW_DEDICATED_TENANT_DISPLAY_NAME": "Tenant A",
        "AIW_BOOTSTRAP_AUTH_ENABLED": "false",
        "AIW_DEV_PORTAL_ENABLED": "false",
        "AIW_MANAGED_SECRETS_ENABLED": "true",
        "AIW_MANAGED_SECRETS_REQUIRED": "true",
        "AIW_MANAGED_SECRETS_REGION": "us-east-1",
        "AIW_JWT_SIGNING_KEYS_SECRET_ID": (
            "arn:aws:secretsmanager:us-east-1:123456789012:"
            "secret:aiw/prod/jwt-signing-keys"
        ),
        "AIW_ASSESSMENT_TOKEN_SECRET": "a" * 64,
        "AIW_OBJECT_STORAGE_BACKEND": "s3",
        "AIW_OBJECT_STORAGE_BUCKET": "aiw-operational-prod",
        "AIW_OBJECT_STORAGE_REGION": "us-east-1",
        "AIW_ANALYTICS_DELIVERY_MODE": "http",
        "AIW_ANALYTICS_DELIVERY_URL": "https://analytics.example/ingest",
        "AIW_ANALYTICS_DELIVERY_BEARER_TOKEN": "analytics-delivery-token",
        "AIW_MODEL_PROVIDER": "litellm",
        "AIW_LITELLM_BASE_URL": "https://litellm.example/v1",
        "AIW_LITELLM_API_KEY": "sk-live",
        "AIW_REDIS_URL": "rediss://aiw-prod.cache.amazonaws.com:6379/0",
        "AIW_SESSION_EXECUTOR_BACKEND": "disabled",
        "AIW_ALLOW_FIXTURE_TIMELINE": "false",
    }


def _exchange(client, token: str, **extra_identity: str):
    return client.post(
        "/v1/auth/candidate-session-token",
        params={
            "candidate_id": extra_identity.get("query_candidate_id", ""),
            "organization_id": extra_identity.get("query_organization_id", ""),
            "session_id": extra_identity.get("query_session_id", ""),
        },
        json={
            "token": token,
            "candidate_id": extra_identity.get("candidate_id"),
            "organization_id": extra_identity.get("organization_id"),
            "session_id": extra_identity.get("session_id"),
        },
    )


def test_candidate_session_token_exchange_returns_working_workspace_jwt(
    client,
    admin_headers,
    monkeypatch,
):
    participant, token = _create_participant(
        client,
        admin_headers,
        email="candidate-token-valid@example.test",
    )

    response = _exchange(client, token)

    assert response.status_code == 201
    token_payload = response.json()
    participant_payload = store.assessment_participants[UUID(participant["id"])]
    session_id = participant_payload["session_id"]
    candidate_id = participant_payload["launch_metadata"]["candidate_id"]
    claims = _decode_access_token(token_payload["access_token"])
    assert claims["sub"] == candidate_id
    assert claims["role"] == "candidate"
    assert claims["organization_id"] == "tenant_a"
    session_read = client.get(
        f"/v1/sessions/{session_id}",
        headers={"Authorization": f"Bearer {token_payload['access_token']}"},
    )
    assert session_read.status_code == 200
    assert session_read.json()["id"] == str(session_id)


def test_assessment_launch_returns_working_candidate_jwt_with_bootstrap_auth_disabled(
    client,
    admin_headers,
    monkeypatch,
):
    settings = get_settings()
    monkeypatch.setattr(settings, "bootstrap_auth_enabled", False)
    _participant, token = _create_participant(
        client,
        admin_headers,
        email="assessment-launch-auth@example.test",
    )

    response = client.post("/v1/assessment-launch", json={"token": token})

    assert response.status_code == 201
    launch = response.json()
    claims = _decode_access_token(launch["access_token"])
    assert claims["sub"] == launch["candidate_id"]
    assert claims["organization_id"] == launch["organization_id"]
    assert claims["role"] == "candidate"
    assert launch["organization_slug"] == "tenant-a"
    session_read = client.get(
        f"/v1/sessions/{launch['session_id']}",
        headers={"Authorization": f"Bearer {launch['access_token']}"},
    )
    assert session_read.status_code == 200
    assert session_read.json()["id"] == launch["session_id"]


def test_assessment_launch_audits_candidate_jwt_mint_on_launch_and_replay(
    client,
    admin_headers,
    monkeypatch,
):
    settings = get_settings()
    monkeypatch.setattr(settings, "trusted_proxy_hops", 1)
    participant, token = _create_participant(
        client,
        admin_headers,
        email="assessment-launch-audit@example.test",
    )
    headers = {
        "X-Forwarded-For": "203.0.113.99, 198.51.100.42",
    }

    launched = client.post(
        "/v1/assessment-launch",
        headers=headers,
        json={"token": token},
    )
    replayed = client.post(
        "/v1/assessment-launch",
        headers=headers,
        json={"token": token},
    )

    assert launched.status_code == 201
    assert replayed.status_code == 200
    mint_events = [
        event
        for event in store.audit_logs
        if event.get("action") == "candidate_session_token_minted"
        and event.get("resource_id") == participant["id"]
    ]
    assert len(mint_events) == 2
    for event, response in zip(
        mint_events,
        (launched.json(), replayed.json()),
        strict=True,
    ):
        assert event["tenant_id"] == response["organization_id"]
        assert event["actor_role"] == "candidate"
        assert event["metadata"] == {
            "participant_id": participant["id"],
            "candidate_id": response["candidate_id"],
            "tenant_id": response["organization_id"],
            "kid": response["kid"],
            "client_ip": "198.51.100.42",
        }


def test_candidate_session_token_exchange_rejects_tampered_token(
    client,
    admin_headers,
):
    participant, token = _create_participant(
        client,
        admin_headers,
        email="candidate-token-tampered@example.test",
    )
    tampered_last = "A" if token[-1] != "A" else "B"

    response = _exchange(client, f"{token[:-1]}{tampered_last}")

    assert response.status_code == 401
    assert response.json()["detail"] == "This assessment link has expired or been used, please request a new link."
    assert store.assessment_participants[UUID(participant["id"])]["session_id"] is None


def test_candidate_session_token_exchange_rejects_prelaunch_expired_token(
    client,
    admin_headers,
):
    participant, token = _create_participant(
        client,
        admin_headers,
        email="candidate-token-expired@example.test",
    )
    participant_id = UUID(participant["id"])
    payload = store.assessment_participants[participant_id]
    store.assessment_participants[participant_id] = {
        **payload,
        "launch_expires_at": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),
    }

    response = _exchange(client, token)

    assert response.status_code == 410
    assert response.json()["detail"] == "assessment link expired"
    assert store.assessment_participants[participant_id]["session_id"] is None


def test_candidate_session_token_exchange_rejects_expired_token_after_launch(
    client,
    admin_headers,
    monkeypatch,
):
    participant, token = _create_participant(
        client,
        admin_headers,
        email="candidate-token-expired-after-launch@example.test",
    )
    initial = _exchange(client, token)
    assert initial.status_code == 201

    participant_id = UUID(participant["id"])
    payload = store.assessment_participants[participant_id]
    assert payload["session_id"] is not None
    store.assessment_participants[participant_id] = {
        **payload,
        "launch_expires_at": (
            datetime.now(timezone.utc) - timedelta(minutes=1)
        ).isoformat(),
    }

    replay = _exchange(client, token)

    assert replay.status_code == 410
    assert replay.json()["detail"] == "assessment link expired"


def test_candidate_session_token_exchange_rejects_closed_run(
    client,
    admin_headers,
):
    participant, token = _create_participant(
        client,
        admin_headers,
        email="candidate-token-closed@example.test",
    )
    participant_payload = store.assessment_participants[UUID(participant["id"])]
    run_id = UUID(participant_payload["run_id"])
    run_payload = store.assessment_runs[run_id]
    store.assessment_runs[run_id] = {
        **run_payload,
        "status": "closed",
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }

    response = _exchange(client, token)

    assert response.status_code == 409
    assert response.json()["detail"] == "assessment run is closed"
    assert store.assessment_participants[UUID(participant["id"])]["session_id"] is None


def test_candidate_session_token_exchange_ignores_spoofed_identity(
    client,
    admin_headers,
    monkeypatch,
):
    participant, token = _create_participant(
        client,
        admin_headers,
        email="candidate-token-spoof@example.test",
    )
    spoofed_session_id = str(uuid4())

    response = _exchange(
        client,
        token,
        candidate_id="attacker_candidate",
        organization_id="tenant_attacker",
        session_id=spoofed_session_id,
        query_candidate_id="query_attacker",
        query_organization_id="tenant_query_attacker",
        query_session_id=str(uuid4()),
    )

    assert response.status_code == 201
    participant_payload = store.assessment_participants[UUID(participant["id"])]
    claims = _decode_access_token(response.json()["access_token"])
    assert claims["sub"] == participant_payload["launch_metadata"]["candidate_id"]
    assert claims["organization_id"] == participant_payload["organization_id"]
    assert participant_payload["session_id"] != spoofed_session_id


def test_each_participant_gets_an_isolated_identity(
    client,
    admin_headers,
):
    seeded = create_frozen_session()
    run_response = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Participant identity test",
            "task_family_id": str(seeded.task_family_id),
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
            },
        },
    )
    assert run_response.status_code == 201
    run_id = run_response.json()["id"]
    participants = [
        client.post(
            f"/v1/assessment-runs/{run_id}/participants",
            headers=admin_headers,
            json={
                "participant_label": f"Candidate {index}",
                "participant_email": f"candidate-{index}@example.test",
            },
        ).json()
        for index in (1, 2)
    ]

    exchanges = [
        _exchange(client, participant["start_url"].split("token=", 1)[1])
        for participant in participants
    ]

    assert [response.status_code for response in exchanges] == [201, 201]
    claims = [
        _decode_access_token(response.json()["access_token"])
        for response in exchanges
    ]
    assert claims[0]["sub"] != claims[1]["sub"]
    participant_rows = [
        store.assessment_participants[UUID(participant["id"])]
        for participant in participants
    ]
    first_token_cannot_read_second_session = client.get(
        f"/v1/sessions/{participant_rows[1]['session_id']}",
        headers={
            "Authorization": f"Bearer {exchanges[0].json()['access_token']}"
        },
    )
    assert first_token_cannot_read_second_session.status_code == 404

    from app.core.security import UserContext
    from app.services.jobs import submit_job
    from app.repositories.runtime import session_repository

    second_session_id = UUID(participant_rows[1]["session_id"])
    second_job = submit_job(
        job_type="score",
        target_type="session",
        target_id=second_session_id,
        user=UserContext(
            role="candidate",
            user_id=claims[1]["sub"],
            organization_id="tenant_a",
            org_slug="tenant-a",
        ),
        request_payload={"session_id": str(second_session_id)},
        idempotency_key="candidate-job-ownership-second",
    )
    first_headers = {
        "Authorization": f"Bearer {exchanges[0].json()['access_token']}"
    }
    for suffix in ("", "/result"):
        cross_candidate_job = client.get(
            f"/v1/jobs/{second_job.job_id}{suffix}",
            headers=first_headers,
        )
        assert cross_candidate_job.status_code == 404

    second_session = session_repository.get_session(second_session_id)
    assert second_session is not None
    session_repository.save_session(
        second_session.model_copy(update={"status": "void"})
    )
    second_headers = {
        "Authorization": f"Bearer {exchanges[1].json()['access_token']}"
    }
    for suffix in ("", "/result"):
        revoked_job = client.get(
            f"/v1/jobs/{second_job.job_id}{suffix}",
            headers=second_headers,
        )
        assert revoked_job.status_code == 404


def test_hardened_production_boot_allows_only_candidate_token_exchange():
    env = os.environ.copy()
    for name in (
        "AIW_AUTH_BOOTSTRAP_TOKEN",
        "AIW_BOOTSTRAP_TOKEN",
        "AIW_DATABASE_OWNER_URL",
        "AIW_JWT_SIGNING_KEYS",
        "AIW_SKIP_STARTUP_PROBE",
    ):
        env.pop(name, None)
    env.update(_production_runtime_env())
    script = textwrap.dedent(
        """
        from types import SimpleNamespace

        import jwt
        from fastapi.testclient import TestClient

        from app.core import rate_limit, secrets, startup_probe
        from app.core.config import get_settings

        def load_test_managed_secrets():
            settings = get_settings()
            settings.jwt_active_kid = "prod-v1"
            settings.jwt_signing_keys = {"prod-v1": "b" * 64}

        secrets.load_managed_secrets = load_test_managed_secrets
        startup_probe.run_startup_probe = lambda _engine: SimpleNamespace(skipped=True)

        from app.main import app
        from app.api.v1.endpoints import auth as auth_endpoint

        settings = get_settings()
        assert settings.runtime_env == "production"
        assert settings.bootstrap_auth_enabled is False
        assert settings.session_executor_backend == "disabled"

        limiter = rate_limit.InMemoryRateLimitStore()
        rate_limit.get_rate_limit_store = lambda: limiter

        def launch_from_server_state(*, token):
            assert token == "production-launch-token"
            return (
                SimpleNamespace(
                    candidate_id="candidate_from_participant",
                    organization_id="tenant_a",
                ),
                True,
            )

        auth_endpoint.launch_assessment_session = launch_from_server_state
        auth_endpoint.slug_for_organization_id = lambda _organization_id: "tenant-a"

        client = TestClient(app)
        bootstrap = client.post(
            "/v1/auth/token",
            headers={"X-Bootstrap-Token": "untrusted"},
            json={
                "role": "candidate",
                "user_id": "caller",
                "tenant_id": "tenant_a",
            },
        )
        assert bootstrap.status_code == 404, bootstrap.text

        exchange = client.post(
            "/v1/auth/candidate-session-token",
            json={"token": "production-launch-token"},
        )
        assert exchange.status_code == 201, exchange.text
        claims = jwt.decode(
            exchange.json()["access_token"],
            settings.jwt_signing_keys[exchange.json()["kid"]],
            algorithms=["HS256"],
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
        )
        assert claims["sub"] == "candidate_from_participant"
        assert claims["organization_id"] == "tenant_a"
        assert claims["role"] == "candidate"
        print("production_candidate_exchange_ok")
        """
    )
    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "production_candidate_exchange_ok"


def test_candidate_session_token_exchange_uses_configured_six_hour_ttl(
    client,
    admin_headers,
    monkeypatch,
):
    settings = get_settings()
    monkeypatch.setattr(settings, "candidate_session_token_ttl_seconds", 6 * 60 * 60)
    _participant, token = _create_participant(
        client,
        admin_headers,
        email="candidate-token-ttl@example.test",
    )
    before = datetime.now(timezone.utc)

    response = _exchange(client, token)

    after = datetime.now(timezone.utc)
    assert response.status_code == 201
    expires_at = datetime.fromisoformat(response.json()["expires_at"])
    assert before + timedelta(hours=6) <= expires_at <= after + timedelta(hours=6)


def test_candidate_session_token_exchange_fails_closed_without_candidate_identity(
    client,
    admin_headers,
):
    participant, token = _create_participant(
        client,
        admin_headers,
        email="candidate-token-missing-identity@example.test",
    )
    participant_id = UUID(participant["id"])
    payload = store.assessment_participants[participant_id]
    store.assessment_participants[participant_id] = {
        **payload,
        "launch_metadata": {},
    }

    response = _exchange(client, token)

    assert response.status_code == 409
    assert response.json()["detail"] == "assessment participant candidate identity is missing"
    assert store.assessment_participants[participant_id]["session_id"] is None
