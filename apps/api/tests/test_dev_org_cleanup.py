from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.instruments import (
    BusinessContextPackModel,
)
from app.models.identity import (
    MembershipModel,
    OrgInviteModel,
    StaffSetupTokenModel,
)
from app.models.jobs import (
    ReleaseGateSnapshotModel,
)
from app.models.organizations import (
    TenantPublicProfileModel,
)
from app.services.dev_org_cleanup import cleanup_dev_organizations
from app.services.org_directory import ensure_membership, ensure_organization, ensure_user
from app.repositories.store import store


@pytest.fixture(autouse=True)
def _empty_organization_directory(client) -> None:
    store.tenant_configs.clear()
    store.organizations.clear()


def _bootstrap_org(client, *, slug: str, name: str):
    response = client.post(
        "/v1/dev/bootstrap-org",
        headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
        json={
            "name": name,
            "slug": slug,
            "admin_email": f"admin@{slug}.test",
            "hiring_manager_email": f"manager@{slug}.test",
            "hiring_specialist_email": f"specialist@{slug}.test",
        },
    )
    assert response.status_code == 201
    return response.json()


def test_strict_dev_org_cleanup_keeps_only_aiw_demo(client):
    qa = _bootstrap_org(client, slug="platform-qa-cleanup", name="Platform QA Cleanup")
    review = _bootstrap_org(client, slug="qa-review-cleanup", name="QA Review Cleanup")
    ensure_organization("tenant_a", slug="tenant-a", name="Tenant A")

    with SessionLocal() as db:
        db.add(
            TenantPublicProfileModel(
                tenant_id=qa["organization"]["organization_id"],
                display_name="Platform QA Cleanup",
                branding={},
            )
        )
        db.add(
            OrgInviteModel(
                id="invite-cleanup",
                organization_id=review["organization"]["organization_id"],
                email="pending@qa-review-cleanup.test",
                role="hiring_specialist",
                status="pending",
                invite_token_hash="0" * 64,
                invited_by_user_id="qa-review-cleanup_admin",
            )
        )
        db.commit()

    result = cleanup_dev_organizations(dry_run=False)

    assert result.seeded_demo_org is True
    assert set(result.removed_slugs) == {"platform-qa-cleanup", "qa-review-cleanup", "tenant-a"}

    listed = client.get(
        "/v1/dev/organizations",
        headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
    )
    assert listed.status_code == 200
    items = listed.json()["items"]
    assert [item["organization"]["slug"] for item in items] == ["aiw-demo"]
    assert items[0]["organization"]["name"] == "AIW Demo"
    assert {item["role"] for item in items[0]["members"]} == {
        "admin",
        "hiring_manager",
        "hiring_specialist",
    }

    assert store.users.get("platform-qa-cleanup_admin") is None
    with SessionLocal() as db:
        assert db.execute(select(TenantPublicProfileModel)).scalars().all() == []
        assert db.execute(select(OrgInviteModel)).scalars().all() == []


@pytest.mark.parametrize("organization_id", ["org_pending_cleanup", "org_aiw-demo"])
def test_cleanup_removes_pending_setup_tokens_before_memberships(client, organization_id):
    ensure_organization(organization_id, slug="aiw-demo" if organization_id == "org_aiw-demo" else "pending-cleanup")
    ensure_user("pending-staff", email="pending@cleanup.test")
    now = datetime.now(timezone.utc)
    with SessionLocal.begin() as db:
        db.add(MembershipModel(
            id="pending-member", organization_id=organization_id, user_id="pending-staff", role="org_admin",
        ))
        db.flush()
        db.add(StaffSetupTokenModel(
            id="pending-token", tenant_id=organization_id, membership_id="pending-member", token_hash="a" * 64,
            created_by="operator@cornell.edu", created_by_actor_type="operator",
            created_at=now, expires_at=now + timedelta(days=7),
        ))

    result = cleanup_dev_organizations(dry_run=False)

    assert result.kept_slugs == ["aiw-demo"]
    assert "pending-staff" in result.removed_user_ids
    with SessionLocal() as db:
        assert db.get(StaffSetupTokenModel, "pending-token") is None
        assert db.get(MembershipModel, "pending-member") is None
        assert len(db.scalars(select(MembershipModel).where(MembershipModel.organization_id == "org_aiw-demo")).all()) == 3


def test_strict_cleanup_replaces_duplicate_demo_slug_with_canonical_org(client):
    ensure_organization("org_old_aiw_demo", slug="aiw-demo", name="Old AIW Demo")
    ensure_user(
        "old_aiw_demo_admin",
        email="old-admin@aiw-demo.test",
        display_name="Old AIW Demo Admin",
    )
    ensure_membership(
        organization_id="org_old_aiw_demo",
        user_id="old_aiw_demo_admin",
        role="admin",
    )

    result = cleanup_dev_organizations(dry_run=False)

    assert result.seeded_demo_org is True
    assert result.removed_slugs == ["aiw-demo"]
    assert result.removed_tenant_ids == ["org_old_aiw_demo"]
    assert result.kept_slugs == ["aiw-demo"]

    listed = client.get(
        "/v1/dev/organizations",
        headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
    )
    assert listed.status_code == 200
    items = listed.json()["items"]
    assert [item["organization"]["organization_id"] for item in items] == ["org_aiw-demo"]
    assert [item["organization"]["slug"] for item in items] == ["aiw-demo"]
    assert {member["user_id"] for member in items[0]["members"]} == {
        "aiw_demo_admin",
        "aiw_demo_hiring_manager",
        "aiw_demo_hiring_specialist",
    }
    assert store.users.get("old_aiw_demo_admin") is None


def test_strict_cleanup_removes_tenant_runtime_artifacts(client):
    qa = _bootstrap_org(client, slug="platform-qa-runtime", name="Platform QA Runtime")
    qa_org_id = qa["organization"]["organization_id"]
    now = datetime.now(timezone.utc)

    with SessionLocal() as db:
        db.add(
            BusinessContextPackModel(
                id="qa-context-pack",
                tenant_id=qa_org_id,
                name="QA context",
                role_focus="data_analyst",
                role_context={},
                job_description="Synthetic QA role",
                core_task_description="Review synthetic QA context.",
                materials_hints=[],
                examples=[],
                constraints={},
                status="draft",
                created_at=now,
                updated_at=now,
            )
        )
        db.add(
            ReleaseGateSnapshotModel(
                id="qa-release-gate",
                tenant_id=qa_org_id,
                gate_id="workspace-release",
                status="failed",
                detail="Stale QA gate",
                generated_at=now,
                manifest_path=None,
                manifest_schema=None,
                max_age_hours=48.0,
                git_sha="qa",
                run_id="qa-run",
                task_family_id=None,
                session_count=0,
                source="manifest",
                metadata_json={},
                updated_by_user_id=None,
                created_at=now,
                updated_at=now,
            )
        )
        db.commit()

    result = cleanup_dev_organizations(dry_run=False)

    assert result.removed_slugs == ["platform-qa-runtime"]
    with SessionLocal() as db:
        assert db.execute(select(BusinessContextPackModel)).scalars().all() == []
        assert db.execute(select(ReleaseGateSnapshotModel)).scalars().all() == []


def test_strict_cleanup_removes_orphan_tenant_runtime_artifacts(client):
    now = datetime.now(timezone.utc)

    with SessionLocal() as db:
        db.add(
            BusinessContextPackModel(
                id="orphan-context-pack",
                tenant_id="org_local",
                name="Orphan context",
                role_focus="data_analyst",
                role_context={},
                job_description="Synthetic orphan role",
                core_task_description="Review synthetic orphan context.",
                materials_hints=[],
                examples=[],
                constraints={},
                status="draft",
                created_at=now,
                updated_at=now,
            )
        )
        db.commit()

    result = cleanup_dev_organizations(dry_run=False)

    assert result.removed_slugs == []
    assert result.removed_tenant_ids == ["org_local"]
    with SessionLocal() as db:
        assert db.execute(select(BusinessContextPackModel)).scalars().all() == []


def test_strict_cleanup_dry_run_reports_hidden_tenant_artifacts(client):
    now = datetime.now(timezone.utc)

    with SessionLocal() as db:
        db.add(
            BusinessContextPackModel(
                id="dry-run-orphan-context-pack",
                tenant_id="org_hidden_qa",
                name="Hidden QA context",
                role_focus="data_analyst",
                role_context={},
                job_description="Synthetic hidden QA role",
                core_task_description="Review synthetic hidden QA context.",
                materials_hints=[],
                examples=[],
                constraints={},
                status="draft",
                created_at=now,
                updated_at=now,
            )
        )
        db.commit()

    result = cleanup_dev_organizations(dry_run=True)

    assert result.dry_run is True
    assert result.removed_slugs == []
    assert result.removed_tenant_ids == ["org_hidden_qa"]
    with SessionLocal() as db:
        assert db.execute(select(BusinessContextPackModel)).scalar_one().tenant_id == "org_hidden_qa"


def test_strict_cleanup_dry_run_reports_orphan_membership_users(client):
    ensure_user(
        "old_qa_user",
        email="old-qa-user@example.test",
        display_name="Old QA User",
    )
    ensure_membership(
        organization_id="org_old_qa",
        user_id="old_qa_user",
        role="hiring_specialist",
    )

    result = cleanup_dev_organizations(dry_run=True)

    assert result.removed_slugs == []
    assert result.removed_tenant_ids == ["org_old_qa"]
    assert result.removed_user_ids == ["old_qa_user"]
    assert store.users.get("old_qa_user") is not None


def test_strict_cleanup_removes_orphan_membership_users(client):
    ensure_user(
        "old_qa_user",
        email="old-qa-user@example.test",
        display_name="Old QA User",
    )
    ensure_membership(
        organization_id="org_old_qa",
        user_id="old_qa_user",
        role="hiring_specialist",
    )

    result = cleanup_dev_organizations(dry_run=False)

    assert result.removed_slugs == []
    assert result.removed_tenant_ids == ["org_old_qa"]
    assert result.removed_user_ids == ["old_qa_user"]
    assert store.users.get("old_qa_user") is None


def test_strict_cleanup_dry_run_reports_extra_demo_members(client):
    ensure_organization("org_aiw-demo", slug="aiw-demo", name="AIW Demo")
    ensure_user(
        "sso:http://old-local-smoke:local-sso-user",
        email="sso-user@aiw-demo.test",
        display_name="Old Local SSO User",
    )
    ensure_membership(
        organization_id="org_aiw-demo",
        user_id="sso:http://old-local-smoke:local-sso-user",
        role="hiring_specialist",
    )

    result = cleanup_dev_organizations(dry_run=True)

    assert result.removed_slugs == []
    assert result.removed_tenant_ids == []
    assert result.removed_user_ids == ["sso:http://old-local-smoke:local-sso-user"]
    assert store.users.get("sso:http://old-local-smoke:local-sso-user") is not None


def test_strict_cleanup_repairs_existing_demo_members(client):
    ensure_organization("org_aiw-demo", slug="aiw-demo", name="AIW Demo")
    _bootstrap_org(client, slug="platform-qa-extra", name="Platform QA Extra")

    result = cleanup_dev_organizations(dry_run=False)

    assert result.seeded_demo_org is False
    assert result.removed_slugs == ["platform-qa-extra"]
    listed = client.get(
        "/v1/dev/organizations",
        headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
    )
    assert listed.status_code == 200
    items = listed.json()["items"]
    assert [item["organization"]["slug"] for item in items] == ["aiw-demo"]
    assert {item["role"] for item in items[0]["members"]} == {
        "admin",
        "hiring_manager",
        "hiring_specialist",
    }


def test_strict_cleanup_prunes_extra_demo_members(client):
    ensure_organization("org_aiw-demo", slug="aiw-demo", name="AIW Demo")
    ensure_user(
        "sso:http://old-local-smoke:local-sso-user",
        email="sso-user@aiw-demo.test",
        display_name="Old Local SSO User",
    )
    ensure_membership(
        organization_id="org_aiw-demo",
        user_id="sso:http://old-local-smoke:local-sso-user",
        role="hiring_specialist",
    )

    cleanup_dev_organizations(dry_run=False)

    listed = client.get(
        "/v1/dev/organizations",
        headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
    )
    assert listed.status_code == 200
    members = listed.json()["items"][0]["members"]
    assert {member["user_id"] for member in members} == {
        "aiw_demo_admin",
        "aiw_demo_hiring_manager",
        "aiw_demo_hiring_specialist",
    }
    assert store.users.get("sso:http://old-local-smoke:local-sso-user") is None


def test_demo_cleanup_keeps_the_library_and_its_bundle(client, operator_headers, monkeypatch, tmp_path):
    import sys
    from scripts import cleanup_dev_organizations as command
    from scripts.seed_bundles import import_seed
    from pipeline_test_client import _TestPipelineClient
    from scenario_bundle_fixtures import SMOKE

    cleanup_dev_organizations(dry_run=False)
    operator = _TestPipelineClient(client, operator_headers)
    scenario_id = import_seed(operator, SMOKE, slug="seed-generator-smoke")["scenario_id"]
    monkeypatch.setattr(command, "API_DIR", tmp_path)
    monkeypatch.setattr(sys, "argv", ["cleanup_dev_organizations.py", "--assert-clean"])
    assert command.main() == 0
    ensure_organization("org_extra", slug="extra", name="Extra")
    assert command.main() == 1
    response = client.post("/v1/dev/organizations/cleanup", headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
                           json={"dry_run": False})
    assert response.status_code == 200
    assert response.json()["removed_slugs"] == ["extra"]
    assert response.json()["kept_slugs"] == ["aiw-demo", "scenario-library"]
    assert command.main() == 0
    assert operator.get(f"/v1/operator/scenarios/{scenario_id}", step="read preserved scenario")["id"] == scenario_id


def test_cleanup_refuses_restricted_registration_before_deletion(client, operator_headers):
    from app.models.assessments import ScenarioRegistrationModel
    from scenario_bundle_fixtures import imported

    ensure_organization("recipient", slug="recipient")
    client.post("/v1/operator/scenario-library", headers=operator_headers).raise_for_status()
    scenario_id = imported(client, operator_headers, availability="restricted", organization_id="recipient")
    response = client.post("/v1/dev/organizations/cleanup", headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
                           json={"dry_run": False})
    assert response.status_code == 409
    assert "restricted scenario" in response.text
    with SessionLocal() as db:
        row = db.get(ScenarioRegistrationModel, scenario_id)
        assert (row.availability, row.organization_id) == ("restricted", "recipient")
        assert store.organizations.get("recipient") is not None
