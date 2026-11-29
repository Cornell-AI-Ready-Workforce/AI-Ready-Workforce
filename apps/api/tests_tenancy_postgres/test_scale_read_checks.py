"""Scale replay parity and negatives with two populated tenants (#406)."""
import pytest
from sqlalchemy import text

from scripts.scale_read_checks import check_read


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


@pytest.fixture
def replay_probe(owner_engine, runtime_engine):
    with owner_engine.begin() as conn:
        conn.execute(text("""CREATE TABLE scale_read_probe (
            id int, tenant_id text, created_at int, launch_metadata json,
            study_entry_participant_id text GENERATED ALWAYS AS
                ((launch_metadata -> 'external_ref') ->> 'participant_id') STORED)"""))
        conn.execute(text("ALTER TABLE scale_read_probe ENABLE ROW LEVEL SECURITY"))
        conn.execute(text("ALTER TABLE scale_read_probe FORCE ROW LEVEL SECURITY"))
        conn.execute(text("CREATE POLICY tenant ON scale_read_probe "
                          "USING (tenant_id = current_setting('app.current_tenant_id', true))"))
        role = conn.dialect.identifier_preparer.quote(runtime_engine.url.username)
        conn.execute(text(f"GRANT SELECT ON scale_read_probe TO {role}"))
        conn.execute(text("""INSERT INTO scale_read_probe VALUES
            (1, 'scale-0', 10, '{"external_ref":{"participant_id":"same"}}'),
            (2, 'scale-0', 10, '{"external_ref":{"participant_id":"same"}}'),
            (3, 'scale-1', 10, '{"external_ref":{"participant_id":"same"}}')"""))
        # Opposite tie order from the heap makes index/sequence ties reproducible.
        conn.execute(text("CREATE INDEX ON scale_read_probe (created_at DESC, id DESC)"))
    try:
        yield runtime_engine
    finally:
        with owner_engine.begin() as conn:
            conn.execute(text("DROP TABLE scale_read_probe"))


@pytest.mark.parametrize("tenant_filter", [True, False])
def test_replay_ties_and_populated_foreign_tenant(replay_probe, tenant_filter):
    item = {
        "participant_read": "study_entry",
        "sql": "SELECT assessment_participants.id FROM scale_read_probe AS assessment_participants "
               "WHERE assessment_participants.study_entry_participant_id = %(participant)s "
               + ("AND assessment_participants.tenant_id = %(tenant)s " if tenant_filter else "")
               + "ORDER BY assessment_participants.created_at DESC LIMIT 1",
        "parameters": {"participant": "same", "tenant": "scale-0"},
        "settings": {"app.current_tenant_id": "scale-0", "enable_seqscan": "off"},
    }
    result = check_read(replay_probe, item)
    assert result["positive"]
    # A missing tenant predicate returns the populated foreign tenant's row.
    assert result["cross_tenant_denied"] is tenant_filter
    assert result["response_equal"]


@pytest.mark.parametrize("tenant,visible", [("scale-0", 1), ("scale-1", 0), ("", 0)])
def test_generic_replay_preserves_forced_tenant_scope(replay_probe, tenant, visible):
    from scripts.scale_plans import explain_statement

    plan = explain_statement(replay_probe, {
        "sql": "SELECT id FROM scale_read_probe WHERE id=%(id)s",
        "parameters": {"id": 1}, "settings": {"app.current_tenant_id": tenant},
    }, generic=True)
    assert plan["Plan"]["Actual Rows"] == visible
    assert "$1" in str(plan["Plan"])


@pytest.mark.parametrize("query", ["stale", "claim"])
def test_job_queue_uses_partial_indexes_in_both_modes_and_isolates_tenants(owner_engine, runtime_engine, monkeypatch, query):
    from datetime import datetime, timedelta, timezone
    from uuid import uuid4
    from sqlalchemy import event
    from sqlalchemy.orm import sessionmaker
    from app.core.principal_context import PrincipalContext, with_principal
    from app.db.session import register_principal_session_listener
    from app.models.jobs import JobRunModel
    from app.services import jobs
    from scripts.scale_plans import explain_statement, nodes, plan_failures

    tenant_a, tenant_b = (f"queue_{uuid4().hex}" for _ in range(2))
    now = datetime.now(timezone.utc)
    factory = sessionmaker(bind=runtime_engine, expire_on_commit=False)
    register_principal_session_listener(factory)
    monkeypatch.setattr(jobs, "get_session_for_current_tenant", factory)
    monkeypatch.setattr(jobs, "get_session_for_tenant", lambda _: factory())
    ids = {}
    with owner_engine.begin() as conn:
        conn.execute(text("""INSERT INTO job_runs
            (id, tenant_id, created_by, job_type, target_type, target_id, status,
             request_payload, attempt_count, max_attempts, created_at, updated_at, lease_expires_at)
            SELECT md5(:a || n::text), CASE WHEN n % 2=0 THEN :a ELSE :b END,
                   'probe', 'score', 'session', 'probe', CASE WHEN n % 3=0 THEN 'running' ELSE 'completed' END,
                   '{}', 1, 3, :now, :now, :future
            FROM generate_series(1, 20000) n"""), {"a": tenant_a, "b": tenant_b, "now": now,
                                                  "future": now + timedelta(days=1)})
        for tenant in (tenant_a, tenant_b):
            for status in ("pending", "retrying", "running"):
                ids[tenant, status] = str(uuid4())
                conn.execute(JobRunModel.__table__.insert().values(
                    id=ids[tenant, status], tenant_id=tenant, created_by="probe", job_type="score",
                    target_type="session", target_id="probe", status=status, request_payload={},
                    attempt_count=0, max_attempts=3, created_at=now, updated_at=now,
                    next_attempt_at=now - timedelta(seconds=1), lease_expires_at=now - timedelta(seconds=1),
                ))
        conn.execute(text("ANALYZE job_runs"))
    captured = []

    def capture(conn, cursor, sql, parameters, context, executemany):
        if sql.startswith("SELECT") and "FROM job_runs" in sql:
            captured.append({"sql": sql, "parameters": parameters,
                             "settings": {"app.current_tenant_id": tenant_a}})

    try:
        event.listen(runtime_engine, "before_cursor_execute", capture)
        try:
            with with_principal(PrincipalContext(tenant_id=tenant_a, user_id="probe", actor_type="worker", roles=("worker",))):
                if query == "stale":
                    assert [str(j.job_id) for j in jobs.get_stale_leases_for_tenant(tenant_a)] == [ids[tenant_a, "running"]]
                    assert jobs.get_stale_leases_for_tenant(tenant_b) == []
                else:
                    claimed = [jobs._claim_next_job(worker_id="probe", now=now)[1] for _ in range(3)]
                    assert set(claimed) == {ids[tenant_a, s] for s in ("pending", "retrying", "running")}
                    assert jobs._claim_next_job(worker_id="probe", now=now) is None
        finally:
            event.remove(runtime_engine, "before_cursor_execute", capture)
        for generic in (False, True):
            plan = explain_statement(runtime_engine, captured[0], generic=generic)["Plan"]
            assert not plan_failures(plan), plan
            indexes = {node.get("Index Name", "") for node in nodes(plan)}
            assert any(index.startswith(("ix_job_runs_ready_", "ix_job_runs_dispatch_running_")) for index in indexes), plan
        with owner_engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM job_runs WHERE tenant_id=:tenant AND lease_owner='probe'"),
                                {"tenant": tenant_b}).scalar_one() == 0
    finally:
        with owner_engine.begin() as conn:
            conn.execute(text("DELETE FROM job_attempts WHERE tenant_id IN (:a, :b)"), {"a": tenant_a, "b": tenant_b})
            conn.execute(text("DELETE FROM job_runs WHERE tenant_id IN (:a, :b)"), {"a": tenant_a, "b": tenant_b})
