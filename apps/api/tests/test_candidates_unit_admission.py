"""Both app admission paths name the locked-engine refusal for a misplaced contract."""

import json
from importlib.resources import files

import pytest
from aiw_scoring.hashes import digest

from app.schemas.scoring_units import ScoringUnit
from app.services import scoring_unit_checks as checks
from scripts.build_recovery_day_unit import recovery_day_unit


@pytest.mark.parametrize('label', ['recovery_day_v1', 'recovery_day_v2'])
@pytest.mark.parametrize('check', [checks._rubric, checks._compile])
def test_legacy_engine_contract_refuses_with_engine_code(label, check):
    unit = recovery_day_unit(label)
    current = recovery_day_unit('recovery_day_v3')
    data = json.loads(unit['files'][unit['rubric']])
    data['candidates_contract'] = json.loads(current['files'][current['rubric']])['candidates_contract']
    unit['files'][unit['rubric']] = json.dumps(data)
    with pytest.raises(checks.ScoringUnitError, match='^scoring_unit_invalid:unit_rubric_locked$'):
        check(ScoringUnit.model_validate(unit))


@pytest.mark.parametrize('check', [checks._rubric, checks._compile])
def test_new_items_on_draft13_base_refuse_with_engine_code(check):
    unit = recovery_day_unit('recovery_day_v3')
    data = json.loads(unit['files'][unit['rubric']])
    path = 'schemas/rubrics/study1-draft13.json'
    data['base'] = dict(file='src/aiw_research/' + path, block='document',
                        sha256=digest(files('aiw_scoring').joinpath(path).read_bytes()))
    unit['files'][unit['rubric']] = json.dumps(data)
    with pytest.raises(checks.ScoringUnitError, match='^scoring_unit_invalid:unit_rubric_locked$'):
        check(ScoringUnit.model_validate(unit))
