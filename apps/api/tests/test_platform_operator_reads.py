from __future__ import annotations

from session_instrument_fixtures import session_instrument_columns

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.principal_context import (
    PlatformOperatorContext,
    PrincipalContext,
    get_current_principal,
    with_principal,
)
from app.db.router import clear_engine_cache
from app.db.session import SessionLocal
from app.models.assessments import (
    AssessmentParticipantModel,
    AssessmentRunModel,
    EmployeeLinkModel,
)
from app.models.events import (
    EventLogModel,
    PlatformOperatorAuditLogModel,
)
from app.models.identity import (
    MembershipModel,
)
from app.models.entities import (
    ReportModel,
)
from app.models.sessions import (
    SessionModel,
)
from app.services.org_directory import ensure_dedicated_organization, ensure_membership, ensure_organization, ensure_user
from app.repositories.store import store
from app.repositories.tenant_config import get_tenant_config
from helpers import ensure_task_family
from test_ws23_employee_links import employee_assignment as employee_assignment, upload_employees
from test_ws23_organizations import create_org
from test_ws23_scenarios import scenario_library as scenario_library
from test_ws23_staff_auth import add_staff, complete


def test_staff_count_matches_portal_staff_memberships(client, operator_headers):
    org = create_org(client, operator_headers)
    for role in ("admin", "hiring_manager", "hiring_specialist"):
        ensure_user(role, email=f"{role}@acme.example")
        ensure_membership(organization_id=org["organization_id"], user_id=role, role=role)
    active = add_staff(client, operator_headers, org)
    assert complete(client, active).status_code == 200
    pending = add_staff(client, operator_headers, org, "pending@acme.example", "org_staff")
    disabled = add_staff(client, operator_headers, org, "disabled@acme.example", "org_staff")
    with SessionLocal.begin() as db:
        db.get(MembershipModel, disabled["membership_id"]).is_active = False

    path = f"/v1/operator/organizations/{org['organization_id']}"
    staff = client.get(path + "/staff", headers=operator_headers)
    assert staff.status_code == 200, staff.text
    assert {member["membership_id"]: member["status"] for member in staff.json()["items"]} == {
        active["membership_id"]: "active", pending["membership_id"]: "pending", disabled["membership_id"]: "disabled",
    }
    listed = client.get("/v1/operator/organizations", headers=operator_headers)
    detail = client.get(path, headers=operator_headers)
    assert listed.status_code == detail.status_code == 200
    listed_org = next(item for item in listed.json()["items"] if item["organization_id"] == org["organization_id"])
    assert listed_org["staff_count"] == detail.json()["staff_count"] == len(staff.json()["items"])


def _set_isolation_tier(tenant_id: str, isolation_tier: str) -> None:
    current = get_tenant_config(tenant_id)
    store.tenant_configs[tenant_id] = current.model_copy(
        update={"isolation_tier": isolation_tier}
    ).model_dump(mode="json")


def _operator_audit_rows() -> list[PlatformOperatorAuditLogModel]:
    with SessionLocal() as db:
        return (
            db.execute(
                select(PlatformOperatorAuditLogModel).order_by(
                    PlatformOperatorAuditLogModel.created_at.asc(),
                    PlatformOperatorAuditLogModel.id.asc(),
                )
            )
            .scalars()
            .all()
        )


def _seed_usage_sessions(*, now: datetime) -> None:
    ensure_task_family("family-a", tenant_id="tenant_a")
    ensure_task_family("family-b", tenant_id="tenant_b")
    session_rows = [
        (
            "tenant-a-current",
            "tenant_a",
            "family-a",
            "candidate-a-current",
            "submitted",
            False,
            2,
        ),
        ("tenant-a-void", "tenant_a", "family-a", "candidate-a-void", "void", False, 2),
        (
            "tenant-a-preview",
            "tenant_a",
            "family-a",
            "candidate-a-preview",
            "submitted",
            True,
            2,
        ),
        (
            "tenant-a-old",
            "tenant_a",
            "family-a",
            "candidate-a-old",
            "submitted",
            False,
            31,
        ),
        (
            "tenant-b-current",
            "tenant_b",
            "family-b",
            "candidate-b-current",
            "submitted",
            False,
            1,
        ),
    ]
    with SessionLocal() as db:
        db.add_all(
            [
                SessionModel(
                    id=session_id,
                    tenant_id=tenant_id,
                    **session_instrument_columns(tenant_id),
                    task_family_id=task_family_id,
                    candidate_id=candidate_id,
                    status=status,
                    is_preview=is_preview,
                    policy={},
                    created_at=now - timedelta(days=age_days),
                    updated_at=now,
                )
                for (
                    session_id,
                    tenant_id,
                    task_family_id,
                    candidate_id,
                    status,
                    is_preview,
                    age_days,
                ) in session_rows
            ]
        )
        db.flush()
        db.add_all([
            ReportModel(session_id=sid, tenant_id=tenant, payload={"score_result": {"id": "synthetic-result"}},
                        created_at=now - timedelta(days=1), updated_at=now)
            for sid, tenant in (("tenant-a-current", "tenant_a"), ("tenant-a-preview", "tenant_a"),
                                ("tenant-b-current", "tenant_b"))
        ])
        db.commit()


def test_operator_fanout_reads_registry_tenants_under_delegated_principals(
    client,
    operator_headers,
    monkeypatch,
) -> None:
    from app.services import platform_operator_reads

    ensure_organization("tenant_b", slug="tenant-b", name="Tenant B")
    ensure_organization("tenant_a", slug="tenant-a", name="Tenant A")
    observed_principals: list[PrincipalContext] = []
    original_probe = platform_operator_reads.get_queue_runtime_probe

    def capture_probe(tenant_id: str):
        principal = get_current_principal()
        assert isinstance(principal, PrincipalContext)
        observed_principals.append(principal)
        return original_probe(tenant_id)

    monkeypatch.setattr(
        platform_operator_reads,
        "get_queue_runtime_probe",
        capture_probe,
    )

    response = client.get(
        "/v1/operator/organizations?limit=10",
        headers={**operator_headers, "X-Request-Id": "operator-fanout-1"},
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["total"] == 2
    assert payload["offset"] == 0
    assert payload["limit"] == 10
    assert [item["organization_id"] for item in payload["items"]] == [
        "tenant_a",
        "tenant_b",
    ]
    assert all(item["status"] == "available" for item in payload["items"])
    assert all(item["isolation_tier"] == "shared" for item in payload["items"])
    assert all(item["health"]["status"] == "ok" for item in payload["items"])
    assert all(
        item["usage"]
        == {
            "window_days": 30,
            "sessions": 0,
            "emails_sent": 0,
            "reports_available": 0,
        }
        for item in payload["items"]
    )
    assert {
        (principal.tenant_id, principal.user_id, principal.actor_type, principal.roles)
        for principal in observed_principals
    } == {
        ("tenant_a", "operator@cornell.edu", "staff", ()),
        ("tenant_b", "operator@cornell.edu", "staff", ()),
    }
    assert get_current_principal() is None

    rows = _operator_audit_rows()
    fanout_rows = [
        row
        for row in rows
        if row.action == "operator_tenant_health_usage_read"
    ]
    assert [(row.target_tenant_id, row.outcome) for row in fanout_rows] == [
        ("tenant_a", "success"),
        ("tenant_b", "success"),
    ]
    assert all(row.request_id == "operator-fanout-1" for row in fanout_rows)


def test_operator_fanout_scope_comes_from_registry_not_client_tenant_id(
    client,
    operator_headers,
) -> None:
    ensure_organization("tenant_b", slug="tenant-b", name="Tenant B")
    ensure_organization("tenant_a", slug="tenant-a", name="Tenant A")

    response = client.get(
        "/v1/operator/organizations?offset=1&limit=1&tenant_id=attacker-tenant",
        headers=operator_headers,
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["total"] == 2
    assert payload["offset"] == 1
    assert payload["limit"] == 1
    assert [item["organization_id"] for item in payload["items"]] == [
        "tenant_b"
    ]


def test_operator_fanout_reads_registered_isolated_tenant(
    client,
    operator_headers,
    tmp_path,
) -> None:
    tenant_id = "tenant_isolated"
    ensure_organization(tenant_id, slug="tenant-isolated", name="Tenant Isolated")
    _set_isolation_tier(tenant_id, "isolated_data")
    store.tenant_databases[tenant_id] = {
        "tenant_id": tenant_id,
        "connection_url": f"sqlite+pysqlite:///{tmp_path / 'isolated.db'}",
    }

    try:
        response = client.get(
            "/v1/operator/organizations",
            headers=operator_headers,
        )
    finally:
        clear_engine_cache()

    assert response.status_code == 200, response.text
    isolated = next(
        item
        for item in response.json()["items"]
        if item["organization_id"] == tenant_id
    )
    assert {key: value for key, value in isolated.items() if key not in {"allowed_email_domain", "created_at", "staff_count", "entered_count", "completed_count", "last_activity_at", "portal_activity_error", "assigned_scenario_count", "assigned_scenarios"}} == {
        "organization_id": tenant_id,
        "slug": "tenant-isolated",
        "name": "Tenant Isolated",
        "kind": "customer",
        "organization_status": "active",
        "isolation_tier": "isolated_data",
        "status": "available",
        "health": isolated["health"],
        "usage": {
            "window_days": 30,
            "sessions": 0,
            "emails_sent": 0,
            "reports_available": 0,
        },
        "error": None,
    }


def test_operator_fanout_reports_unregistered_isolated_tenant_as_error(
    client,
    operator_headers,
) -> None:
    tenant_id = "tenant_unregistered_isolated"
    ensure_organization(
        tenant_id,
        slug="tenant-unregistered-isolated",
        name="Tenant Unregistered Isolated",
    )
    _set_isolation_tier(tenant_id, "isolated_data")

    response = client.get(
        "/v1/operator/organizations",
        headers=operator_headers,
    )

    assert response.status_code == 200, response.text
    item = next(
        item
        for item in response.json()["items"]
        if item["organization_id"] == tenant_id
    )
    assert item["organization_id"] == tenant_id
    assert item["isolation_tier"] == "isolated_data"
    assert item["status"] == "error"
    assert item["health"] is None
    assert item["usage"] is None
    assert item["error"] == {
        "code": "tenant_routing_failed",
        "detail": "Tenant operational data is unavailable.",
    }


@pytest.mark.parametrize(("deploy_tier", "slug_matches", "id_matches"), [
    ("shared", True, True), ("dedicated", False, True), ("dedicated", True, False),
    ("dedicated", True, None), ("dedicated", None, True),
])
def test_operator_fanout_reports_dedicated_tenant_as_unavailable(
    client,
    operator_headers,
    monkeypatch,
    deploy_tier,
    slug_matches,
    id_matches,
) -> None:
    from app.core.config import get_settings

    tenant_id = "tenant_dedicated"
    ensure_organization(tenant_id, slug="tenant-dedicated", name="Tenant Dedicated")
    _set_isolation_tier(tenant_id, "dedicated")
    monkeypatch.setattr(get_settings(), "deploy_tier", deploy_tier)
    monkeypatch.setattr(get_settings(), "dedicated_tenant_slug", "tenant-dedicated" if slug_matches else "other-tenant" if slug_matches is False else None)
    monkeypatch.setattr(get_settings(), "dedicated_tenant_id", tenant_id if id_matches else "other-id" if id_matches is False else None)

    response = client.get(
        "/v1/operator/organizations",
        headers=operator_headers,
    )

    assert response.status_code == 200, response.text
    item = next(
        item
        for item in response.json()["items"]
        if item["organization_id"] == tenant_id
    )
    assert item["organization_id"] == tenant_id
    assert item["isolation_tier"] == "dedicated"
    assert item["status"] == "unavailable"
    assert item["health"] is None
    assert item["usage"] is None
    assert item["error"] == {
        "code": "dedicated_tenant_unavailable",
        "detail": "Dedicated deployments are not reachable from this control plane.",
    }
    fanout_rows = [
        row
        for row in _operator_audit_rows()
        if row.action == "operator_tenant_health_usage_read"
        and row.target_tenant_id == tenant_id
    ]
    assert [(row.target_tenant_id, row.outcome) for row in fanout_rows] == [
        (tenant_id, "unavailable"),
    ]


def _seed_attempt(db, participant, *, entered, completed=None, trusted=True):
    session_id = str(uuid4())
    db.add(SessionModel(
        id=session_id, tenant_id=participant.organization_id, task_family_id=participant.task_family_id,
        **session_instrument_columns(participant.organization_id),
        candidate_id=participant.launch_metadata["candidate_id"], status="submitted" if completed else "active",
        policy={}, created_at=entered, updated_at=completed or entered,
    ))
    db.flush()
    participant.session_id = session_id
    participant.submitted_at = completed
    db.add(EventLogModel(
        id=str(uuid4()), tenant_id=participant.organization_id, session_id=session_id,
        event_type="session_started", payload={}, created_at=entered, occurred_at=entered - timedelta(days=1),
        schema_version="0.3.0", stream_position=1, actor="system" if trusted else "candidate",
        producer="session_lifecycle" if trusted else "session_ingest",
        trust_class="server_authoritative" if trusted else "client_asserted", producer_event_id=str(uuid4()),
    ))
    return session_id


def _participant(db, run, *, group=None, index=None, source="study"):
    participant_id = str(uuid4())
    participant = AssessmentParticipantModel(
        id=participant_id, organization_id=run.organization_id, run_id=run.id,
        task_family_id=run.task_family_id, participant_label="Private participant",
        participant_email="private@example.invalid", launch_token_hash=uuid4().hex * 2,
        launch_metadata={"candidate_id": participant_id, "external_ref": {"source": source}},
        attempt_group_id=group, attempt_index=index,
    )
    db.add(participant)
    return participant


def test_operator_reads_own_dedicated_study_and_tryout_participants(
    client, operator_headers, monkeypatch,
) -> None:
    from app.core.config import get_settings

    tenant_id = "org_example-study-aug"
    slug = "example-study-aug"
    ensure_dedicated_organization(tenant_id, slug=slug, name="Pilot")
    family_id = ensure_task_family(uuid4(), tenant_id=tenant_id)
    monkeypatch.setattr(get_settings(), "deploy_tier", "dedicated")
    monkeypatch.setattr(get_settings(), "dedicated_tenant_slug", slug)
    monkeypatch.setattr(get_settings(), "dedicated_tenant_id", tenant_id)
    now = datetime.now(timezone.utc)
    completed = now - timedelta(minutes=10)
    with SessionLocal.begin() as db:
        study = AssessmentRunModel(id=str(uuid4()), organization_id=tenant_id, task_family_id=family_id,
            title="Study", status="active", panel_study=True, attempt_keys=["baseline", "transfer"])
        tryout = AssessmentRunModel(id=str(uuid4()), organization_id=tenant_id, task_family_id=family_id,
            title="Tryout", status="active", attempt_keys=["baseline"])
        db.add_all([study, tryout])
        db.flush()
        group = str(uuid4())
        first = _participant(db, study, group=group, index=1)
        second = _participant(db, study, group=group, index=2)
        visitor = _participant(db, tryout, source="open")
        session_ids = {
            _seed_attempt(db, first, entered=now - timedelta(minutes=50), completed=now - timedelta(minutes=40)),
            _seed_attempt(db, second, entered=now - timedelta(minutes=30), completed=completed),
            _seed_attempt(db, visitor, entered=now - timedelta(minutes=20)),
        }
        assert db.scalar(select(EmployeeLinkModel).where(EmployeeLinkModel.tenant_id == tenant_id)) is None

    path = f"/v1/operator/organizations/{tenant_id}"
    listed = client.get("/v1/operator/organizations", headers=operator_headers)
    detail = client.get(path, headers=operator_headers)
    activity = client.get(path + "/activity", headers=operator_headers)
    assert listed.status_code == detail.status_code == activity.status_code == 200
    listed_org = next(item for item in listed.json()["items"] if item["organization_id"] == tenant_id)
    for item in (listed_org, detail.json()):
        assert item["status"] == "available", item
        assert item["isolation_tier"] == "dedicated"
        assert item["staff_count"] == 0
        assert item["entered_count"] == 2
        assert item["completed_count"] == 1
        assert datetime.fromisoformat(item["last_activity_at"]) == completed
        assert item["assigned_scenario_count"] == 0
        assert item["assigned_scenarios"] == []
        assert item["health"]["status"] == "ok"
        assert item["usage"] == {"window_days": 30, "sessions": 3, "emails_sent": 0, "reports_available": 0}
        assert item["error"] is item["portal_activity_error"] is None
    payload = activity.json()
    assert payload["status"] == "available", payload
    assert payload["error"] is None
    assert payload["activity"]["active_cases"] == 1
    assert payload["activity"]["awaiting_review"] == 0
    assert payload["activity"]["in_flight_jobs"] == 0
    assert payload["activity"]["scored_session_count"] == 0
    assert {row["id"] for row in payload["activity"]["recent_sessions"]} == session_ids
    for response in (listed, detail, activity):
        assert "candidate_id" not in response.text
        assert "candidate_label" not in response.text
        assert "private@example.invalid" not in response.text
    assert get_current_principal() is None


def test_ops_counts_link_and_tryout_participants_but_employer_roster_stays_link_only(
    client, operator_headers, employee_assignment,
):
    org, assignment = employee_assignment
    uploaded = upload_employees(client, operator_headers, org, assignment["scenario_id"])
    assert uploaded.status_code == 201, uploaded.text
    now = datetime.now(timezone.utc)
    with SessionLocal.begin() as db:
        linked = db.scalar(select(AssessmentParticipantModel).where(
            AssessmentParticipantModel.organization_id == org["organization_id"],
        ))
        run = db.get(AssessmentRunModel, linked.run_id)
        visitor = _participant(db, run, source="open")
        _seed_attempt(db, linked, entered=now - timedelta(minutes=40), completed=now - timedelta(minutes=30))
        _seed_attempt(db, visitor, entered=now - timedelta(minutes=20), completed=now - timedelta(minutes=10))
    path = f"/v1/operator/organizations/{org['organization_id']}"
    ops = client.get(path, headers=operator_headers)
    assert ops.status_code == 200, ops.text
    assert ops.json()["status"] == "available", ops.text
    assert ops.json()["entered_count"] == ops.json()["completed_count"] == 2
    assert datetime.fromisoformat(ops.json()["last_activity_at"]) == now - timedelta(minutes=10)
    dashboard = client.get(path + "/portal-view/dashboard?group=all", headers=operator_headers)
    assert dashboard.status_code == 200, dashboard.text
    assert dashboard.json()["totals"]["invited"] == 1
    assert dashboard.json()["totals"]["entered_all_time"] == dashboard.json()["totals"]["completed_all_time"] == 1


def test_ops_counts_require_trusted_entry_and_all_eligible_attempts(client, operator_headers):
    family_id = ensure_task_family(uuid4())
    now = datetime.now(timezone.utc)
    first_entry = now - timedelta(hours=2)
    with SessionLocal.begin() as db:
        run = AssessmentRunModel(id=str(uuid4()), organization_id="tenant_a", task_family_id=family_id,
            title="Study", status="active", attempt_keys=["baseline", "transfer"])
        excluded_run = AssessmentRunModel(id=str(uuid4()), organization_id="tenant_a", task_family_id=family_id,
            title="Tryout", status="active", attempt_keys=["baseline"])
        db.add_all([run, excluded_run])
        db.flush()
        # A submitted baseline alone does not complete a two-attempt participant.
        root = _participant(db, run, group=str(uuid4()), index=1)
        _seed_attempt(db, root, entered=first_entry, completed=now - timedelta(hours=1))
        for exclusion in ("participant_preview", "revoked", "session_preview", "void", "untrusted"):
            row = _participant(db, excluded_run)
            session_id = _seed_attempt(db, row, entered=now, completed=None if exclusion == "untrusted" else now,
                trusted=exclusion != "untrusted")
            if exclusion == "participant_preview":
                row.is_preview = True
            elif exclusion == "revoked":
                row.revoked_at = now
            elif exclusion == "session_preview":
                db.get(SessionModel, session_id).is_preview = True
            elif exclusion == "void":
                db.get(SessionModel, session_id).status = "void"
    response = client.get("/v1/operator/organizations/tenant_a", headers=operator_headers)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "available", response.text
    assert response.json()["entered_count"] == 1
    assert response.json()["completed_count"] == 0
    assert datetime.fromisoformat(response.json()["last_activity_at"]) == first_entry


def test_operator_fanout_keeps_explicit_tenant_error_without_misattribution_and_cleans_principal(
    client,
    operator_headers,
    monkeypatch,
) -> None:
    from app.services import platform_operator_reads

    ensure_organization("tenant_a", slug="tenant-a", name="Tenant A")
    ensure_organization("tenant_b", slug="tenant-b", name="Tenant B")
    original_probe = platform_operator_reads.get_queue_runtime_probe

    def fail_tenant_b(tenant_id: str):
        if tenant_id == "tenant_b":
            principal = get_current_principal()
            assert isinstance(principal, PrincipalContext)
            assert principal.tenant_id == "tenant_b"
            raise RuntimeError("secret connection_url should not leak")
        return original_probe(tenant_id)

    monkeypatch.setattr(
        platform_operator_reads,
        "get_queue_runtime_probe",
        fail_tenant_b,
    )

    response = client.get(
        "/v1/operator/organizations",
        headers=operator_headers,
    )

    assert response.status_code == 200, response.text
    by_tenant = {
        item["organization_id"]: item for item in response.json()["items"]
    }
    assert by_tenant["tenant_a"]["status"] == "available"
    assert by_tenant["tenant_b"]["status"] == "error"
    assert by_tenant["tenant_b"]["health"] is None
    assert by_tenant["tenant_b"]["usage"] is None
    assert by_tenant["tenant_b"]["error"] == {
        "code": "tenant_read_failed",
        "detail": "Tenant operational data is unavailable.",
    }
    assert "connection_url" not in response.text
    assert get_current_principal() is None

    fanout_rows = [
        row
        for row in _operator_audit_rows()
        if row.action == "operator_tenant_health_usage_read"
    ]
    assert [(row.target_tenant_id, row.outcome) for row in fanout_rows] == [
        ("tenant_a", "success"),
        ("tenant_b", "error"),
    ]


def test_delegated_principal_restores_operator_context_after_tenant_exception(
    client,
    monkeypatch,
) -> None:
    from app.services import platform_operator_reads

    ensure_organization("tenant_a", slug="tenant-a", name="Tenant A")

    def fail_probe(_tenant_id: str):
        raise RuntimeError("probe failed")

    monkeypatch.setattr(
        platform_operator_reads,
        "get_queue_runtime_probe",
        fail_probe,
    )
    operator = PlatformOperatorContext(subject="operator_1")

    with with_principal(operator):
        response = platform_operator_reads.fan_out_operator_tenant_reads(
            operator=operator,
            offset=0,
            limit=100,
        )
        assert response.items[0].status == "error"
        assert get_current_principal() is operator


def test_operator_usage_read_is_30_day_tenant_scoped_and_excludes_void_preview(
    client,
) -> None:
    from app.services.platform_operator_reads import read_operator_tenant_usage

    now = datetime.now(timezone.utc)
    _seed_usage_sessions(now=now)

    with with_principal(
        PrincipalContext(
            tenant_id="tenant_a",
            user_id="operator_1",
            actor_type="staff",
        )
    ):
        usage = read_operator_tenant_usage("tenant_a", now=now)

    assert usage.model_dump() == {
        "window_days": 30,
        "sessions": 1,
        "emails_sent": 0,
        "reports_available": 1,
    }


def test_tenant_admin_cannot_read_operator_fanout(
    client,
    admin_headers,
) -> None:
    response = client.get(
        "/v1/operator/organizations",
        headers=admin_headers,
    )

    assert response.status_code == 403


def test_operator_organization_drilldown_reads_health_usage_and_writes_ledger(
    client,
    operator_headers,
) -> None:
    response = client.get(
        "/v1/operator/organizations/tenant_a",
        headers={**operator_headers, "X-Request-Id": "operator-detail-1"},
    )

    assert response.status_code == 200, response.text
    assert {key: value for key, value in response.json().items() if key not in {"allowed_email_domain", "created_at", "staff_count", "entered_count", "completed_count", "last_activity_at", "portal_activity_error", "assigned_scenario_count", "assigned_scenarios"}} == {
        "organization_id": "tenant_a",
        "slug": "tenant-a",
        "name": "Tenant A",
        "kind": "customer",
        "organization_status": "active",
        "isolation_tier": "shared",
        "status": "available",
        "health": response.json()["health"],
        "usage": {
            "window_days": 30,
            "sessions": 0,
            "emails_sent": 0,
            "reports_available": 0,
        },
        "error": None,
    }
    assert response.json()["health"]["status"] == "ok"
    rows = [
        row
        for row in _operator_audit_rows()
        if row.action == "operator_organization_health_usage_read"
    ]
    assert [(row.target_tenant_id, row.outcome, row.request_id) for row in rows] == [
        ("tenant_a", "success", "operator-detail-1"),
    ]


def test_operator_organization_activity_projects_existing_dashboard_without_candidate_identity(
    client,
    operator_headers,
    monkeypatch,
) -> None:
    from uuid import uuid4

    from app.core.principal_context import PrincipalContext, get_current_principal
    from app.schemas.contracts import EmployerDashboardResponse, EmployerRecentSession
    from app.services import platform_operator_reads

    session_id = uuid4()

    def dashboard(tenant_id: str) -> EmployerDashboardResponse:
        principal = get_current_principal()
        assert isinstance(principal, PrincipalContext)
        assert (principal.tenant_id, principal.user_id, principal.actor_type) == (
            "tenant_a",
            "operator@cornell.edu",
            "staff",
        )
        assert tenant_id == "tenant_a"
        return EmployerDashboardResponse(
            active_cases=3,
            awaiting_review=2,
            in_flight_jobs=1,
            scored_session_count=4,
            recent_sessions=[
                EmployerRecentSession(
                    id=session_id,
                    candidate_id="candidate-secret-id",
                    candidate_label="Candidate Secret Name",
                    status="submitted",
                    review_status="awaiting_review",
                    last_scored_at=None,
                    created_at=datetime(2026, 8, 12, tzinfo=timezone.utc),
                )
            ],
        )

    monkeypatch.setattr(platform_operator_reads.employer_read_models, "dashboard", dashboard)

    response = client.get(
        "/v1/operator/organizations/tenant_a/activity",
        headers={**operator_headers, "X-Request-Id": "operator-activity-1"},
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "organization_id": "tenant_a",
        "status": "available",
        "activity": {
            "active_cases": 3,
            "awaiting_review": 2,
            "in_flight_jobs": 1,
            "scored_session_count": 4,
            "recent_sessions": [{
                "id": str(session_id), "status": "submitted", "review_status": "awaiting_review",
                "last_scored_at": None, "created_at": "2026-08-12T00:00:00Z", "score_status": None,
            }],
        },
        "error": None,
    }
    assert "candidate-secret-id" not in response.text
    assert "Candidate Secret Name" not in response.text
    assert get_current_principal() is None
    rows = [
        row
        for row in _operator_audit_rows()
        if row.action == "operator_organization_activity_read"
    ]
    assert [(row.target_tenant_id, row.outcome, row.request_id) for row in rows] == [
        ("tenant_a", "success", "operator-activity-1"),
    ]


@pytest.mark.parametrize(
    ("path", "action"),
    [
        (
            "/v1/operator/organizations/tenant_missing",
            "operator_organization_health_usage_read",
        ),
        (
            "/v1/operator/organizations/tenant_missing/activity",
            "operator_organization_activity_read",
        ),
    ],
)
def test_operator_drilldown_missing_organization_is_sanitized_and_audited(
    client,
    operator_headers,
    path: str,
    action: str,
) -> None:
    response = client.get(path, headers=operator_headers)

    assert response.status_code == 404
    assert response.json()["detail"] == "Organization not found."
    assert response.json()["error_code"] == "not_found"
    assert response.json()["error_detail"] == "Organization not found."
    assert response.json()["request_id"]
    assert "tenant_missing" not in response.text
    rows = [row for row in _operator_audit_rows() if row.action == action]
    assert [(row.target_tenant_id, row.outcome) for row in rows] == [
        ("tenant_missing", "error"),
    ]


@pytest.mark.parametrize(("deploy_tier", "slug_matches", "id_matches"), [
    ("shared", True, True), ("dedicated", False, True), ("dedicated", True, False),
    ("dedicated", True, None), ("dedicated", None, True),
])
@pytest.mark.parametrize(
    ("path", "activity_key"),
    [
        ("/v1/operator/organizations/tenant_dedicated_detail", "health"),
        (
            "/v1/operator/organizations/tenant_dedicated_detail/activity",
            "activity",
        ),
    ],
)
def test_operator_drilldown_reports_dedicated_tenant_as_unavailable(
    client,
    operator_headers,
    monkeypatch,
    deploy_tier,
    slug_matches,
    id_matches,
    path: str,
    activity_key: str,
) -> None:
    from app.core.config import get_settings

    tenant_id = "tenant_dedicated_detail"
    ensure_organization(tenant_id, slug="tenant-dedicated-detail", name="Tenant Dedicated")
    _set_isolation_tier(tenant_id, "dedicated")
    monkeypatch.setattr(get_settings(), "deploy_tier", deploy_tier)
    monkeypatch.setattr(get_settings(), "dedicated_tenant_slug", "tenant-dedicated-detail" if slug_matches else "other-tenant" if slug_matches is False else None)
    monkeypatch.setattr(get_settings(), "dedicated_tenant_id", tenant_id if id_matches else "other-id" if id_matches is False else None)

    response = client.get(path, headers=operator_headers)

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["organization_id"] == tenant_id
    assert payload["status"] == "unavailable"
    assert payload[activity_key] is None
    assert payload["error"] == {
        "code": "dedicated_tenant_unavailable",
        "detail": "Dedicated deployments are not reachable from this control plane.",
    }


@pytest.mark.parametrize("surface", ["health_usage", "activity"])
def test_operator_drilldown_cleans_delegated_principal_and_returns_explicit_error(
    client,
    operator_headers,
    monkeypatch,
    surface: str,
) -> None:
    from app.core.principal_context import get_current_principal
    from app.services import platform_operator_reads

    if surface == "health_usage":
        monkeypatch.setattr(
            platform_operator_reads,
            "get_queue_runtime_probe",
            lambda _tenant_id: (_ for _ in ()).throw(
                RuntimeError("secret health failure")
            ),
        )
        path = "/v1/operator/organizations/tenant_a"
        unavailable_key = "health"
    else:
        monkeypatch.setattr(
            platform_operator_reads.employer_read_models,
            "dashboard",
            lambda _tenant_id: (_ for _ in ()).throw(
                RuntimeError("secret activity failure")
            ),
        )
        path = "/v1/operator/organizations/tenant_a/activity"
        unavailable_key = "activity"

    response = client.get(path, headers=operator_headers)

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "error"
    assert response.json()[unavailable_key] is None
    assert response.json()["error"] == {
        "code": "tenant_read_failed",
        "detail": "Tenant operational data is unavailable.",
    }
    assert "secret" not in response.text
    assert get_current_principal() is None


@pytest.mark.parametrize(
    "path",
    [
        "/v1/operator/organizations/tenant_a",
        "/v1/operator/organizations/tenant_a/activity",
    ],
)
def test_tenant_admin_cannot_read_operator_drilldown(
    client,
    admin_headers,
    path: str,
) -> None:
    assert client.get(path, headers=admin_headers).status_code == 403


@pytest.mark.parametrize(
    ("method", "path"),
    [
        (method, path)
        for path in (
            "/v1/operator/organizations/tenant_a",
            "/v1/operator/organizations/tenant_a/activity",
        )
        for method in ("post", "put", "patch", "delete")
        # PATCH on the organization is the edit route (test_ws23_organizations).
        if (method, path) != ("patch", "/v1/operator/organizations/tenant_a")
    ],
)
def test_operator_drilldown_read_models_have_no_mutation_routes(
    client,
    operator_headers,
    method: str,
    path: str,
) -> None:
    response = client.request(
        method.upper(),
        path,
        headers=operator_headers,
        json={"status": "mutated"},
    )

    assert response.status_code == 405
