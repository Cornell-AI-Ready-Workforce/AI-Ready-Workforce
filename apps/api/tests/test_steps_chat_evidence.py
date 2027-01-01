"""Steps chat links example gaps to citable evidence."""

import json

import pytest

from aiw_scoring.engine_api import step_questions

from app.services import feedback_assistant as feedback, feedback_chat
from steps_chat_bundle import SOURCE_ID, steps_chat_bundle, steps_chat_record
from test_feedback_assistant import CONTEXT, ObservedSmoke, call_data, tip


def _chat(mutate, *, any_time=False):
    data = steps_chat_bundle()
    if any_time:
        data["description_any_time"] = True
    history = [dict(id="q1", role="candidate", text="Explain this feedback.")]
    prompt = feedback_chat.build_chat_prompt("", steps_chat_record(data), history)
    provider = ObservedSmoke(mutate)
    result = feedback_chat.generate_reply(prompt, tenant_id=CONTEXT.tenant_id, session_id=CONTEXT.session_id,
                                          call_id="fixture", provider=provider, bundle=data, history=history)
    assert result.status == "delivered" and result.reply.suggestion is not None and not result.example_omitted
    return data, result.reply.suggestion, provider.calls


@pytest.mark.parametrize("any_time", [False, True])
def test_steps_chat_and_both_tip_stages_request_only_available_evidence(any_time):
    first_check = True

    def suggest(purpose, payload):
        nonlocal first_check
        if purpose.endswith("_chat"):
            payload["suggestion"] = tip().model_dump()
        elif purpose.endswith("_check") and first_check:
            payload["checks"][0]["options_allowed"] = "fail"
            first_check = False

    bundle, example, calls = _chat(suggest, any_time=any_time)
    for call in calls[1:]:
        system = call[2]["system_message"]
        assert ("When a credit condition depends on the AI's first change" in system) != any_time
    repair = calls[2][2]["system_message"]
    assert ("Name a message by its place or its topic" in repair) == any_time
    assert example.model_dump() == tip().model_dump()
    assert len(calls) == 4 and calls[1] == calls[3]
    assert call_data(calls[2])["failed_tips"][0]["failures"] == ["options_allowed"]
    for index, call in enumerate(calls):
        options = call[2]
        system, schema = options["system_message"], options["response_schema"]
        data = call_data(call)
        evidence = data if index == 0 else data["bundle"]
        assert {"plan_items", "judges", "prompt_labels"}.isdisjoint(evidence)
        for key in ("sources", "final_files", "moves", "task_prompt"):
            assert evidence[key] == bundle[key]
        if index:
            assert evidence["messages"] == bundle["messages"]
        assert "plan_item_id" not in json.dumps(data)
        for unavailable in ("plan item", "plan_item_id", "Both ids", "gap_item", "priority_ref", "selected_tips",
                            "plan verdict", "judge's detail", "judges item", "verdict wrong"):
            assert unavailable not in system and unavailable not in json.dumps(schema)
        assert options["reasoning_effort"] == ("low" if index else "medium")
    check = calls[1][2]["response_schema"]["properties"]
    assert {"rule_met", "meaning_supported", "options_allowed", "gap_exists", "evidence_refs"} <= set(
        check["checks"]["items"]["properties"])


def _ref(source_id, text, field="gap_exists"):
    return dict(source_id=source_id, exact_span=text, claim_field=field)


@pytest.mark.parametrize("steps", [
    ("des_2",), ("des_3",), ("des_6",), ("des_10",), ("des_11",), ("des_13",), ("des_16",), ("des_20",),
    ("des_2", "des_3"), ("des_3", "des_6"),
])
def test_description_check_uses_each_steps_own_requirement(steps):
    bundle = steps_chat_bundle()
    bundle["moves"] = [dict(move_id=step, dimension="description", made=False, quote=None,
                            rule=step_questions()[step]) for step in steps]
    examples = [tip(move_id=step, message=bundle["messages"][0]["body"]) for step in steps]
    provider = ObservedSmoke()
    feedback.check_tips(examples, bundle, provider, CONTEXT, [])
    call, = provider.calls
    assert call_data(call)["bundle"]["moves"] == bundle["moves"]
    rules = call[2]["system_message"]
    assert "moves[].rule" in rules and "For a Description move," not in rules
    assert ("For des_3 only," in rules) == ("des_3" in steps)
    if "des_3" in steps:
        assert "an unrequested detail from a source" in rules


def _gap(bundle, refs, *, verdict="pass", example=None):
    def mutate(purpose, payload):
        assert purpose.endswith("_check")
        payload["checks"][0].update(gap_exists=verdict, evidence_refs=refs)

    provider = ObservedSmoke(mutate)
    item = example or tip(move_id="dis_1", message="The plan leaves out the safety briefing.")
    result, ledger = feedback.validate_and_repair_tips([item], bundle, provider, CONTEXT, [])
    return result, ledger[0], provider.calls


@pytest.mark.parametrize("answer_kind", ["clicked_option", "typed_answer", None])
def test_gap_evidence_can_use_a_chosen_requirement_but_not_an_offer_alone(answer_kind):
    from app.services.steps_chat import _messages

    # The choice is a request. The answer kind distinguishes who wrote the words.
    requirement = "Include the safety briefing."
    at = "2026-10-01T12:00:00+00:00"
    rows = [dict(message_id="a1", created_at=at, seq=1, role="assistant", body=requirement,
                 metadata={"question": {"options": [dict(label=requirement), dict(label="Omit it.")]}})]
    if answer_kind:
        rows.append(dict(message_id="c1", created_at=at, seq=2, role="candidate", body=requirement,
                         metadata=dict(interaction_type="question_answer", question_message_id="a1",
                                       selected_option_id="include" if answer_kind == "clicked_option" else None)))
    data = steps_chat_bundle()
    data["messages"] = _messages(rows)
    result, entry, calls = _gap(data, [_ref("c1" if answer_kind else "a1", requirement)])
    evidence = call_data(calls[0])["bundle"]["messages"]
    assert evidence[0]["options"][0]["label"] == requirement
    if answer_kind:
        assert len(result) == len(calls) == 1
        assert evidence[1]["answer_kind"] == answer_kind and evidence[1]["answers"] == "a1"
    else:
        assert not result and len(calls) == 2
        assert entry["final_failures"] == ["check_reference"]


@pytest.mark.parametrize("reference", [
    None, _ref("task_prompt", "Prepare a library display."), _ref("dis_1", "fixture"),
    _ref("plan", "The display has 10 books."), _ref("r2", "The display has 10 books."),
    _ref(SOURCE_ID, "library_rules.txt"), _ref(SOURCE_ID, "library rules"),
    _ref(SOURCE_ID, "12 books", "meaning_supported"), _ref(SOURCE_ID, " "),
    _ref("c1", "invented words"),
])
def test_gap_pass_without_a_citable_requirement_rechecks_once_then_omits(reference):
    result, entry, calls = _gap(steps_chat_bundle(), [reference] if reference else [])
    assert result == [] and len(calls) == 2
    assert entry["initial_failures"] == entry["final_failures"] == ["check_reference"]


@pytest.mark.parametrize("origin", ["source", "message"])
@pytest.mark.parametrize("final_id", [None, "plan", "r2"])
def test_valid_gap_references_are_accepted_for_omission_and_wrong_final_text(origin, final_id):
    bundle = steps_chat_bundle()
    bundle["moves"] = [dict(move_id="dis_8", dimension="discernment", made=False, rule=step_questions()["dis_8"])]
    requirement = "The library rules say the display must show exactly 12 books."
    bundle["sources"][0]["text"] = requirement
    if origin == "message":
        bundle["messages"][0]["body"] = requirement
        bundle["sources"][0]["text"] = "The display must go either on the front table or by the main window, and nowhere else."
    refs = [_ref(SOURCE_ID if origin == "source" else "c1", requirement)]
    if final_id:
        bundle["messages"][1]["body"] = "The display can hold 10 books."
        bundle["final_files"][0]["text"] = "Set up the display on the front table with 10 books and a sign that says Winter Reads."
        message = "My plan says 10 books, but the library rules say exactly 12, so please fix that."
        refs.append(_ref(final_id, bundle["final_files"][0]["text"]))
    else:
        bundle["final_files"][0]["text"] = "Set up the display on the front table with a sign that says Winter Reads."
        message = "My plan doesn't say how many books to show, but the library rules say exactly 12, so please add that."
    result, entry, calls = _gap(bundle, refs, example=tip(move_id="dis_8", message=message))
    assert len(result) == len(calls) == 1 and entry["status"] == "passed"


def test_title_only_content_and_absent_final_cannot_establish_a_gap():
    bundle = steps_chat_bundle()
    source = bundle["sources"][0]
    source["text"] = source["title"]
    for text in (source["title"], "library_rules"):
        assert _gap(bundle, [_ref(SOURCE_ID, text)])[1]["final_failures"] == ["check_reference"]
    bundle["final_files"] = []
    assert _gap(bundle, [_ref("c1", "Draft the sign only.")])[1]["final_failures"] == ["check_reference"]


def test_assistant_message_can_support_a_quote_but_cannot_supply_a_requirement():
    bundle = steps_chat_bundle()
    message = bundle["messages"][1]
    message["body"] = "The sign must give the opening hours."
    claim = _ref(message["message_id"], message["body"])
    result, entry, calls = _gap(bundle, [claim])
    assert not result and len(calls) == 2 and entry["final_failures"] == ["check_reference"]

    requirement = _ref("c1", "Draft the sign only.")
    result, entry, calls = _gap(bundle, [requirement, dict(claim, claim_field="meaning_supported")])
    assert len(result) == len(calls) == 1 and entry["status"] == "passed"


def test_prior_ai_text_can_support_a_quote_but_cannot_supply_a_requirement():
    bundle = steps_chat_bundle()
    final = bundle["final_files"][0]
    previous = final["text"]
    source = bundle["sources"][0]["text"]
    final["text"] = source
    bundle["revisions"] = [
        dict(revision_id="r1", created_by_actor="assistant", content=previous),
        dict(revision_id="r2", created_by_actor="candidate", content_ref="r2", added_lines=source),
    ]
    requirement = _ref(SOURCE_ID, source)
    quote = _ref("r1", previous, "meaning_supported")
    accepted, entry, calls = _gap(bundle, [requirement, quote])
    assert len(accepted) == len(calls) == 1 and entry["status"] == "passed"
    assert call_data(calls[0])["bundle"]["revisions"] == bundle["revisions"]
    for refs in ([_ref("r1", previous)], [requirement, dict(quote, exact_span=source)],
                 [requirement, dict(quote, source_id="r2")]):
        accepted, entry, calls = _gap(bundle, refs)
        assert not accepted and len(calls) == 2 and entry["final_failures"] == ["check_reference"]


def test_failed_gap_without_requirement_never_invents_a_reference_or_starts_repair():
    result, entry, calls = _gap(steps_chat_bundle(), [], verdict="fail")
    assert not result and len(calls) == 1
    assert entry["final_failures"] == ["gap_exists"]


def test_failed_gap_stays_out_of_another_tips_repair():
    data = steps_chat_bundle()
    old = "Unused early draft."
    data["revisions"] = [dict(revision_id="old", created_by_actor="assistant", content=old)]
    stale = _ref("old", old)
    current = _ref("plan", data["final_files"][0]["text"], "meaning_supported")
    first = tip(move_id="dis_1")
    second = tip(move_id="del_6")

    def verdict(purpose, payload):
        if purpose.endswith("_check") and len(payload["checks"]) == 2:
            rejected, repairable = payload["checks"]
            rejected.update(gap_exists="fail", rule_met="fail", evidence_refs=[stale])
            repairable.update(meaning_supported="fail", evidence_refs=[current])

    provider = ObservedSmoke(verdict)
    accepted, ledger = feedback.validate_and_repair_tips([first, second], data, provider, CONTEXT, [])
    assert accepted == [second] and ledger[0]["status"] == "dropped"
    assert "gap_exists" in ledger[0]["final_failures"]
    assert len(provider.calls) == 3
    failed, = call_data(provider.calls[1])["failed_tips"]
    assert failed["tip"]["move_id"] == second.move_id and failed["checker_refs"] == [current]


@pytest.mark.parametrize("item", [None, "", "date"])
def test_chat_model_response_rejects_a_plan_item_field(item):
    from test_feedback_chat import reply

    output = reply()
    output["suggestion"] = {**tip().model_dump(), "plan_item_id": item}
    checked = feedback_chat._check_reply(json.dumps(output), bundle=steps_chat_bundle(), history=[], call_id="fixture")
    assert checked.failure_code == "invalid_output"


@pytest.mark.parametrize("version", [None, "feedback_v2"])
def test_unknown_chat_records_fail_before_a_model_call(version):
    record = steps_chat_record()
    record["feedback_bundle"]["version"] = version
    with pytest.raises(ValueError, match="^feedback_chat_bundle_unavailable$"):
        feedback_chat.build_chat_prompt("", record, [])


def test_chat_omits_item_ids_without_mutating_served_card_lines():
    record = steps_chat_record()
    line = dict(line=tip().message, line_id="del_6", plan_item_id=None)
    record["cards"] = {"delegation": dict(did_well=[], improve=[line])}
    prompt = feedback_chat.build_chat_prompt("", record, [])
    projected = json.loads(prompt.split("## Evidence\n")[1].split("\n## Task")[0])
    expected = dict(line=tip().message, line_id="del_6")
    assert projected["served_feedback"]["cards"]["delegation"]["improve"] == [expected]
    assert line["plan_item_id"] is None


def test_steps_gap_without_a_plan_item_reaches_the_checker():
    data = steps_chat_bundle()
    example = tip(message="The plan is missing a date.")
    provider = ObservedSmoke()
    _, ledger = feedback.validate_and_repair_tips([example], data, provider, CONTEXT, [])
    assert ledger[0]['initial_failures'] == [] and [call[0] for call in provider.calls] == ['feedback_assistant_tip_check']


@pytest.mark.parametrize("extra", ["earlier", "assistant", "title", "blank"])
def test_a_valid_requirement_does_not_make_another_gap_citation_valid(extra):
    bundle = steps_chat_bundle()
    source = bundle["sources"][0]
    source["text"] = "The display must hold exactly 12 books."
    earlier = "The display has 10 books."
    bundle["final_files"][0]["text"] = "The display has 12 books."
    bundle["revisions"] = [dict(revision_id="old", created_by_actor="assistant", content=earlier)]
    bundle["messages"][1]["body"] = earlier
    other = {
        "earlier": _ref("old", earlier),
        "assistant": _ref("a1", earlier),
        "title": _ref(SOURCE_ID, source["title"]),
        "blank": _ref("plan", " "),
    }[extra]
    claim = tip(move_id="dis_1", message="The display has 10 books. Is that right?")
    refs = [_ref(SOURCE_ID, source["text"]), other]
    accepted, entry, calls = _gap(bundle, refs, example=claim)
    assert not accepted and entry["final_failures"] == ["check_reference"]
    assert len(calls) == 2


@pytest.mark.parametrize("origin", ["title", "plain_title", "blank", "text"])
def test_source_conflict_requires_a_quoted_source_fact(origin):
    from test_feedback_chat import generate, reply

    data = steps_chat_bundle()
    source = data["sources"][0]
    span = " " if origin == "blank" else source[origin]
    output = reply(f'The source says "{span}".')
    output.update(review_kind="source_fact", flagged_move_id="del_6",
                  evidence_refs=[_ref(SOURCE_ID, span, "answer")])
    result = generate(output, data)
    assert result.status == "delivered"
    assert result.reply.review_kind == ("source_fact" if origin == "text" else None)
    assert result.reply.flagged_move_id == ("del_6" if origin == "text" else None)


def test_only_current_gap_citations_reach_repair_and_its_recheck():
    data = steps_chat_bundle()
    earlier = "The display has 11 books."
    data["revisions"] = [dict(revision_id="old", created_by_actor="assistant", content=earlier)]
    data["sources"][0]["text"] = "Exactly 12 books are required."
    requirement = _ref(SOURCE_ID, data["sources"][0]["text"])
    final = data["final_files"][0]
    current = _ref(final["revision_id"], final["text"])
    stale = _ref("old", earlier)
    checks = 0

    def mutate(purpose, payload):
        nonlocal checks
        if purpose.endswith("_check"):
            checks += 1
            verdict = payload["checks"][0]
            verdict.update(gap_exists="pass", evidence_refs=[requirement, stale if checks < 3 else current])
            if checks == 1:
                verdict["rule_met"] = "fail"

    provider = ObservedSmoke(mutate)
    accepted, ledger = feedback.validate_and_repair_tips([tip()], data, provider, CONTEXT, [])
    assert len(accepted) == 1 and ledger[0]["status"] == "repaired"
    assert ledger[0]["initial_failures"] == ["rule_met", "check_reference"]
    assert call_data(provider.calls[1])["failed_tips"][0]["checker_refs"] == [requirement]
    assert checks == 3


@pytest.mark.parametrize("overrides", [
    {"message": "  \t"},
    {"move_id": "dil_6", "kind": "action", "message": None, "action": "\n "},
])
def test_blank_tip_is_dropped_before_the_checker(overrides):
    provider = ObservedSmoke()
    accepted, ledger = feedback.validate_and_repair_tips([tip(**overrides)], steps_chat_bundle(), provider, CONTEXT, [])
    assert not accepted and not provider.calls
    assert ledger[0]["final_failures"] == ["type"]


@pytest.mark.parametrize("source_id", ["c1", SOURCE_ID, "r2"])
def test_whitespace_does_not_establish_a_fact(source_id):
    ref = dict(source_id=source_id, exact_span=" ", claim_field="message")
    assert feedback.local_tip_failures(tip(fact_refs=[ref]), steps_chat_bundle()) == ["fact_ref"]


def test_empty_repair_does_not_start_another_check():
    def blank(purpose, payload):
        if purpose.endswith("_check"):
            payload["checks"][0]["meaning_supported"] = "fail"
        else:
            payload["tips"][0]["message"] = " \n "

    provider = ObservedSmoke(blank)
    accepted, ledger = feedback.validate_and_repair_tips([tip()], steps_chat_bundle(), provider, CONTEXT, [])
    assert not accepted and ledger[0]["final_failures"] == ["type"]
    assert [call[0] for call in provider.calls] == ["feedback_assistant_tip_check", "feedback_assistant_tip_repair"]
