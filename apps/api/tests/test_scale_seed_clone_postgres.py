"""Exercise real template lifecycles and COPY against the database harness's migration head."""

import os
import random

import pytest
from sqlalchemy import select, text

from app.core.config import get_settings
from app.db.base import Base
from app.db.session import engine
from app.providers import registry
from app.services import steps_checkpoint_store
from scale_seed_fixture import synthetic_manifest
from scripts import scale_workload as workload
from scripts.check_migration_head import repo_heads
from scripts.scale_seed_clone import clone_history, clone_ids, identity_inputs, remap, snapshot_templates
from scripts.seed_scale import seed_optional_history, seed_history_task_two, summarize_seed


@pytest.fixture
def cloned_history(client, monkeypatch, tmp_path, request):
    monkeypatch.setattr(get_settings(), "model_provider", "smoke")
    monkeypatch.setattr(get_settings(), "git_sha", "a" * 40)
    monkeypatch.setattr(registry, "SmokeProvider", registry.SmokeProvider)
    workload.install_provider(0)
    manifest = synthetic_manifest(tmp_path / "pack")
    tables = list(Base.metadata.sorted_tables)
    checkpoints = Base.metadata.tables["steps_judge_checkpoints"]
    published_checkpoints = {}
    finish_publication = steps_checkpoint_store.finish_publication

    def observe_publication(db, *, job, run_id):
        # Observe the real engine's committed rows before normal publication clears them.
        published_checkpoints[job.target_id] = [dict(row) for row in db.execute(
            select(checkpoints).where(checkpoints.c.job_id == job.id)).mappings()]
        return finish_publication(db, job=job, run_id=run_id)

    monkeypatch.setattr(steps_checkpoint_store, "finish_publication", observe_publication)
    result = {}
    rng = random.Random(406)
    for tenant in ("scale-0", "scale-1"):
        catalog = workload.create_catalog(client, tenant, manifest)
        row = workload.prepare(client, workload.launch(client, workload.create_participant(client, catalog)))
        for index in range(6):
            workload.save(client, row, content=str(index))
            if index < 4:
                workload.turn(client, row)
        workload.submit(client, row)
        workload.score(row)
        workload.self_assessment(client, row)
        workload.debrief(client, row)
        workload.feedback_chat(client, row)
        workload.score(row)
        seed_history_task_two(client, row, engine, mode=getattr(request, "param", "plans"))
        seed_optional_history(row)
        templates, catalog_ids = snapshot_templates(engine, tables, tenant)
        preview = clone_ids(identity_inputs(templates, tables, catalog_ids), tenant=tenant, number=1, rng=random.Random(0))
        unchanged_keys = sum(job["idempotency_key"] is not None and
            remap(job["idempotency_key"], preview) == job["idempotency_key"] for job in templates["job_runs"])
        with engine.connect() as conn:
            dispatch = conn.execute(text("SELECT pending_count, running_count FROM job_dispatch_summary WHERE tenant_id=:tenant"),
                                    dict(tenant=tenant)).one()
        clone_history(engine, tables, templates, catalog_ids, tenant=tenant, count=3, rng=rng)
        result[tenant] = dict(catalog=catalog, templates=templates, dispatch=tuple(dispatch),
                              unchanged_keys=unchanged_keys,
                              published_checkpoints=published_checkpoints[row["session_id"]])
    return result, tables


def test_bulk_clone_constraints_and_dispatch_at_head(cloned_history):
    histories, _tables = cloned_history
    with engine.connect() as conn:
        assert set(conn.scalars(text("SELECT version_num FROM alembic_version"))) == repo_heads()
        for tenant, history in histories.items():
            assert conn.execute(text("SELECT count(*) FROM sessions WHERE tenant_id=:tenant"), dict(tenant=tenant)).scalar_one() == 6
            assert tuple(conn.execute(text("SELECT pending_count, running_count FROM job_dispatch_summary WHERE tenant_id=:tenant"),
                                      dict(tenant=tenant)).one()) == history["dispatch"]
            assert conn.execute(text("SELECT count(*) FROM job_runs WHERE tenant_id=:tenant AND status NOT IN ('completed','failed_permanent')"),
                                dict(tenant=tenant)).scalar_one() == 0
            expected = sum(row["idempotency_key"] is not None for row in history["templates"]["job_runs"])
            assert expected > 0
            assert conn.execute(text("SELECT count(*) FROM job_runs WHERE tenant_id=:tenant AND idempotency_key LIKE 'scale-history-%'"),
                                dict(tenant=tenant)).scalar_one() == 2 * history["unchanged_keys"]
            assert conn.execute(text("SELECT count(*) FROM job_runs WHERE tenant_id=:tenant AND idempotency_key IS NOT NULL"),
                                dict(tenant=tenant)).scalar_one() == 3 * expected
            checkpoints = history["published_checkpoints"]
            assert len(checkpoints) == 4
            assert {row["dimension"] for row in checkpoints} == {"description", "delegation", "discernment", "diligence"}
            assert all(row["payload"] and row["source_job_attempt"] == 1 for row in checkpoints)
            [current] = [row for row in history["templates"]["score_runs"] if row["is_current"]]
            receipt = current["judge_checkpoint_provenance"]
            assert receipt["skipped_dimensions"] == []
            assert set(receipt["dimensions"]) == {row["dimension"] for row in checkpoints}
            assert {row["source_score_run_id"] for row in checkpoints} == {current["id"]}
            [report] = history["templates"]["reports"]
            score = report["payload"]["score_result"]
            assert score["scoring_protocol"] == "steps_v1"
            assert score["rubric_version"] == "recovery_day_v3"
            # Published and permanently failed jobs clear checkpoints; terminal history has none to copy.
            assert "steps_judge_checkpoints" not in history["templates"]
        assert conn.execute(text("SELECT count(*) FROM steps_judge_checkpoints")).scalar_one() == 0
        assert conn.execute(text("SELECT count(*) FROM score_promotions")).scalar_one() == 6
        assert conn.execute(text("""
            SELECT count(*) FROM score_promotions p JOIN score_results r
              ON (p.tenant_id, p.session_id, p.prior_run_id) = (r.tenant_id, r.session_id, r.score_run_id)
            WHERE p.saved_report ->> 'score_result_id' = r.id
        """)).scalar_one() == 6
        assert conn.execute(text("SELECT count(*) FROM reports WHERE score_result_id <> payload->'score_result'->>'id'")).scalar_one() == 0
        assert conn.execute(text("SELECT count(*) FROM candidate_workspace_artifact_revisions WHERE format='output_html_v1'")).scalar_one() >= 12
        assert conn.execute(text("SELECT count(*) FROM assessment_participants WHERE study_entry_participant_id IS NULL")).scalar_one() == 0


def test_cloned_audit_chains_and_analytics_links_are_consistent(cloned_history):
    from app.core.audit_hash import compute_audit_entry_hash
    from app.db.analytics_outbox import cohort_id_for
    histories, _tables = cloned_history
    with engine.connect() as conn:
        expected = set()
        for tenant in histories:
            sessions = conn.execute(text("SELECT id, candidate_id FROM sessions WHERE tenant_id=:tenant"),
                                    dict(tenant=tenant)).mappings().all()
            expected.update(cohort_id_for(tenant, row[key]) for row in sessions for key in ("id", "candidate_id"))
            tail = "GENESIS"
            for row in conn.execute(text("SELECT * FROM audit_logs WHERE tenant_id=:tenant ORDER BY created_at,id"),
                                    dict(tenant=tenant)).mappings():
                assert row["prev_hash"] == tail
                tail = compute_audit_entry_hash(prev_hash=tail, entry_id=row["id"], tenant_id=tenant,
                    actor_role=row["actor_role"], action=row["action"], resource_type=row["resource_type"],
                    resource_id=row["resource_id"], metadata=row["metadata"], created_at=row["created_at"])
                assert row["entry_hash"] == tail
        cohorts = set(conn.execute(text("SELECT DISTINCT cohort_id FROM analytics_ai_call_summaries")).scalars())
        assert cohorts and cohorts <= expected
        assert len(cohorts) >= 6


def test_cloned_score_and_chat_job_keys_keep_product_joins(cloned_history, client):
    histories, _tables = cloned_history
    with engine.connect() as conn:
        assert conn.execute(text("""SELECT count(*) FROM sessions s WHERE s.status='scored' AND NOT EXISTS (
            SELECT 1 FROM job_runs j WHERE j.tenant_id=s.tenant_id AND j.target_id=s.id
            AND j.idempotency_scope=s.tenant_id || '\\:score' AND j.idempotency_key='score-session-' || s.id)
        """)).scalar_one() == 0
        assert conn.execute(text("""SELECT count(*) FROM feedback_chat_messages m WHERE m.role='assistant'
            AND NOT EXISTS (SELECT 1 FROM job_runs j WHERE j.tenant_id=m.tenant_id AND j.target_id=m.session_id
            AND j.job_type='feedback_chat_reply' AND j.idempotency_key=m.id)
        """)).scalar_one() == 0
        for tenant in histories:
            assert conn.execute(text("""SELECT count(*) FROM feedback_chat_messages m JOIN sessions s
                ON s.tenant_id=m.tenant_id AND s.id=m.session_id
                WHERE m.tenant_id=:tenant AND m.role='assistant' AND s.candidate_id LIKE 'scale-candidate-%'
            """), dict(tenant=tenant)).scalar_one() > 0
            rows = conn.execute(text("SELECT id, candidate_id FROM sessions WHERE tenant_id=:tenant AND status='scored'"),
                                dict(tenant=tenant)).mappings().all()
            assert len(rows) == 3
            for row in rows:
                response = client.post(f"/v1/sessions/{row['id']}/submit",
                    headers=workload.candidate_headers(row["candidate_id"], tenant), json={})
                assert response.status_code == 200


def assert_only_paused_sweep_candidates(monkeypatch):
    from app.core.principal_context import with_principal
    from app.services import session_timebox_sweep
    from app.services.job_dispatch import worker_principal_for_tenant

    selected = []

    def record_selection(session_id, *, tenant_id):
        selected.append((tenant_id, session_id))

    # The opt-in test must never submit work in the seeded database. Inspect each selected clock.
    monkeypatch.setattr(session_timebox_sweep, "freeze_expired_session_if_due", record_selection)
    for tenant in ("scale-0", "scale-1"):
        with with_principal(worker_principal_for_tenant(tenant)):
            with session_timebox_sweep.get_session_for_current_tenant() as db:
                assert db.scalar(text("""
                    SELECT count(*) FROM assessment_participants WHERE tenant_id=:tenant
                    AND attempt_index=2 AND session_id IS NOT NULL
                """), dict(tenant=tenant)) > 0
            assert session_timebox_sweep.sweep_current_tenant() == {"submitted": 0, "failures": 0}
            with session_timebox_sweep.get_session_for_current_tenant() as db:
                for owner, session_id in selected:
                    if owner == tenant:
                        assert db.scalar(text("""
                            SELECT event_type FROM event_logs WHERE session_id=:session AND tenant_id=:tenant
                            AND event_type IN ('session_timebox_paused', 'session_timebox_resumed')
                            ORDER BY stream_position DESC LIMIT 1
                        """), dict(session=session_id, tenant=tenant)) == "session_timebox_paused"
    return selected


@pytest.mark.postgres
def test_sweep_selects_no_plan_history(cloned_history, monkeypatch):
    _histories, tables = cloned_history
    summarize_seed(engine, tables, mode="plans")
    assert assert_only_paused_sweep_candidates(monkeypatch) == []


@pytest.mark.postgres
def test_sweep_on_fresh_scale_database(monkeypatch):
    from sqlalchemy import create_engine
    from app.db.session import SessionLocal
    from app.services import session_timebox_sweep
    from scripts.scale_plans import check_runtime_role
    from scripts.seed_scale import validate_target

    url = os.environ.get("AIW_SCALE_DB_URL")
    if not url:
        pytest.skip("Set AIW_SCALE_DB_URL to the seeded scale database before arrivals")
    validate_target(url)
    runtime = create_engine(url)
    try:
        with runtime.connect() as conn:
            check_runtime_role(conn)
        monkeypatch.setattr(session_timebox_sweep, "get_session_for_current_tenant",
                            lambda: SessionLocal(bind=runtime))
        assert_only_paused_sweep_candidates(monkeypatch)
    finally:
        runtime.dispose()


@pytest.mark.postgres
def test_cloned_task_two_can_read_served_task_one_cards(cloned_history):
    from app.services.steps_records import steps_packet_inputs

    histories, _tables = cloned_history
    with engine.connect() as conn:
        for tenant in histories:
            sessions = conn.scalars(text("""
                SELECT session_id FROM assessment_participants
                WHERE tenant_id=:tenant AND attempt_index=2
            """), dict(tenant=tenant)).all()
            assert len(sessions) == 3
            for session_id in sessions:
                _, context = steps_packet_inputs(tenant_id=tenant, session_id=session_id)
                assert context.session_record["cards"]


def test_seed_history_mix_keeps_retries_in_the_future(cloned_history):
    _histories, tables = cloned_history
    totals, _sizes, _feedback, _states, _jobs = summarize_seed(engine, tables, mode="plans")
    assert totals["sessions"] == 12
    assert _states == {"submitted": 6, "scored": 6}
    assert totals["steps_judge_checkpoints"] == _jobs["retrying"] > 0
    with engine.connect() as conn:
        assert conn.scalar(text("""
            SELECT count(*) FROM sessions s
            JOIN assessment_participants p ON p.tenant_id=s.tenant_id AND p.session_id=s.id
            JOIN job_runs j ON j.tenant_id=p.tenant_id AND j.id=p.score_job_id
            WHERE p.attempt_index=2 AND p.submitted_at IS NOT NULL AND s.submit_source='participant'
              AND j.target_id=s.id AND j.job_type='score' AND j.status IN ('retrying', 'failed_permanent')
        """)) == 6
        assert conn.execute(text("""
            SELECT count(*) FROM steps_judge_checkpoints c
            JOIN job_runs j ON (c.tenant_id, c.job_id, c.session_id) = (j.tenant_id, j.id, j.target_id)
            JOIN score_runs r ON (c.tenant_id, c.session_id, c.job_id, c.source_score_run_id, c.source_job_attempt)
                               = (r.tenant_id, r.session_id, r.job_id, r.id, r.job_attempt)
            WHERE j.status='retrying' AND j.next_attempt_at > now() AND j.attempt_count < j.max_attempts
              AND r.status='failed' AND NOT r.is_current
        """)).scalar_one() == _jobs["retrying"]
        assert conn.execute(text("SELECT count(*) FROM job_runs WHERE status='retrying' AND next_attempt_at > now()")).scalar_one() > 0
        assert conn.execute(text("SELECT count(*) FROM job_runs WHERE status='pending' OR (status='retrying' AND next_attempt_at <= now())")).scalar_one() == 0
        for tenant in ("scale-0", "scale-1"):
            expected = conn.execute(text("SELECT count(*) FROM job_runs WHERE tenant_id=:tenant AND status IN ('pending','retrying')"),
                                    dict(tenant=tenant)).scalar_one()
            actual = conn.execute(text("SELECT pending_count, running_count FROM job_dispatch_summary WHERE tenant_id=:tenant"),
                                  dict(tenant=tenant)).one()
            assert tuple(actual) == (expected, 0)


@pytest.mark.parametrize("cloned_history", ["load"], indirect=True)
def test_load_seed_leaves_dispatch_idle(cloned_history):
    _, tables = cloned_history
    totals, _, _, _, jobs = summarize_seed(engine, tables, mode="load")
    assert not set(jobs).intersection({"retrying", "pending", "running"})
    assert totals["steps_judge_checkpoints"] == 0
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT sum(pending_count + running_count) FROM job_dispatch_summary")) == 0


@pytest.mark.parametrize("cloned_history", ["load"], indirect=True)
def test_load_history_has_task_two_scores_and_open_clocks_that_cannot_expire(cloned_history, monkeypatch):
    from datetime import datetime, timedelta, timezone

    from app.core.principal_context import with_principal
    from app.repositories import session_clock
    from app.services.job_dispatch import worker_principal_for_tenant
    from app.services.session_timebox_sweep import sweep_current_tenant

    histories, tables = cloned_history
    _, _, _, states, _ = summarize_seed(engine, tables, mode="load")
    assert states.get("active", 0) > 0
    with engine.connect() as conn:
        assert conn.scalar(text("""
            SELECT count(*) FROM assessment_participants p
            JOIN reports r ON r.tenant_id=p.tenant_id AND r.session_id=p.session_id
            JOIN event_logs e ON e.tenant_id=p.tenant_id AND e.session_id=p.session_id
            WHERE p.attempt_index=2 AND p.tenant_id='scale-0' AND e.event_type='feedback_instance_served'
        """)) == 3
        assert conn.scalar(text("""
            SELECT count(*) FROM sessions s JOIN event_logs e ON e.session_id=s.id AND e.tenant_id=s.tenant_id
            WHERE s.status='active' AND e.event_type='session_timebox_paused'
        """)) == states["active"]
    # The sweep selects a session only after its time limit could have ended.
    later = datetime.now(timezone.utc) + timedelta(hours=2)
    monkeypatch.setattr(session_clock, "_now", lambda: later)
    with monkeypatch.context() as patch:
        assert len(assert_only_paused_sweep_candidates(patch)) == states["active"]
    for tenant in histories:
        with with_principal(worker_principal_for_tenant(tenant)):
            assert sweep_current_tenant() == {"submitted": 0, "failures": 0}
