from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.assessments import ScenarioAssignmentModel
from app.models.events import PlatformOperatorAuditLogModel
from app.models.organizations import OrganizationModel
from scenario_bundle_fixtures import bundle_library, imported
from test_aiw_ops_scenarios import ops, config_dir, keychain
from test_ws23_organizations import create_org

__all__ = ["bundle_library", "ops", "config_dir", "keychain"]
ENTRIES = "/v1/operator/tryout/entries"
ENTRY = "/v1/assessment-open-entry"


@pytest.fixture
def shared(client, operator_headers, monkeypatch, bundle_library):
    monkeypatch.setattr(get_settings(), "open_entry_org_slug", "tryout")
    return create_org(client, operator_headers, slug="tryout")["organization_id"]


def test_practice_entries_leave_default_run_and_each_other_alone(client, operator_headers, shared):
    def publish(slug, key):
        scenario = imported(client, operator_headers, slug=slug, key=slug)
        response = client.post("/v1/operator/tryout", headers=operator_headers,
                               json={"scenario_id": scenario, "key": key})
        assert response.status_code == 200, response.text
        return response.json()["run_id"]

    def launch(key):
        response = client.post(ENTRY, json={"visitor_id": str(uuid4()), "key": key})
        assert response.status_code == 201, response.text
        token = response.json()["start_url"].split("token=")[1]
        launched = client.post("/v1/assessment-launch", json={"token": token})
        assert launched.status_code == 201, launched.text
        return launched.json()["run_id"]

    default = publish("recovery-day-v3", "recovery-day")

    def recovery_assignment():
        with SessionLocal() as db:
            return db.execute(select(ScenarioAssignmentModel.id, ScenarioAssignmentModel.task_family_id).where(
                ScenarioAssignmentModel.tenant_id == shared, ScenarioAssignmentModel.run_id == default,
            )).one()

    original = recovery_assignment()
    assert launch("recovery-day") == default
    # Enumerate the public practice links independently to detect a missing key in the API.
    keys = ["customer-faq", "public-notice", "customer-complaints"]
    runs = {key: publish(key, key) for key in keys}
    assert len(set(runs.values()) | {default}) == 4
    entries = client.get(ENTRIES, headers=operator_headers).json()
    assert {item["key"]: item["run_id"] for item in entries} == {"recovery-day": default, **runs}
    for key in keys:
        assert launch(key) == runs[key]
    assert launch("recovery-day") == default
    assert recovery_assignment() == original
    with SessionLocal() as db:
        assert db.get(OrganizationModel, shared).open_entry_run_id == default
    assert client.delete(ENTRIES + "/public-notice", headers=operator_headers).status_code == 200
    missing = client.post(ENTRY, json={"visitor_id": str(uuid4()), "key": "public-notice"})
    assert missing.status_code == 503
    assert missing.json()["error_code"] == "scenario_unavailable"
    assert launch("customer-faq") == runs["customer-faq"]
    assert client.delete(ENTRIES + "/recovery-day", headers=operator_headers).status_code == 200
    missing = client.post(ENTRY, json={"visitor_id": str(uuid4()), "key": "recovery-day"})
    assert missing.status_code == 503
    assert missing.json()["error_code"] == "scenario_unavailable"
    assert launch("customer-complaints") == runs["customer-complaints"]
    with SessionLocal() as db:
        actions = db.scalars(select(PlatformOperatorAuditLogModel.action).where(
            PlatformOperatorAuditLogModel.target_tenant_id == shared,
        )).all()
    assert actions.count("organization_entry_replace") == 2
    assert "tryout_remove:recovery-day" not in actions


def test_invalid_entry_never_selects_default_or_another_tenant(client, shared, operator_headers):
    scenario = imported(client, operator_headers, slug="customer-faq")
    result = client.post("/v1/operator/tryout", headers=operator_headers,
                         json={"scenario_id": scenario, "key": "public-notice"})
    assert result.status_code == 409
    # Omitting --key must not turn a practice scenario into the default.
    assert client.post("/v1/operator/tryout", headers=operator_headers,
                       json={"scenario_id": scenario}).status_code == 409
    assert client.get(ENTRIES, headers=operator_headers).json() == []
    entry = {"visitor_id": str(uuid4()), "key": "customer-faq"}
    assert client.post(ENTRY, json=entry).status_code == 503
    assert client.post(ENTRY, json={**entry, "key": "unknown"}).status_code == 422
    assert client.post(ENTRY, json={**entry, "org_slug": "tryout"}).status_code == 422
    assert client.post(ENTRY, json=entry, headers={"x-aiw-org-slug": "other"}).status_code == 503
    for slug in ("invalid_slug", "a" * 64):
        assert client.post(ENTRY, json={"visitor_id": str(uuid4()), "org_slug": slug}).status_code == 422


def test_tryout_cli_plans_and_audits_only_writes(client, operator_headers, shared, ops):
    scenario = imported(client, operator_headers, slug="customer-faq")
    setting = ("tryout", "set", scenario, "--key", "customer-faq")
    removal = ("tryout", "remove", "customer-faq")
    assert ops(*setting, "--dry-run")[1]["dry_run"]
    assert ops("tryout", "list")[:2] == (0, [])
    code, applied, _ = ops(*setting, "--yes")
    assert code == 0 and applied["key"] == "customer-faq"
    assert ops(*removal)[0] == 4
    assert ops(*removal, "--dry-run")[1]["dry_run"]
    assert ops("tryout", "list")[1] == [applied]
    assert ops(*removal, "--yes")[0] == 0
    assert ops("tryout", "list")[1] == []
    with SessionLocal() as db:
        logs = db.scalars(select(PlatformOperatorAuditLogModel.action).where(
            PlatformOperatorAuditLogModel.target_tenant_id == shared,
            PlatformOperatorAuditLogModel.action.like("tryout_%"),
        )).all()
    assert sorted(logs) == ["tryout_remove:customer-faq", "tryout_set:customer-faq"]

