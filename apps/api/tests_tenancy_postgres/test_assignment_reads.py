"""Assignment link totals and run policy use one read under forced RLS."""
from uuid import uuid4

import pytest
from sqlalchemy import event, insert, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.models.assessments import EmployeeUploadBatchModel, ScenarioAssignmentModel
from app.services.scenario_assignment_reads import list_assignments
from tests.library_org_read_fixtures import LibrarySeed

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_assignment_counts_are_bounded_and_tenant_local(owner_engine, runtime_role_url):
    tenants = [f"assign-{uuid4().hex[:12]}" for _ in range(2)]
    scenario_ids = [str(uuid4()), str(uuid4())]
    with owner_engine.connect() as conn:
        for tenant, links in zip(tenants, (3, 9), strict=True):
            seed = LibrarySeed(conn, tenant)
            for scenario_id in scenario_ids:
                assignment_id = str(uuid4())
                conn.execute(insert(ScenarioAssignmentModel).values(
                    id=assignment_id, tenant_id=tenant, scenario_id=scenario_id, scenario_slug="sample",
                    scenario_name="Sample", source_version=1, task_family_id=seed.family_id, run_id=seed.run_id,
                    task_count=1, assigned_by="fixture", idempotency_key=assignment_id,
                ))
                if scenario_id == scenario_ids[0]:
                    conn.execute(insert(EmployeeUploadBatchModel).values(
                        id=str(uuid4()), tenant_id=tenant, assignment_id=assignment_id, scenario_id=scenario_id,
                        scenario_name="Sample", run_id=seed.run_id, file_name="sample.csv", uploaded_by="fixture",
                        links_issued=links, skipped_duplicate_count=0, skipped_other_domain_count=0,
                        idempotency_key=assignment_id, request_hash="fixture",
                    ))
        role = make_url(runtime_role_url).username
        conn.exec_driver_sql(f'SET LOCAL ROLE "{role}"')
        conn.execute(text("SELECT set_config('app.current_tenant_id', :tenant, true)"), {"tenant": tenants[0]})
        statements = []
        event.listen(conn, "before_cursor_execute", lambda *args: statements.append(args[2]))
        with Session(conn) as db:
            result = list_assignments(db, tenants[0])
            assert {row.scenario_id: row.links_issued for row in result.items} == dict(zip(scenario_ids, (3, 0), strict=True))
            assert len(statements) == 1
            assert list_assignments(db, tenants[1]).items == []
