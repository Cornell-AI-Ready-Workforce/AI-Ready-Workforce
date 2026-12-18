"""Chat gates run after the session lock and use one read of the message history."""
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import event

from app.models.assessments import AssessmentParticipantModel
from app.models.entities import FeedbackChatMessageModel
from app.models.events import EventLogModel
from app.models.jobs import JobRunModel
from app.models.sessions import SessionModel
from app.services import feedback_chat as chat
from test_hot_json_reads import projected_store as projected_store


@pytest.mark.parametrize("state", ["new", "opened", "closed", "launched", "unlaunched", "foreign", "purged"])
def test_locked_chat_state(projected_store, state):
    factory, ((sid, *_), _) = projected_store
    engine = factory.kw["bind"]
    EventLogModel.__table__.create(engine)
    with factory.begin() as db:
        if state in {"opened", "closed", "foreign"}:
            tenant = "tenant_b" if state == "foreign" else "tenant_a"
            chat._append_locked(db, sid, tenant, "feedback_chat_closed" if state == "closed" else "feedback_chat_opened", {})
        if state in {"launched", "unlaunched", "foreign"}:
            db.add(AssessmentParticipantModel(
                id=str(uuid4()), organization_id="tenant_b" if state == "foreign" else "tenant_a",
                task_family_id=str(uuid4()), session_id=None if state == "unlaunched" else str(uuid4()),
                source_session_id=sid, participant_label="Fixture", participant_email="case@example.test",
                launch_token_hash=uuid4().hex,
            ))
        if state == "purged":
            db.get(SessionModel, sid).raw_content_purged_at = datetime.now(timezone.utc)
    queries = []
    event.listen(engine, "before_cursor_execute", lambda _, __, sql, *args: queries.append(sql))
    with factory() as db:
        if state in {"purged", "closed", "launched"}:
            with pytest.raises(HTTPException) as failure:
                chat._lock_open(db, sid, "tenant_a")
            assert failure.value.status_code == (410 if state == "purged" else 409)
        else:
            assert chat._lock_open(db, sid, "tenant_a") is (state == "opened")
    assert len(queries) == (1 if state == "purged" else 2)


def test_delivered_history_includes_no_foreign_or_other_session_messages(projected_store):
    factory, ((sid, *_), (other, *_)) = projected_store
    engine = factory.kw["bind"]
    for model in (FeedbackChatMessageModel, JobRunModel):
        model.__table__.create(engine)
    with factory.begin() as db:
        now = datetime.now(timezone.utc)
        for key, session, tenant in (("b", sid, "a"), ("a", sid, "a"), ("c", other, "a"), ("d", sid, "b")):
            db.add(FeedbackChatMessageModel(id=key, tenant_id="tenant_" + tenant, session_id=session,
                                           role="candidate", text="Test", status="delivered", created_at=now))
    with factory() as db:
        assert [row.id for row in chat._expire_pending(db, sid, "tenant_a")] == ["a", "b"]


def test_chat_reads_the_served_score_inside_the_callers_snapshot(projected_store):
    from uuid import UUID
    from app.models.score_reports import ScoreResultModel
    from app.repositories.runtime import scoring_repository

    factory, ((sid, rid, _), (foreign_sid, other, _)) = projected_store
    with factory() as db:
        run_id = db.get(ScoreResultModel, rid).score_run_id
        other_run_id = db.get(ScoreResultModel, other).score_run_id
        score = scoring_repository.get_score_for_run(UUID(sid), run_id, db=db)
        assert score.id == UUID(rid)
        assert scoring_repository.get_score_for_run(UUID(sid), other_run_id, db=db) is None
        assert scoring_repository.get_score_for_run(UUID(foreign_sid), run_id, db=db) is None
        assert db.in_transaction()
