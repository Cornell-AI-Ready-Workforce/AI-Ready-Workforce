"""Exercise the real PostgreSQL bind limit with distinct invitation and attempt keys."""

from sqlalchemy import text

from app.db.session import SessionLocal
from app.services import org_dashboard
from test_ws23_organizations import create_org
from test_ws23_employee_links import employee_assignment as employee_assignment, upload_employees
from test_ws23_scenarios import scenario_library as scenario_library


def test_dashboard_with_33000_invited_people(client, operator_headers, employee_assignment):
    org, assignment = employee_assignment
    response = upload_employees(client, operator_headers, org, assignment["scenario_id"])
    assert response.status_code == 201
    tenant = org["organization_id"]
    with SessionLocal.begin() as db:
        _fill_batch(db, tenant, response.json()["id"], 33000)
        db.execute(text("ANALYZE assessment_participants, employee_links"))
    with SessionLocal() as db:
        report = org_dashboard.read_dashboard(db, tenant, range_days=7)
    assert report.totals.invited == 33000
    assert report.status.not_started == 33000


def _fill_batch(db, tenant, batch, count):
    source = db.scalar(text("SELECT participant_id FROM employee_links WHERE batch_id = :batch"),
                       {"batch": batch})
    for first in range(2, count + 1, 1000):
        db.execute(text("""
            WITH invitations AS (
                INSERT INTO assessment_participants (
                    id, tenant_id, run_id, task_family_id, is_preview, participant_label,
                    participant_email, launch_token_hash, launch_metadata, attempt_group_id,
                    attempt_index, attempt_role, created_at, updated_at
                )
                SELECT gen_random_uuid(), tenant_id, run_id, task_family_id, false, 'Synthetic',
                       'invitation-' || n || '@example.test', md5(tenant_id || n::text), '{}', gen_random_uuid(),
                       1, attempt_role, now(), now()
                FROM assessment_participants
                CROSS JOIN generate_series(CAST(:first AS integer), CAST(:last AS integer)) n
                WHERE tenant_id = :tenant AND id = :source
                RETURNING id, tenant_id, participant_email
            )
            INSERT INTO employee_links (participant_id, tenant_id, batch_id, email, row_number)
            SELECT id, tenant_id, :batch, participant_email, :first - 1 + row_number() OVER ()
            FROM invitations
        """), {"tenant": tenant, "source": source, "batch": batch,
               "first": first, "last": min(first + 999, count)})


def _start_sessions(db, tenant):
    db.execute(text("""
        WITH started AS (
            INSERT INTO sessions (
                id, tenant_id, task_family_id, candidate_id, status, is_preview, policy, config_snapshot,
                instrument_snapshot, instrument_case_id, instrument_case_title, instrument_assessment_format,
                created_at, updated_at
            )
            SELECT gen_random_uuid(), tenant_id, task_family_id, id, 'active', false, '{}', '{}',
                   '{}', gen_random_uuid(), 'Seed', 'analysis_simulation', now(), now()
            FROM assessment_participants WHERE tenant_id = :tenant
            RETURNING id, tenant_id, candidate_id
        ), linked AS (
            UPDATE assessment_participants p SET session_id = s.id
            FROM started s WHERE p.tenant_id = s.tenant_id AND p.id = s.candidate_id
            RETURNING p.tenant_id, p.session_id
        )
        INSERT INTO event_logs (
            id, tenant_id, session_id, event_type, payload, created_at, stream_position, occurred_at,
            schema_version, actor, producer, trust_class, producer_event_id
        )
        SELECT gen_random_uuid(), tenant_id, session_id, 'session_started', '{}', now(), 1, now(),
               '0.3.0', 'system', 'session_lifecycle', 'server_authoritative', gen_random_uuid()
        FROM linked
    """), {"tenant": tenant})


def test_dashboard_before_statistics_include_new_organization(client, operator_headers, employee_assignment):
    first, assignment = employee_assignment
    scenario = assignment["scenario_id"]
    batch = upload_employees(client, operator_headers, first, scenario)
    assert batch.status_code == 201
    with SessionLocal.begin() as db:
        _fill_batch(db, first["organization_id"], batch.json()["id"], 3000)
        _start_sessions(db, first["organization_id"])
        db.execute(text("ANALYZE assessment_participants, employee_links, employee_upload_batches, sessions, event_logs"))

    second = create_org(client, operator_headers, slug="second", domain="second.example")
    tenant = second["organization_id"]
    response = client.post(
        f"/v1/operator/organizations/{tenant}/scenarios",
        headers={**operator_headers, "Idempotency-Key": "second-assignment"}, json={"scenario_id": scenario},
    )
    assert response.status_code == 201
    other = upload_employees(client, operator_headers, second, scenario, b"email\na@second.example\n")
    assert other.status_code == 201
    arrivals = 250
    # Measure this transaction's work so other test lanes cannot affect the result.
    participant_reads = text("""
        SELECT seq_tup_read + idx_tup_fetch FROM pg_stat_xact_user_tables
        WHERE relid = 'assessment_participants'::regclass
    """)
    # Read in the insert transaction so automatic analysis cannot see the new population.
    with SessionLocal.begin() as db:
        _fill_batch(db, tenant, other.json()["id"], arrivals)
        _start_sessions(db, tenant)
        before = db.scalar(participant_reads)
        report = org_dashboard.read_dashboard(db, tenant, range_days=7)
        # The reader needs a few participant reads for each arrival.
        assert db.scalar(participant_reads) - before < arrivals * 10
    assert report.totals.invited == report.totals.entered == report.status.in_progress == arrivals
    assert report.status.not_started == report.hero_completed == 0
    assert sum(day.entered for day in report.daily) == arrivals
