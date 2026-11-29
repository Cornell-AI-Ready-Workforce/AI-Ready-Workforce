"""Tip evidence checks and bounded tip repair."""
import json
from dataclasses import replace

import pytest

from app.providers.llm_call_context import LLMCallContext
from app.providers.smoke_provider import SmokeProvider
from app.services import feedback_assistant as feedback
from app.services import feedback_chat
from app.services.steps_chat import STEPS_CHAT_VERSION
from steps_chat_bundle import SOURCE_ID, steps_chat_bundle

CONTEXT = LLMCallContext(tenant_id="tenant_a", session_id="fixture", job_id="job", score_run_id="report", purpose="feedback_assistant_cards")


def call_data(call):
    return json.loads(call[1].split("## Evidence\n")[1].split("\n## Task")[0])


@pytest.mark.parametrize('text,expected', [
    pytest.param('Check SPACE_AVAILABILITY.XLSX.', 'Check space availability.', id='Check SPACE_AVAILABILITY.XLSX.-Check space availability.'),
    pytest.param('Check workplace-policy.', 'Check Workplace policy.', id='Check workplace-policy.-Check Workplace policy.'),
    pytest.param('Use space_availability.xlsx; keep "space_availability.xlsx" and “space_availability.xlsx”.', 'Use space availability; keep "space_availability.xlsx" and “space_availability.xlsx”.', id='Use space_availability.xlsx; keep "space_availability.xlsx" and “space_availability.xlsx”.-Use space availability; keep "space_availability.xlsx" and “space_availability.xlsx”.'),
    pytest.param('old_space_availability.xlsx space_availability.xlsx.bak space_availability.xlsx-copy space_availability_extra space_availability.csv', 'old_space_availability.xlsx space_availability.xlsx.bak space_availability.xlsx-copy space_availability_extra space_availability.csv', id='old_space_availability.xlsx space_availability.xlsx.bak space_availability.xlsx-copy space_availability_extra space_availability.csv-old_space_availability.xlsx space_availability.xlsx.bak space_availability.xlsx-copy space_availability_extra space_availability.csv'),
])
def test_replace_source_titles_preserves_quotes_and_whole_name_boundaries(text, expected):
    sources = [dict(title="space_availability.xlsx", plain_title="space availability"),
               dict(title="workplace-policy.pdf", plain_title="Workplace policy"),
               dict(title="Library rules", plain_title="Library rules")]
    assert feedback.replace_source_titles(text, sources) == expected


def test_tip_calls_render_frozen_deck_labels_without_mutating_templates():
    data = steps_chat_bundle()
    data["feedback_labels"] = dict(primary_label="workforce plan", email_label="decision email",
                                   primary_source_label="workforce records")
    constants = {name: getattr(feedback, name) for name in ("WRITING_STANDARD", "TIP_CHECK_PROMPT", "TIP_REPAIR_PROMPT")}
    descriptions = (feedback.Tip.model_json_schema(), feedback.TipChecks.model_json_schema())
    checks = 0

    def mutate(purpose, response):
        nonlocal checks
        if purpose == "feedback_assistant_tip_check":
            checks += 1
            if checks == 1:
                response["checks"][0]["rule_met"] = "fail"

    provider = ObservedSmoke(mutate)
    _, ledger = feedback.validate_and_repair_tips([tip()], data, provider, CONTEXT, [])
    assert ledger[0]["status"] == "repaired"
    assert [purpose for purpose, _, _ in provider.calls] == [
        "feedback_assistant_tip_check", "feedback_assistant_tip_repair", "feedback_assistant_tip_check"]
    for _, prompt, options in provider.calls:
        assert all("{" + name + "}" not in json.dumps((prompt, options)) for name in data["feedback_labels"])
        assert "workforce plan" in options["system_message"]
        assert "workforce records" in options["system_message"]
    assert constants == {name: getattr(feedback, name) for name in constants}
    assert descriptions == (feedback.Tip.model_json_schema(), feedback.TipChecks.model_json_schema())


@pytest.fixture
def plan_item():
    return {
        "item_id": "t1_attendees", "verdict": "wrong", "evidence": "t1_attendees_required_people",
        "ai_miss_credited": False,
        "conditions": [
            {"condition_id": "t1_attendees_required_people", "status": "missing", "citations": [],
             "note": "The plan does not include an attendee list or list by team and omits several required participants."},
            {"condition_id": "t1_attendees_in_person_count", "status": "met",
             "citations": [{"document_id": "plan", "quote": "Cost breakdown (19 in-person attendees):"}],
             "note": "The plan bases catering on 19 in-person attendees, correctly excluding Grace Okafor."},
        ],
    }


class ObservedSmoke(SmokeProvider):
    def __init__(self, mutate=None):
        super().__init__(agent_type="evaluator")
        self.calls = []
        self.mutate = mutate

    def evaluate_structured(self, prompt, *, response_schema, context, **kwargs):
        self.calls.append((context.purpose, prompt, {**kwargs, "response_schema": response_schema}))
        output = super().evaluate_structured(prompt, response_schema=response_schema, context=context, **kwargs)
        payload = json.loads(output.content)
        if self.mutate:
            self.mutate(context.purpose, payload)
        return replace(output, content=json.dumps(payload))


@pytest.mark.parametrize('model,field,accepted_count', [
    (feedback.Tip, 'fact_refs', 4), (feedback.TipVerdict, 'evidence_refs', 5),
    (feedback_chat.ChatReply, 'evidence_refs', 7), (feedback_chat.ChatTip, 'fact_refs', 4),
])
def test_ref_source_description_matches_field_validator(model, field, accepted_count, plan_item):
    data = steps_chat_bundle()
    span = 'Synthetic evidence for reference validation.'
    data['messages'][0]['body'] = span
    data['final_files'][0]['text'] = span
    data['sources'][0]['text'] = span
    item = {**plan_item, 'evidence': span, 'verdict': 'right',
            'conditions': [dict(note=span, citations=[dict(document_id='plan', quote=span)])]}
    data['plan_items'] = [item]
    data['judges'] = {'delegation': {'runs': [dict(reason=span, quotes=[])]}}
    data['served_feedback'] = dict(cards=dict(delegation=dict(
        did_well=[dict(line_id='fixture', line=span, try_message=span)], improve=[])))
    cases = [
        ('a message_id', 'c1'), ('a revision_id', 'r2'), ('a source_id', SOURCE_ID),
        ('the slot_id of a final document', 'plan'), ('a plan item_id', item['item_id']),
        ('judge:<dimension> for a judge reason', 'judge:delegation'),
        ('card:<line_id> for a served card line', 'card:fixture'),
        ('tip:<line_id> for a served example message', 'tip:fixture'),
    ]
    accepted = []
    for kind, source_id in cases:
        ref = dict(source_id=source_id, exact_span=span, claim_field='why')

        def mutate(purpose, payload):
            payload['checks'][0]['evidence_refs'] = [ref]

        if model is feedback_chat.ChatReply:
            checked = feedback_chat._check_reply(json.dumps(dict(answer='The evidence says "' + span + '".',
                evidence_refs=[{**ref, 'claim_field': 'answer'}], move_ids=[], branch='in_scope', suggestion=None,
                review_kind=None, flagged_move_id=None, flagged_plan_item_id=None)),
                bundle=data, history=[], call_id='fixture')
            valid = isinstance(checked, feedback_chat.ChatReply) and bool(checked.evidence_refs)
        elif model is feedback.TipVerdict:
            checked_tip = tip()
            valid = not feedback.check_tips([checked_tip], data, ObservedSmoke(mutate), CONTEXT, [])[checked_tip.move_id]
        else:
            valid = not feedback.local_tip_failures(model.model_validate(tip(fact_refs=[ref]).model_dump()), data)
        if valid:
            accepted.append(kind)

    expected = [kind for kind, _ in cases if not (model is feedback_chat.ChatReply and kind.startswith('judge:'))]
    assert accepted == expected[:accepted_count]
    schema = feedback.feedback_response_schema(model, data)['properties'][field]
    ref_schema = schema['items'] if schema.get('type') == 'array' else next(
        option for option in schema['anyOf'] if option.get('type') != 'null')
    assert set(ref_schema['properties']) == {'source_id', 'exact_span', 'claim_field'}
    assert ref_schema['properties']['source_id']['description'] == (
        'The id of the text the span comes from: ' + ', '.join(accepted[:-1]) + ', or ' + accepted[-1] + '.')


@pytest.mark.parametrize('malformed', ['unknown', 'missing', 'schema'])
@pytest.mark.parametrize('repaired', [True, False])
def test_malformed_tip_checker_gets_one_medium_recheck(malformed, repaired):
    checks = 0

    def mutate(purpose, payload):
        nonlocal checks
        if purpose == 'feedback_assistant_tip_check':
            checks += 1
            if checks == 1 or not repaired:
                if malformed == 'unknown':
                    payload['checks'][0]['move_id'] = 'UNKNOWN'
                elif malformed == 'missing':
                    payload['checks'] = []
                else:
                    payload['checks'][0]['rule_met'] = 'INVALID'

    provider = ObservedSmoke(mutate)
    survivors, ledger = feedback.validate_and_repair_tips([tip()], steps_chat_bundle(), provider, CONTEXT, [])
    assert [call[0] for call in provider.calls] == ['feedback_assistant_tip_check'] * 2
    assert [call[2]['reasoning_effort'] for call in provider.calls] == ['low', 'medium']
    assert len(survivors) == int(repaired)
    assert ledger[0]['initial_failures'] == ['check_unavailable']
    assert ledger[0]['final_failures'] == ([] if repaired else ['check_unavailable'])


@pytest.mark.parametrize('failure', ['rule_met', 'check_reference'])
def test_malformed_checker_recheck_uses_the_current_fault(failure):
    checks = 0

    def mutate(purpose, payload):
        nonlocal checks
        if purpose == 'feedback_assistant_tip_check':
            checks += 1
            if checks == 1:
                payload['checks'] = []
            elif checks == 2:
                if failure == 'rule_met':
                    payload['checks'][0].update(rule_met='fail', failed_conditions=['missing_condition'])
                else:
                    payload['checks'][0]['evidence_refs'] = [dict(source_id=SOURCE_ID, exact_span='NOT_IN_SOURCE', claim_field='rule_met')]

    provider = ObservedSmoke(mutate)
    survivors, ledger = feedback.validate_and_repair_tips([tip()], steps_chat_bundle(), provider, CONTEXT, [])
    if failure == 'rule_met':
        assert len(survivors) == 1 and ledger[0]['status'] == 'repaired'
        repair = next(call for call in provider.calls if call[0] == 'feedback_assistant_tip_repair')
        assert call_data(repair)['failed_tips'][0]['failures'] == ['rule_met']
        assert [call[2]['reasoning_effort'] for call in provider.calls] == ['low', 'medium', 'low', 'low']
    else:
        assert survivors == [] and ledger[0]['status'] == 'dropped'
        assert ledger[0]['final_failures'] == ['check_reference']
        assert [call[2]['reasoning_effort'] for call in provider.calls] == ['low', 'medium']


def test_tip_quote_failure_repair_receives_defined_code():
    def mutate(purpose, payload):
        if purpose == 'feedback_assistant_tip_repair':
            payload['tips'][0]['message'] = 'Draft the sign only.'
    provider = ObservedSmoke(mutate)
    repaired, ledger = feedback.validate_and_repair_tips(
        [tip(message='Check "invented words".')], steps_chat_bundle(), provider, CONTEXT, [])
    repair_call = next(call for call in provider.calls if call[0] == 'feedback_assistant_tip_repair')
    assert call_data(repair_call)['failed_tips'][0]['failures'] == ['quote']
    rules = repair_call[2]['system_message']
    assert '\nquote: a double-quoted span in the tip' in rules
    assert rules.index('\nfact_ref:') < rules.index('\nquote:') < rules.index('\nunsupported_token:')
    assert ledger[0]['status'] == 'repaired'
    assert repaired[0].message == 'Draft the sign only.'


@pytest.mark.parametrize("text,code", [("Check 99 books.", "unsupported_token"), ("Ask Zed to check.", "unsupported_token")])
def test_tip_first_filter_rejects_unsupported_facts_and_long_messages(text, code):
    assert code in feedback.local_tip_failures(tip(message=text), steps_chat_bundle())


@pytest.mark.parametrize("field", ["message", "action"])
@pytest.mark.parametrize("quote,in_facts,accepted", [
    ("rubric level 2", True, True), ("mail dana@example.com today", True, False),
    ("you were a confident hire", False, False), ("12 books", True, True),
])
def test_tip_quotes_require_admissible_fact_spans(field, quote, in_facts, accepted):
    data = steps_chat_bundle()
    if in_facts:
        data["sources"][0]["text"] += " " + quote
    values = dict(move_id="dil_6" if field == "action" else "del_6",
                  kind="action" if field == "action" else "message",
                  message=None if field == "action" else "Check the plan.",
                  action="Check the plan." if field == "action" else None,
                  priority_reason="Check one value.", plan_item_id=None, fact_refs=[])
    values[field] = f'Check "{quote}".'
    assert ("quote" not in feedback.local_tip_failures(feedback.Tip(**values), data)) is accepted


@pytest.mark.parametrize('field', ['why', 'try_message'])
def test_tip_tokens_cannot_come_only_from_served_feedback(field):
    data = steps_chat_bundle()
    line = dict(line_id='line1', line='You asked for one part.')
    line[field] = 'This kept the request small, and Cascade Ballroom fits 40 guests.'
    data['served_feedback'] = {'cards': {'delegation': {'did_well': [], 'improve': [line]}}}
    item = tip(message='Check that Cascade Ballroom fits 40 guests.')
    assert 'unsupported_token' in feedback.local_tip_failures(item, data)


def test_plain_language_measures_instructions_descriptions_and_filler_without_text_logs(caplog):
    from app.services.feedback_prose import log_plain_language
    instruction = "Read " + "word " * 20 + "."
    description = "You " + "word " * 22 + "."
    with caplog.at_level("INFO"):
        result = log_plain_language([(instruction, 25), (description, 25), ("Use robust checks.", 20)], purpose="fixture")
    assert result == (1, 3)
    assert instruction not in caplog.text and description not in caplog.text


@pytest.mark.parametrize('line,evidence,supported', [
    pytest.param('$1,371.89, 2026.', '$1,371.89 2026', True, id='$1,371.89, 2026.-$1,371.89 2026-True'),
    pytest.param('$1,371.90, 2026.', '$1,371.89 2026', False, id='$1,371.90, 2026.-$1,371.89 2026-False'),
    pytest.param('Choose a room with video for Marcus Bell’s session.', 'Marcus Bell', True, id='Choose a room with video for Marcus Bell’s session.-Marcus Bell-True'),
    pytest.param('Hal presents for 45 minutes.', 'Hal presents.', False, id='Hal presents for 45 minutes.-Hal presents.-False'),
])
def test_number_punctuation_is_checked_in_tips(line, evidence, supported, plan_item):
    data = steps_chat_bundle()
    data['sources'][0]['text'] = evidence
    plan_item['conditions'][0]['note'] = '$1,371.90 2026'
    data['plan_items'] = [{**plan_item, 'verdict': 'right'}]
    assert ('unsupported_token' not in feedback.local_tip_failures(tip(message=line), data)) is supported


def tip(**overrides):
    return feedback.Tip.model_validate(dict(move_id="del_6", kind="message", message="Draft the sign only.",
        action=None, priority_reason="fixture", plan_item_id=None, fact_refs=[]) | overrides)


def source_name_bundle():
    return dict(version=STEPS_CHAT_VERSION, rule_version="fixture", task_version="fixture", task_prompt="Check the room.",
        feedback_labels=dict(primary_label="plan", email_label="email", primary_source_label="space availability"),
        sources=[dict(source_id="attempt_1_space_availability_xlsx", title="space_availability.xlsx",
                      plain_title="space availability", text="The room is open.")],
        final_files=[dict(slot_id="plan", revision_id="r1", text="The plan lists Willamette Room.")],
        messages=[], revisions=[], moves=[], plan_items=[],
        served_feedback={"cards": {"diligence": {"did_well": [], "improve": [
            dict(line_id="room", line="space availability", try_message="space availability")]}}})


@pytest.mark.parametrize("source_id,span,expected", [
    ("attempt_1_space_availability_xlsx", "space availability", []),
    ("attempt_1_space_availability_xlsx", "space_availability.xlsx", []),
    ("card:room", "space availability", ["fact_ref"]),
    ("tip:room", "space availability", ["fact_ref"]),
    ("attempt_1_space_availability_xlsx", "NOT_IN_SOURCE", ["fact_ref"]),
])
def test_tip_fact_refs_accept_source_names_only_on_the_named_source(source_id, span, expected):
    item = tip(message="The plan lists Willamette Room. Check that against space availability.", fact_refs=[
        dict(source_id="plan", exact_span="Willamette Room", claim_field="message"),
        dict(source_id=source_id, exact_span=span, claim_field="message")])
    assert feedback.local_tip_failures(item, source_name_bundle()) == expected


@pytest.mark.parametrize("span", ["space availability", "space_availability.xlsx"])
def test_candidate_refs_reject_source_names(span):
    ref = dict(source_id="attempt_1_space_availability_xlsx", exact_span=span, claim_field="message")
    assert not feedback.valid_ref(ref, source_name_bundle(), candidate=True)


@pytest.mark.parametrize("span", ["space availability", "space_availability.xlsx"])
def test_tip_source_names_are_not_verified_quotes(span):
    item = tip(message='Check that against "' + span + '".', fact_refs=[
        dict(source_id="attempt_1_space_availability_xlsx", exact_span=span, claim_field="message")])
    assert feedback.local_tip_failures(item, source_name_bundle()) == ["quote"]


@pytest.mark.parametrize("span", ["space availability", "space_availability.xlsx"])
def test_tip_checker_accepts_source_names(span):
    def mutate(purpose, payload):
        payload["checks"][0]["evidence_refs"] = [
            dict(source_id="attempt_1_space_availability_xlsx", exact_span=span, claim_field="meaning_supported")]
    item = tip(message="Check the room.")
    assert feedback.check_tips([item], source_name_bundle(), ObservedSmoke(mutate), CONTEXT, []) == {item.move_id: []}


@pytest.mark.parametrize("case,expected", [
    ("notes", []), ("citation", []), ("missing", ["check_reference"]),
    ("other_item", ["check_reference"]), ("condition_id", ["check_reference"]),
    ("joined", ["check_reference"]), ("no_conditions", ["check_reference"]),
])
def test_tip_check_plan_item_references(case, expected, plan_item):
    data = steps_chat_bundle()
    data["plan_items"] = [dict(item_id="date", verdict="wrong", evidence="date_set", conditions=[
        dict(condition_id="date_set", status="missing", citations=[], note="The plan names no date.")]), plan_item]
    notes = [condition["note"] for condition in plan_item["conditions"]]
    spans = {
        "notes": notes,
        "citation": [plan_item["conditions"][1]["citations"][0]["quote"]],
        "missing": ["NOT_IN_ITEM"],
        "other_item": [notes[0]],
        "condition_id": [plan_item["evidence"]],
        "joined": ["\n".join(notes)],
        "no_conditions": [notes[0]],
    }[case]
    if case == "no_conditions":
        plan_item.pop("conditions")
    source_id = data["plan_items"][0]["item_id"] if case == "other_item" else plan_item["item_id"]
    def mutate(purpose, payload):
        payload["checks"][0]["evidence_refs"] = [
            dict(source_id=source_id, exact_span=span, claim_field="gap_exists") for span in spans]
    provider = ObservedSmoke(mutate)
    item = tip()
    assert feedback.check_tips([item], data, provider, CONTEXT, []) == {item.move_id: expected}


def test_tips_reader_and_prompt_inputs_have_only_tip_evidence():
    data = steps_chat_bundle()
    data["moves"][0]["closest_message"] = dict(message_id="c1", body="Draft the sign only.")
    allowed = {"version", "rule_version", "task_version", "task_prompt", "feedback_labels", "messages", "sources", "final_files", "moves", "plan_items"}
    projected = feedback.feedback_reader_input(data, reader="tips")
    assert set(projected) == allowed
    expected = {key: data[key] for key in allowed}
    expected["moves"] = [{key: value for key, value in move.items() if key != "closest_message"} for move in data["moves"]]
    assert projected == expected
    def mutate(purpose, payload):
        if purpose.endswith('_check'):
            payload['checks'][0]['rule_met'] = 'fail'
    provider = ObservedSmoke(mutate)
    feedback.validate_and_repair_tips([tip()], data, provider, CONTEXT, [])
    for purpose, prompt, options in provider.calls:
        inputs = json.loads(prompt.split("## Evidence\n")[1].split("\n## Task")[0])
        assert set(inputs['bundle']) == allowed
        assert options['reasoning_effort'] == 'low'
        template = feedback.TIP_REPAIR_PROMPT if purpose.endswith('_repair') else feedback.TIP_CHECK_PROMPT
        assert options['system_message'] == feedback.render_feedback_labels(template, data['feedback_labels'])


def test_local_failure_goes_only_to_repair_while_clean_tip_is_checked():
    provider = ObservedSmoke()
    bad = tip(message='Check "invented words".')
    clean = tip(move_id="dis_1")
    _, ledger = feedback.validate_and_repair_tips([bad, clean], steps_chat_bundle(), provider, CONTEXT, [])
    initial = json.loads(provider.calls[0][1].split("## Evidence\n")[1].split("\n## Task")[0])
    assert [item['move_id'] for item in initial['tips']] == [clean.move_id]
    repair = json.loads(provider.calls[1][1].split("## Evidence\n")[1].split("\n## Task")[0])
    assert repair['failed_tips'] == [dict(tip=bad.model_dump(), failures=['quote'], checker_notes=[], checker_refs=[])]
    assert ledger[0]['status'] == 'dropped' and ledger[1]['status'] == 'passed'


@pytest.mark.parametrize('overrides,code', [
    ({'message': 'Draft the sign only.', 'action': 'Read the plan.'}, 'type'),
    ({'move_id': 'dil_6', 'kind': 'action', 'message': None, 'action': 'Read the plan.'}, 'action_unavailable'),
])
def test_unrepairable_local_tip_is_dropped_before_model(overrides, code):
    data = steps_chat_bundle()
    data['final_files'] = []
    provider = ObservedSmoke()
    survivors, ledger = feedback.validate_and_repair_tips([tip(**overrides)], data, provider, CONTEXT, [])
    assert survivors == [] and provider.calls == []
    assert ledger[0]['initial_failures'] == [code] and ledger[0]['status'] == 'dropped'
    assert ledger[0]['final_failures'] == [code]


@pytest.mark.parametrize('failure', ['gap_exists', 'check_unavailable'])
def test_checker_drop_failures_never_repair(failure):
    def mutate(purpose, payload):
        if failure == 'check_unavailable':
            payload['checks'] = []  # checker output that names no tip
        else:
            payload['checks'][0]['gap_exists'] = 'fail'
    provider = ObservedSmoke(mutate)
    traces = []
    survivors, ledger = feedback.validate_and_repair_tips([tip()], steps_chat_bundle(), provider, CONTEXT, traces)
    assert survivors == [] and ledger[0]['initial_failures'] == [failure]
    assert ledger[0]['status'] == 'dropped' and ledger[0]['final_failures'] == [failure]
    assert [call[0] for call in provider.calls] == ['feedback_assistant_tip_check'] * (2 if failure == 'check_unavailable' else 1)
    assert len(traces) == (2 if failure == 'check_unavailable' else 1)


@pytest.mark.parametrize('second_failure', [None, 'check_reference', 'rule_met'])
def test_checker_reference_only_rechecks_once_without_repair(second_failure):
    count = 0
    def mutate(purpose, payload):
        nonlocal count
        count += 1
        if count == 1 or second_failure == 'check_reference':
            payload['checks'][0]['evidence_refs'] = [dict(source_id=SOURCE_ID, exact_span='NOT_IN_SOURCE', claim_field='rule_met')]
        elif second_failure == 'rule_met':
            payload['checks'][0]['rule_met'] = 'fail'
    provider = ObservedSmoke(mutate)
    item = tip()
    survivors, ledger = feedback.validate_and_repair_tips([item], steps_chat_bundle(), provider, CONTEXT, [])
    assert survivors == ([item] if second_failure is None else [])
    assert ledger[0]['initial_failures'] == ['check_reference']
    assert ledger[0]['final_failures'] == ([] if second_failure is None else [second_failure])
    assert [call[0] for call in provider.calls] == ['feedback_assistant_tip_check'] * 2
    # The first check keeps low effort (as built); the one recheck of the checker's misquote runs at medium (L138).
    assert [call[2]['reasoning_effort'] for call in provider.calls] == ['low', 'medium']


@pytest.mark.parametrize('second_failure', [None, 'check_reference'])
def test_repaired_tip_misquoted_by_checker_is_rechecked_once(second_failure):
    checks = 0
    def mutate(purpose, payload):
        nonlocal checks
        if purpose.endswith('_check'):
            checks += 1
            if checks == 1:
                payload['checks'][0]['rule_met'] = 'fail'
            elif checks == 2 or second_failure == 'check_reference':
                payload['checks'][0]['evidence_refs'] = [dict(source_id=SOURCE_ID, exact_span='NOT_IN_SOURCE', claim_field='rule_met')]
    provider = ObservedSmoke(mutate)
    item = tip()
    survivors, ledger = feedback.validate_and_repair_tips([item], steps_chat_bundle(), provider, CONTEXT, [])
    assert len(survivors) == (1 if second_failure is None else 0)
    assert ledger[0]['initial_failures'] == ['rule_met']
    assert ledger[0]['status'] == ('repaired' if second_failure is None else 'dropped')
    assert ledger[0]['final_failures'] == ([] if second_failure is None else ['check_reference'])
    # The repaired tip's check gets the same one medium recheck of the checker's own misquote (L138).
    assert [call[0] for call in provider.calls] == ['feedback_assistant_tip_check', 'feedback_assistant_tip_repair',
                                                    'feedback_assistant_tip_check', 'feedback_assistant_tip_check']
    assert [call[2]['reasoning_effort'] for call in provider.calls] == ['low', 'low', 'low', 'medium']


def test_gap_item_tip_goes_to_repair_unless_its_plan_item_is_wrong(plan_item):
    data = steps_chat_bundle()  # no plan items
    gap_tip = tip(move_id="dis_1", message="The plan is missing a date.", plan_item_id=plan_item["item_id"])
    provider = ObservedSmoke()
    survivors, ledger = feedback.validate_and_repair_tips([gap_tip], data, provider, CONTEXT, [])
    assert ledger[0]['initial_failures'] == ['gap_item'] and survivors == []
    assert [call[0] for call in provider.calls] == ['feedback_assistant_tip_repair']  # repair, not a drop
    other = tip(message="The plan is missing a date.")
    provider = ObservedSmoke()
    _, ledger = feedback.validate_and_repair_tips([other], data, provider, CONTEXT, [])
    assert ledger[0]['initial_failures'] == [] and [call[0] for call in provider.calls] == ['feedback_assistant_tip_check']
    data['plan_items'] = [plan_item]  # verdict wrong
    provider = ObservedSmoke()
    _, ledger = feedback.validate_and_repair_tips([gap_tip], data, provider, CONTEXT, [])
    assert ledger[0]['initial_failures'] == [] and [call[0] for call in provider.calls] == ['feedback_assistant_tip_check']


def test_checker_notes_code_and_valid_references_reach_repair():
    def mutate(purpose, payload):
        if purpose.endswith('_check'):
            payload['checks'][0]['failed_conditions'] = ['fixture diagnosis']
            payload['checks'][0]['evidence_refs'] = [
                dict(source_id=SOURCE_ID, exact_span='The display can hold 12 books.', claim_field='rule_met'),
                dict(source_id=SOURCE_ID, exact_span='NOT_IN_SOURCE', claim_field='rule_met')]
    provider = ObservedSmoke(mutate)
    _, ledger = feedback.validate_and_repair_tips([tip()], steps_chat_bundle(), provider, CONTEXT, [])
    repair = json.loads(provider.calls[1][1].split("## Evidence\n")[1].split("\n## Task")[0])['failed_tips'][0]
    assert repair['failures'] == ['checker_notes', 'check_reference']
    assert repair['checker_notes'] == ['fixture diagnosis']
    assert repair['checker_refs'] == [dict(source_id=SOURCE_ID, exact_span='The display can hold 12 books.', claim_field='rule_met')]
    assert ledger[0]['checker_notes'] == ['fixture diagnosis']
