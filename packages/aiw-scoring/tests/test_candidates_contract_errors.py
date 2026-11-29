"""Candidates transport refuses missing inputs and invalid pinned contracts."""

import json

import pytest
from rubric_fixture import copy_references, inline_document, repin

from aiw_scoring.prompts import generate_prompts
from aiw_scoring.rubric import SCHEMAS, RubricError, load_rubric


@pytest.mark.parametrize('case', [
    'candidates_contract_dimension', 'candidates_contract_builder',
    'candidates_contract_generation', 'candidates_contract_generation_schema',
    'candidates_contract_prose', 'candidates_contract_template',
])
def test_invalid_pinned_candidates_contract_refuses(tmp_path, case):
    code = case.removesuffix('_schema')
    document = json.loads((SCHEMAS / 'study1-draft15.json').read_bytes())
    copy_references(document, tmp_path)
    base = json.loads((tmp_path / document['base']['file']).read_bytes())
    copy_references(base, tmp_path)
    copy_references(inline_document(), tmp_path)
    contract = document['candidates_contract']
    if code == 'candidates_contract_dimension':
        contract['dimension'] = 'delegation'
    elif code == 'candidates_contract_builder':
        contract['builder'] = 'unknown'
    elif code == 'candidates_contract_generation':
        plan = json.loads((tmp_path / contract['generation']['file']).read_bytes())
        if case.endswith('_schema'):
            dimension = next(row for row in plan['dimensions'] if row['dimension'] == 'discernment')
            dimension['sections'][0].pop('when')
        else:
            plan['dimensions'][0]['sections'].pop()
        repin(tmp_path, contract['generation'], json.dumps(plan).encode())
    elif code == 'candidates_contract_prose':
        contract['prose']['description'] = contract['prose'].pop('discernment_dis2')
    else:
        base['templates'].append(dict(base['templates'][1], id='candidates_prompt'))
        repin(tmp_path, document['base'], json.dumps(base).encode())
    path = tmp_path / 'rubric.json'
    path.write_text(json.dumps(document))
    with pytest.raises(RubricError, match=f'^{code}$'):
        load_rubric(path, root=tmp_path)


@pytest.mark.parametrize('draft, candidates, code', [
    ('draft15', None, 'generation_candidates_required'),
    ('draft13', b'none', 'generation_candidates_unexpected'),
])
def test_render_refuses_missing_or_unexpected_candidates(tmp_path, draft, candidates, code):
    document = json.loads((SCHEMAS / f'study1-{draft}.json').read_bytes())
    copy_references(document, tmp_path)
    copy_references(json.loads((tmp_path / document['base']['file']).read_bytes()), tmp_path)
    copy_references(inline_document(), tmp_path)
    path = tmp_path / 'rubric.json'
    path.write_text(json.dumps(document))
    spec = load_rubric(path, root=tmp_path)
    with pytest.raises(RubricError, match=f'^{code}$'):
        generate_prompts(spec, {}).render('discernment', facts_sheet=b'', packet=b'',
                                          candidates=candidates)
