"""Result parity and bounded transfer for the tenant-sized reads in #408."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import bindparam, event, select, text
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import DBAPIError
from sqlalchemy.schema import CreateTable

from app.db.session import SessionLocal
from app.schemas.memory import MemoryEntry
from app.services.memory import MemoryProjectionService, MemoryRetrievalService
from app.services.participant_identity import participant_identity_for_session
from app.services.participant_identity import participant_identities_by_session
from app.repositories.runtime import session_repository
from app.repositories.store import store
from test_participant_identity import _seed_two_attempt_assessment_identity


@pytest.fixture
def read_counts():
    reads = []
    def capture(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("SELECT"):
            reads.append((statement, cursor.rowcount))
    engine = SessionLocal.kw["bind"]
    event.listen(engine, "after_cursor_execute", capture)
    try:
        yield reads
    finally:
        event.remove(engine, "after_cursor_execute", capture)


@pytest.mark.parametrize("consumer,role,with_session", [
    ("assistant", "candidate", True), ("evaluator", "admin", True),
    ("codesign", "admin", True), ("assistant", "candidate", False),
])
def test_memory_sql_matches_in_memory_filters(client, monkeypatch, read_counts, consumer, role, with_session):
    from app.services import memory
    now = datetime(2026, 10, 18, tzinfo=timezone.utc)
    monkeypatch.setattr(memory, "_now", lambda: now)
    sid = uuid4()
    common = dict(tenant_id="tenant_a", layer="episode", source_entity_type="session_digest",
                  source_entity_id=str(sid), source_type="model_inferred", status="active",
                  visibility_scope=["candidate", "admin"], text_content="synthetic evidence", updated_at=now)
    variants = [{}, {"source_entity_id": "other", "metadata_json": {"session_id": str(sid)}},
                {"source_entity_id": "unrelated"}, {"status": "deprecated"},
                {"visibility_scope": ["admin"]}, {"tenant_id": "tenant_b"},
                {"layer": "content", "source_entity_type": "task_family"},
                {"source_entity_type": "human_review"}]
    entries = {}
    for index, fields in enumerate(variants):
        # Distinct recency scores avoid imposing an order on unspecified score ties.
        entry = MemoryEntry(**(common | fields | {"updated_at": now - timedelta(days=index)}))
        entries[entry.id] = entry.model_dump(mode="json")
        store.memory_entries[entry.id] = entries[entry.id]
        MemoryProjectionService().reindex_entry(entry.id)
    chunks = {UUID(c["id"]): c for c in store.memory_chunks.values()}
    kwargs = dict(tenant_id="tenant_a", actor_role=role, consumer=consumer, query_text="synthetic",
                  session_id=sid if with_session else None, token_budget=1000, max_chunks=20)
    expected = MemoryRetrievalService(entry_store=entries, chunk_store=chunks).retrieve(**kwargs)
    read_counts.clear()
    actual = MemoryRetrievalService().retrieve(**kwargs)
    assert actual == expected
    eligible = len({r.entry_id for r in expected})
    assert eligible > 0
    for table in ("memory_entries", "memory_chunks"):
        counts = [count for sql, count in read_counts if f"FROM {table}" in sql]
        assert counts and sum(counts) == eligible


def test_single_participant_identity_reads_only_its_attempt_group(client, read_counts):
    first, second, revoked = _seed_two_attempt_assessment_identity(score_attempt_2=False)
    source = next(p for p in store.assessment_participants.values_where(organization_id="tenant_a")
                  if p["session_id"] == str(first))
    # Unlaunched participants in other groups used to be transferred on every score.
    for _ in range(8):
        key = uuid4()
        store.assessment_participants[key] = source | {"id": str(key), "session_id": None,
            "attempt_group_id": str(uuid4()), "launch_token_hash": str(uuid4())}
    session = session_repository.get_session(second)
    read_counts.clear()
    identity = participant_identity_for_session(session)
    assert identity.candidate_label == "Stable Assessment Candidate"
    counts = [count for sql, count in read_counts if "FROM assessment_participants" in sql]
    assert counts and sum(counts) <= 5  # One group-key row, then the four-member group.
    assert participant_identity_for_session(session_repository.get_session(revoked)).source == "session"


@pytest.mark.parametrize("group", [None, "", "shared-group"])
def test_filtered_identity_matches_full_projection_and_excludes_foreign_groups(client, group):
    first, second, revoked = _seed_two_attempt_assessment_identity(score_attempt_2=False)
    for row in store.assessment_participants.values_where(organization_id="tenant_a"):
        store.assessment_participants[row["id"]] = row | {"attempt_group_id": group}
    for row in store.assessment_participants.values_where(organization_id="tenant_b"):
        store.assessment_participants[row["id"]] = row | {"attempt_group_id": group}
    full = participant_identities_by_session("tenant_a")
    requested = {first, second, revoked}
    assert participant_identities_by_session("tenant_a", requested) == full
    assert not participant_identities_by_session("tenant_a", set())
    foreign = store.assessment_participants.values_where(organization_id="tenant_b")
    assert not participant_identities_by_session("tenant_a", {UUID(row["session_id"]) for row in foreign})


@pytest.mark.parametrize("dialect,expression", [
    (sqlite.dialect(), "json_extract(launch_metadata, '$.external_ref.participant_id')"),
    (postgresql.dialect(), "(launch_metadata -> 'external_ref') ->> 'participant_id'"),
], ids=["sqlite", "postgresql"])
def test_study_lookup_generated_column_ddl(dialect, expression):
    from app.models.assessments import AssessmentParticipantModel

    ddl = str(CreateTable(AssessmentParticipantModel.__table__).compile(dialect=dialect))
    assert f"study_entry_participant_id TEXT GENERATED ALWAYS AS ({expression}) STORED" in ddl
    if dialect.name == "sqlite":
        assert "->" not in ddl


def test_study_lookup_tracks_metadata_without_changing_payload_or_export_fields(client):
    from app.models.assessments import AssessmentParticipantModel as Participant
    from app.services.export_serialization import serialized_row
    from app.services.research_exports import record_schemas

    first, _, _ = _seed_two_attempt_assessment_identity(score_attempt_2=False)
    source = store.assessment_participants.values_where(session_id=str(first))[0]
    for metadata in ({}, {"external_ref": {}}, *(
        {"external_ref": {"participant_id": value}} for value in (None, "", "synthetic", 17)
    )):
        expected = source | {"launch_metadata": metadata}
        store.assessment_participants[source["id"]] = expected
        assert store.assessment_participants[source["id"]] == expected
        with SessionLocal() as db:
            lookup, original = db.execute(select(
                Participant.__table__.c.study_entry_participant_id,
                Participant.launch_metadata["external_ref"]["participant_id"].as_string(),
            ).where(Participant.id == source["id"])).one()
            assert lookup == original
            row = db.get(Participant, source["id"])
            assert "study_entry_participant_id" not in serialized_row(row)
    assert "study_entry_participant_id" not in record_schemas("raw")["participants"]["columns"]


@pytest.mark.parametrize("indexes,predecessor,revision,filename,column", [
    (("ix_audit_logs_tenant_tail", "ix_assessment_participants_tenant_group"),
     "20261018_0001_filtered_reads", "20261018_0002_hot_reads", "participant-hot-reads.sql", None),
    (("ix_fairness_smoke_runs_tenant_created",),
     "20261018_0002_hot_reads", "20261018_0003_staff_reads", "staff-reads.sql", None),
    (("ix_event_logs_session_type_position", "ix_assessment_participants_tenant_source",
      "ix_assessment_participants_study_entry"),
     "20261018_0003_staff_reads", "20261018_0004_participant_reads", "participant-reads.sql", "study_entry_participant_id"),
])
def test_hot_read_one_shot_matches_migration_and_rejects_wrong_version(client, indexes, predecessor, revision, filename, column):
    if column:
        first, _, _ = _seed_two_attempt_assessment_identity(score_attempt_2=False)
        participant = store.assessment_participants.values_where(session_id=str(first))[0]
        store.assessment_participants[participant["id"]] = participant | {
            "launch_metadata": {"external_ref": {"participant_id": "existing-study-participant"}},
        }
    engine = SessionLocal.kw["bind"]
    query = text("SELECT indexname, indexdef FROM pg_indexes WHERE indexname IN :names").bindparams(
        bindparam("names", expanding=True)
    )
    column_query = text("SELECT data_type, is_generated, generation_expression FROM information_schema.columns "
                        "WHERE table_name='assessment_participants' AND column_name=:column")
    with engine.begin() as conn:
        expected = dict(conn.execute(query, {"names": indexes}).all())
        assert len(expected) == len(indexes)
        original_revision = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        for name in indexes:
            conn.execute(text(f"DROP INDEX {name}"))
        if column:
            expected_column = conn.execute(column_query, {"column": column}).one()
            conn.execute(text(f"ALTER TABLE assessment_participants DROP COLUMN {column}"))
        conn.execute(text("UPDATE alembic_version SET version_num=:revision"), {"revision": predecessor})
    sql = (Path(__file__).resolve().parents[3] / "deploy/aws/one-shots" / filename).read_text()
    if column:
        # The event index must build before the participant rewrite takes its lock.
        sql = sql.replace(f"CREATE INDEX {indexes[0]}", """DO $$ BEGIN
                IF EXISTS (SELECT FROM pg_locks WHERE pid=pg_backend_pid()
                           AND relation='assessment_participants'::regclass
                           AND mode='AccessExclusiveLock') THEN
                    RAISE EXCEPTION 'participant reads blocked during independent index build';
                END IF;
            END $$;
            """ + f"CREATE INDEX {indexes[0]}")
        alter = "ALTER TABLE public.assessment_participants ADD COLUMN"
        sql = sql.replace(alter, """DO $$ BEGIN
                IF to_regclass('ix_event_logs_session_type_position') IS NULL
                   OR to_regclass('ix_assessment_participants_tenant_source') IS NOT NULL THEN
                    RAISE EXCEPTION 'event index must precede rewrite; participant indexes must follow it';
                END IF;
            END $$;
            """ + alter)
    with engine.connect() as conn:
        conn.exec_driver_sql(sql)
        conn.commit()
        assert dict(conn.execute(query, {"names": indexes}).all()) == expected
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == revision
        if column:
            assert conn.execute(column_query, {"column": column}).one() == expected_column
            assert conn.execute(text(f"SELECT {column} FROM assessment_participants WHERE id=:id"),
                                {"id": participant["id"]}).scalar_one() == "existing-study-participant"
        conn.commit()
        with pytest.raises(DBAPIError, match="alembic_version was not"):
            conn.exec_driver_sql(sql)
        conn.rollback()
        assert dict(conn.execute(query, {"names": indexes}).all()) == expected
        if column:
            conn.commit()
            reverse = sql.split("-- Reverse", 1)[1].splitlines()[1:]
            conn.exec_driver_sql("\n".join(line.removeprefix("-- ") for line in reverse))
            conn.commit()
            assert not conn.execute(query, {"names": indexes}).all()
            assert conn.execute(column_query, {"column": column}).first() is None
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == predecessor
            conn.commit()
            conn.exec_driver_sql(sql)
            conn.commit()
        conn.execute(text("UPDATE alembic_version SET version_num=:revision"), {"revision": original_revision})
        conn.commit()
