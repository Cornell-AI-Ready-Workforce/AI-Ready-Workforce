"""The reply path of the steps_v1 feedback chat."""

from __future__ import annotations

import json

import pytest

from app.providers.smoke_provider import SmokeProvider
from app.repositories.runtime import session_repository
from app.services import feedback_chat, steps_chat
from app.services.feedback_labels import feedback_labels_for_bundle, render_feedback_labels
from app.services.steps_records import StepsRecordsError
from app.services.steps_chat_prompt import STEPS_CHAT_PROMPT
from test_feedback_chat import ChatProvider, reply, reply_job
from test_steps_chat import scored_chat_session
from test_steps_score_job import PERSON, _served, steps  # noqa: F401

ACTION = "Open the final plan after the AI's last change and read it before you submit."


def steps_bundle(sid):
    served = _served(sid)
    record = feedback_chat._session_record(sid, tenant_id="tenant_a", served=served)
    return {**record["feedback_bundle"], "served_feedback": {"text": served[1]["text"], "cards": record["cards"]}}


def raise_records(**_):
    raise StepsRecordsError("steps_records_unavailable")


def raise_purged(*_):
    raise ValueError("feedback_chat_steps_revision_purged")


@pytest.mark.parametrize("name,fault,code", [("steps_packet_inputs", raise_records, "steps_records_unavailable"),
                                             ("_revisions", raise_purged, "feedback_chat_steps_revision_purged")])
def test_a_steps_read_failure_in_the_reply_job_keeps_an_explicit_code(steps, monkeypatch, caplog, name, fault, code):  # noqa: F811
    from app.services.jobs import _execute_job_with_principal

    sid = scored_chat_session(steps)
    who = dict(session_id=sid, tenant_id="tenant_a", candidate_id=PERSON)
    exchange = feedback_chat.submit_message(**who, text="Why did I get this step?")
    monkeypatch.setattr(steps_chat, name, fault)
    monkeypatch.setattr(feedback_chat, "get_assistant_provider", lambda **_: pytest.fail("provider reached"))
    _execute_job_with_principal(reply_job({"session_id": str(sid)}, str(exchange.reply.id)))
    failed = [event["payload"] for event in session_repository.list_events(sid)
              if event["event_type"] == "feedback_chat_reply_failed"]
    assert [payload["failure_code"] for payload in failed] == ["feedback_chat_bundle_unavailable"]
    assert f"feedback_chat_record_unavailable error_code={code}" in caplog.text


def test_a_final_read_step_tip_stays_an_action(steps):  # noqa: F811
    data = steps_bundle(scored_chat_session(steps))
    assert "dil_6" in {move["move_id"] for move in data["moves"]}
    output = {**reply("This step needs the final plan read again after the AI's last change."), "move_ids": ["dil_6"],
              "suggestion": dict(move_id="dil_6", kind="action", message=None, action=ACTION,
                                 priority_reason="fixture", fact_refs=[])}

    class ActionSmoke(SmokeProvider):
        def evaluate_structured(self, prompt, *, context, **kwargs):
            if context.purpose == "feedback_assistant_chat":
                return self._output(json.dumps(output))
            return super().evaluate_structured(prompt, context=context, **kwargs)

    history = [dict(id="q1", role="candidate", text="What should I do next time?")]
    result = feedback_chat.generate_reply("prompt", tenant_id="tenant_a", session_id="fixture", call_id="r1",
                                          provider=ActionSmoke(agent_type="assistant"), bundle=data, history=history)
    assert result.status == "delivered" and result.example_omitted is False
    assert (result.reply.suggestion.kind, result.reply.suggestion.action) == ("action", ACTION)
    assert result.text.endswith("\n" + ACTION)
    assert [steps_chat.tip_kind(move_id) for move_id in ("dil_6", "dil_7", "dil_9")] == ["action", "action", "message"]


def test_a_steps_bundle_receives_the_steps_chat_prompt(steps):  # noqa: F811
    data = steps_bundle(scored_chat_session(steps))
    provider = ChatProvider(reply())
    history = [dict(id="q1", role="candidate", text="Explain my feedback.")]
    result = feedback_chat.generate_reply("prompt", tenant_id="tenant_a", session_id="fixture", call_id="r1",
                                          provider=provider, bundle=data, history=history)
    assert result.status == "delivered"
    labels = feedback_labels_for_bundle(data)
    assert provider.calls[0][2]["system_message"] == render_feedback_labels(STEPS_CHAT_PROMPT, labels)


def test_feedback_reply_reads_one_snapshot_while_holding_the_session_lock(steps):  # noqa: F811 - imported pytest fixture
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    from app.db.router import get_session_for_tenant

    sid = scored_chat_session(steps)
    exchange = feedback_chat.submit_message(
        session_id=sid, tenant_id="tenant_a", candidate_id=PERSON, text="Why did I get this step?",
    )
    snapshots = []

    def record_transaction(session, transaction, connection):
        if not transaction.nested:
            snapshots.append((session, connection.get_isolation_level()))

    with get_session_for_tenant("tenant_a") as db:
        event.listen(Session, "after_begin", record_transaction)
        try:
            _, _, history = feedback_chat._reply_inputs(
                db, session_id=str(sid), tenant_id="tenant_a", message_id=str(exchange.message.id),
            )
        finally:
            event.remove(Session, "after_begin", record_transaction)
        assert history[-1]["text"] == "Why did I get this step?"
        assert snapshots == [(db, "REPEATABLE READ")]
