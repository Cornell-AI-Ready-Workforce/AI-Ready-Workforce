import hashlib
import logging
import re
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app.api.deps import PASSWORD_SESSION_REQUIRED
from app.core import operator_api_keys
from app.core.config import get_settings
from app.core.principal_context import PlatformOperatorContext, with_principal
from app.db.session import SessionLocal
from app.models.events import PlatformOperatorAuditLogModel
from app.models.identity import MembershipModel, OperatorApiKeyModel, StaffSetupTokenModel
from test_ws23_employee_links import employee_assignment as employee_assignment, upload_employees
from test_ws23_organizations import create_org
from test_ws23_scenarios import scenario_library as scenario_library
from test_ws23_staff_auth import add_staff

OPERATOR = "operator@cornell.edu"
KEYS = "/v1/operator/api-keys"


def create_key(client, operator_headers, label="ci runner"):
    response = client.post(KEYS, headers=operator_headers, json={"label": label})
    assert response.status_code == 201, response.text
    return response.json()


def key_headers(created, **extra):
    return {"Authorization": f"Bearer {created['key']}", **extra}


def key_row(key_id):
    with with_principal(PlatformOperatorContext(subject=OPERATOR)), SessionLocal() as db:
        return db.get(OperatorApiKeyModel, key_id)


def audit_rows(action=None, outcome=None):
    with SessionLocal() as db:
        query = select(PlatformOperatorAuditLogModel).order_by(PlatformOperatorAuditLogModel.created_at)
        if action:
            query = query.where(PlatformOperatorAuditLogModel.action == action)
        if outcome:
            query = query.where(PlatformOperatorAuditLogModel.outcome == outcome)
        return db.scalars(query).all()


def test_key_is_shown_once_and_only_its_digest_is_stored(client, operator_headers):
    created = create_key(client, operator_headers)

    assert re.fullmatch(r"aiw_opk_[A-Za-z0-9_-]{43}", created["key"])
    row = key_row(created["id"])
    assert row.key_hash == hashlib.sha256(created["key"].encode()).hexdigest()
    assert created["key"] not in {str(value) for value in vars(row).values()}
    listed = client.get(KEYS, headers=operator_headers)
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()["items"]] == [created["id"]]
    assert "key" not in listed.json()["items"][0]
    [audit] = audit_rows("operator_api_key_create")
    assert (audit.outcome, audit.api_key_id) == ("success", created["id"])


def test_create_response_is_not_cached(client, operator_headers):
    response = client.post(KEYS, headers=operator_headers, json={"label": "ci"})

    assert response.status_code == 201
    assert response.headers["cache-control"] == "private, no-store"


@pytest.mark.parametrize("body", [{"label": "   "}, {"label": "x" * 101}, {"label": "ci", "subject": "x@cornell.edu"}])
def test_create_rejects_invalid_labels(client, operator_headers, body):
    assert client.post(KEYS, headers=operator_headers, json=body).status_code == 422


def test_each_request_records_one_use_and_stamps_last_used(client, operator_headers):
    created = create_key(client, operator_headers)

    for _ in range(2):
        response = client.get("/v1/operator/session", headers=key_headers(created, **{"X-Request-Id": "same-id"}))
        assert response.status_code == 200, response.text
        assert response.json() == {"subject": OPERATOR, "actor_type": "platform_operator"}

    uses = audit_rows(operator_api_keys.USE_ACTION)
    # A client-chosen request id never merges two requests into one use row.
    assert [(use.outcome, use.api_key_id, use.request_id) for use in uses] == [("success", created["id"], "same-id")] * 2
    assert key_row(created["id"]).last_used_at is not None


def test_key_use_on_a_public_route_is_recorded(client, operator_headers):
    created = create_key(client, operator_headers)

    assert client.get("/v1/meta/version", headers=key_headers(created)).status_code == 200
    assert len(audit_rows(operator_api_keys.USE_ACTION)) == 1


@pytest.mark.parametrize("path", ["/v1/operator/session", "/v1/meta/version"])
def test_failed_use_record_refuses_the_request_before_any_route(client, operator_headers, monkeypatch, path):
    created = create_key(client, operator_headers)

    def fail(*_args, **_kwargs):
        raise SQLAlchemyError("audit store down")

    # The stamp runs first in the same transaction, so a failed append must roll it back.
    monkeypatch.setattr(operator_api_keys, "append_operator_audit_in_session", fail)
    response = client.get(path, headers=key_headers(created))

    assert response.status_code == 503, response.text
    assert response.json()["detail"] == "Operator API key authentication is unavailable"
    assert "audit store down" not in response.text
    assert key_row(created["id"]).last_used_at is None
    assert audit_rows(operator_api_keys.USE_ACTION) == []


# A fixed id: xdist workers must collect the same test ids.
ABSENT_ID = "33333333-3333-4333-8333-333333333333"


@pytest.mark.parametrize(("method", "path", "action"), [
    ("POST", KEYS, "operator_api_key_create"),
    ("GET", KEYS, "operator_api_key_list"),
    ("POST", f"{KEYS}/{ABSENT_ID}/revoke", "operator_api_key_revoke"),
    ("POST", f"/v1/operator/scenario-library/task-families/{ABSENT_ID}/preview-session", "scenario_library_preview"),
])
def test_key_cannot_manage_keys_or_fetch_credentials(client, operator_headers, method, path, action):
    created = create_key(client, operator_headers)

    response = client.request(method, path, headers=key_headers(created), json={"label": "child"})

    assert response.status_code == 403, response.text
    assert response.json()["detail"] == PASSWORD_SESSION_REQUIRED
    [denied] = audit_rows(action, "denied")
    assert denied.api_key_id == created["id"]
    with with_principal(PlatformOperatorContext(subject=OPERATOR)), SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(OperatorApiKeyModel)) == 1


def test_key_issues_participant_links(client, operator_headers, employee_assignment):
    org, assignment = employee_assignment
    headers = key_headers(create_key(client, operator_headers))

    uploaded = upload_employees(client, headers, org, assignment["scenario_id"])
    assert uploaded.status_code == 201, uploaded.text
    links = client.get(f"/v1/operator/organizations/{org['organization_id']}/employee-uploads/"
                       f"{uploaded.json()['id']}/links.csv", headers=headers)

    assert links.status_code == 200, links.text
    assert "a@acme.example" in links.text
    assert audit_rows(outcome="denied") == []


def test_key_cannot_start_the_staff_credential_exchange(client, operator_headers):
    org = create_org(client, operator_headers)
    staff = add_staff(client, operator_headers, org)
    headers = key_headers(create_key(client, operator_headers))
    base = f"/v1/operator/organizations/{org['organization_id']}/staff"

    def counts():
        with SessionLocal() as db:
            return (db.scalar(select(func.count()).select_from(MembershipModel)),
                    db.scalar(select(func.count()).select_from(StaffSetupTokenModel)))

    before = counts()
    added = client.post(base, headers=headers, json={"email": "second@acme.example", "role": "org_admin"})
    relinked = client.post(f"{base}/{staff['membership_id']}/setup-link", headers=headers)

    assert (added.status_code, relinked.status_code) == (403, 403)
    assert "setup_url" not in added.text + relinked.text
    assert counts() == before
    # A password session still issues the link that the key could not.
    assert client.post(f"{base}/{staff['membership_id']}/setup-link", headers=operator_headers).status_code == 200


@pytest.mark.parametrize(("method", "path"), [
    ("GET", "/v1/cases"), ("GET", "/v1/org-portal/staff"), ("POST", "/v1/appeals")])
def test_key_is_never_a_tenant_principal(client, operator_headers, method, path):
    created = create_key(client, operator_headers)

    response = client.request(method, path, headers=key_headers(created, **{"x-aiw-org-slug": "acme"}), json={})

    assert response.status_code == 403, response.text


@pytest.mark.parametrize("fixture", ["admin_headers", "candidate_headers"])
def test_tenant_tokens_cannot_manage_keys(client, request, fixture):
    headers = request.getfixturevalue(fixture)

    assert client.get(KEYS, headers=headers).status_code == 403
    assert client.post(KEYS, headers=headers, json={"label": "x"}).status_code == 403


def test_revoked_key_is_refused_on_the_next_request(client, operator_headers):
    created = create_key(client, operator_headers)
    assert client.get("/v1/operator/session", headers=key_headers(created)).status_code == 200

    revoked = client.post(f"{KEYS}/{created['id']}/revoke", headers=operator_headers)
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["revoked_by"] == OPERATOR and revoked.json()["revoked_at"]

    assert client.get("/v1/operator/session", headers=key_headers(created)).status_code == 401
    assert client.post(f"{KEYS}/{created['id']}/revoke", headers=operator_headers).status_code == 409
    assert client.post(f"{KEYS}/{uuid4()}/revoke", headers=operator_headers).status_code == 404
    assert [(row.outcome, row.api_key_id) for row in audit_rows(operator_api_keys.USE_ACTION)] == [
        ("success", created["id"]), ("denied", created["id"])]
    assert [(row.outcome, row.api_key_id) for row in audit_rows("operator_api_key_revoke")] == [
        ("success", created["id"]), ("denied", created["id"]), ("denied", None)]


def test_key_stops_when_its_operator_leaves_the_allowlist(client, operator_headers, monkeypatch):
    created = create_key(client, operator_headers)
    monkeypatch.setattr(get_settings(), "platform_operator_emails", ["someone-else@cornell.edu"])

    assert client.get("/v1/operator/session", headers=key_headers(created)).status_code == 401
    [denied] = audit_rows(operator_api_keys.USE_ACTION)
    assert (denied.outcome, denied.api_key_id) == ("denied", created["id"])
    assert key_row(created["id"]).last_used_at is None


@pytest.mark.parametrize("token", ["aiw_opk_" + "U" * 43, "aiw_opk_short"], ids=["unknown", "malformed"])
def test_unknown_or_malformed_key_is_refused_without_an_audit_row(client, operator_headers, token):
    create_key(client, operator_headers)
    before = len(audit_rows())

    response = client.get("/v1/operator/session", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 401
    assert len(audit_rows()) == before


def test_raw_key_never_reaches_logs_audit_rows_or_errors(client, operator_headers, caplog, capsys):
    caplog.set_level(logging.DEBUG)
    created = create_key(client, operator_headers)
    key = created["key"]
    bodies = [
        client.get("/v1/operator/session", headers=key_headers(created)).text,
        client.get(KEYS, headers=key_headers(created)).text,
        client.post(f"{KEYS}/{created['id']}/revoke", headers=operator_headers).text,
        client.get("/v1/operator/session", headers=key_headers(created)).text,
    ]

    assert all(key not in body for body in bodies)
    assert caplog.records, "logging must be capturing for this check to mean anything"
    assert key not in caplog.text
    captured = capsys.readouterr()
    assert key not in captured.out + captured.err
    for row in audit_rows():
        assert key not in " ".join(str(value) for value in vars(row).values())
