"""Library admission codes and the operator's unit-wording review (L618)."""

import copy
import hashlib
import json
from importlib.resources import files

import pytest

from scripts import aiw_ops  # noqa: F401
from aiw_ops_lib import core, scenario_bundles
from app.services.scoring_unit_validation import ScoringUnitError
from scenario_bundle_fixtures import bundle_library, import_bundle, imported, push, two_attempt_bundle
from test_aiw_ops_scenarios import ops
from test_aiw_ops_script import config_dir, keychain
from test_scoring_unit_checks import (BINDING, NEW_ITEM, PHRASED, RUBRIC, WORDING, _repinned_tiers,
                                     derived, flow, materials, pins, run, text)

from test_build_library_unit import source_bundle

__all__ = ['bundle_library', 'config_dir', 'keychain', 'ops', 'source_bundle']
SNAPSHOT = 'src/aiw_research/schemas/library/snapshots/s1.json'


def library(unit):
    raw = files('aiw_scoring').joinpath('schemas/library/snapshots/s1.json').read_bytes()
    data = json.loads(unit['files'][unit['rubric']])
    data['library'] = {'snapshot': {'file': SNAPSHOT, 'block': 'document',
                                  'sha256': hashlib.sha256(raw).hexdigest()},
                       'items': json.loads(raw)['items']}
    unit['files'][unit['rubric']] = json.dumps(data)
    return unit


def change(unit, edit):
    data = json.loads(unit['files'][unit['rubric']])
    edit(data['library'])
    unit['files'][unit['rubric']] = json.dumps(data)


@pytest.mark.parametrize('edit,message', [
    (lambda c: c['snapshot'].update(file=SNAPSHOT.replace('s1.json', 'missing.json')),
     'scoring_library_snapshot_unknown:src/aiw_research/schemas/library/snapshots/missing.json'),
    (lambda c: c['snapshot'].update(sha256='0' * 64),
     'scoring_library_snapshot_pin_mismatch:' + SNAPSHOT),
    (lambda c: c['items'].update(des_2='0' * 64), 'scoring_item_hash_mismatch:des_2'),
    (lambda c: c['items'].pop('des_15'), 'scoring_gate_required:des_15'),
    (lambda c: c['items'].pop('dil_5'), 'scoring_gate_parent_missing:dil_5'),
    (lambda c: c['items'].pop('dil_4'), 'scoring_gate_parent_missing:dil_5'),
], ids=['snapshot_unknown', 'snapshot_pin', 'hash_mismatch', 'gate_required', 'parent_without_gate',
        'gate_without_parent'])
def test_library_refusal_keeps_named_code_and_location(edit, message):
    unit = library(derived())
    config, groups = flow(unit), materials(unit)
    change(unit, edit)
    with pytest.raises(ScoringUnitError) as exc:
        run(unit, config, groups)
    assert str(exc.value) == message


@pytest.mark.parametrize('chosen', [False, True], ids=['legacy', 'library'])
@pytest.mark.parametrize('removed,code', [
    (['des_1'], 'unit_exclude_items_floor'),
    (['del_5', 'del_6'], 'unit_dimension_items_minimum'),
])
def test_floor_and_minimum_keep_legacy_push_codes(chosen, removed, code):
    unit = library(derived()) if chosen else derived()
    config, groups = flow(unit), materials(unit)
    data = json.loads(unit['files'][RUBRIC])
    if chosen:
        data['library']['items'] = {key: value for key, value in data['library']['items'].items()
                                    if key not in removed}
    else:
        data['exclude_items'] = removed
    unit['files'][RUBRIC] = json.dumps(data)
    with pytest.raises(ScoringUnitError, match=f'^scoring_unit_invalid:{code}$'):
        run(unit, config, groups)


def test_snapshot_pin_uses_engine_stem_path(tmp_path, monkeypatch):
    from app.services import scoring_unit_library

    unit = library(derived())
    config, groups = flow(unit), materials(unit)
    name = 'S1-review.2.json'
    path = SNAPSHOT.removesuffix('s1.json') + name
    resource = tmp_path / 'schemas/library/snapshots' / name
    resource.parent.mkdir(parents=True)
    resource.write_bytes(files('aiw_scoring').joinpath('schemas/library/snapshots/s1.json').read_bytes())
    change(unit, lambda choice: choice['snapshot'].update(file=path, sha256='0' * 64))
    monkeypatch.setattr(scoring_unit_library, 'files', lambda package: tmp_path)
    with pytest.raises(ScoringUnitError) as exc:
        run(unit, config, groups)
    assert str(exc.value) == f'scoring_library_snapshot_pin_mismatch:{path}'


def test_chosen_item_tier_mismatch():
    unit = library(derived())
    config, groups = flow(unit), materials(unit)
    _repinned_tiers(unit, lambda tiers: tiers['des_2'].update(tier='easy'))
    with pytest.raises(ScoringUnitError, match='^scoring_item_tier_mismatch:des_2$'):
        run(unit, config, groups)


def test_legacy_unit_has_no_library_finding_or_output(capsys):
    unit = derived()
    assert run(unit, flow(unit), materials(unit)) is None
    assert capsys.readouterr() == ('', '')


def test_library_and_exclusions_have_named_refusal():
    unit = library(derived())
    config, groups = flow(unit), materials(unit)
    data = json.loads(unit['files'][RUBRIC])
    data['exclude_items'] = ['des_3']
    unit['files'][RUBRIC] = json.dumps(data)
    with pytest.raises(ScoringUnitError, match='^scoring_library_exclude_conflict$'):
        run(unit, config, groups)


def test_library_generation_plan_has_named_refusal():
    unit = library(derived())
    config, groups = flow(unit), materials(unit)
    data = json.loads(unit['files'][RUBRIC])
    plan = data['description_contract']['generation']
    raw = text(plan['file'].removeprefix('src/aiw_research/')) + '\n'
    unit['files']['scenario/generation.json'] = raw
    plan.update(file='scenario/generation.json', sha256=hashlib.sha256(raw.encode()).hexdigest())
    unit['files'][RUBRIC] = json.dumps(data)
    with pytest.raises(ScoringUnitError, match='^scoring_library_plan_mismatch$'):
        run(unit, config, groups)


def added_bundle():
    bundle = two_attempt_bundle()
    unit = library(derived())
    original = bundle['scoring']
    binding = json.loads(unit['files'][BINDING])
    original_binding = json.loads(original['files'][original['binding']])
    binding['facts'] = original_binding['facts']
    binding['primary_source_label'] = original_binding['primary_source_label']
    unit['files'].update({row['approved']['file']: original['files'][row['approved']['file']]
                          for row in binding['facts']})
    unit['files'][BINDING] = json.dumps(binding)
    bundle['scoring'] = unit
    bundle['manifest']['flow_config']['scoring_binding'] = pins(unit)
    return bundle


def test_import_and_push_keep_library_hash_mismatch_detail(client, operator_headers, bundle_library):
    good = added_bundle()
    scenario_id = imported(client, operator_headers, good)
    bad = copy.deepcopy(good)
    change(bad['scoring'], lambda choice: choice['items'].update(des_2='0' * 64))
    responses = [import_bundle(client, operator_headers, bad, slug='bad-library', key='bad-library'),
                 push(client, operator_headers, scenario_id, bad)]
    for response in responses:
        assert response.status_code == 422, response.text
        assert response.json()['error_code'] == 'scoring_item_hash_mismatch'
        assert response.json()['detail'] == 'scoring_item_hash_mismatch:des_2'


def test_cli_check_and_push_list_unit_wording(ops, client, operator_headers, tmp_path):
    bundle = added_bundle()
    scenario_id = imported(client, operator_headers, bundle)
    folder = tmp_path / 'unit'
    assert ops('scenarios', 'pull', scenario_id, '--dir', folder)[0] == 0
    expected = [{'id': NEW_ITEM, **PHRASED, 'nested_in': None, 'judge': None}]
    code, checked, error = ops('scenarios', 'check', folder)
    assert code == 0, error
    assert checked['wording'] == expected
    code, unchanged, error = ops('scenarios', 'push', folder)
    assert code == 0, error
    assert unchanged['wording'] == expected
    path = folder / 'scoring' / BINDING
    path.write_text(path.read_text() + '\n')
    # The manifest must name the edited binding bytes too.
    import yaml
    manifest_path = folder / 'manifest.yaml'
    manifest = yaml.safe_load(manifest_path.read_text())
    changed = scenario_bundles.read_folder(folder)['scoring']
    manifest['flow_config']['scoring_binding'] = pins(changed)
    manifest_path.write_text(yaml.safe_dump(manifest, sort_keys=False))
    # A different label permits different unit bytes under the version-label rule.
    keys = folder / 'scoring' / 'unit.yaml'
    data = yaml.safe_load(keys.read_text())
    data['version_label'] = 'unit_demo_v2'
    keys.write_text(yaml.safe_dump(data, sort_keys=False))
    code, planned, error = ops('scenarios', 'push', folder)
    assert code == core.CONFIRM, error
    assert planned['changes']['wording'] == expected
    code, applied, error = ops('scenarios', 'push', folder, '--yes')
    assert code == 0, error
    assert applied['wording'] == expected


def test_wording_review_names_the_judge_file_and_nesting():
    from aiw_ops_lib.scoring_folder import wording_review

    unit = library(derived())
    data = json.loads(unit['files'][RUBRIC])
    data['items'][-1]['judge'] = {'text': {'file': 'scenario/judge.txt'}}
    unit['files'][RUBRIC] = json.dumps(data)
    unit['files'][WORDING] = json.dumps({NEW_ITEM: {**PHRASED, 'nested_in': 'dil_9'}})
    assert wording_review(unit) == {'wording': [
        {'id': NEW_ITEM, **PHRASED, 'nested_in': 'dil_9', 'judge': 'scenario/judge.txt'}]}
    data.pop('library')
    unit['files'][RUBRIC] = json.dumps(data)
    assert wording_review(unit)['wording'][0]['judge'] == 'scenario/judge.txt'
    data['items'] = []
    unit['files'][RUBRIC] = json.dumps(data)
    assert wording_review(unit) == {'wording': [
        {'id': NEW_ITEM, **PHRASED, 'nested_in': 'dil_9', 'judge': None}]}


@pytest.mark.parametrize('body', ['{bad', json.dumps({NEW_ITEM: []})],
                         ids=['malformed-wording', 'non-object-wording-row'])
def test_invalid_wording_keeps_push_and_check_named_refusals(ops, client, operator_headers, tmp_path, body):
    scenario_id = imported(client, operator_headers, added_bundle())
    folder = tmp_path / 'invalid-wording'
    assert ops('scenarios', 'pull', scenario_id, '--dir', folder)[0] == 0
    (folder / 'scoring' / WORDING).write_text(body)
    for action in ('push', 'check'):
        args = ['scenarios', action, folder, *(['--yes'] if action == 'push' else [])]
        code, result, error = ops(*args)
        assert code == core.INPUT, error
        assert result is None
        assert (error['status'], error['error_code']) == (422, 'scoring_wording_form')
        assert 'wording' not in error and 'Traceback' not in json.dumps(error)
        if action == 'push':
            assert error['detail'].startswith(f'POST {scenario_bundles.BASE}/{scenario_id}/push failed:')



def test_builder_v8_shaped_s3_unit_passes_admission(source_bundle, tmp_path):
    from scripts import build_library_unit
    from test_build_library_unit import unit_at
    from aiw_ops_lib import scenario_check
    from types import SimpleNamespace

    path = source_bundle / 'scoring/scenario/acme_ferry-rubric.json'
    rubric = json.loads(path.read_bytes())
    rubric['exclude_items'].append('del_5')
    path.write_text(json.dumps(rubric))
    output = tmp_path / 'v8'
    assert build_library_unit.main([str(source_bundle), str(output), 'acme_hr_v8']) == 0
    unit = unit_at(output)
    selection = json.loads(unit['files'][unit['rubric']])['library']
    assert selection['snapshot']['file'].endswith('/s3.json')
    assert len(selection['items']) == 30
    assert {key for key in selection['items'] if key.startswith('dis_')} == {
        'dis_1', 'dis_2', 'dis_3', 'dis_4', 'dis_12', 'dis_14'}
    assert scenario_check.check(SimpleNamespace(dir=output))['ok'] is True


def test_saved_v8_shaped_s2_unit_passes_admission(source_bundle):
    from aiw_scoring.engine_api import library_choice_for
    from scripts.build_library_unit import repin_engine
    from test_build_library_unit import compiled, unit_at
    from aiw_ops_lib import scenario_check
    from types import SimpleNamespace

    # Assemble the pre-s3 unit from the saved Acme fixture, without the current builder.
    unit = unit_at(source_bundle)
    rubric = json.loads(unit['files'][unit['rubric']])
    rubric['exclude_items'].append('del_5')
    unit['files'][unit['rubric']] = json.dumps(rubric)
    rubric['library'] = library_choice_for(compiled(unit))
    rubric.pop('exclude_items')
    repin_engine(rubric)
    (source_bundle / 'scoring' / unit['rubric']).write_text(json.dumps(rubric))
    selection = rubric['library']
    assert selection['snapshot']['file'].endswith('/s2.json')
    assert len(selection['items']) == 33
    assert selection['items']['dis_13'].startswith('60b32d98')
    assert scenario_check.check(SimpleNamespace(dir=source_bundle))['ok'] is True
