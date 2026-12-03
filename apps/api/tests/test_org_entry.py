import io
import json
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4
from zipfile import ZipFile

import pytest

from research_export_helpers import export_job, research_export_storage  # noqa: F401
from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.organizations import OrganizationModel, TenantConfigModel
from app.models.events import PlatformOperatorAuditLogModel
from app.services.assessment_runs_tokens import _completion_code, panel_completion_for_session
from app.repositories.store import store
from test_study_entry import CONNECT_IDS, _create_run
from test_operator_research_exports import _tenant_headers
from app.services.org_directory import ensure_organization
from helpers import create_candidate_workspace_family


EMPTY_ENTRY = {
    "study_entry_run_id": None,
    "open_entry_run_id": None,
    "study_completion_redirect_url": None,
    "study_completion_code": None,
}
ENTRY_PATH = "/v1/operator/organizations/tenant_a/entry"


@pytest.fixture
def org_run(client, admin_headers):
    return _create_run(client, admin_headers)


def configure(client, operator_headers, **values):
    response = client.put(ENTRY_PATH, headers=operator_headers, json={**EMPTY_ENTRY, **values})
    assert response.status_code == 200, response.text
    return response


@pytest.mark.parametrize("kind", ["study", "open"])
def test_org_entry_scope_resume_and_platform_default(client, operator_headers, org_run, monkeypatch, kind):
    ensure_organization("tenant_b", slug="tenant-b")
    family = create_candidate_workspace_family(tenant_id="tenant_b")
    created = client.post("/v1/assessment-runs", headers=_tenant_headers("tenant_b"), json={
        "title": "Platform run", "task_family_id": str(family.id),
        "policy": {"condition_assignment": "fixed", "feedback_condition": "ai_feedback"},
    })
    assert created.status_code == 201, created.text
    env_run = created.json()["id"]
    settings = get_settings()
    if kind == "open":
        monkeypatch.setattr(settings, "open_entry_org_slug", "tenant-b")
        with SessionLocal.begin() as db:
            db.get(OrganizationModel, "tenant_b").open_entry_run_id = env_run
    else:
        monkeypatch.setattr(settings, "study_entry_tenant_id", "tenant_b")
        monkeypatch.setattr(settings, "study_entry_run_id", env_run)
    configure(client, operator_headers, **{f"{kind}_entry_run_id": org_run})
    payload = CONNECT_IDS if kind == "study" else {"visitor_id": str(uuid4())}
    path = f"/v1/assessment-{kind}-entry"
    if kind == "open":
        view = client.get(path, headers={"x-aiw-org-slug": "tenant-a"})
        assert view.status_code == 200, view.text
        changed = client.post(path, json={**payload, "view_version": view.json()["version"]})
        assert changed.status_code == 409
        assert changed.json()["detail"] == "open_entry_view_changed"
        assert not list(store.assessment_participants.values())
    org_entry = client.post(path, json={**payload, "org_slug": "tenant-a"})
    assert org_entry.status_code == 201, org_entry.text
    resumed = client.post(path, json={**payload, "org_slug": "tenant-a"})
    assert resumed.status_code == 200, resumed.text
    assert resumed.json() == org_entry.json()
    platform_entry = client.post(path, json=payload)
    assert platform_entry.status_code == 201, platform_entry.text
    for response, tenant, run in [(org_entry, "tenant_a", org_run), (platform_entry, "tenant_b", env_run)]:
        launched = client.post("/v1/assessment-launch", json={"token": response.json()["start_url"].split("token=", 1)[1]})
        assert launched.status_code == 201, launched.text
        assert launched.json()["organization_id"] == tenant
        assert launched.json()["run_id"] == run


@pytest.mark.parametrize("kind", ["study", "open"])
def test_org_entry_fails_closed(client, operator_headers, org_run, kind):
    payload = CONNECT_IDS if kind == "study" else {"visitor_id": str(uuid4())}
    path = f"/v1/assessment-{kind}-entry"
    assert client.post(path, json={**payload, "org_slug": "unknown"}).status_code == 404
    missing = client.post(path, json={**payload, "org_slug": "tenant-a"})
    assert missing.status_code == 503
    assert f"{kind} entry is not configured" in missing.json()["detail"]
    assert "tenant-a" in missing.json()["detail"]
    configure(client, operator_headers, **{f"{kind}_entry_run_id": org_run})
    for tier in ("isolated_data", "dedicated"):
        with SessionLocal.begin() as db:
            db.get(TenantConfigModel, "tenant_a").isolation_tier = tier
        response = client.post(path, json={**payload, "org_slug": "tenant-a"})
        assert response.status_code == 409
        assert response.json()["error_code"] == "isolated_tenant_unsupported"


@pytest.mark.parametrize("kind", ["study", "open"])
def test_wrong_org_run_rejected_on_write_and_entry_even_for_existing_token(client, operator_headers, org_run, kind):
    payload = CONNECT_IDS if kind == "study" else {"visitor_id": str(uuid4())}
    configure(client, operator_headers, **{f"{kind}_entry_run_id": org_run})
    assert client.post(f"/v1/assessment-{kind}-entry", json={**payload, "org_slug": "tenant-a"}).status_code == 201
    ensure_organization("tenant_b", slug="tenant-b")
    rejected = client.put("/v1/operator/organizations/tenant_b/entry", headers=operator_headers,
                          json={**EMPTY_ENTRY, f"{kind}_entry_run_id": org_run})
    assert rejected.status_code == 422, rejected.text
    # Simulate a corrupted directory row; token lookup must not bypass ownership.
    with SessionLocal.begin() as db:
        setattr(db.get(OrganizationModel, "tenant_b"), f"{kind}_entry_run_id", org_run)
    denied = client.post(f"/v1/assessment-{kind}-entry", json={**payload, "org_slug": "tenant-b"})
    assert denied.status_code == 404, denied.text
    assert len(list(store.assessment_participants.values())) == 1


def test_operator_entry_auth_full_replace_validation_and_audit(client, operator_headers, admin_headers, org_run):
    assert client.get(ENTRY_PATH).status_code == 401
    assert client.put(ENTRY_PATH, json=EMPTY_ENTRY).status_code == 401
    assert client.put(ENTRY_PATH, headers=admin_headers, json=EMPTY_ENTRY).status_code == 403
    assert client.get(ENTRY_PATH, headers=admin_headers).status_code == 403
    configured = configure(client, operator_headers, study_entry_run_id=org_run, study_completion_code="ORG-CODE")
    read = client.get(ENTRY_PATH, headers=operator_headers)
    assert read.json() == configured.json()
    for invalid in ({"study_entry_run_id": str(uuid4())}, {"study_completion_redirect_url": "javascript:alert(1)"}, {"tenant_id": "tenant_b"}):
        assert client.put(ENTRY_PATH, headers=operator_headers, json={**EMPTY_ENTRY, **invalid}).status_code == 422
    assert client.put(ENTRY_PATH, headers=operator_headers, json={}).status_code == 422
    assert configure(client, operator_headers).json() == EMPTY_ENTRY
    assert client.get("/v1/operator/organizations/missing/entry", headers=operator_headers).status_code == 404
    with SessionLocal() as db:
        audits = db.scalars(select(PlatformOperatorAuditLogModel).where(
            PlatformOperatorAuditLogModel.action.in_(["organization_entry_read", "organization_entry_replace"])
        )).all()
        assert {row.action for row in audits if row.outcome == "success"} == {"organization_entry_read", "organization_entry_replace"}
        assert all(row.actor_subject == "operator@cornell.edu" for row in audits)
        assert any(row.target_tenant_id == "tenant_a" and row.outcome == "denied" for row in audits)


@pytest.mark.parametrize("redirect_url,configured_code", [
    ("https://survey.example.test/end?participantId=stale&platformSessionId=stale&source=cc#done", "ORG-CODE"),
    (None, "ORG-CODE"),
    (None, None),
])
def test_org_completion_never_falls_back_to_env(client, operator_headers, org_run, monkeypatch, redirect_url, configured_code):
    configure(client, operator_headers, study_entry_run_id=org_run,
              study_completion_redirect_url=redirect_url, study_completion_code=configured_code)
    settings = get_settings()
    monkeypatch.setattr(settings, "study_entry_run_id", org_run)
    monkeypatch.setattr(settings, "study_completion_redirect_url", "https://env.example.test/complete")
    monkeypatch.setattr(settings, "study_completion_code", "ENV-CODE")
    session_id = uuid4()
    code, redirect = panel_completion_for_session(
        task_count=2,
        session_id=session_id, tenant_id="tenant_a", run_id=org_run,
        policy={"panel_study": True}, attempt_role="final_memo", external_ref=CONNECT_IDS,
    )
    if redirect_url:
        assert code is None
        parts = urlsplit(redirect)
        assert parts.netloc == "survey.example.test"
        assert parts.fragment == "done"
        assert parse_qs(parts.query) == {
            "source": ["cc"], "participantId": [CONNECT_IDS["participant_id"]],
            "assignmentId": [CONNECT_IDS["assignment_id"]], "projectId": [CONNECT_IDS["project_id"]],
            "platformSessionId": [str(session_id)],
        }
    else:
        assert redirect is None
        assert code == (configured_code or _completion_code(session_id))


def test_org_completion_only_for_the_configured_study_run(client, admin_headers, operator_headers, org_run):
    other_run = _create_run(client, admin_headers)
    configure(client, operator_headers, study_entry_run_id=org_run,
              study_completion_redirect_url="https://survey.example.test/end", study_completion_code="ORG-CODE")
    session_id = uuid4()
    code, redirect = panel_completion_for_session(
        task_count=2,
        session_id=session_id, tenant_id="tenant_a", run_id=other_run,
        policy={"panel_study": True}, attempt_role="final_memo", external_ref=CONNECT_IDS,
    )
    assert redirect is None
    assert code == _completion_code(session_id)


@pytest.mark.usefixtures("research_export_storage")
def test_org_study_session_in_operator_research_export(client, operator_headers, org_run):
    configure(client, operator_headers, study_entry_run_id=org_run)
    entered = client.post("/v1/assessment-study-entry", json={**CONNECT_IDS, "org_slug": "tenant-a"})
    assert entered.status_code == 201, entered.text
    launch = client.post("/v1/assessment-launch", json={"token": entered.json()["start_url"].split("token=", 1)[1]})
    assert launch.status_code == 201, launch.text
    exported = export_job(client, f"/v1/operator/organizations/tenant_a/assessment-runs/{org_run}/research-export/raw", headers=operator_headers)
    assert exported.status_code == 200, exported.text
    with ZipFile(io.BytesIO(exported.content)) as archive:
        sessions = [json.loads(line) for line in archive.read("records/sessions.jsonl").splitlines()]
    assert [row["id"] for row in sessions] == [launch.json()["session_id"]]
    assert sessions[0]["tenant_id"] == "tenant_a"
