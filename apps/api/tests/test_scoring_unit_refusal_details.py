"""A unit refusal names safe locations only: the public 422 detail carries no authored text (L535)."""
import hashlib
import json
from types import SimpleNamespace

import pytest
from aiw_scoring.engine_api import RubricError
from aiw_scoring.engine_facts import effective_sha256

from app.services import scoring_unit_checks as checks
from app.services.scoring_unit_validation import ScoringUnitError
from test_scoring_unit_checks import (NEW_ITEM, OVERRIDE, PHRASED, RUBRIC, TIERS, _binding, _file, _new_item,
                                      _rubric, _wording, pins, refused, text)

MARKER = 'zqmarker'


def _duplicate_key(unit, _flow, _groups):
    unit['files'][RUBRIC] = unit['files'][RUBRIC][:-1] + f', "{MARKER}": 1, "{MARKER}": 2}}'


def _facts_title(unit, flow_config, _groups):
    # The materials keep the old title, so the check refuses the facts source.
    path = 'scenario/facts-task2.json'
    facts = json.loads(unit['files'][path])
    facts['sources'][0]['title'] = f'sources/{MARKER}'
    unit['files'][path] = json.dumps(facts)
    digest = hashlib.sha256(unit['files'][path].encode('utf-8')).hexdigest()
    # The engine adds the binding overlay fields that the sheet lacks before it hashes the effective facts.
    effective = {**json.loads(text('schemas/steps_v6/study1-facts-fields.json'))['2'], **facts}
    _binding(unit, lambda data: data['facts'][1].update(
        approved={**data['facts'][1]['approved'], 'sha256': digest}, effective_sha256=effective_sha256(effective)))
    flow_config['scoring_binding'] = pins(unit)


def _slot(_unit, _flow, groups):
    groups['attempt_1'].append({'id': MARKER, 'title': MARKER, 'content': 'Text.',
                                'metadata': {'candidate_visible': True, 'deliverable': MARKER}})


# Each case puts MARKER in authored text of the passing derivation.
LEAKS = {
    'version label': (lambda u, f, g: u.update(version_label=f'{MARKER}-v1'), 'scoring_version_label_invalid'),
    'duplicate rubric key': (_duplicate_key, 'scoring_unit_invalid'),
    'locked rubric key': (lambda u, f, g: _rubric(u, lambda d: d.update({MARKER: 1})), 'scoring_unit_invalid'),
    'binding key': (lambda u, f, g: _binding(u, lambda d: d.update({MARKER: 1})), 'scoring_unit_invalid'),
    'tiers key': (lambda u, f, g: _file(u, TIERS, json.dumps({MARKER: {'tier': 'hard'}})), 'scoring_tiers_invalid'),
    'tier value': (lambda u, f, g: _file(u, TIERS, json.dumps({NEW_ITEM: {'tier': MARKER, 'guess': True}})),
                   'scoring_tier_value_invalid'),
    'item id': (lambda u, f, g: _new_item(u, id=MARKER), 'scoring_item_id_invalid'),
    'item dimension': (lambda u, f, g: _new_item(u, dimension=MARKER), 'scoring_item_dimension_mismatch'),
    'facts source title': (_facts_title, 'scoring_facts_source_unknown'),
    'deliverable slot': (_slot, 'scoring_deliverable_roles_required'),
    'wording key': (lambda u, f, g: _wording(u, {NEW_ITEM: PHRASED, MARKER: OVERRIDE}), 'scoring_wording_unused'),
    'wording text': (lambda u, f, g: _wording(u, {NEW_ITEM: {**PHRASED, 'question': f'Did {MARKER} read the rubric?'}}),
                     'scoring_wording_forbidden'),
    'nesting target': (lambda u, f, g: _wording(u, {NEW_ITEM: {**PHRASED, 'nested_in': MARKER}}),
                       'scoring_item_nesting_invalid'),
}


@pytest.mark.parametrize(('edit', 'code'), LEAKS.values(), ids=LEAKS.keys())
def test_a_refusal_detail_carries_no_authored_text(edit, code):
    error = refused(edit)
    assert error.code == code, str(error)
    assert MARKER not in str(error).casefold()


# An engine refusal with no mapped code: its code, or "engine" when the code is not a plain engine code.
UNMAPPED = {
    'engine code': (RubricError(f'new_engine_refusal: {MARKER}', location=MARKER),
                    'scoring_unit_invalid:new_engine_refusal'),
    'not an engine code': (RubricError(f'Engine Detail: {MARKER}', location=MARKER), 'scoring_unit_invalid:engine'),
    'located code without a location': (RubricError('invalid_must_not_share_deliverables'),
                                        'scoring_unit_invalid:invalid_must_not_share_deliverables'),
}


@pytest.mark.parametrize(('refusal', 'expected'), UNMAPPED.values(), ids=UNMAPPED.keys())
def test_an_unmapped_engine_refusal_fails_closed(monkeypatch, refusal, expected):
    def compile_unit(*_args):
        raise refusal

    monkeypatch.setattr(checks, 'compile_unit', compile_unit)
    unit = SimpleNamespace(files={}, wording='scenario/wording.json', rubric='r', binding='b', dimensions=None)
    with pytest.raises(ScoringUnitError) as caught:
        checks._compile(unit)
    assert str(caught.value) == expected


def _task1_entry(entry, task):
    """Write one Task 1 must_not_share entry and the sheet's task value; repin the sheet and its facts."""
    def edit(unit, _flow, _groups):
        path = 'scenario/facts-task1.json'
        facts = json.loads(unit['files'][path]) | {'task': task, 'must_not_share': [entry]}
        unit['files'][path] = json.dumps(facts)
        digest = hashlib.sha256(unit['files'][path].encode('utf-8')).hexdigest()
        effective = {**json.loads(text('schemas/steps_v6/study1-facts-fields.json'))['1'], **facts}
        _binding(unit, lambda data: data['facts'][0].update(
            approved={**data['facts'][0]['approved'], 'sha256': digest}, effective_sha256=effective_sha256(effective)))
    return edit


# main trimmed the detail and passed a must_not_share path only when it matched task_[12]:must_not_share[i](.field).
# Each code was confirmed by running these cases with main's scoring_unit_checks.py on this engine.
MAIN_CODES = {
    'unused file with a trailing space': (lambda u, f, g: _file(u, 'scenario/extra.json '),
                                          'scoring_file_unused:scenario/extra.json'),
    'facts task 1.0': (_task1_entry(dict(id='protected', markers=[]), 1.0),
                       'scoring_unit_invalid:invalid_must_not_share_markers'),
    'facts task true': (_task1_entry(dict(id='protected', markers=[]), True),
                        'scoring_unit_invalid:invalid_must_not_share_markers'),
    'empty entry key': (_task1_entry({'id': 'protected', 'markers': ['TOKEN'], '': 1}, 1),
                        'scoring_unit_invalid:invalid_must_not_share_key'),
}


@pytest.mark.parametrize(('edit', 'expected'), MAIN_CODES.values(), ids=MAIN_CODES.keys())
def test_an_untrimmed_or_unlocated_engine_detail_gives_the_main_code(edit, expected):
    assert str(refused(edit)) == expected
