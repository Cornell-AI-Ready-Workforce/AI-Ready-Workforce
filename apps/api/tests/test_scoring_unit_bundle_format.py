"""The scoring section of a scenario bundle: shape, canonical form, push diff and the aiw_ops folder (L537)."""
import copy
import json
import shutil

import httpx
import pytest
import yaml
from pydantic import ValidationError

from scripts import aiw_ops  # noqa: F401  (puts aiw_ops_lib on the import path)
from aiw_ops_lib import core, scenario_bundles, scoring_folder
from app.schemas.scenario_bundles import ScenarioBundle, ScenarioBundleChange, ScenarioBundleImportRequest
from app.services.scenario_bundle_rules import bundle_diff, digest
from scenario_bundle_fixtures import SMOKE, smoke_bundle
from test_aiw_ops_scenarios import export_handler, snapshot
from test_aiw_ops_script import SCENARIO_ID, catalog, cli, config_dir, keychain

__all__ = ['config_dir', 'keychain']

BASE = scenario_bundles.BASE
# Bytes a text-mode reader or a YAML block would change: CR LF with no final newline, a BOM, NEL, non-ASCII.
RUBRIC = '{\r\n  "derives_from": "study1-draft13.json"\r\n}'
BINDING = '{"scenario_id": "queue_triage"}\n'
FACTS = '{"task": 1, "note": "Café ✓\x85"}\n'
TIERS = '﻿{"des_queue": {"tier": "easy", "guess": false}}\n'
WORDING = '{\n  "des_queue": {"question": "question text", "phrase": "phrase text"}\n}\n'


def unit(**overrides) -> dict:
    value = {'version_label': 'queue_triage_v1', 'rubric': 'scenario/rubric.json', 'binding': 'scenario/binding.json',
             'tiers': 'scenario/tiers.json', 'wording': 'scenario/wording.json',
             'files': {'scenario/rubric.json': RUBRIC, 'scenario/binding.json': BINDING,
                       'scenario/facts/task1.json': FACTS, 'scenario/tiers.json': TIERS, 'scenario/wording.json': WORDING}}
    value.update(overrides)
    return value


def with_unit(value=None) -> dict:
    return {**smoke_bundle(), 'scoring': unit() if value is None else value}


def without_unit() -> dict:
    # The smoke bundle carries its own unit; the bundle schema still reads a bundle without one.
    bundle = smoke_bundle()
    del bundle['scoring']
    return bundle


def pull(folder, handler) -> int:
    return cli(['scenarios', 'pull', SCENARIO_ID, '--dir', str(folder)], handler)


def server_form(bundle: dict) -> dict:
    return ScenarioBundle.model_validate(bundle).model_dump(mode='json')


def test_a_bundle_without_a_unit_keeps_its_canonical_form_and_import_fingerprint():
    bundle = without_unit()
    assert server_form(bundle) == bundle
    assert server_form({**bundle, 'scoring': None}) == bundle
    request = ScenarioBundleImportRequest(slug='bundle-smoke', availability='all', bundle=bundle)
    assert 'scoring' not in request.model_dump(mode='json', exclude={'dry_run'})['bundle']


@pytest.mark.parametrize('optional', [True, False], ids=['tiers-and-wording', 'no-tiers-or-wording'])
def test_the_server_form_of_a_unit_is_the_folder_form(optional):
    value = unit()
    if not optional:
        for key in ('tiers', 'wording'):
            del value['files'][value.pop(key)]
    bundle = with_unit(value)
    assert server_form(bundle) == bundle
    assert digest(server_form(bundle)) == scenario_bundles.digest(bundle)
    assert server_form(with_unit({**value, 'tiers': None, 'wording': None}))['scoring'] == {
        key: item for key, item in value.items() if key not in ('tiers', 'wording')}


@pytest.mark.parametrize('change', [
    {'levels': 'scenario/levels.json'},
    {'binding': None},
    {'version_label': 1},
    {'files': ['scenario/rubric.json']},
    {'files': {'scenario/rubric.json': {'derives_from': 'study1-draft13.json'}}},
], ids=['extra-key', 'null-binding', 'label-not-text', 'files-not-mapping', 'file-not-text'])
def test_a_unit_of_the_wrong_shape_is_refused(change):
    with pytest.raises(ValidationError):
        ScenarioBundle.model_validate(with_unit(unit(**change)))
    missing = unit()
    del missing['binding']
    with pytest.raises(ValidationError):
        ScenarioBundle.model_validate(with_unit(missing))


def test_the_push_diff_names_each_scoring_file_without_content():
    plain, first = without_unit(), with_unit()
    paths = ['scenario/binding.json', 'scenario/facts/task1.json', 'scenario/rubric.json', 'scenario/tiers.json',
             'scenario/wording.json', 'unit.yaml']
    assert bundle_diff(plain, first) == [{'section': 'scoring', 'path': path, 'change': 'added'} for path in paths]
    assert bundle_diff(first, plain) == [{'section': 'scoring', 'path': path, 'change': 'removed'} for path in paths]
    assert bundle_diff(first, with_unit()) == []

    second = unit(version_label='queue_triage_v2')
    second['files']['scenario/rubric.json'] = RUBRIC.replace('\r\n', '\n')
    second['files']['scenario/facts/task1.json'] = FACTS.replace('Café', 'Bistro')
    second['files']['scenario/facts/task2.json'] = FACTS
    del second['files'][second.pop('wording')]
    diff = bundle_diff(first, with_unit(second))
    assert diff == [
        {'section': 'scoring', 'path': 'scenario/facts/task1.json', 'change': 'changed'},
        {'section': 'scoring', 'path': 'scenario/facts/task2.json', 'change': 'added'},
        {'section': 'scoring', 'path': 'scenario/rubric.json', 'change': 'changed'},
        {'section': 'scoring', 'path': 'scenario/wording.json', 'change': 'removed'},
        {'section': 'scoring', 'path': 'unit.yaml', 'change': 'changed'},
    ]
    assert 'Bistro' not in repr(diff) and 'queue_triage_v2' not in repr(diff)
    assert [ScenarioBundleChange.model_validate(row).section for row in diff] == ['scoring'] * 5


def test_pull_writes_each_unit_file_byte_for_byte_and_reads_the_unit_back(tmp_path):
    bundle, folder = with_unit(), tmp_path / 'pulled'
    assert pull(folder, export_handler(bundle)) == 0
    for name, text in bundle['scoring']['files'].items():
        assert (folder / 'scoring' / name).read_bytes() == text.encode('utf-8')
    keys = {key: value for key, value in unit().items() if key != 'files'}
    assert yaml.safe_load((folder / 'scoring/unit.yaml').read_text(encoding='utf-8')) == keys
    assert scenario_bundles.read_folder(folder) == bundle
    # Finder files are not unit files, and an unedited folder pulls again.
    for where in ('scoring', 'scoring/scenario'):
        (folder / where / '.DS_Store').write_bytes(b'finder')
    assert scenario_bundles.read_folder(folder) == bundle
    assert pull(folder, export_handler(bundle)) == 0


def test_a_pull_refuses_to_overwrite_an_edited_unit_file(tmp_path, capsys):
    bundle, folder = with_unit(), tmp_path / 'pulled'
    assert pull(folder, export_handler(bundle)) == 0
    rubric = folder / 'scoring/scenario/rubric.json'
    rubric.write_bytes(rubric.read_bytes().replace(b'\r\n', b'\n'))
    before = snapshot(folder)
    capsys.readouterr()
    assert pull(folder, export_handler(bundle)) == core.INPUT
    assert 'it differs from version 1' in json.loads(capsys.readouterr().err.splitlines()[-1])['detail']
    assert snapshot(folder) == before


def test_push_sends_the_unit_the_folder_holds(tmp_path):
    bundle, folder = with_unit(), tmp_path / 'pulled'
    assert pull(folder, export_handler(bundle)) == 0
    (folder / 'scoring/scenario/facts/task2.json').write_bytes(b'{"task": 2}\r\n')
    sent = []

    def handler(request):
        if request.url.path == f'{BASE}/{SCENARIO_ID}/revisions':
            return httpx.Response(200, json={'items': [{'version': 1, 'digest': scenario_bundles.digest(bundle)}]})
        if request.url.path == f'{BASE}/{SCENARIO_ID}/push':
            sent.append(json.loads(request.content))
            return httpx.Response(200, json={'scenario_id': SCENARIO_ID, 'applied': True, 'unchanged': False,
                'dry_run': False, 'from_version': 1, 'version': 2, 'digest': 'e' * 64, 'status': 'published', 'diff': []})
        return catalog(request)

    assert cli(['scenarios', 'push', str(folder), '--yes'], handler) == 0
    expected = copy.deepcopy(bundle)
    expected['scoring']['files']['scenario/facts/task2.json'] = '{"task": 2}\r\n'
    assert [body['bundle'] for body in sent] == [expected]
    assert server_form(sent[0]['bundle']) == expected


@pytest.mark.parametrize('name', ['../../../../escape.json', '/escape.json', 'scenario//escape.json', 'unit.yaml'])
def test_pull_writes_nothing_for_a_unit_path_the_folder_cannot_hold(tmp_path, capsys, name):
    value = unit()
    value['files'][name] = '{}'
    parent = tmp_path / 'scenarios'
    assert pull(parent / 'pulled', export_handler(with_unit(value))) == core.INPUT
    assert f'scoring file {name!r} is not a safe relative path' in json.loads(capsys.readouterr().err)['detail']
    assert list(parent.iterdir()) == []
    assert not list(tmp_path.rglob('escape.json'))


def test_the_folder_reader_keeps_the_unit_rules_of_the_folder_form(tmp_path):
    folder = tmp_path / 'pack'
    shutil.copytree(SMOKE, folder)
    scoring = folder / 'scoring'
    # The seed ships its own unit; start from an empty scoring/ folder.
    shutil.rmtree(scoring)
    scoring.mkdir()
    with pytest.raises(core.OpsError, match='unit.yaml is missing'):
        scenario_bundles.read_folder(folder)
    (scoring / 'unit.yaml').write_text('version_label: queue_triage_v1\nrubric: r.json\nbinding: b.json\ntiers: null\n')
    (scoring / 'r.json').write_bytes(b'R')
    (scoring / 'b.json').write_bytes(b'B\r\n')
    assert scenario_bundles.read_folder(folder)['scoring'] == {
        'version_label': 'queue_triage_v1', 'rubric': 'r.json', 'binding': 'b.json', 'files': {'b.json': 'B\r\n', 'r.json': 'R'}}
    (scoring / 'b.json').write_bytes(b'\xff')
    with pytest.raises(core.OpsError, match='is not UTF-8 text'):
        scenario_bundles.read_folder(folder)
    (scoring / 'unit.yaml').write_text('version_label: queue_triage_v1\nfiles: {}\n')
    with pytest.raises(core.OpsError, match='must not hold files'):
        scenario_bundles.read_folder(folder)


def layout(bundle: dict, materials_dir: str, publish_template: str) -> dict:
    bundle['manifest'] = {**bundle['manifest'], 'materials_dir': materials_dir, 'publish_template': publish_template}
    return bundle


@pytest.mark.parametrize('names', [('scoring', 'publish.yaml'), ('Scoring', 'publish.yaml'), ('materials', 'SCORING')])
def test_a_bundle_without_a_unit_keeps_a_layout_named_scoring(tmp_path, names):
    bundle, folder = layout(without_unit(), *names), tmp_path / 'pulled'
    assert server_form(bundle) == bundle
    assert pull(folder, export_handler(bundle)) == 0
    assert scenario_bundles.read_folder(folder) == bundle
    assert pull(folder, export_handler(bundle)) == 0


@pytest.mark.parametrize('names', [('Scoring', 'publish.yaml'), ('materials', 'scoring')])
def test_a_unit_refuses_a_layout_named_scoring_on_the_server_pull_and_read(tmp_path, capsys, names):
    bundle, parent = layout(with_unit(), *names), tmp_path / 'scenarios'
    with pytest.raises(ValidationError, match='must not be scoring'):
        ScenarioBundle.model_validate(bundle)
    assert pull(parent / 'pulled', export_handler(bundle)) == core.INPUT
    assert 'must not be scoring' in json.loads(capsys.readouterr().err)['detail']
    assert list(parent.iterdir()) == []
    # A case-sensitive disk can hold Scoring/ beside scoring/unit.yaml; the reader refuses that unit too.
    root = tmp_path / 'case'
    (root / 'scoring').mkdir(parents=True)
    (root / 'scoring/unit.yaml').write_text('version_label: queue_triage_v1\n')
    with pytest.raises(core.OpsError, match='must not be scoring'):
        scoring_folder.read(root, None, names)


@pytest.mark.parametrize('link', ['scoring-folder', 'unit-yaml', 'unit-file', 'subfolder'])
def test_the_reader_refuses_a_symbolic_link_before_any_read(tmp_path, link):
    folder, outside = tmp_path / 'pulled', tmp_path / 'outside'
    assert pull(folder, export_handler(with_unit())) == 0
    scoring = folder / 'scoring'
    outside.mkdir()
    # A unit.yaml that does not parse proves that the link check runs before the reader opens a file.
    (scoring / 'unit.yaml').write_text('version_label: [\n')
    if link == 'scoring-folder':
        target = scoring
        scoring.rename(outside / 'scoring')
        scoring.symlink_to(outside / 'scoring')
    elif link == 'unit-yaml':
        target = scoring / 'unit.yaml'
        (outside / 'unit.yaml').write_text('version_label: queue_triage_v1\n')
        target.unlink()
        target.symlink_to(outside / 'unit.yaml')
    elif link == 'unit-file':
        target = scoring / 'scenario/secret.json'
        (outside / 'secret.json').write_text('outside text')
        target.symlink_to(outside / 'secret.json')
    else:
        target = scoring / 'scenario/facts'
        shutil.rmtree(target)
        (outside / 'facts').mkdir()
        (outside / 'facts/task1.json').write_text('outside text')
        target.symlink_to(outside / 'facts')
    with pytest.raises(core.OpsError) as caught:
        scenario_bundles.read_folder(folder)
    assert str(caught.value).startswith(f'{target} is a symbolic link;')


def test_the_reader_refuses_a_path_that_resolves_outside_the_scoring_folder(tmp_path, monkeypatch):
    folder = tmp_path / 'pulled'
    assert pull(folder, export_handler(with_unit())) == 0
    (tmp_path / 'secret.json').write_text('outside text')
    (folder / 'scoring/scenario/secret.json').symlink_to(tmp_path / 'secret.json')
    # A link that the is_symlink test does not see still fails the resolved-path test.
    monkeypatch.setattr(scoring_folder.Path, 'is_symlink', lambda self: False)
    with pytest.raises(core.OpsError, match='resolves outside'):
        scenario_bundles.read_folder(folder)


def test_the_reader_skips_a_hidden_editor_lock_link(tmp_path):
    bundle, folder = with_unit(), tmp_path / 'pulled'
    assert pull(folder, export_handler(bundle)) == 0
    # Emacs writes its lock as a dangling link named .#FILE; the reader never opens a hidden entry.
    (folder / 'scoring/scenario/.#rubric.json').symlink_to('operator@host.1234')
    assert scenario_bundles.read_folder(folder) == bundle
