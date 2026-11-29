"""Scoring unit checks at bundle push and import, the offline check and activation (L535, L537, L539)."""
import hashlib
from functools import partial
import json
import shutil
from importlib.resources import files

import pytest
import yaml
from aiw_scoring import packets
from aiw_scoring.binding_resolution import shipped_pins
from aiw_scoring.engine_api import compile_unit

from scripts import aiw_ops  # noqa: F401  (puts aiw_ops_lib on the import path)
from scripts.build_recovery_day_unit import recovery_day_unit
from aiw_ops_lib import core
from app.schemas.scoring_units import ScoringUnit
from app.schemas.source_packs import SourcePackMaterial
from app.schemas.task_families import TaskFamilyFlowConfig
from app.services import scoring_unit_checks as checks
from app.services.data_pack_validation import DataPackValidationError
from retired_rows import MOVES
from scenario_bundle_fixtures import SMOKE, bundle_library
from test_aiw_ops_scenarios import ops
from test_aiw_ops_script import config_dir, keychain

__all__ = ['bundle_library', 'config_dir', 'keychain', 'ops']

PACKAGE = files('aiw_scoring')
ROLES = {'plan': 'primary', 'reply': 'email'}
NEW_ITEM, TIERS, WORDING = 'dil_vendor_check', 'scenario/tiers.json', 'scenario/wording.json'
RUBRIC, BINDING = 'scenario/study1-draft13.json', 'scenario/study1-binding.json'
PHRASED = {'question': 'Did the person check the vendor quote?', 'phrase': 'checked the vendor quote'}


def text(path: str) -> str:
    return PACKAGE.joinpath(path).read_bytes().decode('utf-8')


def derived() -> dict:
    """A derivation with its own tiers file, the derive-only item NEW_ITEM (a copy of dil_9) and its wording.
    The same unit as packages/aiw-scoring/tests/unit_fixture.unit_with_tiers, which apps/api tests cannot import."""
    tiers = json.loads(text('schemas/rubrics/study1-draft13-tiers.json'))
    tiers[NEW_ITEM] = {'tier': 'hard', 'guess': True}
    tiers_text = json.dumps(tiers, indent=2)
    source = {'scenario_id': 'unit_demo', 'revision': 'unit_demo_1',
              'sha256': hashlib.sha256(tiers_text.encode('utf-8')).hexdigest()}
    rubric = json.loads(text('schemas/rubrics/study1-draft13.json'))
    rubric['items'].append(dict(next(row for row in rubric['items'] if row['id'] == 'dil_9'), id=NEW_ITEM))
    rubric.update(scenario_id='unit_demo', revision='unit_demo_1')
    rubric['tiers'] = {'file': TIERS, 'block': 'document', 'sha256': source['sha256']}
    binding = json.loads(text('schemas/rubrics/study1-binding.json'))
    binding.update(scenario_id='unit_demo', rubric_revision='unit_demo_1', tier_source=source)
    for row in binding['facts']:
        row['approved']['file'] = f"scenario/facts-task{row['task']}.json"
    return {'version_label': 'unit_demo_v1', 'rubric': RUBRIC, 'binding': BINDING, 'tiers': TIERS, 'wording': WORDING,
            'files': {RUBRIC: json.dumps(rubric), BINDING: json.dumps(binding), TIERS: tiers_text,
                      WORDING: json.dumps({NEW_ITEM: PHRASED}),
                      **{f'scenario/facts-task{task}.json': text(f'rating/facts-sheet-v1-task{task}.json')
                         for task in (1, 2)}}}


def compiled(unit: dict):
    return compile_unit({path: body for path, body in unit['files'].items() if path != unit.get('wording')},
                        unit['rubric'], unit['binding'])


def pins(unit: dict) -> dict:
    resolved = compiled(unit)
    return {'id': resolved.binding_id, 'binding_sha256': resolved.binding_sha256,
            'facts_sha256': resolved.facts_sha256}


def flow(unit: dict) -> dict:
    return {'scoring_protocol': 'steps_v1', 'scoring_binding': pins(unit), 'deliverable_roles': dict(ROLES),
            'deliverable_labels': {'plan': 'plan', 'reply': 'reply email'}, 'primary_source_label': 'request email', 'attempt_mode': 'two_attempt',
            'attempts': [{'key': f'attempt_{n}', 'pack_variant': ('baseline', 'near_transfer')[n - 1],
                          'rubric_behavior': 'baseline'}
                         for n in (1, 2)]}


def materials(unit: dict) -> dict:
    """Each attempt holds every facts source of its task and one material per deliverable slot."""
    facts = compiled(unit).facts
    return {f'attempt_{task}': [
        *({'id': f'source_{n}', 'title': row['title'].removeprefix('sources/'), 'content': 'Text.',
           'metadata': {'candidate_visible': True}} for n, row in enumerate(facts[task]['sources'])),
        *({'id': slot, 'title': slot, 'content': 'Text.', 'metadata': {'candidate_visible': True, 'deliverable': slot}}
          for slot in ROLES)] for task in (1, 2)}


def run(unit: dict, flow_config: dict, groups: dict) -> None:
    checks.check_scoring_unit(ScoringUnit.model_validate(unit), TaskFamilyFlowConfig.model_validate(flow_config),
                              {key: [SourcePackMaterial(**row) for row in rows] for key, rows in groups.items()})


@pytest.mark.parametrize('make', [derived, recovery_day_unit], ids=['derivation', 'recovery-day'])
def test_a_unit_the_live_scorer_scores_passes_every_check(make):
    unit = make()
    run(unit, flow(unit), materials(unit))
    checks.require_live_scoring(TaskFamilyFlowConfig.model_validate(flow(unit)), ScoringUnit.model_validate(unit), {
        key: [SourcePackMaterial(**row) for row in rows] for key, rows in materials(unit).items()})


def _file(unit, path, body='{}'):
    unit['files'][path] = body


def _rubric(unit, edit):
    data = json.loads(unit['files'][RUBRIC])
    edit(data)
    unit['files'][RUBRIC] = json.dumps(data)


def _binding(unit, edit):
    data = json.loads(unit['files'][BINDING])
    edit(data)
    unit['files'][BINDING] = json.dumps(data)


def _new_item(unit, **fields):
    _rubric(unit, lambda data: data['items'][-1].update(fields))


def _wording(unit, rows):
    unit['files'][WORDING] = json.dumps(rows)


def _tier(unit, row):
    tiers = json.loads(unit['files'][TIERS])
    tiers[NEW_ITEM] = row
    unit['files'][TIERS] = json.dumps(tiers)


def _repinned_tiers(unit, edit):
    # Keeps the rubric pin and the binding tier_source on the edited tiers bytes, so the engine reads them.
    tiers = json.loads(unit['files'][TIERS])
    edit(tiers)
    unit['files'][TIERS] = json.dumps(tiers)
    digest = hashlib.sha256(unit['files'][TIERS].encode('utf-8')).hexdigest()
    _rubric(unit, lambda data: data['tiers'].update(sha256=digest))
    _binding(unit, lambda data: data['tier_source'].update(sha256=digest))


def _facts_body(unit, body):
    # Repins the sheet, so the engine reads it (scenario_binding._compile).
    _file(unit, 'scenario/facts-task1.json', body)
    _binding(unit, lambda data: data['facts'][0]['approved'].update(sha256=hashlib.sha256(body.encode()).hexdigest()))


def _ungrouped_gap(unit):
    # A material gap id with neither the _format nor the _reason suffix, like the acme-hr v4 greeter.
    sheet = {**json.loads(unit['files']['scenario/facts-task1.json']), 'material_gaps': ['t1_lunch_booking_status']}
    _facts_body(unit, json.dumps(sheet))
    overlay = json.loads(text('schemas/steps_v6/study1-facts-fields.json'))['1']
    effective = json.dumps({**overlay, **sheet}, sort_keys=True).encode()
    _binding(unit, lambda data: data['facts'][0].update(effective_sha256=hashlib.sha256(effective).hexdigest()))
    return pins(unit)


def _engine_id():
    _, ids, derivation = checks._engine()
    return next(item for item in sorted(ids) if checks.ITEM_ID.fullmatch(item) and item.startswith('dil_')
                and item not in derivation)


def _unit_base(unit):
    # Authenticate the bytes so the package-path guard owns the refusal.
    base = text('schemas/rubrics/study1-draft11.json')
    unit['files']['scenario/base.json'] = base
    _rubric(unit, lambda data: data['base'].update(
        file='scenario/base.json', sha256=hashlib.sha256(base.encode('utf-8')).hexdigest()))


def _reserved(unit, flow_config, _groups):
    _binding(unit, lambda data: data.update(scenario_id='study1'))
    flow_config['scoring_binding'] = pins(unit)


def _one_attempt(_unit, flow_config, groups):
    flow_config.update(attempt_mode='single_attempt', attempts=flow_config['attempts'][:1])
    del groups['attempt_2']


OVERRIDE = {'question': 'Did the person check it?', 'phrase': 'checked it'}
# Each case edits the unit, the flow config or the materials of the passing derivation.


def _facts_type(body: str, unit, _flow, _groups) -> None:
    _facts_body(unit, body)


REFUSALS = {
    'label format': (lambda u, f, g: u.update(version_label='Unit_demo_v1'), 'scoring_version_label_invalid'),
    'label length': (lambda u, f, g: u.update(version_label='a' * 30 + '_v1'), 'scoring_version_label_invalid'),
    'key names no file': (lambda u, f, g: u.update(binding='scenario/none.json'), 'scoring_section_invalid'),
    'two keys one file': (lambda u, f, g: u.update(tiers=WORDING), 'scoring_section_invalid'),
    'tiers key not the pin': (lambda u, f, g: u.update(tiers=None), 'scoring_section_invalid'),
    'package path': (lambda u, f, g: _file(u, 'src/aiw_research/x.json'), 'scoring_file_path_reserved'),
    'path not utf-8': (lambda u, f, g: _file(u, 'scenario/\udc80.json'), 'scoring_file_path_invalid'),
    'text not utf-8': (lambda u, f, g: _file(u, WORDING, '{}\udc80'), 'scoring_file_text_invalid'),
    'rating folder': (lambda u, f, g: _file(u, 'rating/x.json'), 'scoring_file_path_invalid'),
    'hidden part': (lambda u, f, g: _file(u, 'scenario/.x.json'), 'scoring_file_path_invalid'),
    'long part': (lambda u, f, g: _file(u, 'scenario/' + 'x' * 256), 'scoring_file_path_invalid'),
    'case twin': (lambda u, f, g: _file(u, 'scenario/Tiers.json'), 'scoring_file_path_invalid'),
    'file in a file': (lambda u, f, g: _file(u, TIERS + '/x.json'), 'scoring_file_path_invalid'),
    'named file size': (lambda u, f, g: _file(u, WORDING, '{}' + ' ' * 20_000), 'scoring_file_too_large'),
    'facts size': (lambda u, f, g: _file(u, 'scenario/facts-task1.json', ' ' * 65_537), 'scoring_file_too_large'),
    **{f'facts {name}': (partial(_facts_type, body), 'scoring_facts_not_object')
       for name, body in (('array', '[]'), ('string', '"x"'), ('number', '1'))},
    'tiers form': (lambda u, f, g: _tier(u, {'tier': 'hard'}), 'scoring_tiers_invalid'),
    'tier value': (lambda u, f, g: _tier(u, {'tier': 'pending', 'guess': True}), 'scoring_tier_value_invalid'),
    'tiers inventory': (lambda u, f, g: _repinned_tiers(u, lambda t: t.pop(NEW_ITEM)), 'scoring_tiers_inventory'),
    'tier source': (lambda u, f, g: _binding(u, lambda d: d['tier_source'].update(revision='other')),
                    'scoring_tier_source_mismatch'),
    'item id': (lambda u, f, g: _new_item(u, id='dil_Vendor'), 'scoring_item_id_invalid'),
    'item dimension': (lambda u, f, g: _new_item(u, id='des_vendor_check'), 'scoring_item_dimension_mismatch'),
    'item engine id': (lambda u, f, g: _new_item(u, id=_engine_id()), 'scoring_item_id_engine_clash'),
    'unused file': (lambda u, f, g: _file(u, 'scenario/extra.json'), 'scoring_file_unused'),
    'gap kind': (lambda u, f, g: f.update(scoring_binding=_ungrouped_gap(u)), 'scoring_unknown_gap_kind'),
    'rubric base': (lambda u, f, g: _unit_base(u), 'scoring_rubric_base_not_engine'),
    'level rule band': (lambda u, f, g: _rubric(u, lambda d: d['level_rule']['bands'][4].update(min_hard=2)),
                        'scoring_level_rule_not_locked'),
    'engine pin': (lambda u, f, g: _binding(u, lambda d: d['overlay'].update(sha256='0' * 64)),
                   'scoring_engine_pin_mismatch'),
    'engine refusal': (lambda u, f, g: _file(u, BINDING, '[]'), 'scoring_unit_invalid'),
    'recovery day label': (lambda u, f, g: u.update(version_label='recovery_day_v1'), 'scoring_version_label_invalid'),
    'flow reference': (lambda u, f, g: f['scoring_binding'].update(facts_sha256='0' * 64),
                       'scoring_binding_reference_mismatch'),
    'reserved id': (_reserved, 'scoring_binding_id_reserved'),
    'task count': (_one_attempt, 'scoring_binding_tasks_mismatch'),
    'no roles': (lambda u, f, g: f.update(deliverable_roles=None), 'scoring_deliverable_roles_required'),
    'slot without role': (lambda u, f, g: g['attempt_1'].append(
        {'id': 'memo', 'title': 'memo', 'content': 'Text.', 'metadata': {'candidate_visible': True, 'deliverable': 'memo'}}),
        'scoring_deliverable_roles_required'),
    'facts source': (lambda u, f, g: g['attempt_2'].pop(0), 'scoring_facts_source_unknown'),
    'hidden source': (lambda u, f, g: g['attempt_1'][0]['metadata'].update(candidate_visible=False),
                      'scoring_facts_source_unknown'),
    'source label': (lambda u, f, g: f.update(primary_source_label='workforce records'),
                     'scoring_primary_source_label_mismatch'),
    'wording object': (lambda u, f, g: _file(u, WORDING, '[]'), 'scoring_wording_form'),
    'wording engine id': (lambda u, f, g: _wording(u, {NEW_ITEM: PHRASED, 'dil_9': OVERRIDE}),
                          'scoring_wording_engine_override'),
    'wording unused': (lambda u, f, g: _wording(u, {NEW_ITEM: PHRASED, 'dil_other': OVERRIDE}), 'scoring_wording_unused'),
    'wording keys': (lambda u, f, g: _wording(u, {NEW_ITEM: {**PHRASED, 'note': 'x'}}), 'scoring_wording_form'),
    'wording period': (lambda u, f, g: _wording(u, {NEW_ITEM: {**PHRASED, 'phrase': 'checked it.'}}),
                       'scoring_wording_form'),
    'wording braces': (lambda u, f, g: _wording(u, {NEW_ITEM: {**PHRASED, 'question': 'Did {0} check?'}}),
                       'scoring_wording_form'),
    'wording length': (lambda u, f, g: _wording(u, {NEW_ITEM: {**PHRASED, 'question': 'x' * 121}}),
                       'scoring_wording_too_long'),
    'wording forbidden': (lambda u, f, g: _wording(u, {NEW_ITEM: {**PHRASED, 'phrase': 'checked the rubric'}}),
                          'scoring_wording_forbidden'),
    'wording forbidden question': (lambda u, f, g: _wording(
        u, {NEW_ITEM: {**PHRASED, 'question': 'Did the person read the rubric?'}}), 'scoring_wording_forbidden'),
    'nesting itself': (lambda u, f, g: _wording(u, {NEW_ITEM: {**PHRASED, 'nested_in': NEW_ITEM}}),
                       'scoring_item_nesting_invalid'),
    'nesting dimension': (lambda u, f, g: _wording(u, {NEW_ITEM: {**PHRASED, 'nested_in': 'dis_13'}}),
                          'scoring_item_nesting_invalid'),
    'unphrased': (lambda u, f, g: _wording(u, {}), 'scoring_item_unphrased'),
    'retired protocol': (lambda u, f, g: f.update(scoring_protocol=MOVES, scoring_binding=None),
                         'scoring_protocol_retired'),
}


def refused(edit) -> checks.ScoringUnitError:
    unit = derived()
    flow_config, groups = flow(unit), materials(unit)
    edit(unit, flow_config, groups)
    with pytest.raises(checks.ScoringUnitError) as refusal:
        run(unit, flow_config, groups)
    str(refusal.value).encode('utf-8')  # A 422 body carries the message.
    return refusal.value


@pytest.mark.parametrize(('edit', 'code'), REFUSALS.values(), ids=REFUSALS.keys())
def test_a_unit_the_live_scorer_cannot_score_is_refused_with_its_code(edit, code):
    error = refused(edit)
    assert error.code == code, str(error)


def test_only_recovery_day_holds_rating_paths():
    unit = recovery_day_unit()
    with pytest.raises(checks.ScoringUnitError, match='^scoring_file_path_invalid:rating/'):
        run({**unit, 'version_label': 'recovery_v2'}, flow(unit), materials(unit))


def test_the_engine_source_label_is_the_packet_label():
    assert checks.ENGINE_SOURCE_LABEL == packets.SOURCE_LABEL


def test_activation_refuses_a_family_without_a_unit_before_its_binding():
    unit = derived()
    config = flow(unit)
    scoring_unit = ScoringUnit.model_validate(unit)
    groups = {key: [SourcePackMaterial(**row) for row in rows] for key, rows in materials(unit).items()}
    checks.require_live_scoring(TaskFamilyFlowConfig.model_validate(config), scoring_unit, groups)
    # The package binding scores only sessions frozen without a unit, so a family on it needs a unit too.
    for binding in (config['scoring_binding'], shipped_pins('study1'), None):
        with pytest.raises(DataPackValidationError, match='^scoring_unit_required$'):
            checks.require_live_scoring(TaskFamilyFlowConfig.model_validate({**config, 'scoring_binding': binding}),
                                        None, groups)
    with pytest.raises(DataPackValidationError, match='^flow_config_scoring_binding_required$'):
        checks.require_live_scoring(TaskFamilyFlowConfig.model_validate({**config, 'scoring_binding': None}),
                                    scoring_unit, groups)
    bad = ScoringUnit.model_validate({**unit, 'version_label': 'Unit_demo_v1'})
    with pytest.raises(DataPackValidationError, match='^scoring_version_label_invalid$'):
        checks.require_live_scoring(TaskFamilyFlowConfig.model_validate(config), bad, groups)


LABEL_REFUSALS = {
    'missing labels': (lambda f: f.pop('deliverable_labels'), 'feedback_label_required:primary_label'),
    'capitalized source label': (lambda f: f.update(primary_source_label='Request Email'),
                                 'feedback_label_case:primary_source_label'),
}


@pytest.mark.parametrize(('edit', 'message'), LABEL_REFUSALS.values(), ids=LABEL_REFUSALS.keys())
def test_activation_refuses_unit_labels_the_score_job_cannot_read(edit, message):
    # The score job reads the labels after the judge calls (steps_scoring cards evidence).
    unit = derived()
    config = flow(unit)
    edit(config)
    groups = {key: [SourcePackMaterial(**row) for row in rows] for key, rows in materials(unit).items()}
    with pytest.raises(DataPackValidationError, match=f'^{message}$'):
        checks.require_live_scoring(TaskFamilyFlowConfig.model_validate(config), ScoringUnit.model_validate(unit),
                                    groups)



@pytest.mark.parametrize(('label', 'code', 'detail'), [
    ('Generator_smoke_v1', 'scoring_version_label_invalid', '"scoring_version_label_invalid"'),
    (5, 'validation_error', 'scoring.version_label: Input should be a valid string'),
], ids=['unit-check', 'bundle-shape'])
def test_the_offline_check_refuses_a_unit_with_the_server_code(ops, tmp_path, label, code, detail):
    folder = tmp_path / 'pack'
    shutil.copytree(SMOKE, folder)
    path = folder / 'scoring' / 'unit.yaml'
    keys = yaml.safe_load(path.read_text(encoding='utf-8'))
    path.write_text(yaml.safe_dump({**keys, 'version_label': label}, sort_keys=False), encoding='utf-8')
    status, _, error = ops('scenarios', 'check', folder)
    assert status == core.INPUT, error
    assert (error['status'], error['error_code']) == (422, code)
    assert error['detail'] == f'Import refuses {folder}: {detail}'



@pytest.mark.parametrize('label', ['recovery_day_v1', 'recovery_day_v2'])
def test_recovery_labels_accept_rating_and_require_their_own_pins(label):
    unit = recovery_day_unit(label)
    run(unit, flow(unit), materials(unit))
    data = json.loads(unit['files'][unit['rubric']])
    data['owner_locks'].append('L999999')
    unit['files'][unit['rubric']] = json.dumps(data)
    with pytest.raises(checks.ScoringUnitError, match='^scoring_version_label_invalid:' + label):
        run(unit, flow(unit), materials(unit))


@pytest.mark.parametrize('label', ['synthetic_v2', 'recovery_day_v4'])
def test_other_labels_cannot_use_rating_on_the_l630_engine(label):
    unit = recovery_day_unit('recovery_day_v2')
    with pytest.raises(checks.ScoringUnitError, match='^scoring_file_path_invalid:rating/'):
        run({**unit, 'version_label': label}, flow(unit), materials(unit))



def test_v2_on_the_package_engine_path_is_admitted():
    unit = recovery_day_unit('recovery_day_v2')
    unit['files'].pop(unit['rubric'])
    unit['rubric'] = 'src/aiw_research/schemas/rubrics/study1-draft13-l630.json'
    run(unit, flow(unit), materials(unit))
