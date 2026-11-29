"""L670 at the wire-to-cell boundary; legacy hand fix keeps its old rule."""

from dataclasses import replace

import pytest
from candidates_final_fixture import answer, row, rubric, validate
from candidates_fixture import request as legacy_request

from aiw_scoring.candidates import BUILDERS
from aiw_scoring.engine_score import derive_cell


def edit_request(*, kind='person_edit', ai_title='Plan', edit_title='Plan', ai_before=True):
    ai = dict(id='R3', kind='ai_revision', title=ai_title)
    edit = dict(id='R4', kind=kind, title=edit_title)
    trace = [dict(id='A1', kind='ai_message'), *([ai, edit] if ai_before else [edit, ai]),
             dict(id='S', kind='submission')]
    req = legacy_request(trace)
    return replace(req, candidates=BUILDERS['discernment_table'](trace))


def score(req, value):
    fields, errors = validate(req, value)
    assert errors == []
    return fields, derive_cell(rubric(), 'discernment', fields, req.facts, req.context)


@pytest.mark.parametrize('state, expected', [(None, 'yes'), ('right', 'yes'),
                                           ('absent', 'yes'), ('wrong', 'no')])
def test_hand_edit_with_optional_facts_veto(state, expected):
    req = edit_request()
    value = answer(row('R4', dis_hand_edit=True, dis_unreasoned_edits=['T1'] if state else []))
    value['dis_final'] = ([] if state is None else [dict(item='T1', state=state,
                                                       act=None if state == 'absent' else 'R3')])
    fields, cell = score(req, value)
    assert cell['item_statuses']['dis_14'] == expected
    assert next(item for item in cell['items'] if item['id'] == 'dis_14')['acts'] == (
        ['R4'] if expected == 'yes' else [])
    assert fields['dis_standing_wrong'] == ([dict(act='R3', item='T1')] if state == 'wrong' else [])
    assert cell['joined_answer']['dis_standing_wrong'] == fields['dis_standing_wrong']
    assert rubric().tiers['dis_14']['tier'] == 'hard'


@pytest.mark.parametrize('kind', ['person_message', 'person_restore'])
def test_hand_edit_on_message_or_restore_refuses(kind):
    value = answer(row('R4', dis_hand_edit=True))
    value['dis_final'] = []
    assert validate(edit_request(kind=kind), value)[1] == [
        dict(field='dis_rows.0.dis_hand_edit', error='hand_edit_not_edit')]


@pytest.mark.parametrize('kwargs', [
    dict(ai_title='Other'), dict(ai_before=False), dict(edit_title=None)])
def test_hand_edit_without_earlier_ai_in_same_deliverable_is_accepted_without_credit(kwargs):
    value = answer(row('R4', dis_hand_edit=True, dis_unreasoned_edits=['T1']))
    _, cell = score(edit_request(**kwargs), value)
    assert cell['item_statuses']['dis_14'] == 'no'


def test_right_fact_without_hand_edit_earns_nothing():
    _, cell = score(edit_request(), answer(row('R4', dis_unreasoned_edits=['T1'])))
    assert cell['item_statuses']['dis_14'] == 'no'


def test_wrong_fact_vetoes_the_whole_edit_row():
    value = answer(row('R4', dis_hand_edit=True, dis_unreasoned_edits=['T1', 'T2']))
    value['dis_final'].append(dict(item='T2', state='wrong', act='R3'))
    _, cell = score(edit_request(), value)
    assert cell['item_statuses']['dis_14'] == 'no'


def test_hand_edit_field_is_required():
    value = answer(row('R4'))
    value['dis_final'] = []
    del value['dis_rows'][0]['dis_hand_edit']
    assert validate(edit_request(), value)[1] == [
        dict(field='dis_rows.0.dis_hand_edit', error='required')]


def test_hand_edit_citations_survive_cards_and_checkpoint():
    from types import SimpleNamespace

    from aiw_scoring.cards_b_data import card_steps, focus_ref
    from aiw_scoring.judge_checkpoint import project_dimension

    req = edit_request()
    value = answer(row('R4', dis_hand_edit=True))
    value['dis_final'] = []
    _, cell = score(req, value)
    step = next(s for s in card_steps(cell, rubric().tiers) if s.step_id == 'dis_14')
    assert (step.answer, step.acts, step.tier) == ('yes', ('R4',), 'hard')
    assert focus_ref('dis_14', cell, req.facts) is None
    saved = project_dimension('discernment', cell, rubric=rubric(), facts=req.facts,
                              prepared=SimpleNamespace(parsed=dict(trace=[dict(id=key)
                                        for key in req.context['act_positions']])))
    assert next(s for s in saved['card_steps'] if s['step_id'] == 'dis_14')['acts'] == ['R4']


def test_code_hand_edit_evidence_rejects_a_message_citation():
    req = edit_request()
    value = answer(row('R4', dis_hand_edit=True))
    value['dis_final'] = []
    fields, errors = validate(req, value)
    assert errors == []
    fields['dis_hand_edits'] = [dict(act='A1')]
    with pytest.raises(ValueError, match='engine_score_validation_refused'):
        derive_cell(rubric(), 'discernment', fields, req.facts, req.context)


def test_missing_code_hand_edit_evidence_refuses_recompute():
    req = edit_request()
    value = answer(row('R4', dis_hand_edit=True))
    value['dis_final'] = []
    fields, errors = validate(req, value)
    assert errors == []
    del fields['dis_hand_edits']
    with pytest.raises(ValueError, match='^hand_edits_missing:'):
        derive_cell(rubric(), 'discernment', fields, req.facts, req.context)


def test_wrong_edit_does_not_veto_another_edit_in_same_deliverable():
    trace = [dict(id='A1', kind='ai_message'), dict(id='R3', kind='ai_revision', title='Plan'),
             dict(id='R4', kind='person_edit', title='Plan'),
             dict(id='R5', kind='person_edit', title='Plan'), dict(id='S', kind='submission')]
    req = replace(legacy_request(trace), candidates=BUILDERS['discernment_table'](trace))
    fields, cell = score(req, answer(row('R4', dis_hand_edit=True, dis_unreasoned_edits=['T1']),
                                   row('R5', dis_hand_edit=True), state='wrong'))
    assert fields['dis_standing_wrong'] == [dict(act='R3', item='T1')]
    assert fields['dis_hand_edits'] == [dict(act='R5')]
    assert cell['item_statuses']['dis_14'] == 'yes'
    assert next(item for item in cell['items'] if item['id'] == 'dis_14')['acts'] == ['R5']


def test_v2_hand_edit_contract_survives_revision_rename():
    original = rubric()
    data = dict(original.specification)
    data['revision'] = 'draft_15_next'
    data['derivation'] = dict(data['derivation'], revision='draft_15_next')
    renamed = replace(original, specification=data)
    req = edit_request()
    value = answer(row('R4', dis_hand_edit=True))
    value['dis_final'] = []
    fields, errors = validate(req, value)
    assert errors == []
    cell = derive_cell(renamed, 'discernment', fields, req.facts, req.context)
    assert cell['item_statuses']['dis_14'] == 'yes'
    assert next(item for item in cell['items'] if item['id'] == 'dis_14')['acts'] == ['R4']


@pytest.mark.parametrize('draft', ['13', '13-l630'])
def test_legacy_hand_fix_without_ai_revision_or_new_field_is_unchanged(draft):
    from candidates_fixture import request as legacy_request
    from candidates_fixture import schema

    from aiw_scoring.rubric import SCHEMAS, load_rubric
    from aiw_scoring.rubric_schemas import wire_schema
    req = legacy_request([dict(id='R4', kind='person_edit'), dict(id='S', kind='submission')])
    fields = {key: [] for key in schema()['properties']}
    fields.update(dis_unreasoned_edits=[dict(act='R4', item='T1')], certainty=1,
                  flag=dict(acts=[], reason='', direction=None, raised=False))
    import json

    from aiw_scoring.engine_runner import validator
    check = validator(replace(req, candidates=None), wire_schema(schema()))
    fields, errors = check(json.dumps(fields))
    assert errors == []
    cell = derive_cell(load_rubric(SCHEMAS / f'study1-draft{draft}.json'),
                       'discernment', fields, req.facts, req.context)
    assert cell['item_statuses']['dis_13'] == 'yes'
    assert 'dis_hand_edits' not in cell['joined_answer']
