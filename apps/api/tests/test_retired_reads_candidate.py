"""L539: the feedback chat surfaces refuse a session whose served score has a protocol other than steps_v1."""

from uuid import UUID

import pytest
from helpers import steps_score
from retired_rows import RETIRED, column_value, detail, store_retired_score
from sqlalchemy import func, select, update
from test_feedback_chat import chat_context, post, reply_job
from test_retired_reads_candidate_runs import _assert_retired
from test_self_reflection import _launch_condition_session, _set_status

from app.db.router import get_session_for_tenant
from app.models.entities import FeedbackChatMessageModel, ScoreResultModel
from app.models.sessions import SessionModel
from app.repositories.runtime import session_repository
from app.schemas.score_protocols import ScoringProtocolRetiredError
from app.services import feedback_chat, jobs
from app.services.feedback_instances import first_served_feedback, serve_feedback_instance



def _retired_debrief(protocol):
    # The None kind is a debrief without the scoring_protocol key, as the legacy scorer left it.
    return {} if protocol is None else {"scoring_protocol": protocol}


@pytest.fixture(params=RETIRED)
def retired_chat(request, client, admin_headers, monkeypatch):
    context = _launch_condition_session(client, admin_headers, monkeypatch, feedback_condition="ai_feedback_chat")
    _set_status(context["session_id"])
    session_id = UUID(context["session_id"])
    result_id = store_retired_score(session_id, protocol=request.param)
    with get_session_for_tenant("tenant_a") as db:
        run_id = db.scalar(select(ScoreResultModel.score_run_id).where(ScoreResultModel.id == result_id))
    score = steps_score(session_id).model_copy(update={"score_run_id": UUID(run_id)})
    serve_feedback_instance(session_id=session_id, tenant_id="tenant_a", score=score, feedback_condition="ai_feedback_chat",
                            content={"text": "RETIRED_TEXT", "debrief": _retired_debrief(request.param)})
    return {**context, "session_uuid": session_id, "protocol": request.param}


def _chat_writes(session_id):
    with get_session_for_tenant("tenant_a") as db:
        messages = db.scalar(select(func.count()).select_from(FeedbackChatMessageModel).where(
            FeedbackChatMessageModel.session_id == str(session_id)))
    events = {event["event_type"] for event in session_repository.list_events(session_id)}
    return messages, events & {"feedback_chat_opened", "feedback_chat_message_submitted"}


def test_feedback_chat_endpoints_answer_409_and_write_nothing(client, admin_headers, retired_chat):
    path = f"/v1/sessions/{retired_chat['session_id']}/feedback-chat"
    # The candidate reads check the served receipt first; the staff read checks the served score.
    protocol = retired_chat["protocol"]
    _assert_retired(client.get(path, headers=retired_chat["headers"]), detail(protocol, dump=True))
    _assert_retired(post(client, retired_chat, "Explain my feedback."), detail(protocol, dump=True))
    _assert_retired(client.get(path, headers=admin_headers), detail(protocol))
    assert _chat_writes(retired_chat["session_uuid"]) == (0, set())


def test_feedback_chat_services_raise_for_a_retired_row(retired_chat):
    session = session_repository.get_session(retired_chat["session_uuid"])
    # availability reads the served score row; first_served_feedback reads the receipt's debrief.
    reads = ((lambda: feedback_chat.availability(session), False),
             (lambda: first_served_feedback(tenant_id="tenant_a", session_id=session.id), True))
    for read, dump in reads:
        with pytest.raises(ScoringProtocolRetiredError, match=f"^{detail(retired_chat['protocol'], dump=dump)}$"):
            read()


@pytest.mark.parametrize("protocol", RETIRED)
def test_a_pending_chat_reply_fails_without_a_model_call(client, admin_headers, monkeypatch, protocol):
    real_record = feedback_chat._session_record
    context = chat_context(client, admin_headers, monkeypatch)
    response = post(client, context, "Explain my feedback.")
    assert response.status_code == 202, response.text
    reply_id = response.json()["reply"]["id"]
    # The stored rows turn retired after the message was queued, as at the L539 deploy.
    monkeypatch.setattr(feedback_chat, "_session_record", real_record)
    session_id = context["session_id"]
    with get_session_for_tenant("tenant_a") as db:
        db.execute(update(ScoreResultModel).where(ScoreResultModel.session_id == session_id).values(
            scoring_protocol=column_value(protocol)))
        row = db.scalar(select(SessionModel).where(SessionModel.id == session_id))
        row.feedback_instance_content = {key: {**value, "debrief": _retired_debrief(protocol)}
                                         for key, value in row.feedback_instance_content.items()}
        db.commit()
    calls = []
    monkeypatch.setattr(feedback_chat, "get_assistant_provider", lambda **kwargs: calls.append(kwargs))
    with pytest.raises(ScoringProtocolRetiredError, match=f"^{detail(protocol, dump=True)}$"):
        jobs._execute_job_with_principal(reply_job(context, reply_id))
    with get_session_for_tenant("tenant_a") as db:
        assert db.scalar(select(FeedbackChatMessageModel.status).where(FeedbackChatMessageModel.id == reply_id)) == "pending"
    assert calls == []
