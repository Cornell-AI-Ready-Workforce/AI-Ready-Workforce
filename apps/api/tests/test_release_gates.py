from __future__ import annotations

from datetime import datetime, timedelta, timezone

from tests_tenancy_postgres.staff_identity import provisioned_access_token
from app.services.org_directory import ensure_organization


def _headers(role: str, *, user_id: str, tenant_id: str = "tenant_a") -> dict[str, str]:
    token = provisioned_access_token(
        role=role,
        user_id=user_id,
        tenant_id=tenant_id,
    ).access_token
    return {"Authorization": f"Bearer {token}"}


def _snapshot_payload(**overrides):
    generated_at = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat().replace("+00:00", "Z")
    payload = {
        "status": "passed",
        "detail": "Workspace release gate manifest is fresh.",
        "generated_at": generated_at,
        "manifest_path": "/tmp/assessment_demo_manifest_final.json",
        "manifest_schema": "aiw.assessment_demo_smoke_manifest.v1",
        "max_age_hours": 48,
        "git_sha": "abc1234",
        "run_id": "assessment-smoke-1",
        "task_family_id": "tf-assessment-1",
        "session_count": 4,
        "source": "manifest",
        "metadata": {"qa_host": "releaseqa.localhost"},
    }
    payload.update(overrides)
    return payload


def test_admin_upserts_and_reads_release_gate_snapshot(client, admin_headers):
    create = client.put(
        "/v1/release-gates/workspace-release/snapshot",
        headers=admin_headers,
        json=_snapshot_payload(),
    )
    assert create.status_code == 200, create.text
    body = create.json()
    assert body["organization_id"] == "tenant_a"
    assert body["gate_id"] == "workspace-release"
    assert body["status"] == "passed"
    assert body["session_count"] == 4
    assert body["updated_by_user_id"] == "admin_1"
    assert body["metadata"]["qa_host"] == "releaseqa.localhost"

    read = client.get("/v1/release-gates/workspace-release/snapshot", headers=admin_headers)
    assert read.status_code == 200, read.text
    assert read.json()["id"] == body["id"]

    update = client.put(
        "/v1/release-gates/workspace-release/snapshot",
        headers=admin_headers,
        json=_snapshot_payload(
            status="stale",
            detail="Workspace release gate manifest is too old.",
            session_count=3,
        ),
    )
    assert update.status_code == 200, update.text
    updated = update.json()
    assert updated["id"] == body["id"]
    assert updated["status"] == "stale"
    assert updated["session_count"] == 3


def test_release_gate_rejects_retired_june_fields(client, admin_headers):
    retired_fields = {
        "missing_bands": [],
        "score_order_ok": True,
        "retry_improved": True,
    }

    for field, value in retired_fields.items():
        response = client.put(
            "/v1/release-gates/workspace-release/snapshot",
            headers=admin_headers,
            json={**_snapshot_payload(), field: value},
        )

        assert response.status_code == 422


def test_release_gate_read_marks_old_passed_snapshot_stale(client, admin_headers):
    create = client.put(
        "/v1/release-gates/workspace-release/snapshot",
        headers=admin_headers,
        json=_snapshot_payload(
            status="passed",
            detail="Workspace release gate manifest is fresh.",
            generated_at="2020-01-01T00:00:00Z",
            max_age_hours=1,
        ),
    )
    assert create.status_code == 200, create.text

    read = client.get("/v1/release-gates/workspace-release/snapshot", headers=admin_headers)
    assert read.status_code == 200, read.text
    body = read.json()
    assert body["status"] == "stale"
    assert "older than 1" in body["detail"]
    assert body["age_hours"] > 1


def test_release_gate_snapshot_requires_admin(client, hiring_specialist_headers):
    read = client.get(
        "/v1/release-gates/workspace-release/snapshot",
        headers=hiring_specialist_headers,
    )
    assert read.status_code == 403

    write = client.put(
        "/v1/release-gates/workspace-release/snapshot",
        headers=hiring_specialist_headers,
        json=_snapshot_payload(),
    )
    assert write.status_code == 403


def test_release_gate_snapshot_is_tenant_scoped(client, admin_headers):
    create = client.put(
        "/v1/release-gates/workspace-release/snapshot",
        headers=admin_headers,
        json=_snapshot_payload(run_id="tenant-a-smoke"),
    )
    assert create.status_code == 200, create.text

    ensure_organization("tenant_b")
    tenant_b_admin = _headers("admin", user_id="admin_b", tenant_id="tenant_b")
    tenant_b_read = client.get(
        "/v1/release-gates/workspace-release/snapshot",
        headers=tenant_b_admin,
    )
    assert tenant_b_read.status_code == 404

    tenant_b_create = client.put(
        "/v1/release-gates/workspace-release/snapshot",
        headers=tenant_b_admin,
        json=_snapshot_payload(run_id="tenant-b-smoke"),
    )
    assert tenant_b_create.status_code == 200, tenant_b_create.text
    assert tenant_b_create.json()["organization_id"] == "tenant_b"
    assert tenant_b_create.json()["run_id"] == "tenant-b-smoke"
