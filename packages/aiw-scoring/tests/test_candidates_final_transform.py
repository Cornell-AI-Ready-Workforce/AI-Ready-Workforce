"""Draft 15 admission, final-state closure, code markers and the real repair lifecycle."""

import json
from copy import deepcopy

import pytest
from candidates_final_fixture import answer, request, row, rubric, validate, wire
from candidates_fixture import schema
from candidates_scripted import Scripted

from aiw_scoring.candidate_table import ITEM_LISTS
from aiw_scoring.candidates_final import row_errors, rows_to_fields
from aiw_scoring.engine_runner import run_dimension
from aiw_scoring.engine_score import derive_cell
from aiw_scoring.rubric import SCHEMAS, load_rubric


@pytest.mark.parametrize('state, act, closed', [
    ('right', 'R3', 'R3'), ('wrong', 'R3', 'open'),
    ('absent', None, 'open'),
])
def test_final_state_closes_before_raise(state, act, closed):
    req = request()
    value = answer(row('M5', dis_questions_claim=True, dis_things=['T1']), state=state, act=act)
    fields, errors = validate(req, value)
    assert errors == []
    assert fields['dis_issues'] == [dict(raised_by='M5', closed_by=closed,
                                       failed_turn=None, item='T1')]
    cell = derive_cell(rubric(), 'discernment', fields, req.facts, req.context)
    assert not {'dis_8', 'dis_9', 'dis_10'} & cell['item_statuses'].keys()
    assert cell['joined_answer']['dis_issues'][0]['closed_by'] == closed


@pytest.mark.parametrize('draft', ['13', '13-l630'])
def test_legacy_closure_still_opens_before_raise(draft):
    req = request()
    fields, errors = validate(req, answer(row('M5', dis_questions_claim=True, dis_things=['T1'])))
    assert errors == []
    spec = load_rubric(SCHEMAS / f'study1-draft{draft}.json')
    legacy = {key: value for key, value in fields.items() if key != 'dis_hand_edits'}
    cell = derive_cell(spec, 'discernment', legacy, req.facts, req.context)
    assert cell['joined_answer']['dis_issues'][0]['closed_by'] == 'open'
    assert cell['item_statuses']['dis_9'] == cell['item_statuses']['dis_10'] == 'no'


def test_present_starting_revision_closes_without_kind_test():
    req = request()
    req.context['act_kinds']['R3'] = 'starting'
    req.context['act_positions']['R3'] = -1
    fields, errors = validate(req, answer(row('M5', dis_questions_claim=True, dis_things=['T1'])))
    assert errors == []
    cell = derive_cell(rubric(), 'discernment', fields, req.facts, req.context)
    assert cell['joined_answer']['dis_issues'][0]['closed_by'] == 'R3'
    assert not {'dis_9', 'dis_10'} & cell['item_statuses'].keys()


@pytest.mark.parametrize('state, parent, closed, failed', [
    ('wrong', 'M5', 'unknown', 'X1'), ('right', 'M5', 'R3', None),
    ('wrong', 'M2', 'open', None),
])
def test_last_raise_and_failed_turn(state, parent, closed, failed):
    req = request('A1:ai_change R3 M2 M5 X1 X2 S')
    req.context['failed_turns'] = dict(X2=parent, X1=parent)
    value = answer(row('M5', dis_judges_part=True, dis_things=['T1']),
                   row('M2', dis_questions_claim=True, dis_things=['T1']), state=state)
    fields, errors = validate(req, value)
    assert errors == []
    assert fields['dis_issues'] == [dict(raised_by='M5', closed_by=closed,
                                       failed_turn=failed, item='T1')]
    if closed == 'unknown':
        cell = derive_cell(rubric(), 'discernment', fields, req.facts, req.context)
        markers = cell['joined_answer']['cannot_assess_items']
        assert {m['item'] for m in markers} == {'dis_9', 'dis_10'}
        assert cell['cannot_assess'] == []


def test_case1_code_builds_only_nonpassing_markers():
    req = request('M1 A1 M5 X1 X2 S')
    assert req.context['case'] == 1
    fields, errors = validate(req, answer(row('M5', dis_questions_claim=True), item='T1'))
    # Untouched final entries are refused; the judge supplies no final rows here.
    assert errors == [dict(field='dis_final.0.item', error='unknown_final_item')]
    value = answer(row('M5', dis_questions_claim=True))
    value['dis_final'] = []
    fields, errors = validate(req, value)
    assert errors == []
    assert all(m['reason'] == 'ai_turn_failed' and m['ref'] == 'X1'
               for m in fields['cannot_assess_items'])
    from aiw_scoring.step_markers_v6 import required_markers

    expected = required_markers('discernment', fields, req.facts, req.context, scorer=req.scorer)
    assert {m['item'] for m in fields['cannot_assess_items']} == set(expected)
    assert 'dis_1' not in expected and 'dis_9' in expected
    derive_cell(rubric(), 'discernment', fields, req.facts, req.context)


def test_missing_final_code_marker_passes_legacy_validation():
    req = request()
    req.context['missing_final_refs'] = ['MISSING: final deliverables in the submission event']
    value = answer(row('M5'))
    value['dis_final'] = []
    fields, errors = validate(req, value)
    assert errors == []
    assert fields['cannot_assess_items'] == [dict(
        item='dis_11', reason='absent_record', ref=req.context['missing_final_refs'][0], note='')]
    # The draft rubric removes this gate after legacy admission, as in draft 14.
    derive_cell(rubric(), 'discernment', fields, req.facts, req.context)


def test_judge_missing_final_marker_is_replaced_once():
    req = request()
    ref = 'MISSING: final deliverables in the submission event'
    req.context['missing_final_refs'] = [ref]
    value = answer(row('M5'))
    value['dis_final'] = []
    value['cannot_assess_items'] = [dict(item='dis_11', reason='absent_record',
                                        ref=ref, note='judge note')]
    fields, errors = validate(req, value)
    assert errors == []
    assert fields['cannot_assess_items'] == [dict(item='dis_11', reason='absent_record',
                                                ref=ref, note='')]


@pytest.mark.parametrize('field', ['dis_questions_claim', 'dis_judges_part',
                                   'dis_reasoned', 'dis_content_changes'])
def test_each_act_field_allows_things(field):
    fields, errors = validate(request(), answer(row('M5', dis_things=['T1'], **{field: True})))
    assert errors == []
    assert fields['dis_issues'] == [dict(raised_by='M5', item='T1', closed_by='R3',
                                       failed_turn=None)]


@pytest.mark.parametrize('state, expected', [('wrong', [dict(act='R3', item='T1')]), ('right', [])])
def test_standing_wrong_unique_and_lists_ordered(state, expected):
    req = request('A1:ai_change R3 M5 R4:person_edit R5:person_restore S')
    value = answer(row('R5', dis_unreasoned_edits=['T1']),
                   row('M5', dis_reasoned=True, dis_content_changes=True),
                   row('R4', dis_unreasoned_edits=['T1']), state=state)
    fields, errors = validate(req, value)
    assert errors == []
    assert list(fields) == [*schema()['properties'], 'dis_hand_edits']
    assert fields['dis_standing_wrong'] == expected
    assert fields['dis_unreasoned_edits'] == [dict(act='R4', item='T1'), dict(act='R5', item='T1')]
    assert fields['dis_reasoned'] == fields['dis_content_changes'] == [dict(act='M5')]


@pytest.mark.parametrize('change, expected', [
    (lambda v: v['dis_rows'][0].update(act='M9'), [('dis_rows.0.act', 'unknown_candidate_row'),
                                               ('dis_rows.M5', 'missing_candidate_row')]),
    (lambda v: v['dis_rows'].append(deepcopy(v['dis_rows'][0])),
     [('dis_rows.2.act', 'duplicate_candidate_row')]),
    (lambda v: v['dis_rows'].pop(0), [('dis_rows.M5', 'missing_candidate_row')]),
    (lambda v: v['dis_rows'][1].update(dis_things=['T1']),
     [('dis_rows.1.dis_things', 'things_on_edit_row')]),
    (lambda v: v['dis_rows'][0].update(dis_questions_claim=False, dis_fixes_form=True),
     [('dis_rows.0.dis_things', 'things_without_act')]),
    (lambda v: v['dis_rows'][0]['dis_things'].append('T1'),
     [('dis_rows.0.dis_things.1', 'duplicate_thing')]),
    (lambda v: v['dis_rows'][0].update(dis_unreasoned_edits=['T1']),
     [('dis_rows.0.dis_unreasoned_edits', 'unreasoned_edit_not_edit')]),
    (lambda v: v['dis_rows'][1]['dis_unreasoned_edits'].append('T1'),
     [('dis_rows.1.dis_unreasoned_edits.1', 'duplicate_thing')]),
    (lambda v: v['dis_final'].append(deepcopy(v['dis_final'][0])),
     [('dis_final.1.item', 'duplicate_final_item')]),
    (lambda v: v['dis_final'].append(dict(item='T2', state='absent', act=None)),
     [('dis_final.1.item', 'unknown_final_item')]),
    (lambda v: v['dis_final'].clear(), [('dis_final.T1', 'missing_final_entry')]),
    (lambda v: v['dis_final'][0].update(act=None),
     [('dis_final.0.act', 'final_act_state_mismatch')]),
    (lambda v: v['dis_final'][0].update(state='absent'),
     [('dis_final.0.act', 'final_act_state_mismatch')]),
    (lambda v: v['dis_final'][0].update(act='A1'),
     [('dis_final.0.act', 'final_act_not_present_final')]),
])
def test_row_error_codes_and_fields(change, expected):
    req = request('A1:ai_change R3 M5 R4:person_edit S')
    value = answer(row('M5', dis_questions_claim=True, dis_things=['T1']),
                   row('R4', dis_unreasoned_edits=['T1']))
    change(value)
    assert row_errors(value, req.candidates, req.context) == [
        dict(field=field, error=code) for field, code in expected]


@pytest.mark.parametrize('field', ITEM_LISTS)
def test_each_field_on_edit_row_refuses(field):
    req = request('R4:person_edit S')
    value = answer(row('R4', **{field: True}))
    value['dis_final'] = []
    assert validate(req, value)[1] == [dict(field=f'dis_rows.0.{field}', error='field_on_edit_row')]


def test_membership_error_maps_to_dis_things():
    req = request()
    value = answer(row('M5', dis_questions_claim=True, dis_things=['T9']), item='T9')
    assert validate(req, value)[1] == [dict(field='dis_rows.0.dis_things.0',
                                          error='unknown_item_id')]


def test_missing_final_repair_uses_wire_path_and_accepts_fields():
    req = request()
    complete = answer(row('M5', dis_questions_claim=True, dis_things=['T1']))
    missing = deepcopy(complete)
    missing['dis_final'] = []
    transport = Scripted([missing, complete])
    result = run_dimension(req, [dict(role='user', content='')], schema(), transport,
                           wire=wire(), sleep=lambda _: None)
    assert result.failure is None and result.stage == 'repair'
    assert result.answer['dis_issues'][0]['closed_by'] == 'R3'
    assert json.loads(transport.bodies[1]['messages'][-1]['content']) == dict(errors=[
        dict(field='dis_final.T1', error='missing_final_entry')])


def test_provenance_uses_final_and_judge_row_indexes():
    req = request('A1:ai_change R3 M2 M5 R4:person_edit S')
    value = answer(row('R4', dis_unreasoned_edits=['T1']),
                   row('M5', dis_questions_claim=True, dis_things=['T1']), row('M2'), state='wrong')
    fields, provenance = rows_to_fields(value, req.candidates, req.facts, req.context, req.scorer)
    assert provenance['dis_issues.0.raised_by'] == 'dis_rows.1.act'
    assert provenance['dis_issues.0.item'] == 'dis_rows.1.dis_things.0'
    assert provenance['dis_issues.0.closed_by'] == provenance['dis_issues.0'] == 'dis_final.0'
    assert provenance['dis_standing_wrong.0'] == 'dis_final.0'
    assert provenance['dis_standing_wrong.0.act'] == 'dis_final.0.act'
    assert provenance['dis_standing_wrong.0.item'] == 'dis_final.0.item'
    assert fields['dis_standing_wrong'] == [dict(act='R3', item='T1')]


def test_legacy_leaf_error_on_code_built_standing_wrong_maps_to_final_act():
    req = request('A1:ai_change R3 M5 R4:person_edit S')
    req.context['packet_ids'].remove('R3')
    value = answer(row('R4', dis_unreasoned_edits=['T1']), row('M5'), state='wrong')
    assert validate(req, value)[1] == [dict(field='dis_final.0.act', error='unknown_packet_id')]


@pytest.mark.parametrize('state', ['right', 'wrong', 'absent'])
def test_fact_rows_without_hand_flag_keep_facts_and_earn_no_credit(state):
    req = request('A1:ai_change R3 M5 R4:person_edit S')
    value = answer(row('M5'), row('R4', dis_unreasoned_edits=['T1']), state=state,
                   act=None if state == 'absent' else 'R3')
    fields, errors = validate(req, value)
    assert errors == []
    cell = derive_cell(rubric(), 'discernment', fields, req.facts, req.context)
    assert cell['item_statuses']['dis_14'] == 'no'
    assert fields['dis_unreasoned_edits'] == [dict(act='R4', item='T1')]
    assert fields['dis_standing_wrong'] == ([dict(act='R3', item='T1')] if state == 'wrong' else [])


def test_hand_fix_mixed_right_absent_and_cannot_assess():
    from test_candidates_hand_edit import edit_request

    req = edit_request()
    value = answer(row('R4', dis_hand_edit=True, dis_unreasoned_edits=['T1', 'T2']))
    value['dis_final'].append(dict(item='T2', state='absent', act=None))
    fields, errors = validate(req, value)
    assert errors == []
    assert fields['dis_unreasoned_edits'] == [dict(act='R4', item='T1'), dict(act='R4', item='T2')]
    cell = derive_cell(rubric(), 'discernment', fields, req.facts, req.context)
    assert cell['item_statuses']['dis_14'] == 'yes'
    req.context['missing_final_refs'] = ['MISSING: final deliverables in the submission event']
    fields, errors = validate(req, value)
    assert errors == []
    cell = derive_cell(rubric(), 'discernment', fields, req.facts, req.context)
    assert cell['item_statuses']['dis_14'] == 'cannot_assess'


def test_absent_hand_edit_still_gets_legacy_membership_validation():
    req = request('A1:ai_change R3 M5 R4:person_edit S')
    value = answer(row('M5'), row('R4', dis_unreasoned_edits=['T9']),
                   item='T9', state='absent', act=None)
    assert validate(req, value)[1] == [dict(field='dis_rows.1.dis_unreasoned_edits.0',
                                          error='unknown_item_id')]
