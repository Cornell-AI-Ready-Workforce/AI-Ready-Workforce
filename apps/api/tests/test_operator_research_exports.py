from __future__ import annotations

import hashlib
import io
import json
from uuid import uuid4
from zipfile import ZipFile

import pytest

from research_export_helpers import export_job, research_export_storage  # noqa: F401

from app.core.security import issue_access_token
from app.services.org_directory import ensure_organization, ensure_user, ensure_membership
from app.repositories.store import store
from app.repositories.tenant_config import get_tenant_config
from helpers import ensure_task_family


pytestmark = pytest.mark.usefixtures("research_export_storage")


def _tenant_headers(tenant_id: str) -> dict[str, str]:
    ensure_user(f"admin-{tenant_id}", email=f"admin-{tenant_id}@fixtures.test")
    ensure_membership(organization_id=tenant_id, user_id=f"admin-{tenant_id}", role="admin")
    token = issue_access_token(
        role="admin",
        user_id=f"admin-{tenant_id}",
        tenant_id=tenant_id,
    ).access_token
    return {"Authorization": f"Bearer {token}"}


def _create_run(client, *, tenant_id: str, title: str) -> dict:
    ensure_organization(
        tenant_id,
        slug=tenant_id.replace("_", "-"),
        name=title,
    )
    family_id = uuid4()
    ensure_task_family(family_id, tenant_id=tenant_id)
    response = client.post(
        "/v1/assessment-runs",
        headers=_tenant_headers(tenant_id),
        json={
            "title": title,
            "task_family_id": str(family_id),
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
            },
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _set_isolation_tier(tenant_id: str, isolation_tier: str) -> None:
    current = get_tenant_config(tenant_id)
    store.tenant_configs[tenant_id] = current.model_copy(
        update={"isolation_tier": isolation_tier}
    ).model_dump(mode="json")


@pytest.mark.parametrize("isolation_tier", ["shared", "dedicated"])
def test_operator_research_export_contract_is_identical_across_isolation_tiers(
    client,
    operator_headers,
    isolation_tier: str,
) -> None:
    run = _create_run(
        client,
        tenant_id="tenant_a",
        title=f"Operator export {isolation_tier}",
    )
    _set_isolation_tier("tenant_a", isolation_tier)

    list_response = client.get(
        "/v1/operator/organizations/tenant_a/assessment-runs",
        headers=operator_headers,
    )

    assert list_response.status_code == 200, list_response.text
    assert [item["id"] for item in list_response.json()["items"]] == [run["id"]]

    for export_kind in ("raw", "derived"):
        response = export_job(client,
            "/v1/operator/organizations/tenant_a/assessment-runs/"
            f"{run['id']}/research-export/{export_kind}",
            headers=operator_headers,
        )

        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "private, no-store, max-age=0"
        assert response.headers["x-export-sha256"] == hashlib.sha256(
            response.content
        ).hexdigest()
        with ZipFile(io.BytesIO(response.content)) as archive:
            manifest = json.loads(archive.read("manifest.json"))
        assert manifest["run_id"] == run["id"]
        assert manifest["export_kind"] == export_kind


def test_operator_research_export_resolves_scope_from_registered_organization(
    client,
    operator_headers,
) -> None:
    run_a = _create_run(client, tenant_id="tenant_a", title="Tenant A run")
    run_b = _create_run(client, tenant_id="tenant_b", title="Tenant B run")

    list_response = client.get(
        "/v1/operator/organizations/tenant_a/assessment-runs",
        headers=operator_headers,
    )
    crossed_response = export_job(client,
        "/v1/operator/organizations/tenant_a/assessment-runs/"
        f"{run_b['id']}/research-export/raw",
        headers=operator_headers,
    )

    assert list_response.status_code == 200, list_response.text
    assert [item["id"] for item in list_response.json()["items"]] == [run_a["id"]]
    assert crossed_response.status_code == 404
    assert crossed_response.json()["detail"] == "assessment run not found"


def test_operator_research_export_requires_an_operator_bearer(
    client,
    admin_headers,
) -> None:
    response = client.get(
        "/v1/operator/organizations/tenant_a/assessment-runs",
        headers=admin_headers,
    )

    assert response.status_code == 403
    base = f"/v1/operator/organizations/tenant_a/assessment-runs/{uuid4()}/research-export"
    for method, path in (("POST", "raw"), ("GET", f"jobs/{uuid4()}"), ("GET", f"jobs/{uuid4()}/download")):
        assert client.request(method, f"{base}/{path}", headers=admin_headers).status_code == 403


def test_operator_research_export_rejects_unregistered_organization(
    client,
    operator_headers,
) -> None:
    response = client.get(
        "/v1/operator/organizations/not-registered/assessment-runs",
        headers=operator_headers,
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Organization not found."
