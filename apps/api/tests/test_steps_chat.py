"""The feedback chat of a steps_v1 Task 1 session: LIVE prompt, steps data, owner-pick gate (L504)."""

from __future__ import annotations

import dataclasses
import difflib
import hashlib
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.repositories.runtime import scoring_repository, session_repository
from app.services import feedback_chat, score_job, steps_chat
from aiw_scoring.engine_api import step_questions
from app.services import assessment_runs_assignment as assignment
from app.services.feedback_assistant import feedback_reader_input, feedback_response_schema
from app.services.feedback_labels import feedback_labels_for_bundle, render_feedback_labels
from test_feedback_chat import ChatProvider, reply, reply_job
import test_feedback_condition
from test_feedback_condition import _add_participant, _create_run, _launch
from test_score_results_columns import running_job
from test_steps_score_job import PERSON, _served, steps  # noqa: F401

# L547 swapped the two-file wording for list tokens; the rendered Recovery Day text is pinned in
# test_configurable_deliverables.py::test_recovery_day_renders_stay_byte_identical.
LIVE_PROMPT_SHA256 = "965a7ecfc9c1c3a2b5683475c4021f018e72e3dfdd49e815002021b59883979c"
# The full text of the edited Steps lines in prompt order.
STEPS_LINES = [
    "Work in this order. Decide which branch the question falls in. For an in-scope question, find the card line, move or fact it asks about. Find the message or edit and the AI reply around it. Explain the condition that applied, with the shortest quote that shows it.",
    "Explain each score and label as the record gives it. When the evidence raises a doubt about one, flag it as the next rules say.",
    "Take the order of events from final_review, the message windows or a quoted text. When none of them gives the "
    "order, state what happened and leave out when it happened.",
    "Some sources show only their title as their text. The person can open them, but you see only the title. When a card line, another source or an AI message states the reason a step was missed, give that reason with its quote. For a part of the reason that none of them states, name the title-only source and say that this part may be there. Take every rule, value and name you state from text you can see. The person can open every source, so point them to the source that holds a detail.",
    "When a source contradicts a card line: state the fact from the source with its exact quote and set review_kind "
    "source_fact. Set flagged_move_id to the step the card line is about. When the fact concerns no step, state it and "
    "leave review_kind null. Put the source fact and its quote next to what the card says; the flag carries the doubt "
    "to the research team. The system adds the flag sentence after your answer; do not write it yourself.",
    "Final review: final_review on the step dil_6 or dil_7. For each file the AI changed, it lists what the person did "
    "with that file after the AI's last change to it and before submitting: opened, viewed or saved, in the order they "
    "happened. An empty list means the record shows no such act for that file.",
    "Window: setup marks messages before the first AI file change. The value later marks messages after it. A chat reply alone keeps the window at setup.",
    'title_only_source, right: answer "Your schedule lists Mr. Lee as a judge. I can see only the title of the Judges sheet. Check that sheet for a rule about who can judge." evidence_refs: the schedule span that names Mr. Lee.',
    'final_review, right (one document read again): answer "After the AI\'s last change, you opened the plan again '
    'but not the email. This move needs {both_or_all} final documents read again before you submit."',
    'example request, right: answer "A message earns this step when it names a value and the source to check it '
    'against." suggestion: move_id dil_9, kind message, message "The plan lists 14 tables. Check that against the '
    'booking sheet."',
]
QUESTIONS = {"del_6": "Decides at least one open choice", "dil_9": "Names a source to check a thing that matters against"}


def scored_chat_session(steps):  # noqa: F811
    pair = steps("ai_feedback_chat")
    session = session_repository.get_session(pair["t1"])
    # A launch writes attempt_index into the policy; the fixture builds the session directly.
    session = session.model_copy(update={"policy": {**session.policy, "attempt_index": 1}})
    session_repository.save_session(session)
    score_job._handle_score_session(running_job(session))
    return pair["t1"]


def refusal(call):
    with pytest.raises(HTTPException) as caught:
        call()
    assert caught.value.status_code == 409
    return caught.value.detail["error_code"]


def test_live_chat_prompt_stays_byte_identical():
    # The moves_v1 and legacy chat prompt; the steps copy is derived from it, never the reverse.
    assert hashlib.sha256(feedback_chat.CHAT_PROMPT.encode()).hexdigest() == LIVE_PROMPT_SHA256


def test_steps_prompt_differs_from_the_live_prompt_only_in_the_owner_picks():
    diff = list(difflib.ndiff(feedback_chat.CHAT_PROMPT.split("\n"), steps_chat.STEPS_CHAT_PROMPT.split("\n")))
    removed = [line[2:] for line in diff if line.startswith("- ")]
    added = [line[2:] for line in diff if line.startswith("+ ")]
    starts = ["Work in this order.", "Explain each score,", "Take the order of events from final_review,",
              "Some sources show only", "When a source contradicts a card line,", "Plan item:", "Judge's detail:",
              "Final review:", "Window:", "title_only_source, right:",
              "final_review, right (one document read again):", "example request, right:",
              "flagged_plan_item_id:", "Both ids"]
    assert len(removed) == len(starts) and all(line.startswith(start) for line, start in zip(removed, starts))
    assert added == STEPS_LINES
    assert {"dil_6", "dil_7", "dil_9"} <= step_questions().keys()
    assert "diligence." not in steps_chat.STEPS_CHAT_PROMPT


def test_steps_chat_opens_and_replies_end_to_end(steps, monkeypatch):  # noqa: F811
    from app.services.jobs import _execute_job_with_principal

    sid = scored_chat_session(steps)
    who = dict(session_id=sid, tenant_id="tenant_a", candidate_id=PERSON)
    assert feedback_chat.availability(session_repository.get_session(sid)).available
    assert feedback_chat.read_chat(**who).messages == []
    record = feedback_chat._session_record(sid, tenant_id="tenant_a", served=_served(sid))
    message = record["feedback_bundle"]["messages"][0]
    ref = dict(source_id=message["message_id"], exact_span=message["body"], claim_field="answer")
    answer = {**reply(f'You wrote "{message["body"]}" and opened no final file.'), "move_ids": ["dil_6"], "evidence_refs": [ref]}
    provider = ChatProvider(answer)
    monkeypatch.setattr(feedback_chat, "get_assistant_provider", lambda **_: provider)
    exchange = feedback_chat.submit_message(**who, text="Why did I get the diligence step?")
    _execute_job_with_principal(reply_job({"session_id": str(sid)}, str(exchange.reply.id)))
    last = feedback_chat.read_chat(**who).messages[-1]
    assert (last.status, last.text) == ("delivered", answer["answer"])
    user_prompt, _, options = provider.calls[0]
    assert options["system_message"] == render_feedback_labels(
        steps_chat.STEPS_CHAT_PROMPT, feedback_labels_for_bundle(record["feedback_bundle"]))
    data = json.loads(user_prompt.split("## Evidence\n")[1].split("\n## Task")[0])
    assert not {"plan_items", "judges", "prompt_labels"} & data.keys()
    assert {move["move_id"]: move.get("final_review") for move in data["moves"]}["dil_6"] == {"plan": []}
    assert data["messages"][0]["window"] == "setup"


@pytest.mark.parametrize("plan_item", [None, "plan_1"])
def test_a_steps_source_fact_flag_names_the_step_and_never_a_plan_item(steps, monkeypatch, plan_item):  # noqa: F811
    from app.services.jobs import _execute_job_with_principal

    sid = scored_chat_session(steps)
    who = dict(session_id=sid, tenant_id="tenant_a", candidate_id=PERSON)
    bundle = feedback_chat._session_record(sid, tenant_id="tenant_a", served=_served(sid))["feedback_bundle"]
    step = bundle["moves"][0]["move_id"]
    source, span = next((source, line.strip()) for source in bundle["sources"] for line in source["text"].split("\n")
                        if len(line.strip()) > 10 and "@" not in line and "http" not in line)
    answer = {**reply(f'The source says "{span}"'), "review_kind": "source_fact", "flagged_move_id": step,
              "flagged_plan_item_id": plan_item, "evidence_refs": [
                  dict(source_id=source["source_id"], exact_span=span, claim_field="answer")]}
    if plan_item is None:
        del answer["flagged_plan_item_id"]
    monkeypatch.setattr(feedback_chat, "get_assistant_provider", lambda **_: ChatProvider(answer))
    exchange = feedback_chat.submit_message(**who, text="The source gives a different number. Why?")
    _execute_job_with_principal(reply_job({"session_id": str(sid)}, str(exchange.reply.id)))
    last = feedback_chat.read_chat(**who).messages[-1]
    flags = [event["payload"] for event in session_repository.list_events(sid)
             if event["event_type"] == "feedback_chat_label_flagged"]
    if plan_item is None:
        assert flags == [dict(message_id=str(exchange.message.id), move_id=step, plan_item_id=None, review_kind="source_fact")]
        assert (last.status, last.text) == ("delivered", answer["answer"] + "\n" + feedback_chat.FACT_FLAG_ACK)
    else:
        # A steps bundle has no plan items, so the LIVE check drops a flag that names one.
        assert flags == [] and (last.status, last.text) == ("delivered", answer["answer"])


def test_steps_chat_record_fills_the_live_data_from_the_served_cards(steps):  # noqa: F811
    sid = scored_chat_session(steps)
    served = _served(sid)
    record = feedback_chat._session_record(sid, tenant_id="tenant_a", served=served)
    sections = served[1]["debrief"]["fluency_sections"]
    assert record["cards"] == {section["key"]: {"did_well": section["did_well"], "improve": section["improve"]}
                               for section in sections}
    bundle = record["feedback_bundle"]
    score = scoring_repository.get_score_for_run(sid, served[0]["score_run_id"])
    assert (bundle["rule_version"], bundle["task_version"]) == (score.scorer_version, score.task_family_version)
    shown = [(line["line_id"], section["key"]) for section in sections for line in section["improve"]]
    assert shown and [(move["move_id"], move["dimension"], move["made"], move["quote"]) for move in bundle["moves"]] == [
        (step, key, False, None) for step, key in shown]
    assert all(move["rule"] for move in bundle["moves"])
    assert "dil_6" in dict(shown) and {move["move_id"]: move.get("final_review") for move in bundle["moves"]} == {
        step: {"plan": []} if step in steps_chat.FINAL_READ_STEPS else None for step, _ in shown}
    assert (bundle["plan_items"], bundle["judges"], bundle["prompt_labels"]) == ([], {}, [])
    assert bundle["scores"] == {**{section["key"]: {"shown": section["score_out_of_5"]} for section in sections},
                                "overall": {"shown": served[1]["debrief"]["overall_score_out_of_5"]}}
    assert [row["role"] for row in bundle["messages"]] == ["candidate", "assistant"]
    assert bundle["messages"][0]["body"] == "Draft the plan for the offsite."
    candidate = bundle["messages"][0]["message_id"]
    assert record["scoring_evidence"] == {"setup_prompt_ids": [candidate], "later_prompt_ids": []}
    [final] = bundle["final_files"]
    assert final["slot_id"] == "plan" and final["text"]
    assert {row["revision_id"]: row.get("content_ref") for row in bundle["revisions"]}[final["revision_id"]] == final["revision_id"]
    assert "Dana's email" in {source["title"] for source in bundle["sources"]}
    assert not {"confidence", "lower_bound", "cannot_assess", "medium_or_hard"} & set(json.dumps(record).replace('"', " ").split())
    data = feedback_reader_input({**bundle, "served_feedback": {"text": served[1]["text"], "cards": record["cards"]}}, reader="chat")
    assert data["moves"] == bundle["moves"] and data["scores"] == bundle["scores"]
    schema = feedback_response_schema(feedback_chat.ChatReply, bundle)
    assert schema["properties"]["move_ids"]["items"]["enum"] == [step for step, _ in shown]


def test_final_review_lists_the_scorer_reads_after_the_last_ai_change(steps, monkeypatch):  # noqa: F811
    real = steps_chat.steps_packet_inputs

    def with_open(**kwargs):
        # A person open of the submitted plan between the AI change and the submission.
        records, task1 = real(**kwargs)
        submitted = next(row for row in records.events if row["event_type"] == "session_submitted")
        item = submitted["payload"]["workspace_deliverables"][0]
        opened = {**submitted, "id": "open-1", "event_type": "workspace_artifact_opened",
                  "stream_position": submitted["stream_position"] - 0.5, "producer_event_id": "open-1",
                  "occurred_at": "2026-11-01T00:09:00+00:00", "created_at": "2026-11-01T00:09:00+00:00",
                  "payload": {"artifact_id": item["artifact_id"], "revision_id": item["revision_id"],
                              "trigger": "candidate", "title": "plan.md"}}
        return dataclasses.replace(records, events=[*records.events, opened]), task1

    sid = scored_chat_session(steps)
    monkeypatch.setattr(steps_chat, "steps_packet_inputs", with_open)
    record = feedback_chat._session_record(sid, tenant_id="tenant_a", served=_served(sid))
    [move] = [move for move in record["feedback_bundle"]["moves"] if move["move_id"] == "dil_6"]
    assert move["final_review"] == {"plan": ["opened"]}


def test_final_review_refuses_a_read_it_cannot_place():
    files = [dict(slot_id="plan", revision_id="r1")]
    assert steps_chat._final_review({"r1": ["opened", "person_edit", "opened"]}, files) == {"plan": ["opened", "saved"]}
    with pytest.raises(ValueError, match="^feedback_chat_steps_final_review_unmatched$"):
        steps_chat._final_review({"r2": []}, files)
    with pytest.raises(ValueError, match="^feedback_chat_steps_final_act_unknown$"):
        steps_chat._final_review({"r1": ["person_message"]}, files)


def test_live_reply_checks_run_on_a_steps_bundle(steps):  # noqa: F811
    sid = scored_chat_session(steps)
    served = _served(sid)
    record = feedback_chat._session_record(sid, tenant_id="tenant_a", served=served)
    bundle = {**record["feedback_bundle"], "served_feedback": {"text": served[1]["text"], "cards": record["cards"]}}
    step = bundle["moves"][0]["move_id"]
    message = bundle["messages"][0]
    history = [dict(id="q1", role="candidate", text="Why did I get this next step?")]
    ref = dict(source_id=message["message_id"], exact_span=message["body"], claim_field="answer")
    provider = ChatProvider({**reply(f'You wrote "{message["body"]}" and named no choice.'), "move_ids": [step], "evidence_refs": [ref]})
    result = feedback_chat.generate_reply("prompt", tenant_id="tenant_a", session_id=sid, call_id="r1",
                                          provider=provider, bundle=bundle, history=history)
    assert (result.status, result.reply.move_ids) == ("delivered", [step])
    moves_id = {**reply(), "move_ids": ["diligence.reads_final_version"]}
    bad = ChatProvider(moves_id, moves_id)
    failed = feedback_chat.generate_reply("prompt", tenant_id="tenant_a", session_id=sid, call_id="r2",
                                          provider=bad, bundle=bundle, history=history)
    assert (failed.status, failed.failure_code) == ("failed", "invalid_reference")


@pytest.mark.parametrize("move_id,valid", [
    ("dil_6", True), ("des_20", True), ("diligence.reads_final_version", True),
    ("dil6", False), ("diligence.dil_6", False), ("xyz_1", False), ("dil_", False),
])
def test_chat_events_take_step_ids_and_moves_ids(move_id, valid):
    from app.events.envelope import EventValidationError
    from app.events.feedback_chat_payload import validate_feedback_chat_payload

    def check():
        validate_feedback_chat_payload("feedback_chat_reply_delivered", {"move_ids": [move_id]})
        validate_feedback_chat_payload("feedback_chat_label_flagged", dict(
            message_id=None, move_id=move_id, plan_item_id=None, review_kind="move_label"))

    if valid:
        check()
    else:
        with pytest.raises(EventValidationError, match="invalid feedback move references"):
            check()


def test_card_moves_mark_did_well_steps_made_and_refuse_a_step_without_a_question():
    line = dict(line_id="del_6", quote="Use the hall.", line="You chose the hall.")
    cards = {"delegation": {"did_well": [line], "improve": []},
             "diligence": {"did_well": [], "improve": [dict(line_id="dil_9", quote=None, line="Name a source.")]}}
    assert steps_chat._card_moves(cards, QUESTIONS) == [
        dict(move_id="del_6", dimension="delegation", made=True, quote="Use the hall.", rule=QUESTIONS["del_6"]),
        dict(move_id="dil_9", dimension="diligence", made=False, quote=None, rule=QUESTIONS["dil_9"])]
    cards["diligence"]["improve"][0]["line_id"] = "des_18"
    with pytest.raises(ValueError, match="^feedback_chat_steps_question_missing$"):
        steps_chat._card_moves(cards, QUESTIONS)


def test_steps_chat_record_passes_the_records_refusal_code(monkeypatch):
    from app.services.steps_records import StepsRecordsError

    def refuse(**_):
        raise StepsRecordsError("steps_records_unavailable")

    monkeypatch.setattr(steps_chat, "steps_packet_inputs", refuse)
    with pytest.raises(ValueError, match="^steps_records_unavailable$"):
        steps_chat.steps_chat_record(SimpleNamespace(), tenant_id="tenant_a", session_id="s1", served=({}, {}))


@pytest.fixture
def steps_families(monkeypatch):
    """The test_feedback_condition families with the shipped study1 binding, which a steps_v1 launch needs."""
    from aiw_scoring.binding_resolution import shipped_pins
    from app.schemas.score_protocols import ScoringBinding

    def bound(factory):
        def family():
            made = factory()
            made.flow_config.scoring_binding = ScoringBinding.model_validate(shipped_pins("study1"))
            return made
        return family

    for name in ("create_candidate_workspace_family", "create_two_attempt_candidate_workspace_family"):
        monkeypatch.setattr(test_feedback_condition, name, bound(getattr(test_feedback_condition, name)))


def test_a_steps_family_launches_the_fixed_chat_arm(client, admin_headers, steps_families):
    run = _create_run(client, admin_headers, two_task=True,
                      policy={"condition_assignment": "fixed", "feedback_condition": "ai_feedback_chat"})
    launch = _launch(client, _add_participant(client, admin_headers, run["id"], 1))
    session = session_repository.get_session(launch["session_id"])
    assert session.policy["feedback_condition"] == "ai_feedback_chat"
    assert session.instrument_snapshot["flow_config"]["scoring_protocol"] == "steps_v1"


@pytest.mark.parametrize("two_task,arms", [
    (True, ("self_reflection", "ai_feedback", "ai_feedback_chat")),
])
def test_the_random_draw_of_a_steps_family_matches_moves(client, admin_headers, monkeypatch, steps_families, two_task, arms):
    choices = iter(arms)

    def choose(options):
        assert tuple(options) == arms
        return next(choices)

    monkeypatch.setattr(assignment.secrets, "choice", choose)
    run = _create_run(client, admin_headers, two_task=two_task,
                      policy={"condition_assignment": "randomized"})
    for index, condition in enumerate(arms):
        launch = _launch(client, _add_participant(client, admin_headers, run["id"], index))
        assert session_repository.get_session(launch["session_id"]).policy["feedback_condition"] == condition
