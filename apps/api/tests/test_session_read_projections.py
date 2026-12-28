"""Narrow session reads preserve schemas and event trust checks without PostgreSQL."""
from datetime import datetime, timedelta, timezone
import re
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, event, select, update
from sqlalchemy.orm import sessionmaker

from app.models.events import EventLogModel
from app.models.sessions import SessionModel
from app.events.envelope import SCHEMA_VERSION, EVENT_PAYLOAD_SCHEMA_VERSION
from sqlite_arrays import support_any_id

HEAVY = ("instrument_snapshot", "feedback_instance_content", "config_snapshot")


def _heavy_columns(statements):
    # json_type and -> over sessions.instrument_snapshot read the flow_config type and the protocol path, not the
    # column (item 41).
    return {column for sql in statements for column in HEAVY
            if re.search(rf"(?<!json_type\()sessions\.{column}\b(?! -> '\$\.flow_config\.scoring_protocol')", sql)}


# Item 41 (J2): stored flow_config shapes and the protocol that the SQL projection and the Python rule both give.
ABSENT = object()
FROZEN_PROTOCOLS = (
    ({"scoring_protocol": "steps_v1"}, "steps_v1"),
    ({"scoring_protocol": "unknown_v1"}, "unknown_v1"),
    ({"scoring_protocol": "x" * 100}, "x" * 100),
    ({}, "unset"),
    ({"scoring_protocol": None}, "unset"),
    ({"scoring_protocol": ""}, ""),
    ({"scoring_protocol": 7}, "7"),
    ({"scoring_protocol": 1.5}, "1.5"),
    ({"scoring_protocol": True}, "True"),
    ({"scoring_protocol": False}, "False"),
    ({"scoring_protocol": {"name": "steps_v1"}}, "{'name': 'steps_v1'}"),
    ({"scoring_protocol": ["y" * 100]}, str(["y" * 100])[:64]),
    (None, None),
    ("steps_v1", None),
    (ABSENT, None),
)


# N3: a whole stored snapshot that is not a mapping (JSON null, a string, an array) reads as malformed.
WHOLE_SNAPSHOTS = (None, "steps_v1", [{"flow_config": {"scoring_protocol": "steps_v1"}}])


def snapshot_with(flow_config) -> dict:
    return {} if flow_config is ABSENT else {"flow_config": flow_config}


def assert_projection_agrees(read_snapshot, set_snapshot, read_access, read_locked) -> None:
    """Store each shape; the access and lock projections equal the Python rule over the stored snapshot."""
    from app.repositories.session_reads import frozen_snapshot_protocol

    for flow_config, expected in FROZEN_PROTOCOLS:
        set_snapshot(snapshot_with(flow_config))
        python = frozen_snapshot_protocol(read_snapshot())
        assert (read_access(), read_locked(), python) == (expected, expected, expected), flow_config
    for snapshot in WHOLE_SNAPSHOTS:
        set_snapshot(snapshot)
        python = frozen_snapshot_protocol(read_snapshot())
        assert (read_access(), read_locked(), python) == (None, None, None), snapshot


@pytest.fixture
def rows():
    engine = create_engine("sqlite://")
    support_any_id(engine)
    SessionModel.__table__.create(engine)
    EventLogModel.__table__.create(engine)
    factory = sessionmaker(bind=engine)
    session_id = str(uuid4())
    now = datetime.now(timezone.utc)
    with factory() as db:
        db.add(SessionModel(
            id=session_id, tenant_id="tenant_a", task_family_id=str(uuid4()), candidate_id="candidate_a",
            status="active", policy={"time_limit_minutes": 15}, instrument_snapshot={"text": "nul\x00content"},
            instrument_case_id="case", instrument_case_title="Case", instrument_assessment_format="memo",
            config_snapshot={"config": "unused"}, feedback_instance_content={"feedback": "unused"},
            created_at=now, updated_at=now,
        ))
        db.commit()
    statements = []
    event.listen(engine, "before_cursor_execute", lambda conn, cursor, statement, parameters, context, many: statements.append(statement))
    yield factory, session_id, statements
    engine.dispose()


def test_schema_reads_leave_raw_content_to_the_row_map(rows):
    from app.repositories.sql_store import SQLStore
    from app.repositories.sqlalchemy_repositories import SQLAlchemySessionRepository

    factory, session_id, statements = rows
    store = SQLStore(session_factory=factory, tenant_session_factory=factory)
    repository = SQLAlchemySessionRepository(store)
    for read in (
        lambda: [repository.get_session(UUID(session_id))],
        lambda: repository.list_sessions("tenant_a", limit=1),
    ):
        statements.clear()
        sessions = read()
        assert [str(session.id) for session in sessions] == [session_id]
        assert sessions[0].instrument_snapshot == {"text": "nul\x00content"}
        assert len(statements) == 1
        assert _heavy_columns(statements) == {"instrument_snapshot"}
    # The run dashboard and the staff session list do not read the snapshot.
    for read in (lambda: repository.get_sessions([UUID(session_id)]), lambda: repository.list_session_rows("tenant_a")):
        statements.clear()
        assert [(str(session.id), session.status) for session in read()] == [(session_id, "active")]
        assert len(statements) == 1 and _heavy_columns(statements) == set()
    # Staff/retention/export users of SQLRowMap keep the complete raw payload.
    raw = store.sessions.get(UUID(session_id))
    assert raw["feedback_instance_content"] == {"feedback": "unused"}
    assert raw["config_snapshot"] == {"config": "unused"}


def test_access_read_does_not_fetch_or_validate_snapshot(rows, monkeypatch):
    from app.repositories import session_reads

    factory, session_id, statements = rows
    monkeypatch.setattr(session_reads, "get_session_for_current_tenant", factory)
    session = session_reads.get_session_access(session_id)
    assert session.candidate_id == "candidate_a"
    assert session.policy == {"time_limit_minutes": 15}
    # The fixture snapshot has no flow_config: a dump without the key.
    # The row has no flow_config mapping: a malformed snapshot, not a retired one (item 41).
    assert session.scoring_protocol is None
    assert session_reads.get_session_access(str(uuid4())) is None
    assert statements and _heavy_columns(statements) == set()


def test_lock_shape_reads_light_columns_for_update(rows):
    from sqlalchemy.dialects import postgresql
    from app.repositories.session_reads import lock_session

    factory, session_id, statements = rows
    clauses = []
    with factory() as db:
        event.listen(db.get_bind(), "before_execute", lambda conn, clause, *rest: clauses.append(clause))
        session = lock_session(db, "tenant_a", session_id)
        assert lock_session(db, "tenant_b", session_id) is None
    assert (session.candidate_id, session.status, session.raw_content_purged_at) == ("candidate_a", "active", None)
    assert len(statements) == 2 and _heavy_columns(statements) == set()
    assert str(clauses[0].compile(dialect=postgresql.dialect())).endswith("FOR UPDATE")


def test_timebox_filter_keeps_trust_validation_and_order(rows, monkeypatch):
    from app.repositories import session_clock, timebox_events
    from app.repositories.sql_store_domains.events import SQLEventMap

    factory, session_id, statements = rows
    monkeypatch.setattr(timebox_events, "get_session_for_current_tenant", factory)
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    with factory() as db:
        for position, (event_type, actor, producer, payload) in enumerate((
            ("session_started", "candidate", "session_ingest", {"source": "preflight_accepted"}),
            ("workspace_message_appended", "candidate", "candidate_workspace", {"body": "unused"}),
            ("session_started", "system", "session_lifecycle", {"source": "preflight_accepted"}),
            ("session_timebox_tour_deferred", "system", "session_lifecycle", {}),
            ("cowork_tour_terminated", "candidate", "session_ingest", {"reason": "completed"}),
            ("session_timebox_started", "system", "session_lifecycle", {"source": "tour_completed"}),
        ), start=1):
            occurred_at = now + timedelta(seconds=30) if position >= 5 else now
            db.add(EventLogModel(id=str(uuid4()), tenant_id="tenant_a", session_id=session_id,
                event_type=event_type, payload=payload, stream_position=position, created_at=now,
                occurred_at=occurred_at, schema_version=SCHEMA_VERSION, event_schema_version=EVENT_PAYLOAD_SCHEMA_VERSION, actor=actor,
                producer=producer, trust_class="server_authoritative", producer_event_id=str(uuid4())))
        db.commit()
        full = [SQLEventMap._serialize(row) for row in db.scalars(select(EventLogModel).order_by(EventLogModel.stream_position))]
    session = {"id": session_id, "policy": {"time_limit_minutes": 15}}
    expected = session_clock.session_deadline(session, events=full)
    assert expected == now + timedelta(minutes=15, seconds=30)
    statements.clear()
    filtered = timebox_events.list_timebox_events(session_id)
    assert [row["stream_position"] for row in filtered] == [1, 3, 4, 5, 6]
    assert session_clock._session_started_event(session_id, events=filtered) == session_clock._session_started_event(session_id, events=full)
    assert session_clock._session_started_event(session_id, events=filtered)["stream_position"] == 3
    assert session_clock.session_deadline(session, events=filtered) == expected
    assert session_clock.session_deadline(session) == expected
    assert all("event_logs.event_type IN" in sql for sql in statements)
    # A caller holding the session lock reads in its own transaction.
    monkeypatch.setattr(timebox_events, "get_session_for_current_tenant", lambda: pytest.fail("opened a second session"))
    with factory() as db:
        assert timebox_events.list_timebox_events(session_id, db=db) == filtered


def test_save_path_timebox_read_keeps_its_scale_label():
    from types import SimpleNamespace
    from scripts.scale_read_checks import participant_read

    sql = "SELECT event_logs.id FROM event_logs WHERE event_logs.event_type IN (?)"
    frames = [SimpleNamespace(name=name) for name in ("list_timebox_events", "save_candidate_workspace_revision")]
    assert participant_read(sql, frames) == "save_timebox"
    assert participant_read(sql, frames[:1]) == "timebox"


def test_preflight_uses_exists_without_loading_events(monkeypatch):
    from app.services import assessment_preflight
    from app.repositories import workspace_poll

    session_id = uuid4()
    calls = []
    monkeypatch.setattr(workspace_poll, "has_preflight_acknowledgement", lambda sid: calls.append(sid) or True)
    assert assessment_preflight.has_candidate_preflight_acknowledgement(session_id)
    assert calls == [str(session_id)]
    assert not assessment_preflight.has_candidate_preflight_acknowledgement(session_id, events=[])


def test_feedback_retention_still_updates_only_raw_content(rows):
    from app.repositories.feedback_content import retain_feedback_content

    factory, session_id, statements = rows
    with factory() as db:
        row = db.get(SessionModel, session_id)
        row.policy = {"raw_content_opt_in": True}
        db.commit()
    statements.clear()
    with factory() as db:
        assert retain_feedback_content(db, tenant_id="tenant_a", session_id=session_id, instance_id="new", content={"text": "new"})
        db.commit()
    reads = [sql for sql in statements if sql.startswith("SELECT")]
    assert len(reads) == 1
    assert "instrument_snapshot" not in reads[0]
    assert "config_snapshot" not in reads[0]
    with factory() as db:
        row = db.get(SessionModel, session_id)
        assert row.feedback_instance_content == {"feedback": "unused", "new": {"text": "new"}}
        assert row.instrument_snapshot == {"text": "nul\x00content"}
        assert row.config_snapshot == {"config": "unused"}


def test_autosave_response_reads_saved_revision_once(monkeypatch):
    from app.services.candidate_workspace import workspace_service, store

    artifact = {"artifact_id": "artifact", "latest_revision_id": "newer"}
    monkeypatch.setattr(store, "save_candidate_workspace_revision", lambda **kwargs: "saved")
    monkeypatch.setattr(store.candidate_workspace_artifacts, "get", lambda key: artifact.copy())
    revisions = []
    def read(revision_id):
        revisions.append(revision_id)
        return {"revision_id": revision_id, "content": "saved content", "created_at": "2026-01-01"}
    monkeypatch.setattr(workspace_service, "get_revision", read)
    result = workspace_service.save_candidate_revision(
        tenant_id="tenant_a", session_id="session", candidate_id="candidate_a", artifact_id="artifact",
        base_revision_id="base", base_content_hash="hash", content="saved content", client_save_id="save")
    assert revisions == ["saved"]
    assert result["artifact"]["latest_revision_id"] == "saved"
    assert result["artifact"]["latest_revision"]["content"] == "saved content"


def test_conversation_reuses_authorized_session(monkeypatch):
    from types import SimpleNamespace
    from app import projections
    from app.services.candidate_workspace import workspace_service, session_repository

    monkeypatch.setattr(projections, "load_stream_slice", lambda *args, **kwargs: SimpleNamespace(
        messages=[], events=[], change_sets=[], artifact_revisions=[]))
    monkeypatch.setattr(workspace_service, "list_artifacts", lambda sid: [])
    def unexpected(*args, **kwargs):
        pytest.fail("conversation reloaded its authorized session")
    monkeypatch.setattr(session_repository, "get_session", unexpected)
    assert workspace_service.conversation_items(str(uuid4()), tenant_id="tenant_a", session={
        "candidate_id": "candidate_a", "policy": {}, "_instrument_snapshot": {},
    }) == {"items": [], "active_turn": None, "expiry": None, "live_progress": None}


def test_the_projection_and_the_python_rule_agree_on_each_stored_protocol_shape_in_sqlite(rows, monkeypatch):
    from app.repositories import session_reads

    factory, session_id, _ = rows
    monkeypatch.setattr(session_reads, "get_session_for_current_tenant", factory)

    def set_snapshot(snapshot) -> None:
        with factory() as db:
            db.execute(update(SessionModel).where(SessionModel.id == session_id).values(instrument_snapshot=snapshot))
            db.commit()

    def read_snapshot():
        with factory() as db:
            return db.scalar(select(SessionModel.instrument_snapshot).where(SessionModel.id == session_id))

    def read_locked():
        with factory() as db:
            return session_reads.lock_session(db, "tenant_a", session_id).scoring_protocol

    assert_projection_agrees(read_snapshot, set_snapshot,
                             lambda: session_reads.get_session_access(session_id).scoring_protocol, read_locked)
