"""Team and staff lists read their users and setup links in one query, not one per member."""
from datetime import datetime, timezone
import re

from sqlalchemy import event, select

from app.db.session import SessionLocal, engine
from app.models.identity import MembershipModel, StaffSetupTokenModel
from app.services import org_staff_list
from app.services.org_directory import ensure_membership, ensure_user, list_team_members
from test_org_directory_and_dev_auth import _bootstrap_org
from test_ws23_organizations import create_org
from test_ws23_staff_auth import add_staff, bearer, complete


def _reads_from(table, call):
    reads = []

    def record(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("SELECT") and re.search(rf"\bFROM {table}\b", statement):
            reads.append(statement)

    event.listen(engine, "after_cursor_execute", record)
    try:
        result = call()
    finally:
        event.remove(engine, "after_cursor_execute", record)
    return result, reads


def test_team_member_list_reads_users_once_and_only_its_members(client):
    acme = _bootstrap_org(client, name="Acme Analytics", slug="acme", admin_email="admin@acme.test",
                          hiring_manager_email="manager@acme.test", hiring_specialist_email="specialist@acme.test")
    _bootstrap_org(client, name="Beta Ops", slug="beta", admin_email="admin@beta.test",
                   hiring_manager_email="manager@beta.test", hiring_specialist_email="specialist@beta.test")
    org_id = acme["organization"]["organization_id"]
    members, reads = _reads_from("users", lambda: list_team_members(org_id))
    assert len(members) == 3 and len(reads) == 1

    for index in range(3):
        ensure_user(f"acme-extra-{index}", email=f"extra{index}@acme.test")
        ensure_membership(organization_id=org_id, user_id=f"acme-extra-{index}", role="hiring_specialist")
    members, reads = _reads_from("users", lambda: list_team_members(org_id))
    assert len(reads) == 1
    assert {member.email for member in members} == {
        "admin@acme.test", "manager@acme.test", "specialist@acme.test",
        "extra0@acme.test", "extra1@acme.test", "extra2@acme.test",
    }
    assert {member.organization_id for member in members} == {org_id}


def test_staff_list_reads_setup_links_once_and_keeps_each_status(client, operator_headers):
    org = create_org(client, operator_headers)
    admin = bearer(complete(client, add_staff(client, operator_headers, org)))
    add_staff(client, operator_headers, org, "pending@acme.example", "org_staff")
    expired = add_staff(client, operator_headers, org, "expired@acme.example", "org_staff")
    disabled = add_staff(client, operator_headers, org, "disabled@acme.example", "org_staff")
    with SessionLocal.begin() as db:
        db.scalar(select(StaffSetupTokenModel).where(
            StaffSetupTokenModel.membership_id == expired["membership_id"])).expires_at = datetime.now(timezone.utc)
        db.get(MembershipModel, disabled["membership_id"]).is_active = False

    response, reads = _reads_from("staff_setup_tokens", lambda: client.get("/v1/org-portal/staff", headers=admin))
    assert response.status_code == 200, response.text
    assert {item["email"]: item["status"] for item in response.json()["items"]} == {
        "admin@acme.example": "active", "pending@acme.example": "pending",
        "expired@acme.example": "expired", "disabled@acme.example": "disabled",
    }
    assert len(reads) == 1


def test_setup_link_batch_reads_only_the_named_organization(client, operator_headers):
    acme = create_org(client, operator_headers)
    beta = create_org(client, operator_headers, slug="beta", domain="beta.example")
    add_staff(client, operator_headers, acme, "pending@acme.example", "org_staff")
    beta_link = add_staff(client, operator_headers, beta, "pending@beta.example", "org_staff")
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        beta_member = db.get(MembershipModel, beta_link["membership_id"])
        assert org_staff_list.linked_members(db, beta["organization_id"], [beta_member], now) == {beta_member.id}
        assert org_staff_list.linked_members(db, acme["organization_id"], [beta_member], now) == set()
