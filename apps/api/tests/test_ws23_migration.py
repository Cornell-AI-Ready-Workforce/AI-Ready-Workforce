from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, inspect, text


@pytest.mark.parametrize("populated", [True, False])
def test_baseline_upgrade_preserves_rows_and_downgrade_requires_empty_ws23(client, populated):
    from app.db.session import engine

    database = "ws23_migration_" + uuid4().hex[:12]
    owner = create_engine(engine.url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    api_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(api_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(api_dir / "alembic"))
    url = engine.url.set(database=database)
    cfg.attributes["database_url_override"] = url.render_as_string(hide_password=False)
    db_engine = create_engine(url)
    try:
        with owner.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{database}"'))
        command.upgrade(cfg, "20260811_0001")
        if not populated:
            command.upgrade(cfg, "head")
            command.downgrade(cfg, "20260811_0001")
            schema = inspect(db_engine)
            assert not schema.has_table("staff_setup_tokens")
            assert "password_hash" not in {column["name"] for column in schema.get_columns("memberships")}
            assert "portal_features" not in {column["name"] for column in schema.get_columns("tenant_configs")}
            with db_engine.connect() as conn:
                assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "20260811_0001"
            return
        with db_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO organizations (id,slug,name,kind,created_at,updated_at) VALUES ('old','old','Old','customer',now(),now())"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO tenant_configs (tenant_id,config_version,schema_version,status,isolation_tier,data_residency,branding,ai_policy,review_policy,sso_config,integration_config,created_at,updated_at) VALUES ('old',1,'v1','active','shared','us','{}','{}','{}','{}','{}',now(),now())"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO memberships (id,tenant_id,user_id,role,is_active,created_at,updated_at) VALUES ('old-member','old','old-user','admin',true,now(),now())"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO org_invites (id,tenant_id,email,role,status,invite_token_hash,created_at,updated_at,expires_at) VALUES ('old-token','old','old@example.test','admin','pending',repeat('a',64),now(),now(),now()+interval '7 days')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO audit_logs (id,tenant_id,actor_role,action,resource_type,resource_id,metadata,prev_hash,entry_hash,created_at) VALUES ('old-audit','old','admin','old','old','old','{}','GENESIS',repeat('b',64),now())"
                )
            )
            from app.models.instruments import (
                CaseSpecModel,
                TaskFamilyModel,
            )
            from app.models.assessments import (
                AssessmentRunModel,
                AssessmentParticipantModel,
            )
            from datetime import datetime, timezone

            now = datetime.now(timezone.utc)
            conn.execute(
                CaseSpecModel.__table__.insert().values(
                    id="old-case",
                    tenant_id="old",
                    title="Old",
                    scenario="Study",
                    artifacts=[],
                    metrics=[],
                    allowed_tools=[],
                    simulator_block_ids=[],
                    simulator_tool_ids=[],
                    status="published",
                    version="v1",
                    datasets=[],
                    parts=[],
                    blueprint_summary={},
                    blueprint_validation={},
                    created_at=now,
                    updated_at=now,
                )
            )
            conn.execute(
                TaskFamilyModel.__table__.insert().values(
                    id="old-family",
                    tenant_id="old",
                    case_id="old-case",
                    variants=[],
                    rubric_id="r",
                    status="published",
                    generation_diagnostics={},
                    scoring_config={},
                )
            )
            conn.execute(
                AssessmentRunModel.__table__.insert().values(
                    id="old-run",
                    tenant_id="old",
                    task_family_id="old-family",
                    title="Study",
                    status="active",
                    panel_study=True,
                )
            )
            conn.execute(
                AssessmentParticipantModel.__table__.insert().values(
                    id="old-participant",
                    tenant_id="old",
                    run_id="old-run",
                    task_family_id="old-family",
                    participant_label="Study",
                    participant_email="study@example.test",
                    launch_token_hash="c" * 64,
                )
            )
            snapshots = {
                table: conn.execute(text(f"SELECT row_to_json(t) FROM {table} t")).scalars().all()
                for table in ("org_invites", "assessment_runs", "assessment_participants", "audit_logs")
            }
        command.upgrade(cfg, "head")
        with db_engine.begin() as conn:
            for table, rows in snapshots.items():
                current = conn.execute(text(f"SELECT row_to_json(t) FROM {table} t")).scalars().all()
                if table == "assessment_participants":
                    for row in current:
                        assert row.pop("study_entry_participant_id") is None
                assert current == rows
            features = conn.scalar(text("SELECT portal_features FROM tenant_configs WHERE tenant_id='old'"))
            assert len(features) == 14 and "ops" in features
            assert conn.scalar(text("SELECT is_scenario_library FROM organizations WHERE id='old'")) is False
            assert conn.scalar(text("SELECT count(*) FROM employee_links")) == 0
            assert conn.execute(
                text("SELECT staff_auth_mode,allowed_email_domain FROM organizations WHERE id='old'")
            ).one() == ("sso", None)
            assert conn.execute(
                text("SELECT password_hash,auth_version FROM memberships WHERE id='old-member'")
            ).one() == (None, 0)
            conn.execute(
                text(
                    "INSERT INTO staff_setup_tokens (id,tenant_id,membership_id,token_hash,created_by,created_by_actor_type,created_at,expires_at) VALUES ('new','old','old-member',repeat('d',64),'operator','operator',now(),now()+interval '7 days')"
                )
            )
        with pytest.raises(RuntimeError, match="Refusing to discard populated WS23"):
            command.downgrade(cfg, "20260811_0001")
    finally:
        db_engine.dispose()
        with owner.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))
        owner.dispose()


def test_setup_token_export_and_migration_include_membership_parent(client, operator_headers, tmp_path):
    from test_ws23_organizations import create_org
    from test_ws23_staff_auth import add_staff
    from app.core.principal_context import PrincipalContext, with_principal
    from app.core.security import UserContext
    from app.services.tenant_export import export_tenant
    from app.services.tenant_migration import migrate_tenant_to_isolated
    from app.db.router import clear_engine_cache

    org = create_org(client, operator_headers)
    link = add_staff(client, operator_headers, org)
    tenant_id = org["organization_id"]
    assert export_tenant(tenant_id)["tables"]["staff_setup_tokens"]["count"] == 1
    target = f"sqlite+pysqlite:///{tmp_path / 'isolated.db'}"
    user = UserContext(role="admin", user_id="migration", organization_id=tenant_id, org_slug=org["slug"])
    try:
        with with_principal(
            PrincipalContext(tenant_id=tenant_id, user_id="migration", actor_type="staff", roles=("admin",))
        ):
            result = migrate_tenant_to_isolated(user, connection_url=target)
        assert result["tables"]["staff_setup_tokens"]["inserted"] == 1
        destination = create_engine(target)
        try:
            with destination.connect() as db:
                assert db.scalar(text("SELECT membership_id FROM staff_setup_tokens")) == link["membership_id"]
                assert db.scalar(text("SELECT id FROM memberships")) == link["membership_id"]
        finally:
            destination.dispose()
        # Identity stays shared; setup-token status must come from the data plane.
        from app.db.session import SessionLocal
        from app.models.identity import MembershipModel, StaffSetupTokenModel
        from datetime import datetime, timezone

        with SessionLocal.begin() as db:
            db.get(MembershipModel, link["membership_id"]).role = "org_staff"
            db.query(StaffSetupTokenModel).filter_by(tenant_id=tenant_id).update(
                {"revoked_at": datetime.now(timezone.utc)}
            )
        response = client.get(f"/v1/operator/organizations/{tenant_id}/staff", headers=operator_headers)
        assert response.status_code == 200, response.text
        assert response.json()["items"][0]["role"] == "org_staff"
        assert response.json()["items"][0]["status"] == "pending"
    finally:
        clear_engine_cache()


from test_ws23_scenarios import scenario_library as scenario_library
from test_ws23_employee_links import employee_assignment as employee_assignment, upload_employees


def test_employee_assignment_and_upload_migrate_without_library_parents(client, operator_headers, employee_assignment, tmp_path):
    from app.core.principal_context import PrincipalContext, with_principal
    from app.core.security import UserContext
    from app.services.tenant_migration import migrate_tenant_to_isolated
    from app.db.router import clear_engine_cache

    org, assignment = employee_assignment
    batch = upload_employees(client, operator_headers, org, assignment['scenario_id'], b'a@acme.example\na@acme.example\nb@foreign.example\n').json()
    # Exercise the corrective migration on populated 0002 rows, not just fresh DDL.
    from app.db.session import engine
    api_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(api_dir / 'alembic.ini'))
    cfg.set_main_option('script_location', str(api_dir / 'alembic'))
    cfg.attributes['database_url_override'] = engine.url.render_as_string(hide_password=False)
    # This older-migration probe needs reconstructible backfill provenance, not a new copy's creation history.
    with engine.begin() as conn:
        conn.execute(text('''UPDATE scenario_copies c SET created_at=a.assigned_at
            FROM scenario_assignments a WHERE c.tenant_id=a.tenant_id AND c.assignment_id=a.id'''))
    command.downgrade(cfg, '20260930_0002_employee_links')
    for table in ('scenario_assignments', 'employee_upload_batches'):
        assert any(fk['referred_table'] == 'scenario_registrations' for fk in inspect(engine).get_foreign_keys(table))
    command.upgrade(cfg, 'head')
    for table in ('scenario_assignments', 'employee_upload_batches'):
        assert all(fk['referred_table'] != 'scenario_registrations' for fk in inspect(engine).get_foreign_keys(table))
    tenant_id = org['organization_id']
    target = f"sqlite+pysqlite:///{tmp_path / 'employee-isolated.db'}"
    user = UserContext(role='admin', user_id='migration', organization_id=tenant_id, org_slug=org['slug'])
    try:
        with with_principal(PrincipalContext(tenant_id=tenant_id, user_id='migration', actor_type='staff', roles=('admin',))):
            result = migrate_tenant_to_isolated(user, connection_url=target)
        assert result['tables']['employee_links']['inserted'] == 1
        destination = create_engine(target)
        try:
            with destination.connect() as db:
                assert db.scalar(text('SELECT scenario_id FROM scenario_assignments')) == assignment['scenario_id']
                assert db.scalar(text('SELECT id FROM employee_upload_batches')) == batch['id']
                assert db.execute(text('SELECT skipped_duplicate_count,skipped_other_domain_count FROM employee_upload_batches')).one() == (1, 1)
                assert db.scalar(text('SELECT count(*) FROM scenario_registrations')) == 0
                assert db.scalar(text('SELECT run_id FROM assessment_participants')) == assignment['run_id']
                assert db.execute(text('PRAGMA foreign_key_check')).all() == []
        finally:
            destination.dispose()
        from app.db.session import SessionLocal
        from app.models.assessments import ScenarioAssignmentModel, EmployeeUploadBatchModel

        with SessionLocal.begin() as db:
            db.get(ScenarioAssignmentModel, assignment['id']).scenario_name = 'Stale shared copy'
            db.get(EmployeeUploadBatchModel, batch['id']).links_issued = 999
        path = f"/v1/operator/organizations/{tenant_id}"
        assigned = client.get(path + '/scenarios', headers=operator_headers)
        uploads = client.get(path + '/employee-uploads', headers=operator_headers)
        options = client.get(path + '/scenario-options', headers=operator_headers)
        assert assigned.status_code == uploads.status_code == options.status_code == 200
        assert assigned.json()['items'][0]['scenario_name'] == assignment['scenario_name']
        assert uploads.json()['items'][0]['links_issued'] == 1
        assert options.json()['items'][0]['organizations'][0]['links_issued'] == 1
    finally:
        clear_engine_cache()
