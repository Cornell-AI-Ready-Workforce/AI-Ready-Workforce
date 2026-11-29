"""The raw-content purge clears feedback chat text; the chat readers and the reply worker after a purge."""

import threading
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.entities import FeedbackChatMessageModel
from app.models.sessions import SessionModel
from app.repositories.runtime import session_repository
from app.services import feedback_chat, raw_content_purge
from app.services.jobs import _execute_job_with_principal
from helpers import create_frozen_session
from test_admin_policies import _expire_session
from test_feedback_chat import chat_context, post, post_and_deliver, reply_job
from test_raw_content_purge_atomicity import POLICY, _expired_session, _purge, _purge_events, _receipts, wiped  # noqa: F401
from test_raw_content_purge_runs import WAIT_SECONDS, _wait_for_session_lock_waiter

pytestmark = pytest.mark.usefixtures("wiped")


def _seed_chat(session_id: str) -> dict[str, tuple]:
    """A delivered candidate message and assistant reply; returns each row's kept columns by id."""
    now = datetime.now(timezone.utc)
    rows = [FeedbackChatMessageModel(id=str(uuid4()), tenant_id="tenant_a", session_id=session_id, role=role,
                                     text=body, created_at=now, llm_call_id=llm_call_id, status="delivered")
            for role, body, llm_call_id in (("candidate", "PRIVATE question", None),
                                            ("assistant", "PRIVATE reply", str(uuid4())))]
    with SessionLocal() as db:
        db.add_all(rows)
        db.commit()
        return {row.id: (row.role, row.status, row.created_at, row.llm_call_id) for row in rows}


def _chat(session_id: str) -> dict[str, tuple]:
    with SessionLocal() as db:
        rows = db.scalars(select(FeedbackChatMessageModel).where(FeedbackChatMessageModel.session_id == session_id))
        return {row.id: (row.text, (row.role, row.status, row.created_at, row.llm_call_id)) for row in rows}


def test_a_purge_clears_the_chat_text_of_its_session_only_and_reports_it(client, admin_headers) -> None:
    purged = _expired_session("chat_purged")
    kept = str(create_frozen_session(candidate_id="chat_kept", status="submitted", policy=POLICY).id)
    purged_columns, kept_columns = _seed_chat(purged), _seed_chat(kept)

    dry = client.post("/v1/admin/policies/purge-expired", headers=admin_headers, json={"dry_run": True})
    assert dry.status_code == 200, dry.text
    assert dry.json()["proof"][0]["feedback_chat_messages_purged"] == 2
    assert {text for text, _ in _chat(purged).values()} == {"PRIVATE question", "PRIVATE reply"}

    response = _purge(client, admin_headers)

    assert response.status_code == 200, response.text
    [proof] = response.json()["proof"]
    assert (proof["session_id"], proof["feedback_chat_messages_purged"]) == (purged, 2)
    assert proof["post_purge_verified"] is True and proof["remaining_raw_content_fields"] == []
    assert _chat(purged) == {message_id: ("", columns) for message_id, columns in purged_columns.items()}
    assert {message_id: text for message_id, (text, _) in _chat(kept).items()} == {
        message_id: "PRIVATE question" if columns[0] == "candidate" else "PRIVATE reply"
        for message_id, columns in kept_columns.items()}
    [event] = _purge_events(purged)
    assert event["payload"]["cleared"]["feedback_chat_messages"] == 2
    assert {"store": "feedback_chat_messages", "key": purged, "field": "text"} in event["payload"]["content_stores"]
    [receipt] = _receipts(purged)
    assert receipt["metadata"] == event["payload"]
    assert "PRIVATE" not in repr(event) + repr(receipt) + response.text


def test_a_session_purged_before_the_chat_clear_has_its_chat_text_cleared_by_the_next_run(
        client, admin_headers, monkeypatch) -> None:
    session_id = _expired_session("chat_purged_earlier")
    columns = _seed_chat(session_id)
    with monkeypatch.context() as earlier_code:
        earlier_code.setattr(raw_content_purge, "purge_feedback_chat_text", lambda *_args, **_kwargs: 0)
        assert _purge(client, admin_headers).status_code == 200
    with SessionLocal() as db:
        assert db.get(SessionModel, session_id).raw_content_purged_at is not None
    assert len(_purge_events(session_id)) == 1
    assert {text for text, _ in _chat(session_id).values()} == {"PRIVATE question", "PRIVATE reply"}

    repair = _purge(client, admin_headers)

    assert repair.status_code == 200, repair.text
    assert repair.json()["proof"][0]["feedback_chat_messages_purged"] == 2
    assert _chat(session_id) == {message_id: ("", kept) for message_id, kept in columns.items()}
    second = _purge_events(session_id)[1]["payload"]
    assert second["content_stores"] == [{"store": "feedback_chat_messages", "key": session_id, "field": "text"}]
    assert len(_receipts(session_id)) == 2
    assert _purge(client, admin_headers).json()["purged_session_ids"] == []
    assert (len(_purge_events(session_id)), len(_receipts(session_id))) == (2, 2)


def _chat_session(client, admin_headers, monkeypatch) -> tuple[dict, list[list[str]]]:
    """An opted-in, expired chat session with one delivered exchange; the fake model records each history."""
    context = chat_context(client, admin_headers, monkeypatch)
    session = session_repository.get_session(UUID(context["session_id"]))
    session_repository.save_session(session.model_copy(update={"policy": {**session.policy, **POLICY}}))
    histories: list[list[str]] = []

    def generate(*_args, history, **_kwargs):
        histories.append([item["text"] for item in history])
        return feedback_chat.ChatResult(text="PRIVATE reply", status="delivered")

    monkeypatch.setattr(feedback_chat, "generate_reply", generate)
    monkeypatch.setattr(feedback_chat, "get_assistant_provider", lambda **_: None)
    post_and_deliver(client, context, "PRIVATE question")
    _expire_session(context["session_id"])
    return context, histories


def _in_thread(target) -> tuple[threading.Thread, list]:
    outcome: list = []

    def run() -> None:
        try:
            outcome.append(target())
        except Exception as exc:  # The main thread asserts on the outcome.
            outcome.append(exc)

    return threading.Thread(target=run, daemon=True), outcome


def test_chat_reads_writes_and_the_reply_worker_after_a_purge(
        client, admin_headers, hiring_specialist_headers, monkeypatch) -> None:
    context, histories = _chat_session(client, admin_headers, monkeypatch)
    session_id = context["session_id"]
    pending = post(client, context, "PRIVATE second question").json()["reply"]
    path = f"/v1/sessions/{session_id}/feedback-chat"

    assert _purge(client, admin_headers).json()["proof"][0]["feedback_chat_messages_purged"] == 3

    for response in (client.get(path, headers=context["headers"]),
                     client.post(f"{path}/messages", headers=context["headers"], json={"text": "PRIVATE new"})):
        assert (response.status_code, response.json()["detail"]) == (410, "feedback_instance_content_unavailable")
    assert len(_chat(session_id)) == 4
    staff = client.get(path, headers=hiring_specialist_headers)
    assert staff.status_code == 200, staff.text
    assert [(message["role"], message["text"], message["status"]) for message in staff.json()["messages"]] == [
        ("candidate", "", "delivered"), ("assistant", "", "delivered"),
        ("candidate", "", "delivered"), ("assistant", "", "pending")]
    result = _execute_job_with_principal(reply_job(context, pending["id"]))
    assert (result["status"], result["failure_code"], len(histories)) == ("failed", "provider_error", 1)
    assert {text for text, _ in _chat(session_id).values()} == {""}


def test_a_purge_waits_until_the_reply_inputs_are_read(client, admin_headers, monkeypatch) -> None:
    """The purge starts between the feedback read and the history read; the model never gets a cleared row."""
    context, histories = _chat_session(client, admin_headers, monkeypatch)
    pending = post(client, context, "PRIVATE second question").json()["reply"]
    purge, outcome = _in_thread(lambda: _purge(client, admin_headers))

    def record_then_purge(*_args, **_kwargs):
        purge.start()
        purge.join(1)  # Without the worker's session row lock the purge commits here.
        if purge.is_alive():
            _wait_for_session_lock_waiter()  # The purge waits on the worker's session row lock.
        return context["record"]

    monkeypatch.setattr(feedback_chat, "_session_record", record_then_purge)
    real_generate = feedback_chat.generate_reply

    def generate_after_the_purge(*args, **kwargs):
        purge.join(WAIT_SECONDS)
        return real_generate(*args, **kwargs)

    monkeypatch.setattr(feedback_chat, "generate_reply", generate_after_the_purge)
    try:
        result = _execute_job_with_principal(reply_job(context, pending["id"]))
    finally:
        purge.join(WAIT_SECONDS)  # The purge must stop before the wiped fixture deletes the rows.
    assert not purge.is_alive()

    [response] = outcome
    assert response.json()["proof"][0]["feedback_chat_messages_purged"] == 3
    assert histories[-1] == ["PRIVATE question", "PRIVATE reply", "PRIVATE second question"]
    assert (result["status"], result["failure_code"]) == ("failed", "provider_error")
    assert {text for text, _ in _chat(context["session_id"]).values()} == {""}


def test_a_reply_whose_model_call_outlasts_the_purge_stores_no_text(client, admin_headers, monkeypatch) -> None:
    context, histories = _chat_session(client, admin_headers, monkeypatch)
    pending = post(client, context, "PRIVATE second question").json()["reply"]

    def purge_during_the_call(*_args, **_kwargs):
        assert _purge(client, admin_headers).status_code == 200
        return feedback_chat.ChatResult(text="PRIVATE late reply", status="delivered")

    monkeypatch.setattr(feedback_chat, "generate_reply", purge_during_the_call)

    result = _execute_job_with_principal(reply_job(context, pending["id"]))

    assert (result["status"], result["failure_code"]) == ("failed", "provider_error")
    assert {text for text, _ in _chat(context["session_id"]).values()} == {""}
    events = session_repository.list_events(UUID(context["session_id"]))
    assert events[-1]["event_type"] == "feedback_chat_reply_failed"
    assert events[-1]["payload"]["content_ref"]["content_length"] == 0


def test_a_message_post_waiting_on_the_purge_lock_is_refused(client, admin_headers, monkeypatch) -> None:
    context, _histories = _chat_session(client, admin_headers, monkeypatch)
    path = f"/v1/sessions/{context['session_id']}/feedback-chat/messages"
    writer, outcome = _in_thread(lambda: client.post(path, headers=context["headers"], json={"text": "PRIVATE late"}))
    real_append = raw_content_purge.append_purge_event

    def append_then_hold(db, **kwargs):
        real_append(db, **kwargs)
        writer.start()
        _wait_for_session_lock_waiter()  # The POST passed its feedback read and waits on the session row lock.

    monkeypatch.setattr(raw_content_purge, "append_purge_event", append_then_hold)
    try:
        assert _purge(client, admin_headers).status_code == 200
    finally:
        writer.join(WAIT_SECONDS)
    assert not writer.is_alive()

    [response] = outcome
    assert (response.status_code, response.json()["detail"]) == (410, "feedback_instance_content_unavailable")
    assert {text for text, _ in _chat(context["session_id"]).values()} == {""}
    assert len(_chat(context["session_id"])) == 2
