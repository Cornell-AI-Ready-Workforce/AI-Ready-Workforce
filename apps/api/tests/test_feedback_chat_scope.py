"""The model routes other work to one fixed reply. Delivered history keeps the text."""

import json

import pytest

from app.services import feedback_chat
from steps_chat_bundle import steps_chat_bundle as bundle, steps_chat_record as chat_record
from test_feedback_chat import ChatProvider, reply


@pytest.mark.parametrize("prior", [False, True])
def test_scope_schema_keeps_prior_fixed_replies_separate_from_model_routes(prior):
    data = bundle()
    history = [
        dict(id="q1", role="candidate", text="Help with the next task."),
        dict(id="a1", role="assistant", text=feedback_chat.SCOPE_SENTENCE),
    ] if prior else []
    history.append(dict(id="q2", role="candidate", text=feedback_chat.SINGLE_FIRST_PROMPT))
    provider = ChatProvider(reply())
    prompt = feedback_chat.build_chat_prompt("SERVED_TEXT", chat_record(data), history)
    result = feedback_chat.generate_reply(prompt, tenant_id="tenant_a", session_id="fixture", call_id="call",
        provider=provider, bundle=data, history=history)
    assert (result.status, result.text) == ("delivered", reply()["answer"])
    [(sent, _, options)] = provider.calls
    assert json.loads(sent.split("## Evidence\n")[1].split("\n## Task")[0])["history"] == history[:-1]
    schema = options["response_schema"]
    assert schema["properties"]["branch"]["enum"] == ["off_topic", "reflection_request", "missing_evidence", "in_scope"]
    instructions = options["system_message"] + json.dumps(schema)
    assert "the task facts, what to try next" in options["system_message"]
    request = instructions if prior else instructions + sent
    assert all(s not in request for s in ("later_task", "later task", "Task 2", feedback_chat.SCOPE_SENTENCE))


def test_chat_rejects_retired_model_route_then_supplies_only_the_fixed_reply():
    retired = dict(reply("Here is help for the next task."), branch="later_task")
    provider = ChatProvider(retired, dict(retired, branch="off_topic", move_ids=["unknown"]))
    data = bundle()
    history = [dict(id="q1", role="candidate", text="Help with the next task.")]
    prompt = feedback_chat.build_chat_prompt("SERVED_TEXT", chat_record(data), history)
    result = feedback_chat.generate_reply(prompt, tenant_id="tenant_a", session_id="fixture", call_id="call",
        provider=provider, bundle=data, history=history)
    assert len(provider.calls) == 2
    assert result == feedback_chat.ChatResult(text=feedback_chat.SCOPE_SENTENCE, status="delivered")
