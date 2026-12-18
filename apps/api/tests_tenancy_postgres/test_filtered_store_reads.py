"""Issue #398: tenant isolation and exact plans for the three new lookup indexes."""

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, event, select, text

from app.core.principal_context import PrincipalContext, with_principal
from app.models.events import AuditLogModel
from app.models.entities import HumanReviewModel, ScoreRunModel
from app.models.jobs import JobRunModel
from app.models.sessions import SessionModel
from app.repositories.sql_store import SQLStore
from app.schemas.contracts import Interpretation, Report
from tests.helpers import steps_score
from tests_tenancy_postgres.test_event_stream_append_only import _factory, _seed_session


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]

# Each distinct table/predicate combination introduced by the audited callers.
READS = [
    ("assessment_runs", ("organization_id",)),
    ("assessment_participants", ("organization_id",)),
    ("assessment_participants", ("organization_id", "run_id")),
    ("assessment_participants", ("organization_id", "session_id")),
    ("submission_reviews", ("tenant_id",)),
    ("submission_reviews", ("tenant_id", "session_id")),
    ("submission_reviews", ("tenant_id", "reviewer_id")),
    ("calibration_scores", ("tenant_id",)),
    ("calibration_scores", ("tenant_id", "session_id")),
    ("calibration_scores", ("tenant_id", "cohort_id")),
    ("calibration_cohorts", ("tenant_id", "cohort_id")),
    ("calibration_adjudications", ("tenant_id",)),
    ("calibration_adjudications", ("tenant_id", "session_id")),
    ("review_queue", ("tenant_id", "status")),
    ("human_reviews", ("tenant_id",)),
    ("human_reviews", ("tenant_id", "reviewer_id")),
    ("appeal_requests", ("tenant_id",)),
    ("appeal_requests", ("tenant_id", "session_id")),
    ("context_injection_traces", ("session_id",)),
    ("session_deliverables", ("session_id",)),
    ("session_oral_responses", ("session_id",)),
    ("workspace_dictation_recordings", ("session_id",)),
    ("candidate_workspace_artifact_revisions", ("session_id",)),
    ("memory_entries", ("tenant_id",)),
    ("cases", ("tenant_id",)),
    ("business_context_packs", ("tenant_id",)),
    ("source_packs", ("tenant_id",)),
    ("redteam_runs", ("tenant_id",)),
    ("fairness_smoke_runs", ("tenant_id",)),
    ("memberships", ("organization_id",)),
    ("org_invites", ("organization_id", "status")),
    ("job_runs", ("tenant_id", "target_type", "target_id", "job_type", "status")),
    ("audit_logs", ("tenant_id",)),
    ("audit_logs", ("tenant_id", "resource_id")),
    ("audit_logs", ("resource_type", "resource_id")),
]


def _seed_rows(engine, tenant):
    sid = _seed_session(engine, tenant)
    storage = SQLStore(session_factory=_factory(engine))
    session = storage.sessions[sid]
    family = storage.task_families[session["task_family_id"]]
    now = datetime.now(timezone.utc).isoformat()
    run_id, review_id, artifact_id = (str(uuid4()) for _ in range(3))
    common = {"tenant_id": tenant, "session_id": sid, "created_at": now, "updated_at": now}
    rows = {
        "assessment_runs": {"id": run_id, "organization_id": tenant, "task_family_id": family["id"], "title": "Synthetic", "status": "active", "attempt_keys": ["attempt_1"]},
        "assessment_participants": {"organization_id": tenant, "run_id": run_id, "task_family_id": family["id"], "participant_label": "Synthetic", "participant_email": "synthetic@example.test", "launch_token_hash": uuid4().hex},
        "submission_reviews": {"id": review_id, "reviewer_id": "reviewer", "dimension_scores": [], "composite_score": 4.0},
        "calibration_cohorts": {"cohort_id": "default", "label": "Synthetic"},
        "calibration_scores": {"cohort_id": "default", "review_id": review_id, "reviewer_id": "reviewer", "dimension_scores": [], "composite_score": 4.0},
        "calibration_adjudications": {"adjudicator_id": "reviewer", "classification": "no_material_disagreement", "dimension_scores": [], "adjudicator_note": "Synthetic", "blind_review_ids": [], "instrument_hash": "hash", "rubric_version": "v1", "model_id": "fixture"},
        "review_queue": {"status": "open", "reason": "synthetic", "created_by": "test"},
        "human_reviews": {"reviewer_id": "reviewer"},
        "appeal_requests": {"candidate_id": "synthetic", "reason": "Synthetic"},
        "context_injection_traces": {"agent_type": "scoring", "actor_role": "worker", "mode": "test", "context_keys": [], "precedence_order": []},
        "session_deliverables": {"content_markdown": "Synthetic", "embedded_artifacts": [], "status": "draft"},
        "session_oral_responses": {"clip_type": "answer", "mime_type": "audio/webm", "status": "transcribed", "transcript_text": "Synthetic", "transcription_model": "fixture"},
        "workspace_dictation_recordings": {"status": "uploaded", "mime_type": "audio/webm", "duration_ms": 1, "size_bytes": 1, "audio_sha256": "a" * 64, "provider": "fixture", "model": "fixture"},
        "candidate_workspace_artifacts": {"artifact_id": artifact_id, "artifact_type": "document", "title": "Synthetic", "created_by_actor": "system"},
        "candidate_workspace_artifact_revisions": {"artifact_id": artifact_id, "revision_number": 1, "content": "Synthetic", "content_hash": "a" * 64, "created_by_actor": "system", "creation_reason": "system_seed"},
        "memory_entries": {"layer": "episode", "source_entity_type": "session_digest", "source_entity_id": sid, "source_type": "model_inferred", "status": "active", "visibility_scope": ["admin"], "text_content": "Synthetic"},
        "business_context_packs": {"name": "Synthetic", "role_focus": "test", "job_description": "test", "examples": [], "constraints": {}, "status": "draft"},
        "source_packs": {"title": "Synthetic", "description": "test", "source_type": "program_material", "materials": [], "permissions": {}, "reviewer_note_visibility": "staff_only", "status": "draft"},
        "redteam_runs": {"target_type": "session", "target_id": sid, "status": "completed", "findings": []},
        "fairness_smoke_runs": {"scope": "tenant", "status": "completed", "summary": {}},
        "memberships": {"organization_id": tenant, "user_id": f"user-{tenant}", "role": "admin"},
        "org_invites": {"organization_id": tenant, "email": "synthetic@example.test", "role": "admin", "status": "pending", "invite_token_hash": uuid4().hex},
        "job_runs": {"created_by": "test", "job_type": "score", "target_type": "session", "target_id": sid, "status": "completed", "request_payload": {}, "result_payload": {}},
    }
    with with_principal(PrincipalContext(tenant_id=tenant, user_id="test", actor_type="staff", roles=("admin",))):
        for name, fields in rows.items():
            rowmap = getattr(storage, name)
            key = fields.get(rowmap._key_attr, common.get(rowmap._key_attr, str(uuid4())))
            payload = {**common, **fields, rowmap._key_attr: key}
            rowmap[key] = payload
            rows[name] = payload
        audit = {**common, "id": str(uuid4()), "actor_role": "admin", "action": "test", "resource_type": "redteam", "resource_id": sid, "metadata": {}}
        storage.audit_logs.append(audit)
        rows["audit_logs"] = audit
        score_run_id = str(uuid4())
        with _factory(engine).begin() as db:
            db.add(ScoreRunModel(id=score_run_id, tenant_id=tenant, session_id=sid,
                                status="completed", is_current=True, scorer_version="fixture",
                                rubric_record_id="rubric_seed", rubric_version="v1"))
        score = steps_score(UUID(sid)).model_copy(update={"score_run_id": UUID(score_run_id)})
        storage.scores[score.id] = {**score.model_dump(mode="json"), "tenant_id": tenant}
        storage.reports[sid] = Report(session_id=UUID(sid), score_result=score,
                                      interpretation=Interpretation(summary="Synthetic")).model_dump(mode="json")
    rows["cases"] = storage.cases[family["case_id"]]
    return rows


@pytest.fixture(scope="module")
def filtered_store(migrated_database_url, runtime_role_url):
    owner = create_engine(migrated_database_url)
    runtime = create_engine(runtime_role_url)
    tenant_a, tenant_b = f"reads-a-{uuid4().hex[:8]}", f"reads-b-{uuid4().hex[:8]}"
    try:
        rows_a = _seed_rows(owner, tenant_a)
        rows_b = _seed_rows(owner, tenant_b)
        factory = _factory(runtime)
        yield SQLStore(session_factory=factory, tenant_session_factory=factory), runtime, tenant_a, tenant_b, rows_a, rows_b
    finally:
        runtime.dispose()
        owner.dispose()


@pytest.mark.parametrize("table,columns", READS, ids=[f"{table}-{'-'.join(columns)}" for table, columns in READS])
def test_filtered_reads_isolate_tenants(filtered_store, owner_engine, table, columns):
    storage, runtime, tenant_a, tenant_b, rows_a, rows_b = filtered_store
    rowmap = getattr(storage, table)
    filters_a = {key: rows_a[table][key] for key in columns}
    filters_b = {key: rows_b[table][key] for key in columns}
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().startswith("SELECT ") and " FROM " in statement.replace("\n", " "):
            statements.append((statement, parameters))

    event.listen(runtime, "before_cursor_execute", capture)
    try:
        with with_principal(PrincipalContext(tenant_id=tenant_a, user_id="test", actor_type="staff", roles=("admin",))):
            own = rowmap.values_where(**filters_a)
            assert own
            assert all((row.get("tenant_id") or row.get("organization_id")) == tenant_a for row in own)
            # Identity-plane reads use explicit organization filters, not RLS.
            if table not in {"memberships", "org_invites"}:
                assert rowmap.values_where(**filters_b) == []
    finally:
        event.remove(runtime, "before_cursor_execute", capture)
    assert statements
    statement, parameters = statements[0]
    assert "WHERE" in statement
    index_name = None
    if table == "job_runs" and "target_id" in columns:
        index_name = "ix_job_runs_tenant_target_job"
    elif table == "audit_logs" and "resource_id" in columns:
        index_name = "ix_audit_logs_resource_tenant"
    elif table == "human_reviews" and "reviewer_id" in columns:
        index_name = "ix_human_reviews_tenant_reviewer"
    if index_name is None:
        return
    # Same-tenant distractors make the lookup selective beyond the RLS predicate.
    # Roll back the fixtures after EXPLAIN so the isolation cases keep their data.
    model, lookup = {
        "job_runs": (JobRunModel, "target_id"),
        "audit_logs": (AuditLogModel, "resource_id"),
        "human_reviews": (HumanReviewModel, "reviewer_id"),
    }[table]
    relation = model.__table__
    key = next(iter(relation.primary_key)).name
    with owner_engine.connect() as conn:
        row = conn.execute(select(relation).where(relation.c.tenant_id == tenant_a)).mappings().one()
        distractors = [{**row, key: str(uuid4()), lookup: str(uuid4())} for _ in range(512)]
        if table == "audit_logs":
            for distractor in distractors:
                distractor["prev_hash"] = distractor["id"]
        elif table == "human_reviews":
            sessions = SessionModel.__table__
            session = conn.execute(select(sessions).where(sessions.c.id == row["session_id"])).mappings().one()
            conn.execute(sessions.insert(), [{**session, "id": row["session_id"]} for row in distractors])
        conn.execute(relation.insert(), distractors)
        conn.exec_driver_sql(f"ANALYZE {table}")
        role = conn.dialect.identifier_preparer.quote(runtime.url.username)
        conn.exec_driver_sql(f"SET LOCAL ROLE {role}")
        conn.execute(text("SELECT set_config('app.current_tenant_id', :tenant, true)"), {"tenant": tenant_a})
        plan = conn.exec_driver_sql("EXPLAIN (FORMAT JSON) " + statement, parameters).scalar_one()[0]["Plan"]
    nodes = [plan]
    indexes = set()
    while nodes:
        node = nodes.pop()
        nodes.extend(node.get("Plans", []))
        if "Index Name" in node:
            indexes.add(node["Index Name"])
    assert index_name in indexes, plan


def test_fairness_report_lookup_cannot_read_another_tenant(filtered_store, monkeypatch):
    from app.services import fairness

    storage, _, tenant_a, tenant_b, rows_a, rows_b = filtered_store
    monkeypatch.setattr(fairness, "store", storage)
    monkeypatch.setattr(fairness, "get_session_for_tenant", lambda tenant: storage._tenant_session_factory())
    with with_principal(PrincipalContext(tenant_id=tenant_a, user_id="test", actor_type="staff", roles=("admin",))):
        assert len(fairness._score_observations(tenant_a)[0]) == 1
        assert fairness._score_observations(tenant_b) == ([], 0, 0)
        assert fairness._score_observations(tenant_a, target_session_id=rows_b["job_runs"]["target_id"]) == ([], 0, 0)


def test_audit_tail_cannot_follow_or_select_another_tenant(filtered_store, owner_engine):
    from app.models.events import AuditLogModel
    storage, runtime, tenant_a, tenant_b, rows_a, _ = filtered_store
    with _factory(owner_engine)() as db:
        own = db.get(AuditLogModel, rows_a["audit_logs"]["id"])
        db.add(AuditLogModel(
            id=str(uuid4()), tenant_id=tenant_b, actor_role="admin", action="test",
            resource_type="test", resource_id="synthetic", metadata_json={},
            prev_hash=own.entry_hash, entry_hash="b" * 64, created_at=datetime.now(timezone.utc),
        ))
        db.commit()
    with with_principal(PrincipalContext(tenant_a, "test", "staff", ("admin",))):
        with _factory(runtime)() as db:
            newest, tail = storage.audit_logs._read_tail(db, tenant_a)
            assert newest.id == tail.id == rows_a["audit_logs"]["id"]
            assert storage.audit_logs._read_tail(db, tenant_b) == (None, None)


def test_memory_retrieval_and_chunk_filter_cannot_read_another_tenant(filtered_store, owner_engine):
    from app.models.memory import MemoryChunkModel
    from app.services.memory import MemoryProjectionService, MemoryRetrievalService
    storage, _, tenant_a, tenant_b, rows_a, rows_b = filtered_store
    owner_store = SQLStore(session_factory=_factory(owner_engine))
    projection = MemoryProjectionService(entry_store=owner_store.memory_entries, chunk_store=owner_store.memory_chunks)
    for tenant, rows in ((tenant_a, rows_a), (tenant_b, rows_b)):
        with with_principal(PrincipalContext(tenant, "test", "staff", ("admin",))):
            projection.reindex_entry(UUID(rows["memory_entries"]["id"]))
    retrieval = MemoryRetrievalService(entry_store=storage.memory_entries, chunk_store=storage.memory_chunks)
    with with_principal(PrincipalContext(tenant_a, "test", "staff", ("admin",))):
        options = dict(actor_role="admin", consumer="assistant", query_text="Synthetic", token_budget=100, max_chunks=5)
        own = retrieval.retrieve(tenant_id=tenant_a, session_id=UUID(rows_a["memory_entries"]["session_id"]), **options)
        assert [str(row.entry_id) for row in own] == [rows_a["memory_entries"]["id"]]
        assert retrieval.retrieve(tenant_id=tenant_b, **options) == []
        assert storage.memory_chunks.values_where(
            MemoryChunkModel.memory_entry_id.in_([rows_b["memory_entries"]["id"]]), tenant_id=tenant_b,
        ) == []


def test_single_session_identity_cannot_read_another_tenant(filtered_store, monkeypatch):
    from types import SimpleNamespace
    from app.services import participant_identity
    storage, _, tenant_a, tenant_b, rows_a, rows_b = filtered_store
    monkeypatch.setattr(participant_identity, "store", storage)
    monkeypatch.setattr(participant_identity, "get_session_for_tenant", lambda tenant: storage._tenant_session_factory())
    with with_principal(PrincipalContext(tenant_a, "test", "staff", ("admin",))):
        own = SimpleNamespace(tenant_id=tenant_a, id=UUID(rows_a["assessment_participants"]["session_id"]))
        foreign = SimpleNamespace(tenant_id=tenant_b, id=UUID(rows_b["assessment_participants"]["session_id"]))
        assert participant_identity.participant_identity_for_session(own).candidate_label == "Synthetic"
        assert participant_identity.participant_identity_for_session(foreign).source == "session"
        foreign.tenant_id = tenant_a
        assert participant_identity.participant_identity_for_session(foreign).source == "session"


def test_dashboard_counts_only_visible_in_flight_jobs(filtered_store, monkeypatch):
    from app.services import employer_read_models
    from sqlalchemy import literal

    storage, runtime, tenant_a, tenant_b, _, _ = filtered_store
    monkeypatch.setattr(employer_read_models, "get_session_for_tenant", lambda tenant: storage._tenant_session_factory())
    monkeypatch.setattr(employer_read_models.case_repository, "list_cases", lambda tenant: [])
    monkeypatch.setattr(employer_read_models, "_reportable_sessions", lambda tenant, **kwargs: [])
    monkeypatch.setattr(employer_read_models, "participant_identities_by_session", lambda tenant, ids: {})
    monkeypatch.setattr(employer_read_models, "_review_records", lambda tenant, sessions: ({}, {}))
    monkeypatch.setattr(employer_read_models, "_report_facts", lambda tenant: select(literal(False).label("has_report")).subquery())
    inserted = []
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().startswith("SELECT") and "FROM job_runs" in statement:
            statements.append((statement, parameters))

    try:
        for tenant in (tenant_a, tenant_b):
            with with_principal(PrincipalContext(tenant_id=tenant, user_id="test", actor_type="staff", roles=("admin",))):
                for status in ("pending", "running", "retrying", "completed"):
                    job_id = str(uuid4())
                    storage.job_runs[job_id] = {
                        "id": job_id, "tenant_id": tenant, "created_by": "test", "job_type": "score",
                        "target_type": "session", "target_id": str(uuid4()), "status": status,
                        "request_payload": {"large_payload": "x" * 10000},
                    }
                    inserted.append((tenant, job_id))
        event.listen(runtime, "before_cursor_execute", capture)
        with with_principal(PrincipalContext(tenant_id=tenant_a, user_id="test", actor_type="staff", roles=("admin",))):
            assert employer_read_models.dashboard(tenant_a).in_flight_jobs == 3
            assert employer_read_models.dashboard(tenant_b).in_flight_jobs == 0
        assert statements and all("count(" in query and "request_payload" not in query for query, _ in statements)
    finally:
        if event.contains(runtime, "before_cursor_execute", capture):
            event.remove(runtime, "before_cursor_execute", capture)
        for tenant, job_id in inserted:
            with with_principal(PrincipalContext(tenant_id=tenant, user_id="test", actor_type="staff", roles=("admin",))):
                with storage._tenant_session_factory() as db:
                    db.execute(text("DELETE FROM job_runs WHERE id = :id"), {"id": job_id})
                    db.commit()
