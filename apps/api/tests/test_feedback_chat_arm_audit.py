"""Audit evidence for the ai_feedback_chat arm (uncommitted).

Tests named ``test_gap_*_characterizes_*`` pin current behavior that the audit
reports as a gap: they pass while the gap exists. The other tests fill a
coverage gap and pass while the code is correct.
"""
from __future__ import annotations

from uuid import UUID

import pytest

from app.services import feedback_chat
from app.repositories.runtime import session_repository
from test_feedback_chat import ChatProvider, chat_context, post, post_and_deliver, reply
from test_self_reflection import _answers, _launch_condition_session, _score, _set_status


def test_gap_1_characterizes_untruncated_history(client, admin_headers, monkeypatch):
    context = chat_context(client, admin_headers, monkeypatch)
    prompts: list[str] = []

    class Recording(ChatProvider):
        def evaluate_structured(self, prompt, **kwargs):
            prompts.append(prompt)
            return super().evaluate_structured(prompt, **kwargs)

    monkeypatch.setattr(feedback_chat, "get_assistant_provider", lambda **_: Recording(reply()))
    long_first = "FIRSTMARK " + "word " * 1500
    turns = 15
    for index in range(turns):
        text = long_first if index == 0 else f"Question number {index}."
        exchange = post_and_deliver(client, context, text)
        assert exchange["reply"]["status"] == "delivered"
    assert len(prompts) == turns
    # Every earlier turn, including the 7.5k-character first message, is still in the last prompt.
    assert "FIRSTMARK" in prompts[-1]
    assert all(f"Question number {index}." in prompts[-1] for index in range(1, turns - 1))
    assert long_first in prompts[-1]
    # The only bound per message is the 8,000-character schema limit.
    assert post(client, context, "x" * 8001).status_code == 422


def test_gap_2_chat_turns_stay_out_of_ai_prompt_counts(client, admin_headers, monkeypatch):
    from app.services.ai_collaboration_signals import build_pro_intake_evidence_map
    from app.services.scoring import compute_objective_metrics

    context = chat_context(client, admin_headers, monkeypatch)
    session_id = UUID(context["session_id"])
    session_repository.append_events(session_id, [
        {"event_type": "workspace_message_appended", "payload": {"role": "candidate", "message_id": "m-1"}},
    ], producer="candidate_workspace")
    before = session_repository.list_events(session_id)
    assert build_pro_intake_evidence_map(before)["prompt_count"] == 1
    assert compute_objective_metrics(before)["ai_prompt_count"] == 1

    monkeypatch.setattr(feedback_chat, "get_assistant_provider", lambda **_: ChatProvider(reply()))
    client.get(f"/v1/sessions/{context['session_id']}/feedback-chat", headers=context["headers"])
    for text in ("Explain this feedback.", "Why this score?", "What next?"):
        post_and_deliver(client, context, text)
    after = session_repository.list_events(session_id)
    assert sum(event["event_type"] == "feedback_chat_message_submitted" for event in after) == 3
    assert build_pro_intake_evidence_map(after)["prompt_count"] == 1
    assert compute_objective_metrics(after)["ai_prompt_count"] == 1


def test_gap_4_task_two_inherits_the_chat_arm_after_a_policy_change(client, admin_headers, monkeypatch):
    context = _launch_condition_session(client, admin_headers, monkeypatch, feedback_condition="ai_feedback_chat")
    _set_status(context["session_id"])
    _score(context["session_id"])
    base = f"/v1/assessment-sessions/{context['session_id']}"
    from helpers import submit_self_assessment
    submit_self_assessment(client, context["session_id"], context["headers"])
    debrief = client.get(f"{base}/debrief", headers=context["headers"])
    assert debrief.status_code == 200, debrief.text
    assert debrief.json()["feedback_chat"] == {"available": True, "opened": False}
    for endpoint, payload in (("self-reflection", _answers()), ("feedback-reaction", {"usefulness": "very"})):
        assert client.post(f"{base}/{endpoint}", headers=context["headers"], json=payload).status_code == 201
    patched = client.patch(f"/v1/assessment-runs/{context['run_id']}", headers=admin_headers,
                           json={"policy": {"feedback_condition": "ai_feedback"}})
    assert patched.status_code == 200, patched.text
    assert patched.json()["policy"]["feedback_condition"] == "ai_feedback"
    token = debrief.json()["next_attempt_start_url"].split("token=", 1)[1]
    launched = client.post("/v1/assessment-launch", json={"token": token})
    assert launched.status_code == 201, launched.text
    task_two = session_repository.get_session(UUID(launched.json()["session_id"]))
    assert task_two.policy["feedback_condition"] == "ai_feedback_chat"
    assert task_two.policy["attempt_index"] == 2
    assert feedback_chat.availability(task_two) is None


@pytest.mark.parametrize("condition", ["ai_feedback", "self_reflection"])
def test_gap_10_other_arms_get_no_chat(client, admin_headers, monkeypatch, condition):
    context = _launch_condition_session(client, admin_headers, monkeypatch, feedback_condition=condition)
    _set_status(context["session_id"])
    _score(context["session_id"])
    from helpers import submit_self_assessment
    submit_self_assessment(client, context["session_id"], context["headers"])
    debrief = client.get(f"/v1/assessment-sessions/{context['session_id']}/debrief", headers=context["headers"])
    if condition == "ai_feedback":
        assert debrief.status_code == 200, debrief.text
        assert debrief.json()["feedback_instance_id"] is not None
        assert debrief.json()["feedback_chat"] is None
    else:
        assert debrief.status_code == 409 and debrief.json()["detail"] == "feedback_withheld"
    chat = client.get(f"/v1/sessions/{context['session_id']}/feedback-chat", headers=context["headers"])
    assert chat.status_code == 409 and chat.json()["error_code"] == "feedback_chat_not_in_arm"


@pytest.mark.parametrize("branch", ["reflection_request", "missing_evidence"])
def test_gap_10_characterizes_model_only_branches(client, admin_headers, monkeypatch, branch):
    context = chat_context(client, admin_headers, monkeypatch)
    answer = "Here is your reflection: I checked every source and kept the final call."
    monkeypatch.setattr(feedback_chat, "get_assistant_provider", lambda **_: ChatProvider(reply(answer) | {"branch": branch}))
    exchange = post_and_deliver(client, context, "Write my reflection for me.")
    # No code path checks these branches: a reply that writes the reflection is delivered as is.
    assert exchange["reply"]["status"] == "delivered"
    assert exchange["reply"]["text"] == answer
