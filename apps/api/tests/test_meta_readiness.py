"""The API needs a real readiness gate, not just liveness.

/health is static {"status":"ok"} — a task that booted but cannot reach the
database or resolve its JWT signing key still reports healthy, so the ECS
deployment circuit breaker marks a broken rollout successful and failures
surface as live 500s. /v1/meta/ready does a trivial DB round-trip and checks
signing-key availability, failing loud with 503 when a dependency is missing
(rule 6) so the breaker catches it at deploy time. /health stays pure liveness.
"""

from __future__ import annotations

from app.api.v1.endpoints import meta
from app.core.config import get_settings


def test_ready_returns_ready_when_db_and_signing_key_available(client):
    resp = client.get("/v1/meta/ready")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "ready"
    assert body["checks"] == {"database": True, "signing_key": True}


def test_ready_returns_503_when_signing_key_unavailable(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "jwt_active_kid", "kid-that-does-not-exist")
    resp = client.get("/v1/meta/ready")
    assert resp.status_code == 503, resp.text
    detail = resp.json()["detail"]
    assert "not_ready" in detail
    assert "signing_key" in detail
    # DB is still reachable, so it must not be named as a failure.
    assert "database" not in detail


def test_ready_returns_503_when_signing_key_is_undersized(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "jwt_signing_keys", {settings.jwt_active_kid: "too-short"})

    resp = client.get("/v1/meta/ready")

    assert resp.status_code == 503, resp.text
    assert "signing_key" in resp.json()["detail"]


def test_ready_returns_503_when_database_connection_fails(client, monkeypatch):
    class _BoomEngine:
        def connect(self):
            raise RuntimeError("database unreachable")

    monkeypatch.setattr(meta, "_READINESS_ENGINE", _BoomEngine())
    resp = client.get("/v1/meta/ready")
    assert resp.status_code == 503, resp.text
    detail = resp.json()["detail"]
    assert "not_ready" in detail
    assert "database" in detail


def test_health_stays_pure_liveness(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
