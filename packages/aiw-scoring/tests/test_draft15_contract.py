"""Frozen request parity, unit locks and missing issue fields at the public boundary."""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from candidates_final_fixture import answer, request, row, rubric, validate
from draft7_run_fixture import TEXT
from test_candidates_final_gate import facts_for
from unit_fixture import BINDING, RUBRIC, recovery_day_files

from aiw_scoring.candidates_final import SIX_ITEMS
from aiw_scoring.engine_request import build_messages, build_request
from aiw_scoring.engine_score import derive_cell
from aiw_scoring.judge_checkpoint import project_dimension, restore_dimension
from aiw_scoring.step_items_v6 import rules
from aiw_scoring.step_markers_v6 import required_markers
from aiw_scoring.unit import RubricError, compile_unit


def unit_files():
    files = recovery_day_files()
    files[RUBRIC] = (Path(__file__).parents[1] / 'src/aiw_scoring/schemas/rubrics/'
                    'study1-draft15.json').read_text()
    binding = json.loads(files[BINDING])
    binding['rubric_revision'] = binding['tier_source']['revision'] = 'draft_15'
    binding['tier_source']['sha256'] = rubric().specification['derivation']['tiers']['sha256']
    files[BINDING] = json.dumps(binding)
    return files


@pytest.mark.parametrize('task', [1, 2])
@pytest.mark.parametrize('protected', [False, True])
def test_reference_request_golden(task, protected):
    golden = Path(__file__).parent / 'fixtures/discernment_d15_requests.json'
    expected = json.loads(golden.read_bytes())
    facts = facts_for(task, protected)
    # The binding is part of the comparison, not an unbound shorthand.
    spec = compile_unit(unit_files(), RUBRIC, BINDING).rubric
    messages = build_messages(spec, 'discernment', facts, TEXT)
    value = build_request(spec, 'discernment', messages, facts=facts, model='m', nonce='n')
    raw = json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()
    assert hashlib.sha256(raw).hexdigest() == expected['requests'][f'{task}:{protected}']


@pytest.mark.parametrize('excluded', [[], ['dis_8'], ['dis_9'], ['dis_10'],
                                     *[['dis_8', 'dis_9', 'dis_10', step]
                                       for step in sorted(SIX_ITEMS)]])
def test_unit_cannot_restore_issues_or_drop_six(excluded):
    files = unit_files()
    data = json.loads(files[RUBRIC])
    data['exclude_items'] = excluded
    files[RUBRIC] = json.dumps(data)
    with pytest.raises(RubricError, match='^unit_discernment_set_locked$'):
        compile_unit(files, RUBRIC, BINDING)


@pytest.mark.parametrize('engine', ['draft13', 'draft13-l630'])
def test_legacy_engine_cannot_carry_candidates_contract(engine):
    files = recovery_day_files()
    data = json.loads((Path(__file__).parents[1] / 'src/aiw_scoring/schemas/rubrics/'
                       f'study1-{engine}.json').read_bytes())
    data['candidates_contract'] = json.loads(unit_files()[RUBRIC])['candidates_contract']
    files[RUBRIC] = json.dumps(data)
    with pytest.raises(RubricError, match='^unit_rubric_locked:'):
        compile_unit(files, RUBRIC, BINDING)


@pytest.mark.parametrize('engine', ['draft13', 'draft13-l630'])
@pytest.mark.parametrize('lock', [f'L{number}' for number in range(664, 672)])
def test_legacy_engine_cannot_claim_candidates_owner_lock(engine, lock):
    files = recovery_day_files()
    data = json.loads((Path(__file__).parents[1] / 'src/aiw_scoring/schemas/rubrics/'
                       f'study1-{engine}.json').read_bytes())
    data['owner_locks'].append(lock)
    files[RUBRIC] = json.dumps(data)
    with pytest.raises(RubricError, match='^unit_rubric_locked: owner_locks$'):
        compile_unit(files, RUBRIC, BINDING)


def test_case1_new_engine_and_checkpoint_without_issue_steps():
    req = request('M1 A1 M5 X1 S')
    value = answer(row('M5'))
    value['dis_final'] = []
    fields, errors = validate(req, value)
    assert errors == [] and req.context['case'] == 1
    cell = derive_cell(rubric(), 'discernment', fields, req.facts, req.context)
    assert set(cell['item_statuses']) == SIX_ITEMS
    prepared = SimpleNamespace(parsed=dict(trace=[dict(id=act)
                                for act in req.context['act_positions']]))
    saved = project_dimension('discernment', cell, rubric=rubric(),
                              prepared=prepared, facts=req.facts)
    assert saved['card_focus_refs'] == {}
    assert restore_dimension('discernment', saved, rubric=rubric(), prepared=prepared,
                             facts=req.facts) == saved


@pytest.mark.parametrize('case', [1, 2])
def test_case1_and_case2_library_answer_has_no_issue_rows(case):
    from library_fixture import library_unit

    from aiw_scoring.library_selection import base_for
    from aiw_scoring.rubric_schemas import generate_schemas

    spec = library_unit({'dis_8', 'dis_9', 'dis_10'}).rubric
    req = request('M1 A1 M5 X1 S')
    req.context['case'] = case
    schema = generate_schemas(base_for(spec), req.facts)['discernment']
    fields = {key: [] for key in schema['properties']}
    fields.update(flag=dict(acts=[], reason='', direction=None, raised=False), certainty=1)
    assert 'dis_issues' not in fields
    from dataclasses import replace

    from aiw_scoring.engine_runner import validator
    from aiw_scoring.rubric_schemas import wire_schema

    raw = rules('discernment', fields, req.facts, req.context, scorer=req.scorer)
    assert not {'dis_8', 'dis_9', 'dis_10'} & raw.keys()
    markers = required_markers('discernment', fields, req.facts, req.context, scorer=req.scorer)
    fields['cannot_assess_items'] = [dict(item=item, reason=reason, ref=ref, note='')
                                     for item, (reason, ref) in markers.items()]
    admitted, errors = validator(replace(req, candidates=None), wire_schema(schema))(
        json.dumps(fields))
    assert errors == []
    assert admitted is not None
    cell = derive_cell(spec, 'discernment', admitted, req.facts, req.context)
    assert not {'dis_8', 'dis_9', 'dis_10'} & cell['item_statuses'].keys()


def test_focus_ref_without_issue_record_is_empty():
    from aiw_scoring.cards_b_data import focus_ref

    assert focus_ref('dis_9', dict(joined_answer={}), {}) is None
    assert focus_ref('dis_10', dict(joined_answer={}), {}) is None
