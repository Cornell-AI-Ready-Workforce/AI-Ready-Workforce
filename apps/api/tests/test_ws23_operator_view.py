import pytest
from sqlalchemy import select, text

from app.core.principal_context import PlatformOperatorContext, get_current_principal, with_principal
from app.db.session import SessionLocal
from app.models.events import PlatformOperatorAuditLogModel
from test_ws23_organizations import create_org
from test_ws23_staff_auth import add_staff, bearer, complete


def test_view_enter_read_exit_no_staff_session_and_write_denial(client, operator_headers):
    org = create_org(client, operator_headers)
    member = add_staff(client, operator_headers, org)
    path = f"/v1/operator/organizations/{org['organization_id']}/portal-view"
    entered = client.post(path, headers=operator_headers)
    assert entered.status_code == 200, entered.text
    assert entered.json()["actor_type"] == "operator"
    assert entered.json()["read_only"] is True
    assert "set-cookie" not in entered.headers
    response = client.get(path + "/staff", headers=operator_headers)
    assert response.status_code == 200, response.text
    assert response.json()["items"][0]["membership_id"] == member["membership_id"]
    for method in ("post", "put", "patch", "delete"):
        assert client.request(method, path + "/staff", headers=operator_headers).status_code == 405
    staff = bearer(complete(client, member))
    assert client.get(path + "/staff", headers=staff).status_code == 403
    assert client.delete(path, headers=operator_headers).status_code == 204
    with SessionLocal() as db:
        actions = db.scalars(
            select(PlatformOperatorAuditLogModel.action).where(
                PlatformOperatorAuditLogModel.target_tenant_id == org["organization_id"]
            )
        ).all()
        assert {"portal_view_enter", "portal_view_staff_read", "portal_view_write_denied", "portal_view_exit"} <= set(
            actions
        )
    from app.db.platform_operator_audit import list_platform_operator_audit_entries

    assert all(row["actor_type"] == "operator" for row in list_platform_operator_audit_entries())


def test_operator_context_restored_and_transaction_read_only(client, operator_headers):
    from app.services.org_portal import portal_view_session

    org = create_org(client, operator_headers)
    operator = PlatformOperatorContext(subject="operator@cornell.edu")
    with with_principal(operator):
        with pytest.raises(RuntimeError, match="read failed"):
            with portal_view_session(operator, org["organization_id"], "team") as db:
                assert get_current_principal().actor_type == "operator"
                assert get_current_principal().roles == ()
                assert db.scalar(text("SHOW transaction_read_only")) == "on"
                raise RuntimeError("read failed")
        assert get_current_principal() == operator


def test_empty_dashboard_is_audited_as_success(client, operator_headers):
    org = create_org(client, operator_headers)
    response = client.get(
        f"/v1/operator/organizations/{org['organization_id']}/portal-view/dashboard", headers=operator_headers,
    )
    assert response.status_code == 200
    assert response.json()["totals"]["invited"] == 0
    with SessionLocal() as db:
        entry = db.scalar(select(PlatformOperatorAuditLogModel).where(
            PlatformOperatorAuditLogModel.target_tenant_id == org["organization_id"],
            PlatformOperatorAuditLogModel.action == "portal_view_dashboard_read",
        ))
        assert entry.outcome == "success"
