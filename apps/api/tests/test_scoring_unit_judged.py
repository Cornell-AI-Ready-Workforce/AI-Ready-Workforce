"""The supplied judged fixture through unit admission and the operator review."""

import hashlib
import json
from pathlib import Path

import pytest

from scripts import aiw_ops  # noqa: F401 - registers aiw_ops_lib for the CLI helpers.
from aiw_ops_lib.scoring_folder import wording_review
from app.services.scoring_unit_validation import ScoringUnitError
from test_scoring_unit_checks import (
    NEW_ITEM,
    RUBRIC,
    WORDING,
    _repinned_tiers,
    derived,
    flow,
    materials,
    run,
)
from test_scoring_unit_library import library

FIXTURE = Path(__file__).resolve().parents[3] / 'packages/aiw-scoring/tests/fixtures/judged_unit'


def judged_unit():
    unit = library(derived())
    item = json.loads((FIXTURE / 'item.json').read_bytes())
    pins = {}
    for role, filename in item['files'].items():
        path = f'scenario/judged/{filename}'
        raw = (FIXTURE / filename).read_bytes()
        unit['files'][path] = raw.decode('utf-8')
        pins[role] = {'file': path, 'block': 'document', 'sha256': hashlib.sha256(raw).hexdigest()}
    data = json.loads(unit['files'][RUBRIC])
    data['items'][-1] = {
        'id': item['id'], 'dimension': item['dimension'], 'kind': item['kind'],
        'source': item['field'], 'profile': 'act_ids_none_person',
        'policy': 'nonempty_standard_pending_then_majority',
        'judge': {'text': pins['judge'], 'field': pins['property'], 'output_line': pins['output_line']},
    }
    unit['files'][RUBRIC] = json.dumps(data)

    def tiers(rows):
        rows.pop(NEW_ITEM)
        rows[item['id']] = {'tier': 'hard', 'guess': True}

    _repinned_tiers(unit, tiers)
    unit['files'][WORDING] = (FIXTURE / 'wording.json').read_bytes().decode('utf-8')
    return unit


def test_fixture_judged_unit_passes_push_and_lists_wording():
    unit = judged_unit()
    run(unit, flow(unit), materials(unit))
    wording = json.loads((FIXTURE / 'wording.json').read_bytes())['des_101']
    assert wording_review(unit) == {'wording': [
        {'id': 'des_101', **wording, 'nested_in': None, 'judge': 'scenario/judged/judge.txt'},
    ]}


def test_judged_item_without_wording_keeps_existing_refusal():
    unit = judged_unit()
    unit['files'][WORDING] = '{}'
    with pytest.raises(ScoringUnitError, match='^scoring_item_unphrased:des_101$'):
        run(unit, flow(unit), materials(unit))


def test_judged_question_must_equal_its_heading_title():
    unit = judged_unit()
    wording = json.loads(unit['files'][WORDING])
    wording['des_101']['question'] = wording['des_101']['question'].upper()
    unit['files'][WORDING] = json.dumps(wording)
    with pytest.raises(ScoringUnitError, match='^scoring_judged_question_mismatch:des_101$'):
        run(unit, flow(unit), materials(unit))


def test_judged_item_reusing_a_source_keeps_the_push_refusal_code():
    unit = judged_unit()
    config, groups = flow(unit), materials(unit)
    data = json.loads(unit['files'][RUBRIC])
    data['items'][-1]['source'] = 'des_goal'
    unit['files'][RUBRIC] = json.dumps(data)
    with pytest.raises(ScoringUnitError, match='^scoring_unit_invalid:judged_source_reused$'):
        run(unit, config, groups)
