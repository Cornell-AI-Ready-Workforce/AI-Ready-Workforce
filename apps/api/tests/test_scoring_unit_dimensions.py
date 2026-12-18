"""The dimensions field of a scoring unit (L760): the schema, the unit check, the offline check and the library build."""

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from pydantic import ValidationError

from scripts import aiw_ops  # noqa: F401  (puts aiw_ops_lib on the import path)
import scripts.build_library_unit as build
from aiw_ops_lib import core, scenario_bundles, scenario_check
from app.schemas.scoring_units import ScoringUnit
from app.services import scoring_unit_dimensions, scoring_unit_library
from app.services.scoring_unit_validation import ScoringUnitError
from scenario_bundle_fixtures import SMOKE, bundle_library
from test_aiw_ops_scenarios import ops
from test_aiw_ops_script import config_dir, keychain
from test_build_library_unit import LABEL, compiled, source_bundle, unit_at
from test_scoring_unit_checks import BINDING, ROLES, derived, flow, materials, run

__all__ = ['bundle_library', 'config_dir', 'keychain', 'ops', 'source_bundle']

FOUR = ['delegation', 'description', 'discernment', 'diligence']


def one_task_unit(dimensions: list[str]) -> tuple[dict, dict, dict]:
    """The passing derivation of test_scoring_unit_checks with its Task 2 removed: one attempt, Task 1 facts only."""
    unit = derived()
    binding = json.loads(unit['files'][BINDING])
    binding['facts'] = [row for row in binding['facts'] if row['task'] == 1]
    unit['files'][BINDING] = json.dumps(binding)
    del unit['files']['scenario/facts-task2.json']
    unit['dimensions'] = dimensions
    flow_config = flow(unit)
    flow_config.update(attempt_mode='single_attempt', attempts=flow_config['attempts'][:1])
    sources = compiled(unit).facts[1]['sources']
    groups = {'attempt_1': [
        *({'id': f'source_{n}', 'title': row['title'].removeprefix('sources/'), 'content': 'Text.',
           'metadata': {'candidate_visible': True}} for n, row in enumerate(sources)),
        *({'id': slot, 'title': slot, 'content': 'Text.', 'metadata': {'candidate_visible': True, 'deliverable': slot}}
          for slot in ROLES)]}
    return unit, flow_config, groups


@pytest.mark.parametrize(('dimensions', 'message'), [
    ([], 'List should have at least 1 item'),
    (['fluency'], "Input should be 'description', 'delegation', 'discernment' or 'diligence'"),
    (['description', 'description'], 'each dimension may appear once'),
], ids=['empty', 'unknown', 'repeat'])
def test_the_unit_schema_refuses_a_bad_dimensions_list(dimensions, message):
    with pytest.raises(ValidationError, match=message):
        ScoringUnit.model_validate({**derived(), 'dimensions': dimensions})


def test_a_unit_without_the_field_dumps_without_it_so_its_sha_is_unchanged():
    assert 'dimensions' not in ScoringUnit.model_validate(derived()).model_dump(mode='json')
    dumped = ScoringUnit.model_validate({**derived(), 'dimensions': ['description']}).model_dump(mode='json')
    assert dumped['dimensions'] == ['description']


def test_a_one_task_unit_with_all_four_dimensions_passes_the_unit_check():
    run(*one_task_unit(FOUR))


@pytest.mark.parametrize(('dimensions', 'excluded', 'item'), [
    (['description'], False, 'del_5'), (['diligence', 'delegation'], False, 'des_1'), (['description'], True, 'del_12'),
], ids=['item', 'items', 'gate'])
def test_a_one_task_unit_without_a_library_carries_no_item_or_gate_of_another_dimension(dimensions, excluded, item):
    unit, flow_config, groups = one_task_unit(dimensions)
    if excluded:
        # Every item of another dimension is excluded; the gates of the base rubric stay.
        rubric = json.loads(unit['files'][unit['rubric']])
        rubric['exclude_items'] = [row['id'] for row in compiled(unit).rubric.specification['items']
                                   if row['dimension'] not in dimensions]
        unit['files'][unit['rubric']] = json.dumps(rubric)
    with pytest.raises(ScoringUnitError, match=f'^scoring_item_dimension_undeclared:{item}$'):
        run(unit, flow_config, groups)


def test_a_two_task_unit_may_name_all_four_dimensions():
    unit = {**derived(), 'dimensions': FOUR}
    run(unit, flow(unit), materials(unit))


def test_a_two_task_unit_with_a_subset_is_refused():
    # A unit without a library meets the dimension-set refusal first, so this calls the Task 2 rule on its own.
    unit = {**derived(), 'dimensions': ['description']}
    with pytest.raises(ScoringUnitError) as refusal:
        scoring_unit_dimensions.check_dimensions(ScoringUnit.model_validate(unit), compiled(unit))
    error = refusal.value
    assert (error.code, str(error)) == (
        'scoring_dimensions_task2', 'scoring_dimensions_task2:a unit that scores fewer than the 4 dimensions has only Task 1')


def test_a_named_dimension_without_a_scored_step_is_refused(monkeypatch):
    unit, _flow, _groups = one_task_unit(['description', 'diligence'])
    resolved = compiled(unit)
    monkeypatch.setattr(scoring_unit_dimensions, 'step_tiers', lambda _rubric: {'des_1': ('description', 'easy')})
    with pytest.raises(ScoringUnitError) as refusal:
        scoring_unit_dimensions.check_dimensions(ScoringUnit.model_validate(unit), resolved)
    assert refusal.value.code == 'scoring_dimension_unscored'
    assert str(refusal.value) == 'scoring_dimension_unscored:diligence'


def smoke_with(tmp_path: Path, dimensions) -> Path:
    folder = tmp_path / 'pack'
    shutil.copytree(SMOKE, folder)
    path = folder / 'scoring' / 'unit.yaml'
    keys = yaml.safe_load(path.read_text(encoding='utf-8'))
    path.write_text(yaml.safe_dump({**keys, 'dimensions': dimensions}, sort_keys=False), encoding='utf-8')
    return folder


def test_the_offline_check_refuses_a_one_skill_unit_without_a_library(ops, tmp_path):
    folder = smoke_with(tmp_path, ['description'])
    status, _, error = ops('scenarios', 'check', folder)
    assert status == core.INPUT, error
    assert error['error_code'] == 'scoring_item_dimension_undeclared'
    assert error['detail'] == f'Import refuses {folder}: "scoring_item_dimension_undeclared:del_5"'


@pytest.mark.parametrize(('dimensions', 'detail'), [
    ([], 'scoring.dimensions: List should have at least 1 item after validation, not 0'),
    (['fluency'], "scoring.dimensions.0: Input should be 'description', 'delegation', 'discernment' or 'diligence'"),
], ids=['empty', 'unknown'])
def test_the_offline_check_refuses_an_empty_or_unknown_list(ops, tmp_path, dimensions, detail):
    folder = smoke_with(tmp_path, dimensions)
    status, _, error = ops('scenarios', 'check', folder)
    assert status == core.INPUT, error
    assert (error['status'], error['error_code']) == (422, 'validation_error')
    assert error['detail'] == f'Import refuses {folder}: {detail}'


def one_task_bundle(source: Path, target: Path, dimensions: list[str]) -> Path:
    """The library-build source bundle with its second attempt and Task 2 facts removed, repinned."""
    bundle = scenario_bundles.read_folder(source)
    flow_config = bundle['manifest']['flow_config']
    flow_config.update(attempt_mode='single_attempt', attempts=flow_config['attempts'][:1])
    del bundle['materials']['attempt_2']
    del bundle['manifest']['authored_content']['attempts']['attempt_2']
    unit = bundle['scoring']
    binding = json.loads(unit['files'][unit['binding']])
    for row in binding['facts']:
        if row['task'] != 1:
            del unit['files'][row['approved']['file']]
    binding['facts'] = [row for row in binding['facts'] if row['task'] == 1]
    unit['files'][unit['binding']] = json.dumps(binding, indent=2)
    unit['dimensions'] = dimensions
    resolved = compiled(unit)
    flow_config['scoring_binding'] = {**flow_config['scoring_binding'], 'binding_sha256': resolved.binding_sha256,
                                      'facts_sha256': resolved.facts_sha256}
    for relative, text in scenario_bundles._render(bundle).items():
        path = target / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode('utf-8'))
    return target


@pytest.mark.parametrize('dimension', ['description', 'diligence', 'discernment'])
def test_the_library_build_makes_a_one_skill_library_unit(source_bundle, tmp_path, capsys, dimension):
    folder = one_task_bundle(source_bundle, tmp_path / 'one', [dimension])
    # The source has no library choice, so it carries the other dimensions' items; only the build output passes.
    with pytest.raises(core.OpsError, match='scoring_item_dimension_undeclared:'):
        scenario_check.check(SimpleNamespace(dir=folder))
    output = tmp_path / 'output'
    assert build.main([str(folder), str(output), LABEL]) == 0
    capsys.readouterr()
    unit = unit_at(output)
    assert (unit['version_label'], unit['dimensions']) == (LABEL, [dimension])
    # The unit carries only the items and gates of its declared dimension (L760).
    items = json.loads(unit['files'][unit['rubric']])['library']['items']
    assert items and {item[:3] for item in items} == {dimension[:3]}
    assert scenario_check.check(SimpleNamespace(dir=output))['ok'] is True


def test_a_one_skill_library_unit_keeps_the_gates_of_its_dimension(source_bundle, tmp_path, capsys):
    output = tmp_path / 'output'
    assert build.main([str(one_task_bundle(source_bundle, tmp_path / 'one', ['description'])), str(output), LABEL]) == 0
    capsys.readouterr()
    unit = unit_at(output)
    rubric = json.loads(unit['files'][unit['rubric']])
    del rubric['library']['items']['des_15']
    unit['files'][unit['rubric']] = json.dumps(rubric)
    with pytest.raises(ScoringUnitError, match='^scoring_gate_required:des_15$'):
        scoring_unit_library.check_library(ScoringUnit.model_validate(unit))


def test_a_one_skill_library_unit_with_an_item_of_another_dimension_is_refused(source_bundle, tmp_path, capsys):
    from aiw_scoring.library import load_snapshot

    output = tmp_path / 'output'
    assert build.main([str(one_task_bundle(source_bundle, tmp_path / 'one', ['description'])), str(output), LABEL]) == 0
    capsys.readouterr()
    unit = unit_at(output)
    rubric = json.loads(unit['files'][unit['rubric']])
    snapshot = load_snapshot(Path(rubric['library']['snapshot']['file']).stem)
    rubric['library']['items']['dil_1'] = snapshot['items']['dil_1']
    unit['files'][unit['rubric']] = json.dumps(rubric)
    with pytest.raises(ScoringUnitError, match='^scoring_item_dimension_undeclared:dil_1$'):
        scoring_unit_library.check_library(ScoringUnit.model_validate(unit))
