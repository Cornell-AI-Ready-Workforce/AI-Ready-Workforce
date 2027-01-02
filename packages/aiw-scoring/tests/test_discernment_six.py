"""L666 selects six engine items while issue evidence and production scores survive."""

from types import SimpleNamespace

import pytest
from candidates_final_fixture import answer, request, row, rubric, validate

from aiw_scoring.cards_b_data import card_steps, focus_ref
from aiw_scoring.cards_b_select import pick_next_step
from aiw_scoring.engine_score import derive_cell
from aiw_scoring.judge_checkpoint import project_dimension, restore_dimension
from aiw_scoring.rubric import SCHEMAS, load_rubric

SIX = {'dis_1', 'dis_2', 'dis_3', 'dis_4', 'dis_12', 'dis_14'}


@pytest.mark.parametrize('state', ['right', 'wrong'])
@pytest.mark.parametrize('revision', ['draft15', 'draft13', 'draft13-l630'])
def test_only_issue_items_do_not_raise_d15_level_and_keep_evidence(revision, state):
    # The message precedes the first file: its content-change act earns no dis_12.
    req = request('A1 M5 R3 S')
    raw = answer(row('M5', dis_content_changes=True, dis_things=['T1']), state=state)
    fields, errors = validate(req, raw)
    assert errors == []
    spec = rubric() if revision == 'draft15' else load_rubric(SCHEMAS / f'study1-{revision}.json')
    if revision != 'draft15':
        fields = {key: value for key, value in fields.items() if key != 'dis_hand_edits'}
    cell = derive_cell(spec, 'discernment', fields, req.facts, req.context)
    assert cell['level'] == (1 if revision == 'draft15' else 4 if state == 'right' else 2)
    assert cell['joined_answer']['dis_issues'] == [dict(
        raised_by='M5', item='T1', closed_by='R3' if state == 'right' else 'open',
        failed_turn=None)]
    assert raw['dis_final'] == [dict(item='T1', state=state, act='R3')]
    if revision == 'draft15':
        assert set(cell['item_statuses']) == SIX
        assert set(cell['item_statuses'].values()) == {'no'}
    else:
        assert cell['item_statuses']['dis_8'] == 'yes'
        assert cell['item_statuses']['dis_9'] == cell['item_statuses']['dis_10'] == (
            'yes' if state == 'right' else 'no')


def test_d15_cards_and_checkpoint_drop_issue_focus_without_issue_steps():
    req = request('A1 M5 R3 S')
    fields, errors = validate(req, answer(row('M5', dis_content_changes=True, dis_things=['T1']),
                                          state='wrong'))
    assert errors == []
    spec = rubric()
    cell = derive_cell(spec, 'discernment', fields, req.facts, req.context)
    steps = card_steps(cell, spec.tiers)
    assert {step.step_id for step in steps} == SIX
    assert pick_next_step(steps, any_time=False) not in {'dis_8', 'dis_9', 'dis_10'}
    assert focus_ref('dis_9', cell, req.facts) == focus_ref('dis_10', cell, req.facts) == 'T1'
    trace = [dict(id=key) for key in req.context['act_positions']]
    prepared = SimpleNamespace(parsed=dict(trace=trace))
    saved = project_dimension('discernment', cell, rubric=spec, prepared=prepared, facts=req.facts)
    assert saved['card_focus_refs'] == {}
    restored = restore_dimension('discernment', saved, rubric=spec, prepared=prepared,
                                 facts=req.facts)
    assert restored == saved
