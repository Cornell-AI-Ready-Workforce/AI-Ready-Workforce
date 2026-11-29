"""Session access and timebox projections remain under forced tenant RLS."""
from uuid import uuid4

import pytest
from sqlalchemy import select, update

from app.core.principal_context import PrincipalContext, with_principal
from app.models.assessments import AssessmentRunModel, ScenarioAssignmentModel, ScenarioCopyModel
from app.models.sessions import SessionModel
from app.repositories import session_reads, timebox_events, workspace_poll
from tests_tenancy_postgres.test_event_stream_append_only import _factory, _seed_event, _seed_session

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_light_reads_deny_another_tenants_session(owner_engine, runtime_engine, monkeypatch):
    tenant_a, tenant_b = "tenant_light_a", "tenant_light_b"
    session_id = _seed_session(owner_engine, tenant_b)
    _seed_event(owner_engine, tenant_b, session_id, 1)
    event_id = _seed_event(owner_engine, tenant_b, session_id, 2)
    from app.models.events import EventLogModel
    with _factory(owner_engine)() as db:
        db.execute(update(EventLogModel).where(EventLogModel.id == event_id).values(event_type="candidate_preflight_acknowledged"))
        db.commit()
    factory = _factory(runtime_engine)
    for module in (session_reads, timebox_events, workspace_poll):
        monkeypatch.setattr(module, "get_session_for_current_tenant", factory)
    with with_principal(PrincipalContext(tenant_b, "candidate", "candidate_session", ("candidate",))):
        session = session_reads.get_session_access(session_id)
        assert session.id is not None
        assert session.tenant_id == tenant_b
        assert len(timebox_events.list_timebox_events(session_id)) == 1
        assert workspace_poll.has_preflight_acknowledgement(session_id)
    with with_principal(PrincipalContext(tenant_a, "candidate", "candidate_session", ("candidate",))):
        assert session_reads.get_session_access(session_id) is None
        assert timebox_events.list_timebox_events(session_id) == []
        assert not workspace_poll.has_preflight_acknowledgement(session_id)
    with with_principal(None):
        assert session_reads.get_session_access(session_id) is None
        assert not workspace_poll.has_preflight_acknowledgement(session_id)


def test_lock_denies_another_tenants_session(owner_engine, runtime_engine):
    tenant_a, tenant_b = "tenant_lock_a", "tenant_lock_b"
    session_id = _seed_session(owner_engine, tenant_b)
    factory = _factory(runtime_engine)
    with with_principal(PrincipalContext(tenant_b, "worker", "worker")), factory() as db:
        assert session_reads.lock_session(db, tenant_b, session_id).tenant_id == tenant_b
    # Forced RLS hides the row even when the caller names the other tenant.
    with with_principal(PrincipalContext(tenant_a, "worker", "worker")), factory() as db:
        assert session_reads.lock_session(db, tenant_b, session_id) is None


def test_scenario_slug_ignores_a_foreign_copy_for_the_sessions_family(owner_engine, runtime_engine, monkeypatch):
    tenant_a, tenant_b = "tenant_slug_a", "tenant_slug_b"
    session_a = _seed_session(owner_engine, tenant_a)
    session_b = _seed_session(owner_engine, tenant_b)
    owner = _factory(owner_engine)
    with with_principal(PrincipalContext(tenant_a, "seed", "staff")), owner() as db:
        family_a = db.execute(select(SessionModel.task_family_id).where(SessionModel.id == session_a)).scalar_one()

    run_id, assignment_id = str(uuid4()), str(uuid4())
    with with_principal(PrincipalContext(tenant_b, "seed", "operator")), owner.begin() as db:
        family_b = db.execute(select(SessionModel.task_family_id).where(SessionModel.id == session_b)).scalar_one()
        db.add(AssessmentRunModel(id=run_id, organization_id=tenant_b, task_family_id=family_b,
                                  title="Seed run", status="active"))
        db.flush()
        db.add(ScenarioAssignmentModel(id=assignment_id, tenant_id=tenant_b, scenario_id=str(uuid4()),
            scenario_slug="foreign-scenario", scenario_name="Foreign scenario", source_version=1,
            task_family_id=family_b, run_id=run_id, task_count=1, assigned_by="seed", idempotency_key="assign"))
        db.flush()
        # The copy key is tenant-scoped and can collide with a family in another tenant.
        db.add(ScenarioCopyModel(tenant_id=tenant_b, task_family_id=family_a, assignment_id=assignment_id,
                                 source_version=1, family_version=1, created_by="seed"))

    runtime = _factory(runtime_engine)
    monkeypatch.setattr(session_reads, "get_session_for_current_tenant", runtime)
    with with_principal(PrincipalContext(tenant_b, "cand", "candidate_session", ("candidate",))):
        assert session_reads.get_session_scenario_slug(tenant_b, family_a) == "foreign-scenario"
    with with_principal(PrincipalContext(tenant_a, "cand", "candidate_session", ("candidate",))):
        session = session_reads.get_session(runtime, session_a)
        assert session is not None
        assert session_reads.get_session_scenario_slug(session.tenant_id, str(session.task_family_id)) is None
        assert session_reads.get_session_scenario_slug(tenant_b, family_a) is None
