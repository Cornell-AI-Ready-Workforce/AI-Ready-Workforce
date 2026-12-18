"""Task 1 packet construction keeps export provenance without looking up old scores."""
from uuid import uuid4

import pytest
from sqlalchemy import event

from app.models.assessments import ScenarioAssignmentModel, ScenarioCopyModel
from app.models.sessions import SessionModel
from app.services import research_exports as exports
from test_hot_json_reads import projected_store as projected_store


@pytest.mark.parametrize("copy", ["none", "foreign", "current", "newer"])
def test_packet_matches_export_with_no_history_and_one_session_read(projected_store, copy):
    factory, ((sid, *_), (foreign_id, *_)) = projected_store
    engine = factory.kw["bind"]
    for model in [ScenarioAssignmentModel, ScenarioCopyModel,
                  *(exports._SESSION_ORDER[name][0] for name in exports.PACKET_RAW_RECORD_CLASSES)]:
        model.__table__.create(engine)
    with factory.begin() as db:
        session = db.get(SessionModel, sid)
        session.instrument_snapshot = {"task_family": {"family_version": 2}}
        if copy != "none":
            tenant = "tenant_b" if copy == "foreign" else "tenant_a"
            assignment = str(uuid4())
            db.add(ScenarioAssignmentModel(id=assignment, tenant_id=tenant, scenario_id=str(uuid4()),
                   scenario_slug="demo", scenario_name="Demo", source_version=4, task_family_id=session.task_family_id,
                   run_id=str(uuid4()), task_count=1, assigned_by="staff", idempotency_key=str(uuid4())))
            db.add(ScenarioCopyModel(tenant_id=tenant, task_family_id=session.task_family_id, assignment_id=assignment,
                   created_by="staff", source_version=4, family_version=3 if copy == "newer" else 2))
        db.flush()
        source = exports.load_provenance(db, "tenant_a", [session])
        expected = exports._raw_scope_records(participants=[], sessions=[session], provenance=source)["sessions"]
    calls = []
    event.listen(engine, "before_cursor_execute", lambda _, __, sql, *args: calls.append(sql))
    with factory() as db:
        got = exports.packet_session_records(db, tenant_id="tenant_a", session_ids=[sid, foreign_id], report_session_ids=[])

    assert got["sessions"] == expected
    assert got["sessions"][0]["library_version"] == (4 if copy == "current" else None)
    assert got["scores"] == got["feedback_chat_messages"] == []
    assert len(calls) == len(exports.PACKET_RAW_RECORD_CLASSES) + 1
