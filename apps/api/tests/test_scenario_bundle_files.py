"""Bundle materials carry ``file``, their path under the attempt folder; titles may be display names."""
import copy
import json
import shutil
from pathlib import Path, PurePosixPath

import pytest
import yaml

from family_unit import bind_flow_config
from scenario_bundle_fixtures import (BUNDLES, SMOKE, bundle_library, import_bundle, imported, material, push,
                                      smoke_bundle)

__all__ = ['bundle_library']

# Real packs use display titles; manifest hints and pulls use the file names.
_DISPLAY_TITLES = {'escalation_queue': "inputs/Ana's escalation queue", 'refund_policy': 'inputs/Refund rules',
                   'decision_memo_template': 'templates/Decision memo'}


def _refused(response, message: str, label: str) -> None:
    assert response.status_code == 422, response.text
    assert response.json()['error_code'] == 'bundle_invalid'
    assert message in response.json()['detail'] and label in response.json()['detail'], response.json()['detail']


@pytest.mark.parametrize(('file', 'message'), [
    ('', 'material file must not be empty'),
    ('/templates/decision_memo.md', 'material file must be relative to the attempt folder'),
    ('templates\\decision_memo.md', 'material file must use "/" separators'),
    ('templates/../decision_memo.md', 'material file must not have empty, "." or ".." parts'),
    ('templates/./decision_memo.md', 'material file must not have empty, "." or ".." parts'),
    ('templates//decision_memo.md', 'material file must not have empty, "." or ".." parts'),
    ('templates/decision_memo.md.metadata.yaml', 'material file must not end with .metadata.yaml'),
])
def test_import_refuses_an_invalid_material_file(client, operator_headers, bundle_library, file, message):
    bundle = smoke_bundle()
    last = bundle['materials']['attempt_1'][-1]
    last['file'] = file
    _refused(import_bundle(client, operator_headers, bundle), message, f"materials/attempt_1/{last['id']}")


@pytest.mark.parametrize(('material_id', 'file'), [('hidden_ground_truth', '.DS_Store'),
                                                ('known_failure_cases', 'sources/.hidden.md')])
def test_import_refuses_a_hidden_file_part(client, operator_headers, bundle_library, material_id, file):
    bundle = smoke_bundle()
    material(bundle, material_id)['file'] = file
    # Keep file order valid, so only the hidden part is wrong.
    bundle['materials']['attempt_1'].sort(key=lambda item: PurePosixPath(item['file']).parts)
    _refused(import_bundle(client, operator_headers, bundle), 'material file must not have a part that starts with "."',
             f'materials/attempt_1/{material_id}')


def _with_files(bundle: dict, files: list[tuple[str, str]]) -> dict:
    """Add reviewer-material copies at ``files``, then put the list in file path order."""
    items = bundle['materials']['attempt_1']
    template = material(bundle, 'known_failure_cases')
    items.extend({**copy.deepcopy(template), 'id': material_id, 'file': file} for material_id, file in files)
    items.sort(key=lambda item: PurePosixPath(item['file']).parts)
    return bundle


@pytest.mark.parametrize(('files', 'message', 'material_id'), [
    ([('memo_upper', 'templates/DECISION_MEMO.md')],
     'material file templates/decision_memo.md collides with templates/DECISION_MEMO.md', 'decision_memo_template'),
    ([('plain', 'reviewer/a'), ('sidecar_upper', 'reviewer/a.METADATA.YAML')],
     'material file reviewer/a.METADATA.YAML collides with reviewer/a.metadata.yaml', 'sidecar_upper'),
    ([('cafe_nfd', 'reviewer/cafe\u0301.md'), ('cafe_nfc', 'reviewer/caf\u00e9.md')],
     'material file reviewer/caf\u00e9.md collides with reviewer/cafe\u0301.md', 'cafe_nfc'),
    ([('plain', 'reviewer/a'), ('child', 'reviewer/a/b.md')],
     'material file reviewer/a/b.md needs folder reviewer/a, but reviewer/a is a file', 'child'),
    ([('upper_child', 'reviewer/A/b.md'), ('plain', 'reviewer/a')],
     'material file reviewer/a is a folder of another material file', 'plain'),
    ([('upper_dir', 'Reviewer/a.md')],
     'material folder reviewer is also spelled Reviewer; use one spelling', 'hidden_ground_truth'),
])
def test_import_refuses_paths_a_pull_cannot_write_apart(client, operator_headers, bundle_library, files, message,
                                                        material_id):
    bundle = _with_files(smoke_bundle(), files)
    _refused(import_bundle(client, operator_headers, bundle), message, f'materials/attempt_1/{material_id}')


@pytest.mark.parametrize(('file', 'status'), [
    # 241 + len('.metadata.yaml') == 255 bytes, the APFS and ext4 name limit.
    ('reviewer/' + 'a' * 238 + '.md', 201), ('reviewer/' + 'a' * 239 + '.md', 422), ('d' * 256 + '/brief.md', 422)])
def test_import_limits_each_name_to_255_bytes_with_the_sidecar(client, operator_headers, bundle_library, file, status):
    response = import_bundle(client, operator_headers, _with_files(smoke_bundle(), [('long_name', file)]))
    if status == 201:
        assert response.status_code == 201, response.text
    else:
        _refused(response, 'material file parts must be at most 255 UTF-8 bytes', 'materials/attempt_1/long_name')


def test_pulled_files_reload_to_the_same_bundle(client, operator_headers, bundle_library, tmp_path):
    from scripts.curation_sync import load_material_groups

    bundle = _with_files(smoke_bundle(), [('long_name', 'reviewer/' + 'a' * 238 + '.md'),
                                          ('accented', 'reviewer/Caf\u00e9 notes/brief.md')])
    scenario_id = imported(client, operator_headers, copy.deepcopy(bundle))
    exported = client.get(f'{BUNDLES}/{scenario_id}/bundle', headers=operator_headers).json()['bundle']
    # Write each material and its sidecar as a pull does.
    for attempt, items in exported['materials'].items():
        for item in items:
            path = tmp_path / attempt / item['file']
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(item['content'].encode('utf-8'))
            Path(f'{path}.metadata.yaml').write_text(
                yaml.safe_dump({'id': item['id'], **item['metadata']}, sort_keys=False, allow_unicode=True),
                encoding='utf-8')
    reloaded = load_material_groups(tmp_path, include_file=True)
    assert reloaded == bundle['materials']
    response = push(client, operator_headers, scenario_id, {**exported, 'materials': reloaded})
    assert (response.status_code, response.json()['unchanged']) == (200, True), response.text


def test_import_and_push_refuse_materials_out_of_file_order(client, operator_headers, bundle_library):
    bundle = smoke_bundle()
    bundle['materials']['attempt_1'].reverse()
    message = 'materials/attempt_1 must be in file path order: templates/decision_memo.md comes after templates/manager_email.md'
    _refused(import_bundle(client, operator_headers, bundle), message, 'materials/attempt_1/')
    scenario_id = imported(client, operator_headers, key='import-ordered')
    _refused(push(client, operator_headers, scenario_id, bundle), message, 'materials/attempt_1/')


def test_bundle_material_requires_a_file(client, operator_headers, bundle_library):
    bundle = smoke_bundle()
    del bundle['materials']['attempt_1'][0]['file']
    response = import_bundle(client, operator_headers, bundle)
    assert (response.status_code, response.json()['error_code']) == (422, 'validation_error'), response.text


def test_manifest_hints_match_file_names_not_titles(client, operator_headers, bundle_library):
    bundle = smoke_bundle()
    for item in bundle['materials']['attempt_1']:
        if item['id'] in _DISPLAY_TITLES:
            item['title'] = item['metadata']['path'] = _DISPLAY_TITLES[item['id']]
    # The unit's facts sheets name the display titles.
    bundle['manifest']['flow_config'], bundle['scoring'] = bind_flow_config(
        bundle['manifest']['flow_config'], [bundle['materials']['attempt_1']])
    assert sum(item['title'] != item['file'] for item in bundle['materials']['attempt_1']) == 3
    response = import_bundle(client, operator_headers, bundle)
    assert response.status_code == 201, response.text


def _curation_payloads(materials_dir) -> list[dict]:
    from scripts.curation_sync import curate_family

    sent = []

    class _Client:
        def get(self, path, *, step):
            return {'status': 'generated', 'flow_config': {'attempts': [{'key': 'attempt_1', 'source_pack_id': 'pack-1'}]}}

        def patch(self, path, *, step, json_payload):
            sent.append(json_payload)
            return {}

        def post(self, path, **_kwargs):
            return {}

    curate_family(family_id='family-1', materials_dir=materials_dir, client=_Client(), review_note='Test review.',
                  validate=False)
    return sent


def test_curation_payload_has_no_file():
    from scripts.curation_sync import load_material_groups

    sent = _curation_payloads(SMOKE / 'materials')
    assert [list(item) for item in sent[0]['materials']] == [['id', 'title', 'content', 'metadata']] * 7
    with_file = load_material_groups(SMOKE / 'materials', include_file=True)['attempt_1']
    assert [{k: v for k, v in item.items() if k != 'file'} for item in with_file] == sent[0]['materials']


@pytest.mark.parametrize('hidden', ['.DS_Store', 'attempt_1/.DS_Store', 'attempt_1/inputs/._queue.csv',
                                    'attempt_1/inputs/.drafts/queue.csv'])
def test_loader_and_curation_skip_hidden_files(tmp_path, hidden):
    from scripts.curation_sync import load_material_groups

    pack = tmp_path / 'materials'
    shutil.copytree(SMOKE / 'materials', pack)
    (pack / hidden).parent.mkdir(parents=True, exist_ok=True)
    (pack / hidden).write_bytes(b'\x00\x00\x00\x01Bud1')
    if hidden.endswith('/queue.csv'):
        # A hidden folder with a full content and metadata pair.
        shutil.copy(pack / 'attempt_1/inputs/queue.csv.metadata.yaml', pack / f'{hidden}.metadata.yaml')
    assert load_material_groups(pack, include_file=True) == load_material_groups(SMOKE / 'materials', include_file=True)
    assert json.dumps(_curation_payloads(pack)) == json.dumps(_curation_payloads(SMOKE / 'materials'))


def test_real_shaped_pack_with_display_titles_imports_and_round_trips(client, operator_headers, bundle_library, tmp_path):
    from scripts.curation_sync import load_material_groups

    pack = tmp_path / 'pack'
    shutil.copytree(SMOKE, pack)
    for sidecar in (pack / 'materials').rglob('*.metadata.yaml'):
        metadata = yaml.safe_load(sidecar.read_text(encoding='utf-8'))
        if metadata['id'] in _DISPLAY_TITLES:
            metadata['path'] = _DISPLAY_TITLES[metadata['id']]
            sidecar.write_text(yaml.safe_dump(metadata, sort_keys=False), encoding='utf-8')
    materials = load_material_groups(pack / 'materials', include_file=True)
    assert [(item['file'], item['title']) for item in materials['attempt_1']] == [
        ('inputs/queue.csv', "inputs/Ana's escalation queue"), ('inputs/refund_policy.md', 'inputs/Refund rules'),
        ('policy/ai_use_policy.md', 'policy/ai_use_policy.md'),
        ('reviewer/hidden_ground_truth.md', 'reviewer/hidden_ground_truth.md'),
        ('reviewer/known_failure_cases.md', 'reviewer/known_failure_cases.md'),
        ('templates/decision_memo.md', 'templates/Decision memo'),
        ('templates/manager_email.md', 'templates/manager_email.md')]
    manifest = yaml.safe_load((pack / 'manifest.yaml').read_text(encoding='utf-8'))
    # The unit names the display titles as its sources.
    manifest['flow_config'], scoring = bind_flow_config(manifest['flow_config'], [materials['attempt_1']])
    bundle = {'manifest': manifest, 'publish': yaml.safe_load((pack / 'publish.yaml').read_text(encoding='utf-8')),
              'materials': materials, 'scoring': scoring}
    scenario_id = imported(client, operator_headers, copy.deepcopy(bundle))
    exported = client.get(f'{BUNDLES}/{scenario_id}/bundle', headers=operator_headers).json()['bundle']
    assert exported == bundle
