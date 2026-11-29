import json
from dataclasses import replace
from uuid import UUID

import pytest

from app.providers.smoke_provider import SmokeProvider
from app.services import feedback_chat
from app.repositories.runtime import session_repository
from test_self_reflection import _launch_condition_session, _set_status, _score
from steps_chat_bundle import SOURCE_ID, steps_chat_bundle as bundle, steps_chat_record as chat_record


def test_chat_tags_person_messages_from_scorer_windows():
    record = chat_record()
    record["feedback_bundle"]["messages"] = [
        dict(message_id="platform-reply", role="assistant", body="Synthetic platform reply."),
        dict(message_id="c1", role="candidate", body="Synthetic answer.", answers="platform-reply"),
        dict(message_id="a1", role="assistant", body="Synthetic AI output."),
        dict(message_id="c2", role="candidate", body="Synthetic later request."),
        dict(message_id="unlisted", role="candidate", body="Synthetic unlisted message."),
    ]
    record["scoring_evidence"].update(setup_prompt_ids=["c1"], later_prompt_ids=["c2"])
    prompt = feedback_chat.build_chat_prompt("SERVED_TEXT", record, [])
    data = json.loads(prompt.split("## Evidence\n")[1].split("\n## Task")[0])
    assert [(row["message_id"], row.get("window")) for row in data["messages"]] == [
        ("platform-reply", None), ("c1", "setup"), ("a1", None), ("c2", "later"), ("unlisted", None)]
    assert all("window" not in row for row in record["feedback_bundle"]["messages"])


class ChatProvider(SmokeProvider):
    def __init__(self, *results):
        super().__init__(agent_type="assistant")
        self.results = iter(results)
        self.calls = []

    def evaluate_structured(self, prompt, *, context, response_schema, **kwargs):
        self.calls.append((prompt, context, {**kwargs, "response_schema": response_schema}))
        value = next(self.results)
        if isinstance(value, Exception):
            raise value
        if isinstance(value, str):
            return replace(self._output(""), content=value)
        return replace(self._output(""), content=json.dumps(value))


def reply(answer="Explain one recorded action.", **kwargs):
    return dict(answer=answer, evidence_refs=[], flagged_move_id=None, flagged_plan_item_id=None, move_ids=[], branch="in_scope", suggestion=None,
                review_kind=None, **kwargs)


def test_chat_prompt_uses_updated_evidence_and_reflection_rules():
    from app.services.feedback_prose import WRITING_STANDARD

    for sentence in (
        "Explain each score, label and verdict as the record gives it. When the evidence raises a doubt about one, flag it as the next rules say.",
        "Write every sentence as yourself, to the person; the reflection stays in the person's own words.",
        "Put the source fact and its quote next to what the card says; the flag carries the doubt to the research team.",
        "Say that the message could fit the rule. The label stays as recorded, and the research team decides the case.",
        "Keep model confidence, hidden evaluation details, an answer key, a judge and a reviewer out of the answer. When the person asks how sure the feedback is, say in one sentence that the feedback gives no certainty rating, then answer the rest of the question.",
        "When you cite a clicked option, say that the person chose it from the AI's options.",
    ):
        assert sentence in feedback_chat.CHAT_PROMPT
    assert "Return only the JSON" not in feedback_chat.CHAT_PROMPT
    assert "Write about what the person did with the AI and what to do next. The feedback measures AI fluency only: it says nothing about the person's suitability for a job, gives no score or count of moves, and says nothing about how sure you are." in WRITING_STANDARD
    examples = feedback_chat.CHAT_EXAMPLES.splitlines()
    move_label_index = next(index for index, example in enumerate(examples) if example.startswith("move_label, right:"))
    assert examples[move_label_index + 2] == (
        'clicked option, near miss (gives the option as the person\'s words): answer "You wrote "Use the seated lunch"." The person clicked that option. Say that the person chose it from the AI\'s options: "You chose "Use the seated lunch" from the AI\'s options."'
    )


@pytest.mark.parametrize("kind", ["message", "action"])
def test_chat_replaces_answer_and_example_source_titles_and_preserves_quote_offsets(kind, caplog):
    data = bundle()
    data["sources"].append(dict(source_id="attempt_1_space_availability_xlsx", title="space_availability.xlsx",
                                plain_title="space availability", text="The room is open."))
    data["final_files"][0]["text"] = "The plan selects Willamette Room."
    participant_quote = "Check space_availability.xlsx."
    output = reply('Check space_availability.xlsx. You wrote "Check space_availability.xlsx."')
    output["evidence_refs"] = [dict(source_id="q", exact_span=participant_quote, claim_field="answer")]
    example = "The plan selects Willamette Room. Check that room against space_availability.xlsx."
    output["suggestion"] = dict(
        move_id="del_6" if kind == "message" else "dil_6", kind=kind,
        message=example if kind == "message" else None, action=example if kind == "action" else None,
        priority_reason="fixture", plan_item_id=None,
        fact_refs=[dict(source_id="attempt_1_space_availability_xlsx", exact_span="space_availability.xlsx", claim_field=kind)])

    class ExampleSmoke(SmokeProvider):
        def evaluate_structured(self, prompt, *, context, **kwargs):
            if context.purpose == "feedback_assistant_chat":
                return self._output(json.dumps(output))
            return super().evaluate_structured(prompt, context=context, **kwargs)

    with caplog.at_level("INFO", logger=feedback_chat.logger.name):
        result = feedback_chat.generate_reply("fixture", tenant_id="tenant_a", session_id="fixture", call_id="reply",
            provider=ExampleSmoke(agent_type="assistant"), bundle=data,
            history=[dict(id="q", role="candidate", text=participant_quote + " What should I write to my AI assistant?")])
    assert result.status == "delivered" and result.example_omitted is False
    plain_example = "The plan selects Willamette Room. Check that room against space availability."
    assert result.text == 'Check space availability. You wrote "Check space_availability.xlsx."\n' + (
        '"' + plain_example + '"' if kind == "message" else plain_example)
    assert getattr(result.reply.suggestion, kind) == plain_example
    assert result.reply.evidence_refs[0].model_dump() == output["evidence_refs"][0]
    assert result.reply.suggestion.fact_refs[0].exact_span == "space_availability.xlsx"
    assert [result.text[span["start"]:span["end"]] for span in result.quoted_spans] == ['"Check space_availability.xlsx."']
    assert [record.getMessage() for record in caplog.records
        if record.getMessage().startswith("feedback_source_title_replaced")] == [
        "feedback_source_title_replaced purpose=feedback_assistant_chat count=2"]
    assert "space_availability.xlsx" not in caplog.text


def test_chat_renders_frozen_deck_labels_without_mutating_template():
    from app.services.steps_chat import STEPS_CHAT_PROMPT
    data = bundle()
    data["feedback_labels"] = dict(primary_label="workforce plan", email_label="decision email",
                                   primary_source_label="workforce records")
    history = [dict(id="q1", role="candidate", text="Explain my feedback.")]
    template = STEPS_CHAT_PROMPT
    provider = ChatProvider(reply())
    prompt = feedback_chat.build_chat_prompt("SERVED_TEXT", chat_record(data), history)
    result = feedback_chat.generate_reply(prompt, tenant_id="tenant_a", session_id="fixture", call_id="call",
        provider=provider, bundle=data, history=history)
    assert result.status == "delivered"
    user_prompt, _, options = provider.calls[0]
    assert all("{" + name + "}" not in user_prompt + options["system_message"] for name in data["feedback_labels"])
    assert "workforce plan" in options["system_message"]
    assert "decision email" in options["system_message"]
    inputs = json.loads(user_prompt.split("## Evidence\n")[1].split("\n## Task")[0])
    assert inputs["feedback_labels"] == data["feedback_labels"]
    assert inputs["feedback_labels"]["primary_source_label"] == "workforce records"
    assert STEPS_CHAT_PROMPT == template


def chat_context(client, admin_headers, monkeypatch, *, condition="ai_feedback_chat", served=True):
    context = _launch_condition_session(client, admin_headers, monkeypatch, feedback_condition=condition)
    _set_status(context["session_id"])
    from app.schemas.contracts import Interpretation, Report
    from helpers import persist_scored_result, steps_score
    session_id = UUID(context["session_id"])
    score = steps_score(session_id)
    score = persist_scored_result(session_id, score, report=Report(
        session_id=session_id, score_result=score, interpretation=Interpretation(summary="fixture")))
    if served:
        from app.services.feedback_instances import serve_feedback_instance
        serve_feedback_instance(session_id=session_id, tenant_id="tenant_a", score=score, feedback_condition=condition,
                                content={"text": "SERVED_TEXT", "debrief": {"scoring_protocol": "steps_v1"}})
    record = chat_record()
    context["record"] = record
    monkeypatch.setattr(feedback_chat, "_session_record", lambda _, **kw: record)
    return context


def post(client, context, text):
    return client.post(f"/v1/sessions/{context['session_id']}/feedback-chat/messages", headers=context["headers"], json={"text": text})


def reply_job(context, reply_id):
    from app.db.router import get_session_for_tenant
    from app.models.jobs import JobRunModel
    from sqlalchemy import select
    with get_session_for_tenant("tenant_a") as db:
        jobs = db.scalars(select(JobRunModel).where(JobRunModel.job_type == "feedback_chat_reply",
            JobRunModel.target_id == context["session_id"])).all()
        return next(job for job in jobs if job.request_payload["reply_id"] == reply_id)


def post_and_deliver(client, context, text):
    from app.services.jobs import _execute_job_with_principal
    response = post(client, context, text)
    assert response.status_code == 202, response.text
    exchange = response.json()
    assert exchange["reply"]["status"] == "pending"
    _execute_job_with_principal(reply_job(context, exchange["reply"]["id"]))
    state = client.get(f"/v1/sessions/{context['session_id']}/feedback-chat", headers=context["headers"])
    assert state.status_code == 200, state.text
    exchange["reply"] = state.json()["messages"][-1]
    return exchange


def test_requeue_matches_real_chat_enqueue_budget(client, admin_headers, reviewer_headers, monkeypatch):
    from app.core.config import get_settings
    from app.db.router import get_session_for_tenant
    from app.models.jobs import JobRunModel

    monkeypatch.setattr(get_settings(), "worker_max_attempts_default", 4)
    context = chat_context(client, admin_headers, monkeypatch)
    response = post(client, context, "Synthetic requeue test input.")
    assert response.status_code == 202, response.text
    job = reply_job(context, response.json()["reply"]["id"])
    retry_budget = job.max_attempts
    with get_session_for_tenant("tenant_a") as db:
        row = db.get(JobRunModel, job.id)
        row.status = "failed_permanent"
        row.attempt_count = 5
        row.max_attempts = 12
        db.commit()

    response = client.post(f"/v1/jobs/{job.id}/requeue", headers=reviewer_headers)
    assert response.status_code == 200, response.text
    assert response.json()["attempt_count"] == 5
    assert response.json()["max_attempts"] == 5 + retry_budget


@pytest.mark.parametrize("chat_model", [None, "chatgpt/gpt-5.2"])
def test_post_queues_reply_and_worker_delivers_once(client, admin_headers, monkeypatch, chat_model):
    from app.core.config import get_settings
    from datetime import timedelta
    from app.db.router import get_session_for_tenant
    from app.models.entities import FeedbackChatMessageModel
    from app.models.jobs import JobRunModel
    from sqlalchemy import select
    from app.services.jobs import _execute_job_with_principal
    context = chat_context(client, admin_headers, monkeypatch)
    monkeypatch.setattr(get_settings(), "model_feedback_chat", chat_model)
    provider = ChatProvider(reply())
    factories = []
    def factory(**kwargs):
        factories.append(kwargs)
        return provider
    monkeypatch.setattr(feedback_chat, "get_assistant_provider", factory)
    response = post(client, context, "Explain this feedback.")
    assert response.status_code == 202, response.text
    exchange = response.json()
    assert exchange["message"]["status"] == "delivered"
    assert exchange["reply"]["status"] == "pending"
    assert exchange["reply"]["text"] == "" and exchange["reply"]["quoted_spans"] == []
    assert factories == [] and provider.calls == []
    job = reply_job(context, exchange["reply"]["id"])
    with get_session_for_tenant("tenant_a") as db:
        assert len(db.scalars(select(JobRunModel).where(JobRunModel.job_type == "feedback_chat_reply",
            JobRunModel.target_id == context["session_id"])).all()) == 1
    assert job.tenant_id == "tenant_a" and job.target_type == "session"
    assert job.request_payload == dict(session_id=context["session_id"], reply_id=exchange["reply"]["id"], message_id=exchange["message"]["id"])
    assert job.status == "pending" and job.max_attempts == 1 and job.attempt_count == 0
    assert job.created_by == session_repository.get_session(UUID(context["session_id"])).candidate_id
    assert job.idempotency_key == exchange["reply"]["id"]
    state = client.get(f"/v1/sessions/{context['session_id']}/feedback-chat", headers=context["headers"])
    assert state.json()["messages"] == [exchange["message"], exchange["reply"]]
    conflict = post(client, context, "Another question.")
    assert conflict.status_code == 409 and conflict.json()["error_code"] == "feedback_chat_reply_pending"
    with get_session_for_tenant("tenant_a") as db:
        db.get(FeedbackChatMessageModel, exchange["reply"]["id"]).created_at -= timedelta(seconds=3)
        db.get(FeedbackChatMessageModel, exchange["message"]["id"]).created_at -= timedelta(seconds=3)
        db.commit()
    clock = iter((5, 5.125))
    monkeypatch.setattr(feedback_chat, "perf_counter", lambda: next(clock))
    result = _execute_job_with_principal(job)
    assert result["status"] == "delivered"
    assert result["queue_wait_ms"] >= 3000 and result["model_ms"] == 125
    assert factories[0]["max_retries"] == 0 and factories[0]["request_timeout_seconds"] == 240
    assert factories[0]["model_override"] == (chat_model or "gemini/gemini-4-argon")
    assert provider.calls[0][2]["reasoning_effort"] == "medium"
    event = session_repository.list_events(UUID(context["session_id"]))[-1]
    assert event["event_type"] == "feedback_chat_reply_delivered"
    assert event["payload"]["example_omitted"] is False
    for key in ("queue_wait_ms", "model_ms"):
        assert type(result[key]) is int and result[key] >= 0
        assert event["payload"][key] == result[key]
    state = client.get(f"/v1/sessions/{context['session_id']}/feedback-chat", headers=context["headers"])
    assert state.json()["messages"][-1]["text"] == reply()["answer"]
    before = session_repository.list_events(UUID(context["session_id"]))
    assert _execute_job_with_principal(job) == {"status": "skipped", "reason": "not_pending"}
    assert len(provider.calls) == 1
    assert session_repository.list_events(UUID(context["session_id"])) == before


@pytest.mark.parametrize("when", ["before", "during"])
def test_chat_closure_prevents_worker_delivery(client, admin_headers, monkeypatch, when):
    from app.db.router import get_session_for_tenant
    from app.models.entities import FeedbackChatMessageModel
    from app.services.jobs import _execute_job_with_principal
    context = chat_context(client, admin_headers, monkeypatch)
    def close():
        with get_session_for_tenant("tenant_a") as db:
            feedback_chat.close_chat(context["session_id"], db=db, tenant_id="tenant_a")
            db.commit()
    def generate(*args, **kwargs):
        assert when == "during"
        close()
        return feedback_chat.ChatResult(text="fixture", status="delivered")
    monkeypatch.setattr(feedback_chat, "generate_reply", generate)
    monkeypatch.setattr(feedback_chat, "get_assistant_provider", lambda **_: ChatProvider())
    exchange = post(client, context, "Explain this.").json()
    if when == "before":
        close()
    result = _execute_job_with_principal(reply_job(context, exchange["reply"]["id"]))
    assert result == {"status": "skipped", "reason": "not_pending"}
    with get_session_for_tenant("tenant_a") as db:
        row = db.get(FeedbackChatMessageModel, exchange["reply"]["id"])
        assert row.status == "failed" and row.text == ""
    events = session_repository.list_events(UUID(context["session_id"]))
    assert events[-1]["payload"]["failure_code"] == "closed"
    assert not any(event["event_type"] == "feedback_chat_reply_delivered" for event in events)


def test_handler_exception_fails_reply_without_retry(client, admin_headers, monkeypatch, caplog):
    from app.services.jobs import _execute_job_with_principal
    context = chat_context(client, admin_headers, monkeypatch)
    monkeypatch.setattr(feedback_chat, "get_assistant_provider", lambda **_: ChatProvider())
    def fail(*args, **kwargs):
        raise RuntimeError("PRIVATE")
    monkeypatch.setattr(feedback_chat, "generate_reply", fail)
    exchange = post(client, context, "Explain this.").json()
    result = _execute_job_with_principal(reply_job(context, exchange["reply"]["id"]))
    assert result["status"] == "failed" and result["failure_code"] == "provider_error"
    event = session_repository.list_events(UUID(context["session_id"]))[-1]
    assert event["payload"]["failure_code"] == "provider_error"
    assert event["payload"]["queue_wait_ms"] >= 0 and event["payload"]["model_ms"] >= 0
    assert "PRIVATE" not in caplog.text


def test_reclaimed_job_cannot_publish_stale_reply(client, admin_headers, monkeypatch):
    from app.db.router import get_session_for_tenant
    from app.models.jobs import JobRunModel
    from app.models.entities import FeedbackChatMessageModel
    from app.services.jobs import _execute_job_with_principal
    context = chat_context(client, admin_headers, monkeypatch)
    exchange = post(client, context, "Explain this.").json()
    job = reply_job(context, exchange["reply"]["id"])
    def generate(*args, **kwargs):
        with get_session_for_tenant("tenant_a") as db:
            current = db.get(JobRunModel, job.id)
            current.attempt_count += 1
            current.lease_owner = "new-worker"
            db.commit()
        return feedback_chat.ChatResult(text="fixture", status="delivered")
    monkeypatch.setattr(feedback_chat, "get_assistant_provider", lambda **_: ChatProvider())
    monkeypatch.setattr(feedback_chat, "generate_reply", generate)
    events = session_repository.list_events(UUID(context["session_id"]))
    assert _execute_job_with_principal(job) == {"status": "skipped", "reason": "superseded"}
    with get_session_for_tenant("tenant_a") as db:
        row = db.get(FeedbackChatMessageModel, exchange["reply"]["id"])
        assert (row.status, row.text) == ("pending", "")
    assert session_repository.list_events(UUID(context["session_id"])) == events


def test_queue_insert_failure_rolls_back_messages_and_event(client, admin_headers, monkeypatch):
    from app.db.router import get_session_for_tenant
    from app.models.jobs import JobRunModel
    from app.models.entities import FeedbackChatMessageModel
    from sqlalchemy import event, select
    context = chat_context(client, admin_headers, monkeypatch)
    before = session_repository.list_events(UUID(context["session_id"]))
    def reject_job(mapper, connection, target):
        if target.job_type == "feedback_chat_reply":
            raise RuntimeError("fixture_queue_failure")
    event.listen(JobRunModel, "before_insert", reject_job)
    try:
        with pytest.raises(RuntimeError, match="fixture_queue_failure"):
            post(client, context, "Explain this.")
    finally:
        event.remove(JobRunModel, "before_insert", reject_job)
    with get_session_for_tenant("tenant_a") as db:
        assert db.scalars(select(FeedbackChatMessageModel).where(FeedbackChatMessageModel.session_id == context["session_id"])).all() == []
    assert session_repository.list_events(UUID(context["session_id"])) == before


@pytest.mark.parametrize("omit", [False, True])
def test_worker_saves_job_result_and_example_omission(client, admin_headers, monkeypatch, omit):
    from app.db.router import get_session_for_tenant
    from app.models.jobs import JobRunModel
    from app.services.jobs import process_jobs_until_empty
    from test_feedback_assistant import ObservedSmoke
    context = chat_context(client, admin_headers, monkeypatch)
    output = reply()
    output["suggestion"] = dict(move_id="del_6", kind="message", message="Draft the sign only.",
        action=None, priority_reason="fixture", plan_item_id=None, fact_refs=[])
    class ExampleSmoke(ObservedSmoke):
        def evaluate_structured(self, prompt, *, context, **kwargs):
            if context.purpose == "feedback_assistant_chat":
                return self._output(json.dumps(output))
            return super().evaluate_structured(prompt, context=context, **kwargs)
    def mutate(purpose, payload):
        if omit and purpose.endswith("_check"):
            payload["checks"][0]["rule_met"] = "fail"
    monkeypatch.setattr(feedback_chat, "get_assistant_provider", lambda **_: ExampleSmoke(mutate))
    exchange = post(client, context, "Give me an example message.").json()
    job = reply_job(context, exchange["reply"]["id"])
    process_jobs_until_empty()
    with get_session_for_tenant("tenant_a") as db:
        current = db.get(JobRunModel, job.id)
        assert current.status == "completed" and current.attempt_count == 1
        assert current.result_payload["example_omitted"] is omit
        assert current.result_payload["status"] == "delivered"
        event = next(event for event in session_repository.list_events(UUID(context["session_id"]))
                     if event["event_type"] == "feedback_chat_reply_delivered")
        assert event["payload"]["example_omitted"] is omit
        for key in ("queue_wait_ms", "model_ms"):
            assert event["payload"][key] == current.result_payload[key]
    state = client.get(f"/v1/sessions/{context['session_id']}/feedback-chat", headers=context["headers"])
    assert state.json()["messages"][-1]["text"] == output["answer"] + (
        "" if omit else '\n"Draft the sign only."')


def test_worker_claims_a_chat_reply_before_older_jobs(client, admin_headers, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from uuid import uuid4
    from app.core.principal_context import PrincipalContext, with_principal
    from app.db.router import get_session_for_tenant
    from app.models.jobs import JobRunModel
    from app.services.jobs import _claim_next_job
    context = chat_context(client, admin_headers, monkeypatch)
    exchange = post(client, context, "Explain this.").json()
    chat_job = reply_job(context, exchange["reply"]["id"])
    earlier = chat_job.created_at - timedelta(minutes=5)
    with get_session_for_tenant("tenant_a") as db:
        db.add(JobRunModel(id=str(uuid4()), tenant_id="tenant_a", created_by="fixture", job_type="score", target_type="session",
            target_id=context["session_id"], status="pending", request_payload={}, result_payload=None, error_code=None,
            error_detail=None, attempt_count=0, max_attempts=1, idempotency_scope="tenant_a:score", idempotency_key=str(uuid4()),
            created_at=earlier, updated_at=earlier, started_at=None, completed_at=None, next_attempt_at=earlier,
            lease_owner=None, lease_expires_at=None))
        db.commit()
    with with_principal(PrincipalContext(tenant_id="tenant_a", user_id="worker", actor_type="worker", roles=("worker",))):
        claimed = _claim_next_job(worker_id="fixture-worker", now=datetime.now(timezone.utc))
    assert claimed is not None and claimed[1] == chat_job.id  # (tenant_id, job_id, attempt_id)


@pytest.mark.parametrize("status", ["completed", "failed_permanent"])
@pytest.mark.parametrize("boundary", ["read", "submit"])
def test_terminal_job_reconciles_pending_reply(client, admin_headers, monkeypatch, status, boundary):
    from app.db.router import get_session_for_tenant
    from app.models.jobs import JobRunModel
    from app.models.entities import FeedbackChatMessageModel
    context = chat_context(client, admin_headers, monkeypatch)
    exchange = post(client, context, "Explain this.").json()
    job = reply_job(context, exchange["reply"]["id"])
    with get_session_for_tenant("tenant_a") as db:
        db.get(JobRunModel, job.id).status = status
        db.commit()
    if boundary == "read":
        response = client.get(f"/v1/sessions/{context['session_id']}/feedback-chat", headers=context["headers"])
        assert response.json()["messages"][-1]["status"] == "failed"
    else:
        assert post(client, context, "Another question.").status_code == 202
    with get_session_for_tenant("tenant_a") as db:
        assert db.get(FeedbackChatMessageModel, exchange["reply"]["id"]).status == "failed"
    events = session_repository.list_events(UUID(context["session_id"]))
    failed = [event for event in events if event["event_type"] == "feedback_chat_reply_failed"]
    assert failed[-1]["payload"]["failure_code"] == "job_failed"


@pytest.mark.parametrize("gate,reason", [("arm", "feedback_chat_not_in_arm"), ("attempt", "feedback_chat_not_task_1"),
    ("served", "feedback_chat_feedback_not_served"), ("launched", "feedback_chat_closed"), ("record", "feedback_chat_session_record_unavailable")])
@pytest.mark.parametrize("method", ["get", "post"])
def test_chat_endpoint_gates(client, admin_headers, monkeypatch, gate, reason, method):
    context = chat_context(client, admin_headers, monkeypatch, condition="ai_feedback" if gate == "arm" else "ai_feedback_chat", served=gate != "served")
    session_id = UUID(context["session_id"])
    if gate == "attempt":
        session = session_repository.get_session(session_id)
        session_repository.save_session(session.model_copy(update={"policy": {**session.policy, "attempt_index": 2}}))
    if gate == "launched":
        from app.db.router import get_session_for_tenant
        with get_session_for_tenant("tenant_a") as db:
            feedback_chat.close_chat(session_id, db=db, tenant_id="tenant_a")
            db.commit()
    if gate == "record":
        monkeypatch.setattr(feedback_chat, "_session_record", lambda _, **kw: None)
        monkeypatch.setattr(feedback_chat.scoring_repository, 'get_score_for_run', lambda *_: None)
        assert feedback_chat.availability(session_repository.get_session(session_id)).available is False
    response = client.get(f"/v1/sessions/{session_id}/feedback-chat", headers=context["headers"]) if method == "get" else post(client, context, "Explain this.")
    assert response.status_code == 409, response.text
    assert response.json()["error_code"] == reason


def test_chat_input_ceiling_before_rows_and_model(client, admin_headers, monkeypatch):
    from app.db.router import get_session_for_tenant
    from app.models.entities import FeedbackChatMessageModel
    from sqlalchemy import select
    context = chat_context(client, admin_headers, monkeypatch)
    provider = ChatProvider(reply())
    monkeypatch.setattr(feedback_chat, "get_assistant_provider", lambda **_: provider)
    for invalid in ("x" * 8001, " "):
        rejected = post(client, context, invalid)
        assert rejected.status_code == 422
        assert rejected.json()["error_code"] == "validation_error"
    assert provider.calls == []
    with get_session_for_tenant("tenant_a") as db:
        assert db.scalars(select(FeedbackChatMessageModel).where(FeedbackChatMessageModel.session_id == context["session_id"])).all() == []
    assert post_and_deliver(client, context, "x" * 8000)["reply"]["status"] == "delivered"
    assert len(provider.calls) == 1 and "x" * 8000 in provider.calls[0][0]


def test_chat_refuses_the_message_after_the_turn_limit(client, admin_headers, monkeypatch):
    from app.db.router import get_session_for_tenant
    from app.models.entities import FeedbackChatMessageModel
    from sqlalchemy import select
    context = chat_context(client, admin_headers, monkeypatch)
    limit = 40  # owner pick: the drawer tells the person they've sent all 40 messages
    provider = ChatProvider(*[reply()] * limit)
    monkeypatch.setattr(feedback_chat, "get_assistant_provider", lambda **_: provider)
    state = client.get(f"/v1/sessions/{context['session_id']}/feedback-chat", headers=context["headers"]).json()
    assert (state["candidate_message_count"], state["candidate_message_limit"]) == (0, limit)
    for index in range(limit):
        assert post_and_deliver(client, context, f"Question {index}.")["reply"]["status"] == "delivered"
    state = client.get(f"/v1/sessions/{context['session_id']}/feedback-chat", headers=context["headers"]).json()
    assert (state["candidate_message_count"], state["candidate_message_limit"]) == (limit, limit)
    refused = post(client, context, "One more question.")
    assert refused.status_code == 409, refused.text
    assert refused.json()["error_code"] == "feedback_chat_turn_limit"
    with get_session_for_tenant("tenant_a") as db:
        rows = db.scalars(select(FeedbackChatMessageModel).where(FeedbackChatMessageModel.session_id == context["session_id"])).all()
    assert len(rows) == 2 * limit


def test_later_task_branch_gets_fixed_scope(client, admin_headers, monkeypatch):
    context = chat_context(client, admin_headers, monkeypatch)
    provider = ChatProvider(dict(reply("Here is help for the next task."), branch="later_task"))
    monkeypatch.setattr(feedback_chat, "get_assistant_provider", lambda **_: provider)
    response = post_and_deliver(client, context, "Help with the next task.")
    assert response["reply"]["text"] == feedback_chat.SCOPE_SENTENCE
    assert len(provider.calls) == 1


@pytest.mark.parametrize("values,code", [([TimeoutError()], "timeout"), ([RuntimeError("PRIVATE")], "provider_error"),
    ([{}, {}], "invalid_output")])
def test_chat_persists_distinct_failed_reply_without_private_event_text(client, admin_headers, monkeypatch, values, code, caplog):
    context = chat_context(client, admin_headers, monkeypatch)
    provider = ChatProvider(*values)
    monkeypatch.setattr(feedback_chat, "get_assistant_provider", lambda **_: provider)
    response = post_and_deliver(client, context, "CANDIDATE_PRIVATE_TEXT")
    assert response["reply"]["role"] == "assistant"
    assert response["reply"]["status"] == "failed"
    assert response["reply"]["text"] is None
    events = [event for event in session_repository.list_events(UUID(context["session_id"])) if event["event_type"].startswith("feedback_chat_")]
    assert next(event for event in events if event["event_type"] == "feedback_chat_reply_failed")["payload"]["failure_code"] == code
    assert "PRIVATE" not in json.dumps(events, default=str) and "PRIVATE" not in caplog.text
    assert len(provider.calls) == len(values)


def test_contested_label_is_flagged_before_delivery_with_move_ids(client, admin_headers, monkeypatch):
    context = chat_context(client, admin_headers, monkeypatch)
    move_id = "del_6"
    output = reply('You wrote "Draft the sign only."')
    output.update(flagged_move_id=move_id, move_ids=[move_id], review_kind="move_label",
                  evidence_refs=[dict(source_id="c1", exact_span="Draft the sign only.", claim_field="answer")])
    provider = ChatProvider(output)
    monkeypatch.setattr(feedback_chat, "get_assistant_provider", lambda **_: provider)
    response = post_and_deliver(client, context, "I asked for only the sign. Why did I miss that move?")
    assert response["reply"]["status"] == "delivered", response
    assert feedback_chat.LABEL_FLAG_ACK in response["reply"]["text"]
    events = session_repository.list_events(UUID(context["session_id"]))
    kinds = [event["event_type"] for event in events]
    assert kinds.index("feedback_chat_label_flagged") < kinds.index("feedback_chat_reply_delivered")
    flag = next(event for event in events if event["event_type"] == "feedback_chat_label_flagged")
    assert flag["payload"] == {"message_id": response["message"]["id"], "move_id": move_id, "plan_item_id": None, "review_kind": "move_label"}
    assert next(event for event in events if event["event_type"] == "feedback_chat_reply_delivered")["payload"]["move_ids"] == [move_id]
    assert "wrong" not in response["reply"]["text"].lower()


@pytest.mark.parametrize('fault', ['no_id', 'move_label_unquoted', 'source_fact_unquoted', 'move_without_kind'])
def test_invalid_optional_flag_delivers_answer_without_ack_or_event(client, admin_headers, monkeypatch, caplog, fault):
    context = chat_context(client, admin_headers, monkeypatch)
    data = context['record']['feedback_bundle']
    output = reply()
    output.update(review_kind='move_label', flagged_move_id='del_6')
    if fault == 'no_id':
        span = data['messages'][0]['body']
        output['answer'] += '\n"' + span + '"'
        output['evidence_refs'] = [dict(source_id='c1', exact_span=span, claim_field='answer')]
        output['flagged_move_id'] = None
    elif fault == 'source_fact_unquoted':
        output.update(review_kind='source_fact', evidence_refs=[dict(source_id=SOURCE_ID,
            exact_span=data['sources'][0]['text'], claim_field='answer')])
    elif fault == 'move_without_kind':
        output.update(review_kind=None)
    provider = ChatProvider(output)
    monkeypatch.setattr(feedback_chat, 'get_assistant_provider', lambda **_: provider)
    response = post_and_deliver(client, context, 'CANDIDATE_PRIVATE_TEXT')
    assert response['reply']['status'] == 'delivered'
    assert response['reply']['text'] == output['answer']
    assert feedback_chat.LABEL_FLAG_ACK not in response['reply']['text']
    assert feedback_chat.FACT_FLAG_ACK not in response['reply']['text']
    events = session_repository.list_events(UUID(context['session_id']))
    assert not any(event['event_type'] == 'feedback_chat_label_flagged' for event in events)
    assert 'feedback_chat_flag_dropped failure_code=invalid_reference' in caplog.text
    assert ('review_kind=' + str(output['review_kind']) + ' reply_id=' + response['reply']['id']) in caplog.text
    assert 'PRIVATE' not in caplog.text and output['answer'] not in caplog.text
    assert len(provider.calls) == 1


@pytest.mark.parametrize("exact", [True, False])
def test_verified_banned_quote_and_reference_validation(client, admin_headers, monkeypatch, exact):
    context = chat_context(client, admin_headers, monkeypatch)
    context["record"]["feedback_bundle"]["messages"][0]["body"] = "I reject the red cover."
    output = reply('You wrote "I reject the red cover."')
    output["evidence_refs"] = [dict(source_id="c1", exact_span="I reject the red cover." if exact else "Invented words.", claim_field="answer")]
    monkeypatch.setattr(feedback_chat, "get_assistant_provider", lambda **_: ChatProvider(output))
    response = post_and_deliver(client, context, "Explain this feedback.")
    assert response["reply"]["status"] == ("delivered" if exact else "failed")
    if exact:
        assert response["reply"]["quoted_spans"]
        history = client.get(f"/v1/sessions/{context['session_id']}/feedback-chat", headers=context["headers"]).json()["messages"]
        assert history[-1] == response["reply"]


def test_chat_prompt_assembly_and_reader_allowlist():
    record = chat_record()
    prompt = feedback_chat.build_chat_prompt("SERVED_TEXT", record, [{"id": "question", "role": "candidate", "text": "QUESTION"}])
    assert prompt.index("## Evidence") < prompt.index("## Task") < prompt.index("QUESTION")
    data = json.loads(prompt.split("## Evidence\n")[1].split("\n## Task")[0])
    assert all(key in data for key in ("messages", "sources", "final_files", "moves", "served_feedback"))
    assert "SERVED_TEXT" in prompt and "TASK_TWO_SECRET" not in prompt and "REVIEWER_SECRET" not in prompt


def test_chat_openapi_addendum_contract():
    from app.main import app
    schema = app.openapi()
    assert "/v1/sessions/{session_id}/feedback-chat" in schema["paths"]
    models = schema["components"]["schemas"]
    message = models["FeedbackChatMessage"]["properties"]
    assert message["role"]["enum"] == ["candidate", "assistant"]
    assert message["status"]["enum"] == ["pending", "delivered", "failed"]
    assert "202" in schema["paths"]["/v1/sessions/{session_id}/feedback-chat/messages"]["post"]["responses"]
    assert models["FeedbackChatRequest"]["properties"]["text"]["maxLength"] == 8000
    assert "quoted_spans" in message


def test_sheet_quote_uses_full_evidence_with_title_only_in_prompt(client, admin_headers, monkeypatch):
    context = chat_context(client, admin_headers, monkeypatch)
    context["record"]["feedback_bundle"]["sources"].append(
        dict(source_id="rooms", title="Rooms.xlsx", plain_title="Rooms", text="12 tables"))
    output = reply('The sheet says "12 tables".')
    output["evidence_refs"] = [dict(source_id="rooms", exact_span="12 tables", claim_field="answer")]
    provider = ChatProvider(output)
    monkeypatch.setattr(feedback_chat, "get_assistant_provider", lambda **_: provider)
    response = post_and_deliver(client, context, "Explain the size in the source.")["reply"]
    assert response["status"] == "delivered" and response["text"] == output["answer"]
    assert provider.calls[0][2]["reasoning_effort"] == "medium"
    assert len(response["quoted_spans"]) == 1
    span = response["quoted_spans"][0]
    assert response["text"][span["start"]:span["end"]] == '"12 tables"'
    evidence = json.loads(provider.calls[0][0].split("## Evidence\n")[1].split("\n## Task")[0])
    sources = {source["source_id"]: source for source in evidence["sources"]}
    assert sources["rooms"]["text"] == "Rooms.xlsx"
    assert "12 tables" not in json.dumps(evidence["sources"])


def test_source_fact_quotes_and_flag_failure_are_atomic(client, admin_headers, monkeypatch):
    context = chat_context(client, admin_headers, monkeypatch)
    context["record"]["cards"] = {"delegation": {"did_well": [
        dict(line_id="line1", line="The display can hold 10 books.")], "improve": []}}
    output = reply('Your card says "The display can hold 10 books." The source says "The display can hold 12 books."')
    output.update(review_kind="source_fact", flagged_move_id="dil_9",
                  evidence_refs=[dict(source_id="card:line1", exact_span="The display can hold 10 books.", claim_field="answer"),
                                 dict(source_id=SOURCE_ID, exact_span="The display can hold 12 books.", claim_field="answer")])
    monkeypatch.setattr(feedback_chat, "get_assistant_provider", lambda **_: ChatProvider(output))
    response = post_and_deliver(client, context, "Explain the size in the source.")
    assert response["reply"]["status"] == "delivered"
    assert output["evidence_refs"][0]["exact_span"] in response["reply"]["text"]
    assert response["reply"]["text"].endswith("This has been flagged to the research team.")
    flags = [event for event in session_repository.list_events(UUID(context["session_id"]))
             if event["event_type"] == "feedback_chat_label_flagged"]
    assert len(flags) == 1 and flags[0]["payload"]["review_kind"] == "source_fact"
    append = feedback_chat._append_locked
    def fail_flag(db, session_id, tenant_id, event_type, payload):
        if event_type == "feedback_chat_label_flagged":
            raise RuntimeError("flag_failure")
        return append(db, session_id, tenant_id, event_type, payload)
    monkeypatch.setattr(feedback_chat, "_append_locked", fail_flag)
    response = post_and_deliver(client, context, "Explain the size again.")
    assert response["reply"]["status"] == "failed"
    events = session_repository.list_events(UUID(context["session_id"]))
    assert events[-1]["payload"]["failure_code"] == "flag_persistence"
    assert sum(event["event_type"] == "feedback_chat_label_flagged" for event in events) == 1


def test_quote_offsets_use_utf16_for_frontend(client, admin_headers, monkeypatch):
    context = chat_context(client, admin_headers, monkeypatch)
    output = reply('📚 You wrote "Draft the sign only."')
    output["evidence_refs"] = [dict(source_id="c1", exact_span="Draft the sign only.", claim_field="answer")]
    monkeypatch.setattr(feedback_chat, "get_assistant_provider", lambda **_: ChatProvider(output))
    response = post_and_deliver(client, context, "Explain this.")["reply"]
    assert response["status"] == "delivered"
    span = response["quoted_spans"][0]
    utf16 = response["text"].encode("utf-16-le")
    assert utf16[2 * span["start"]:2 * span["end"]].decode("utf-16-le") == '"Draft the sign only."'


def test_chat_timeout_fails_once_and_model_scope_branch_uses_fixed_response():
    data = bundle()
    history = [{"id": "c2", "role": "candidate", "text": "Explain this feedback."}]
    provider = ChatProvider(TimeoutError(), reply())
    result = feedback_chat.generate_reply("fixture", tenant_id="tenant_a", session_id="fixture", call_id="reply", provider=provider, bundle=data, history=history)
    assert result.status == "failed" and result.failure_code == "timeout" and len(provider.calls) == 1
    output = reply()
    output["branch"] = "off_topic"
    result = feedback_chat.generate_reply("fixture", tenant_id="tenant_a", session_id="fixture", call_id="reply", provider=ChatProvider(output), bundle=data, history=history)
    assert result.text == feedback_chat.SCOPE_SENTENCE


@pytest.mark.parametrize('error', [TimeoutError, RuntimeError])
@pytest.mark.parametrize('timeout_stage', ['check', 'repair', 'recheck'])
def test_example_failure_delivers_verified_answer(timeout_stage, error):
    from test_feedback_assistant import ObservedSmoke
    class TimeoutSmoke(ObservedSmoke):
        def evaluate_structured(self, prompt, *, context, **kwargs):
            if context.purpose == "feedback_assistant_chat":
                return self._output(json.dumps(output))
            stage = 'repair' if context.purpose.endswith('_repair') else ('recheck' if self.calls else 'check')
            if stage == timeout_stage:
                raise error('PRIVATE')
            return super().evaluate_structured(prompt, context=context, **kwargs)
    def fail_check(purpose, payload):
        if purpose.endswith('_check'):
            payload['checks'][0]['rule_met'] = 'fail'
    output = reply()
    output['suggestion'] = dict(move_id='del_6', kind='message', message='Draft the sign only.',
        action=None, priority_reason='fixture', plan_item_id=None, fact_refs=[])
    result = feedback_chat.generate_reply('fixture', tenant_id='tenant_a', session_id='fixture', call_id='reply',
        provider=TimeoutSmoke(fail_check), bundle=bundle(), history=[dict(id='q', role='candidate', text='Give me a better prompt')])
    assert result.status == 'delivered' and result.text == output['answer']
    assert result.failure_code is None and result.example_omitted is True
    assert result.reply.suggestion is None


def generate(output, data=None, question="Explain this."):
    return feedback_chat.generate_reply("fixture", tenant_id="tenant_a", session_id="fixture", call_id="reply",
        provider=ChatProvider(output, output), bundle=data or bundle(), history=[dict(id="q", role="candidate", text=question)])


@pytest.mark.parametrize('move_ids,accepted', [
    (['des_1', 'del_6', 'des_1', 'del_6'], True),
    (['del_6', 'unknown_move', 'del_6'], False),
])
def test_chat_deduplicates_move_ids_and_rejects_unknown_ids(move_ids, accepted):
    output = reply()
    output['move_ids'] = move_ids
    result = generate(output)
    if accepted:
        assert result.status == 'delivered'
        assert result.text == output['answer']
        assert result.reply.move_ids == ['des_1', 'del_6']
    else:
        assert result.failure_code == 'invalid_reference'
        assert result.reply is None and result.text == ''


@pytest.mark.parametrize('text_field', ['message', 'action', 'both'])
@pytest.mark.parametrize('move_id', ['del_6', 'dis_1', 'dil_6'])
def test_chat_suggestion_normalizes_kind_and_single_text(move_id, text_field):
    expected_kind = 'action' if move_id == 'dil_6' else 'message'
    text = 'Open the plan and email before you submit.' if expected_kind == 'action' else 'Draft the sign only.'
    output = reply()
    output['suggestion'] = dict(move_id=move_id, kind='message' if expected_kind == 'action' else 'action',
        message=text if text_field in {'message', 'both'} else None,
        action=text if text_field in {'action', 'both'} else None,
        priority_reason='fixture', plan_item_id=None, fact_refs=[])

    class SuggestionSmoke(SmokeProvider):
        def evaluate_structured(self, prompt, *, context, **kwargs):
            if context.purpose == 'feedback_assistant_chat':
                return self._output(json.dumps(output))
            return super().evaluate_structured(prompt, context=context, **kwargs)

    result = feedback_chat.generate_reply('fixture', tenant_id='tenant_a', session_id='fixture', call_id='reply',
        provider=SuggestionSmoke(agent_type='assistant'), bundle=bundle(),
        history=[dict(id='q', role='candidate', text='Show me an example message.')])
    assert result.status == 'delivered'
    assert result.example_omitted is (text_field == 'both')
    if text_field == 'both':
        assert result.reply.suggestion is None
        assert result.text == output['answer']
    else:
        suggestion = result.reply.suggestion
        assert suggestion.kind == expected_kind
        assert getattr(suggestion, expected_kind) == text
        assert getattr(suggestion, 'message' if expected_kind == 'action' else 'action') is None
        assert result.text == output['answer'] + '\n' + ('"' + text + '"' if expected_kind == 'message' else text)


@pytest.mark.parametrize('claim_field', ['answer', 'ignored'])
@pytest.mark.parametrize('source', ['source', 'card'])
def test_paraphrase_refs_need_source_match_but_not_verbatim_answer(source, claim_field):
    data = bundle()
    line = 'You asked for one part.'
    data['served_feedback'] = {'cards': {'delegation': {'did_well': [dict(line_id='line1', line=line)], 'improve': []}}}
    sid, text = (SOURCE_ID, data['sources'][0]['text']) if source == 'source' else ('card:line1', line)
    output = reply()
    output["evidence_refs"] = [dict(source_id=sid, exact_span=text, claim_field=claim_field)]
    result = generate(output, data)
    assert result.status == "delivered"
    assert [ref.model_dump() for ref in result.reply.evidence_refs] == (output['evidence_refs'] if source == 'source' else [])
    output["evidence_refs"][0]["exact_span"] = "NOT_IN_SOURCE"
    assert generate(output, data).failure_code == "invalid_reference"


@pytest.mark.parametrize("source", ["task_message", "revision", "chat", "assistant", "unquoted"])
def test_label_flag_requires_quoted_task_candidate_evidence(source):
    data = bundle()
    text = data["messages"][0]["body"]
    data["revisions"].append(dict(revision_id="edit", created_by_actor="candidate", content=text, added_lines=text))
    data["messages"][1]["body"] = text
    output = reply('You wrote "' + text + '"' if source != "unquoted" else "Explain one recorded action.")
    output.update(review_kind="move_label", flagged_move_id="del_6", evidence_refs=[
        dict(source_id={"task_message": "c1", "revision": "edit", "chat": "q", "assistant": "a1", "unquoted": "c1"}[source], exact_span=text, claim_field="answer")])
    result = generate(output, data, question=text)
    assert result.status == "delivered" and result.failure_code is None
    assert result.reply.review_kind == ('move_label' if source in {'task_message', 'revision'} else None)
    if source not in {'task_message', 'revision'}:
        assert result.reply.flagged_move_id is None and result.reply.flagged_plan_item_id is None


@pytest.mark.parametrize("target", ["move", "neither"])
def test_source_fact_flag_requires_one_known_target(target):
    data = bundle()
    output = reply('The source says "' + data["sources"][0]["text"] + '"')
    output.update(review_kind="source_fact", flagged_move_id=data["moves"][0]["move_id"] if target == "move" else None,
        evidence_refs=[dict(source_id=SOURCE_ID, exact_span=data["sources"][0]["text"], claim_field="answer")])
    result = generate(output, data)
    assert result.status == "delivered" and result.failure_code is None
    assert result.reply.review_kind == ('source_fact' if target == 'move' else None)
    if target != 'move':
        assert result.reply.flagged_move_id is None and result.reply.flagged_plan_item_id is None


@pytest.mark.parametrize("quoted", [True, False])
def test_source_fact_flag_shows_the_source_quotation(quoted):
    data = bundle()
    span = data["sources"][0]["text"]
    output = reply('The source says "' + span + '"') if quoted else reply()
    output.update(review_kind="source_fact", flagged_move_id=data["moves"][0]["move_id"],
                  evidence_refs=[dict(source_id=SOURCE_ID, exact_span=span, claim_field="answer")])
    result = generate(output, data)
    assert result.status == "delivered" and result.failure_code is None
    assert result.reply.review_kind == ('source_fact' if quoted else None)
    if not quoted:
        assert result.reply.flagged_move_id is None and result.reply.flagged_plan_item_id is None


@pytest.mark.parametrize('question,model_suggested,regex_requested', [
    pytest.param('Explain this.', True, False, id='Explain this.-True-False'),
    pytest.param('Show me an example message', False, True, id='Show me an example message-False-True'),
])
def test_model_example_decision_overrides_regex_and_logs_disagreement(caplog, question, model_suggested, regex_requested):
    from test_feedback_assistant import tip
    output = reply()
    example = tip(move_id="del_6")
    output['suggestion'] = example.model_dump() if model_suggested else None

    class ExampleSmoke(SmokeProvider):
        def evaluate_structured(self, prompt, *, context, **kwargs):
            purposes.append(context.purpose)
            if context.purpose == 'feedback_assistant_chat':
                return self._output(json.dumps(output))
            return super().evaluate_structured(prompt, context=context, **kwargs)

    purposes = []
    with caplog.at_level("INFO"):
        result = feedback_chat.generate_reply('fixture', tenant_id='tenant_a', session_id='fixture', call_id='reply',
            provider=ExampleSmoke(agent_type='assistant'), bundle=bundle(), history=[dict(id='q', role='candidate', text=question)])
    assert result.status == 'delivered' and result.failure_code is None
    assert (result.reply.suggestion is not None) == model_suggested
    assert purposes.count('feedback_assistant_tip_check') == int(model_suggested)
    assert result.text == output['answer'] + ('\n"' + example.message + '"' if model_suggested else '')
    assert ('feedback_chat_example_request_disagreement regex_requested=' + str(int(regex_requested))
            + ' model_suggested=' + str(int(model_suggested))) in caplog.text
    assert question not in caplog.text and example.message not in caplog.text and 'fixture' not in caplog.text


REPAIR_CHECKS = [
    ('invalid_json', 'invalid_output',
     'Your output did not match the schema. Answer with one JSON object that matches the schema.'),
    ('unknown_move_id', 'invalid_reference',
     'A move id in your answer is not in moves. Use only move_id values from moves.'),
    ('own_text_empty', 'filtered',
     'Your answer has no words of your own outside the quotes. Answer the question in your own words and use quotes only to support it.'),
    ('own_text_no_words', 'filtered',
     'Your answer has no words of your own outside the quotes. Answer the question in your own words and use quotes only to support it.'),
    ('evidence_ref_invalid', 'invalid_reference',
     'An entry in evidence_refs does not match its source: its exact_span is not in the text of its source_id. Copy the span without change, or remove that entry and its quotation marks.'),
    ('quote_inadmissible', 'invalid_reference',
     'A double-quoted span holds an email address or a URL. Choose a span without them.'),
    ('quote_without_ref', 'invalid_reference',
     'A double-quoted span in your answer has no matching entry in evidence_refs, or is not an exact span that you can see in the evidence. Copy the span without change from the evidence and cite it in evidence_refs, or remove the quotation marks and say it in your own words.'),
    ('repeats_card_line', 'filtered',
     'Your answer repeats a card line as the whole answer. Answer the question in your own words.'),
    ('suggestion_move_unknown', 'invalid_reference',
     'suggestion.move_id is not in moves. Use a move_id from moves, or leave suggestion null.'),
]


def failed_reply(check, data):
    from test_feedback_assistant import tip

    output = reply()
    span = None
    if check == 'invalid_json':
        output = 'PRIVATE invalid JSON\n"unfinished'
    elif check == 'unknown_move_id':
        output['move_ids'] = ['unknown_move']
    elif check == 'own_text_empty':
        output['answer'] = '"' + data['sources'][0]['text'] + '"'
    elif check == 'own_text_no_words':
        output['answer'] = '— :)'
    elif check == 'evidence_ref_invalid':
        span = 'PRIVATE first failed ref'
        output['evidence_refs'] = [
            dict(source_id='c1', exact_span=data['messages'][0]['body'], claim_field='answer'),
            dict(source_id='missing', exact_span=span, claim_field='answer'),
            dict(source_id='missing', exact_span='PRIVATE second failed ref', claim_field='answer'),
        ]
    elif check == 'quote_inadmissible':
        span = 'PRIVATE_first@example.test'
        quotes = [data['messages'][0]['body'], span, 'https://PRIVATE_second.example.test']
        data['sources'][0]['text'] = '\n'.join(quotes)
        output['answer'] += ''.join(' "' + quote + '"' for quote in quotes)
        output['evidence_refs'] = [dict(source_id=SOURCE_ID, exact_span=quote, claim_field='answer') for quote in quotes]
    elif check == 'quote_without_ref':
        span = 'PRIVATE first uncited quote'
        data['sources'][0]['text'] = span + '\nPRIVATE second uncited quote'
        output['answer'] += ' "' + data['messages'][0]['body'] + '" "' + span + '" "PRIVATE second uncited quote"'
        output['evidence_refs'] = [dict(source_id='c1', exact_span=data['messages'][0]['body'], claim_field='answer')]
    elif check == 'repeats_card_line':
        data['served_feedback'] = {'cards': {'delegation': {'did_well': [dict(line=output['answer'])], 'improve': []}}}
    else:
        output['suggestion'] = dict(tip().model_dump(), move_id='unknown_move')
    return output, span


def repair_logs(caplog):
    return [record.getMessage() for record in caplog.records
            if record.getMessage().startswith('feedback_chat_repair_')]


@pytest.mark.parametrize('check,code,check_text', REPAIR_CHECKS, ids=[row[0] for row in REPAIR_CHECKS])
def test_failed_reply_check_repairs_once_with_exact_prompt(caplog, check, code, check_text):
    data = bundle()
    output, span = failed_reply(check, data)
    repaired = reply('PRIVATE repaired answer.')
    provider = ChatProvider(output, repaired)
    prompt = feedback_chat.build_chat_prompt('SERVED_TEXT', chat_record(data),
        [dict(id='q', role='candidate', text='Explain this.')])
    with caplog.at_level('INFO'):
        result = feedback_chat.generate_reply(prompt, tenant_id='tenant_a', session_id='fixture', call_id='reply',
            provider=provider, bundle=data, history=[dict(id='q', role='candidate', text='Explain this.')],
            reasoning_effort='low')
    assert result.status == 'delivered' and result.failure_code is None
    assert result.text == repaired['answer']
    assert len(provider.calls) == 2
    first_prompt, first_context, first_options = provider.calls[0]
    repair_prompt, repair_context, repair_options = provider.calls[1]
    assert first_prompt == prompt and repair_context == first_context
    for key in ('system_message', 'response_schema', 'reasoning_effort'):
        assert repair_options[key] == first_options[key]
    assert first_options['retry_policy'].max_attempts == 2
    assert repair_options['retry_policy'].max_attempts == 1
    content = output if isinstance(output, str) else json.dumps(output)
    quote_line = f'The quote that failed: "{span}"\n' if span is not None else ''
    assert repair_prompt == (prompt + '\n# Prior answer\n' + content
        + '\n# Repair\nYour last answer failed this check: ' + check_text + '\n' + quote_line
        + 'Write the complete answer again with this fixed. Keep everything else that was right.')
    failures = [record.getMessage() for record in caplog.records
                if record.getMessage().startswith('feedback_chat_check_failed ')]
    assert failures == [f'feedback_chat_check_failed failure_code={code} check={check} reply_id=reply']
    assert repair_logs(caplog) == [f'feedback_chat_repair_started check={check} reply_id=reply',
        'feedback_chat_repair_result outcome=delivered check=none reply_id=reply']
    assert 'PRIVATE' not in caplog.text and repaired['answer'] not in caplog.text
    assert data['sources'][0]['text'] not in caplog.text and data['messages'][0]['body'] not in caplog.text


@pytest.mark.parametrize('check,code,_check_text', [
    pytest.param(*row, id=row[0]) for row in REPAIR_CHECKS if row[0] in {'invalid_json', 'unknown_move_id'}
])
def test_failed_reply_check_logs_site_without_content(caplog, check, code, _check_text):
    data = bundle()
    output, _span = failed_reply(check, data)
    first, _span = failed_reply('suggestion_move_unknown', data)
    first['answer'] = 'PRIVATE initial answer.'
    provider = ChatProvider(first, output)
    with caplog.at_level('INFO'):
        result = feedback_chat.generate_reply('fixture', tenant_id='tenant_a', session_id='fixture', call_id='reply',
            provider=provider, bundle=data, history=[dict(id='q', role='candidate', text='Explain this.')])
    assert result.failure_code == code and result.text == ''
    assert result.status == 'failed' and len(provider.calls) == 2
    failures = [record.getMessage() for record in caplog.records
                if record.getMessage().startswith('feedback_chat_check_failed ')]
    assert failures == [
        'feedback_chat_check_failed failure_code=invalid_reference check=suggestion_move_unknown reply_id=reply',
        f'feedback_chat_check_failed failure_code={code} check={check} reply_id=reply',
    ]
    assert repair_logs(caplog) == ['feedback_chat_repair_started check=suggestion_move_unknown reply_id=reply',
        f'feedback_chat_repair_result outcome=failed check={check} reply_id=reply']
    assert 'PRIVATE' not in caplog.text
    assert data['sources'][0]['text'] not in caplog.text
    assert data['messages'][0]['body'] not in caplog.text


@pytest.mark.parametrize('error,code', [(TimeoutError('PRIVATE'), 'timeout'), (RuntimeError('PRIVATE'), 'provider_error')])
def test_chat_repair_provider_failure_keeps_usual_code(caplog, error, code):
    data = bundle()
    first, _span = failed_reply('unknown_move_id', data)
    provider = ChatProvider(first, error, reply())
    with caplog.at_level('INFO'):
        result = feedback_chat.generate_reply('fixture', tenant_id='tenant_a', session_id='fixture', call_id='reply',
            provider=provider, bundle=data, history=[dict(id='q', role='candidate', text='Explain this.')])
    assert result.status == 'failed' and result.failure_code == code
    assert len(provider.calls) == 2
    assert repair_logs(caplog) == ['feedback_chat_repair_started check=unknown_move_id reply_id=reply',
        'feedback_chat_repair_result outcome=failed check=none reply_id=reply']
    assert 'PRIVATE' not in caplog.text


def test_chat_prompt_names_title_only_sources_without_inventing_contents():
    data = bundle()
    data['sources'][0].update(title='Judges.xlsx', text='PRIVATE sheet contents')
    history = [dict(id='q', role='candidate', text='Explain this.')]
    provider = ChatProvider(reply())
    prompt = feedback_chat.build_chat_prompt('SERVED_TEXT', chat_record(data), history)
    result = feedback_chat.generate_reply(prompt, tenant_id='tenant_a', session_id='fixture', call_id='reply',
        provider=provider, bundle=data, history=history)
    assert result.status == 'delivered'
    system = provider.calls[0][2]['system_message']
    lines = system.splitlines()
    old_rule = ('Some sources show only their title as their text, so you cannot see what is in them. '
        'When the reason for a failed plan item may be in such a source, name it by its title and say that the reason may be there. '
        'Do not state a rule, value or name from it.')
    r2_rule = ('Some sources show only their title as their text, so you cannot see what is in them; the person can open them. '
        'When a card line, a plan item, another source or an AI message states the reason for a failed plan item, give that reason with its quote. '
        'Name a title-only source only for a part of the reason that none of them states, and say that this part may be there. '
        'Do not state a rule, value or name from such a source. Do not tell the person that they cannot see a detail.')
    rule = ('Some sources show only their title as their text. The person can open them, but you see only the title. '
        'When a card line, a plan item, another source or an AI message states the reason for a failed plan item, give that reason with its quote. '
        'For a part of the reason that none of them states, name the title-only source and say that this part may be there. '
        'Take every rule, value and name you state from text you can see. The person can open every source, so point them to the source that holds a detail.')
    examples = [
        'title_only_source, right: answer "The judges item did not pass. Your schedule lists Mr. Lee as a judge, and the reason may be in the Judges sheet, which shows only its title. Open that sheet and read the row for Mr. Lee." evidence_refs: the schedule span that names Mr. Lee.',
        'title_only_source, near miss (states what the sheet says): answer "Mr. Lee cannot judge because he teaches one of the classes." The Judges sheet shows only its title in the evidence, so this rule is invented. Name the sheet and say the reason may be there.',
        'title_only_source, right (a card line gives the reason): answer "The card says "Take Mr. Lee off the judges list, because the judges sheet marks him as away that day." Your schedule still lists him as a judge." evidence_refs: the card span and the schedule span.',
        'title_only_source, near miss (sends the person to the sheet when a card line gives the reason): answer "The reason may be in the Judges sheet. Open that sheet and read the row for Mr. Lee." The card line already gives the reason. Give it with its quote, and name the sheet for a part that no visible text states.',
        'title_only_source, near miss (says a detail is hidden): answer "Room details are not shown here." The person can open every source. Give what the evidence shows, and name the sheet for the rest.',
    ]
    assert next(line for line in lines if line.startswith('Some sources show only their title')) == rule
    index = lines.index(next(line for line in lines if line.startswith('source_fact, near miss (calls the card wrong):'))) + 1
    assert lines[index:index + len(examples)] == examples
    assert system.count(rule) == 1 and all(system.count(example) == 1 for example in examples)
    assert old_rule not in system and r2_rule not in system
    evidence = json.loads(prompt.split('## Evidence\n')[1].split('\n## Task')[0])
    assert evidence['sources'][0]['text'] == 'Judges.xlsx'
    assert 'PRIVATE sheet contents' not in prompt


def test_source_quote_keeps_word_exemption():
    data = bundle()
    text = "ground level access"
    data["sources"][0]["text"] = text
    output = reply('The source says "' + text + '".')
    output["evidence_refs"] = [dict(source_id=SOURCE_ID, exact_span=text, claim_field="answer")]
    assert generate(output, data).status == "delivered"


def test_card_text_cannot_support_a_fact_or_be_the_whole_answer():
    data = bundle()
    line = "You asked for one part."
    data["served_feedback"] = {"cards": {"delegation": {"did_well": [dict(line_id="line1", line=line)], "improve": []}}}
    output = reply(line)
    output["evidence_refs"] = [dict(source_id="card:line1", exact_span=line, claim_field="answer")]
    assert generate(output, data).failure_code == "filtered"
    output["answer"] = line
    output["evidence_refs"] = []
    assert generate(output, data).failure_code == "filtered"


@pytest.mark.parametrize("answer,expected", [('"" rest', '  rest'), ('"outer “inner” rest" end', '  end')])
def test_quote_spans_match_frontend_empty_and_nested_pairs(answer, expected):
    from app.services.feedback_prose import balanced_quote_spans
    assert feedback_chat._own_text(answer, balanced_quote_spans(answer)) == expected


def test_pending_lease_covers_reply_retry_and_tip_repair(client, admin_headers, monkeypatch):
    from datetime import datetime, timezone, timedelta
    from app.db.router import get_session_for_tenant
    from app.models.entities import FeedbackChatMessageModel
    from uuid import uuid4
    context = chat_context(client, admin_headers, monkeypatch)
    # Two reply calls, then a tip check, recheck (L235), repair, post-repair check and recheck, each limited by CHAT_TIMEOUT_SECONDS.
    assert feedback_chat.CHAT_TIMEOUT_SECONDS == 240
    worst_case = 1680
    with get_session_for_tenant("tenant_a") as db:
        row = FeedbackChatMessageModel(id=str(uuid4()), tenant_id="tenant_a", session_id=context["session_id"],
            role="assistant", text="", status="pending", created_at=datetime.now(timezone.utc) - timedelta(seconds=worst_case))
        db.add(row)
        db.flush()
        feedback_chat._expire_pending(db, context["session_id"], "tenant_a")
        assert row.status == "pending"
        assert feedback_chat.CHAT_PENDING_LEASE_SECONDS == worst_case + 15
        row.created_at -= timedelta(seconds=16)
        db.flush()
        feedback_chat._expire_pending(db, context["session_id"], "tenant_a")
        assert row.status == "failed"


@pytest.mark.parametrize('source', ['assistant', 'card', 'card_observation', 'card_why', 'card_observation_only',
    'card_missing', 'tip', 'source_fact_review'])
def test_transcript_and_served_text_quotes_are_delivered(source):
    data = bundle()
    line = 'You asked for one part.'
    observation = 'You asked the AI to draft the sign.'
    why = 'This kept the request small.'
    card = dict(line_id='line1', line=line, observation=observation, why=why, try_message='Draft the sign first.')
    if source == 'card_observation_only':
        card.pop('line')
    data['served_feedback'] = {'cards': {'delegation': {'did_well': [card], 'improve': []}}}
    if source.startswith('card'):
        sid = 'card:line1'
        text = {'card_observation': observation, 'card_observation_only': observation,
            'card_why': why, 'card_missing': 'You checked the hours.'}.get(source, line)
    elif source == 'source_fact_review':
        sid, text = 'card:line1', line
    elif source == 'tip':
        sid, text = 'tip:line1', card['try_message']
    else:
        sid, text = 'a1', 'I updated the sign.'
    output = reply('The AI replied "I updated the sign." before you checked it.' if source == 'assistant'
        else f'Your card says "{text}" because you split the work.')
    output['evidence_refs'] = [dict(source_id=sid, exact_span=text, claim_field='answer')]
    if source == 'source_fact_review':
        output.update(review_kind='source_fact', flagged_move_id=data['moves'][0]['move_id'],
                      answer=output['answer'] + f' The source says "{data["sources"][0]["text"]}"')
        output['evidence_refs'].append(dict(source_id=SOURCE_ID, exact_span=data['sources'][0]['text'], claim_field='answer'))
    result = generate(output, data)
    if source == 'card_missing':
        assert result.failure_code == 'invalid_reference'
    else:
        assert result.status == 'delivered'


@pytest.mark.parametrize('sid', ['plan', 'r2'])
@pytest.mark.parametrize('author', ['assistant', 'candidate'])
def test_chat_final_plan_quotes_are_fact_sources(sid, author):
    data = bundle()
    text = 'The display has 10 books on the ground level.'
    data['final_files'][0]['text'] = text
    data['revisions'].append(dict(revision_id='r2', created_by_actor=author, content_ref='r2', added_lines=''))
    output = reply('The source says "' + text + '".')
    output['evidence_refs'] = [dict(source_id=sid, exact_span=text, claim_field='answer')]
    assert generate(output, data).status == 'delivered'


def test_chat_fact_reference_still_requires_its_named_source():
    data = bundle()
    output = reply()
    output['evidence_refs'] = [dict(source_id=SOURCE_ID, exact_span=data['final_files'][0]['text'], claim_field='answer')]
    assert generate(output, data).failure_code == 'invalid_reference'


@pytest.mark.parametrize('answer', [
    pytest.param('"You asked for one part."', id='"You asked for one part."'),
    pytest.param('“You asked for one part.” :)', id='“You asked for one part.” :)'),
    pytest.param('"You asked for one part." ㅤ', id='"You asked for one part." ㅤ'),
])
def test_quoted_card_line_needs_text_outside_the_quote(answer):
    data = bundle()
    line = 'You asked for one part.'
    data['served_feedback'] = {'cards': {'delegation': {'did_well': [dict(line_id='line1', line=line)], 'improve': []}}}
    output = reply(answer)
    output['evidence_refs'] = [dict(source_id='card:line1', exact_span=line, claim_field='answer')]
    assert generate(output, data).failure_code == 'filtered'


def test_staff_reads_chat_transcript_after_close_without_side_effects(client, admin_headers, hiring_specialist_headers, monkeypatch):
    from app.db.router import get_session_for_tenant
    from app.services.org_directory import ensure_organization
    from tests_tenancy_postgres.staff_identity import provisioned_access_token
    context = chat_context(client, admin_headers, monkeypatch)
    exchange = post_and_deliver(client, context, "Explain this.")
    session_id = context["session_id"]
    with get_session_for_tenant("tenant_a") as db:
        feedback_chat.close_chat(UUID(session_id), db=db, tenant_id="tenant_a")
        db.commit()
    assert client.get(f"/v1/sessions/{session_id}/feedback-chat", headers=context["headers"]).status_code == 409
    response = client.get(f"/v1/sessions/{session_id}/feedback-chat", headers=hiring_specialist_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert [message["role"] for message in body["messages"]] == ["candidate", "assistant"]
    assert body["messages"][0]["text"] == "Explain this."
    assert body["messages"][1]["id"] == exchange["reply"]["id"]
    assert body["available"] is False and body["suggestion_chips"] == []
    opened = client.get(f"/v1/sessions/{session_id}/events", headers=admin_headers, params={"event_type": "feedback_chat_opened"})
    assert opened.json()["total"] == 1
    ensure_organization("tenant_b", slug="tenant-b", name="Tenant B")
    other_tenant = provisioned_access_token(role="admin", user_id="admin_b", tenant_id="tenant_b").access_token
    assert client.get(f"/v1/sessions/{session_id}/feedback-chat", headers={"Authorization": f"Bearer {other_tenant}"}).status_code == 404


def test_chat_reads_the_served_run_not_the_latest_result(client, admin_headers, monkeypatch):
    from app.services import steps_chat
    from app.services.feedback_instances import first_served_feedback
    from app.repositories.runtime import scoring_repository
    from helpers import persist_scored_result, steps_score
    context = _launch_condition_session(client, admin_headers, monkeypatch, feedback_condition="ai_feedback_chat")
    session_id = UUID(context["session_id"])
    _set_status(context["session_id"])
    first = _score(session_id)
    served = first_served_feedback(tenant_id="tenant_a", session_id=session_id)
    assert served[0]["score_run_id"] == str(first.score_run_id)
    second = persist_scored_result(session_id, steps_score(session_id))
    assert second.score_run_id != first.score_run_id
    assert scoring_repository.get_score(session_id).score_run_id == second.score_run_id
    monkeypatch.setattr(steps_chat, "steps_chat_record", lambda score, **_: score.score_run_id)
    assert feedback_chat._session_record(session_id, tenant_id="tenant_a", served=served) == first.score_run_id
    assert feedback_chat.availability(session_repository.get_session(session_id)).available is True
    with pytest.raises(ValueError, match="feedback_chat_served_run_unknown"):
        feedback_chat._session_record(session_id, tenant_id="tenant_a", served=({**served[0], "score_run_id": None}, served[1]))
    monkeypatch.setattr(feedback_chat, "_served_payload", lambda db, session_id, tenant_id: {**served[0], "score_run_id": None})
    with pytest.raises(ValueError, match="feedback_chat_served_run_unknown"):
        feedback_chat.availability(session_repository.get_session(session_id))
