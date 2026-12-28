"""A tracked scenario folder keeps its local bytes through pull, import and push."""
import json
import re
import shutil

import httpx
import pytest

from scripts import aiw_ops  # noqa: F401  (puts aiw_ops_lib on the import path)
from aiw_ops_lib import core, scenario_bundles
from scenario_bundle_fixtures import SMOKE, bundle_library, imported, material, revisions, smoke_bundle
from test_aiw_ops_scenarios import edit_queue, export_handler, ops, state
from test_aiw_ops_script import SCENARIO_ID, cli, config_dir, keychain

__all__ = ['bundle_library', 'config_dir', 'keychain', 'ops']


def test_pull_after_lossy_push_protects_the_authored_html(ops, client, operator_headers, tmp_path):
    scenario_id = imported(client, operator_headers)
    folder = tmp_path / 'pulled'
    pull = ('scenarios', 'pull', scenario_id, '--dir', folder)
    assert ops(*pull)[0] == 0
    memo = folder / 'materials/attempt_1/templates/decision_memo.md'
    edited = memo.read_bytes() + b'\n'
    memo.write_bytes(edited)
    edit_queue(folder, 'CS-12')

    code, pushed, error = ops('scenarios', 'push', folder, '--yes')
    assert code == 0, error
    assert pushed['version'] == 2
    code, _, error = ops(*pull)
    assert code == core.INPUT
    assert 'local changes' in error['detail']
    assert memo.read_bytes() == edited


def test_pull_twice_after_api_import_keeps_the_submitted_html(ops, client, operator_headers, tmp_path):
    bundle = smoke_bundle()
    memo = material(bundle, 'decision_memo_template')
    memo['content'] += '\n'
    scenario_id = imported(client, operator_headers, bundle)
    folder = tmp_path / 'pulled'
    for _ in range(2):
        code, _, error = ops('scenarios', 'pull', scenario_id, '--dir', folder)
        assert code == 0, error
        assert (folder / 'materials/attempt_1' / memo['file']).read_text() == memo['content']
    code, pushed, error = ops('scenarios', 'push', folder, '--yes')
    assert code == 0, error
    assert pushed['unchanged']
    assert [row.version for row in revisions(scenario_id)] == [1]


def test_push_sends_untouched_import_verbatim_with_expected_version(tmp_path):
    bundle = smoke_bundle()
    material(bundle, 'decision_memo_template')['content'] += '\n'
    folder = tmp_path / 'pulled'
    assert cli(['scenarios', 'pull', SCENARIO_ID, '--dir', str(folder)], export_handler(bundle)) == 0

    def handler(request):
        if request.url.path.endswith('/revisions'):
            return httpx.Response(200, json={'items': [state(folder)]})
        assert json.loads(request.content) == {'expected_version': 1, 'bundle': bundle, 'dry_run': False}
        return httpx.Response(200, json={'scenario_id': SCENARIO_ID, 'unchanged': True, 'version': 1})

    assert cli(['scenarios', 'push', str(folder), '--yes'], handler) == 0


@pytest.mark.parametrize('relative', ['manifest.yaml', 'publish.yaml', 'materials', 'materials/attempt_1/inputs',
                                      'materials/attempt_1/inputs/queue.csv',
                                      'materials/attempt_1/inputs/queue.csv.metadata.yaml'])
def test_folder_readers_refuse_external_links(tmp_path, relative):
    from scripts.curation_sync import load_material_groups

    folder = shutil.copytree(SMOKE, tmp_path / 'bundle')
    path = folder / relative
    outside = path.rename(tmp_path / path.name)
    path.symlink_to(outside)
    if relative.startswith('materials'):
        with pytest.raises(ValueError, match='symbolic link'):
            load_material_groups(folder / 'materials')
    with pytest.raises(core.OpsError, match='symbolic link'):
        scenario_bundles.read_folder(folder)


@pytest.mark.parametrize('comment,revision', [
    ('html', False), ('yaml', False), ('html', True), ('yaml', True), (None, True),
])
def test_push_only_advances_the_baseline_for_reproducible_files(tmp_path, comment, revision, capsys):
    folder = tmp_path / 'pulled'
    pull = ['scenarios', 'pull', SCENARIO_ID, '--dir', str(folder)]
    original = smoke_bundle()
    assert cli(pull, export_handler(original)) == 0
    previous = state(folder)
    if comment == 'html':
        path = folder / 'materials/attempt_1/templates/decision_memo.md'
        path.write_text(path.read_text() + '<!-- local note -->')
    elif comment == 'yaml':
        path = folder / 'manifest.yaml'
        path.write_text(path.read_text() + '# local note\n')
    if revision:
        edit_queue(folder, 'CS-12')
    stored = scenario_bundles.read_folder(folder)
    assert (stored != original) == revision
    if comment:
        edited = path.read_bytes()
        assert b'local note' not in scenario_bundles.canonical(stored)

    def handler(request):
        if request.url.path.endswith('/revisions'):
            return httpx.Response(200, json={'items': [previous]})
        assert json.loads(request.content)['bundle'] == stored
        return httpx.Response(200, json={'scenario_id': SCENARIO_ID, 'unchanged': not revision,
                                         'version': 2 if revision else 1, 'digest': scenario_bundles.digest(stored)})

    assert cli(['scenarios', 'push', str(folder), '--yes'], handler) == 0
    current = state(folder)
    assert current['digest'] == scenario_bundles.digest(stored)
    assert current['version'] == (2 if revision else 1)
    if comment:
        assert current['local_digest'] == previous['local_digest']
        assert cli(pull, export_handler(stored, current['version'])) == core.INPUT
        assert 'local changes' in capsys.readouterr().err
        assert path.read_bytes() == edited
    else:
        assert current['local_digest'] == current['digest']
        assert cli(pull, export_handler(stored, current['version'])) == 0


def test_unchanged_push_cannot_advance_an_older_local_baseline(tmp_path):
    folder = tmp_path / 'pulled'
    bundle = smoke_bundle()
    pull = ['scenarios', 'pull', SCENARIO_ID, '--dir', str(folder)]
    assert cli(pull, export_handler(bundle)) == 0
    previous = state(folder)
    # After a lossy revision, even a folder edited back to the server copy needs a new baseline.
    edit_queue(folder, 'CS-12')
    stored = scenario_bundles.read_folder(folder)
    tracked = {**previous, 'version': 2, 'digest': scenario_bundles.digest(stored)}
    (folder / scenario_bundles.STATE).write_text(json.dumps(tracked))

    def handler(request):
        if request.url.path.endswith('/revisions'):
            return httpx.Response(200, json={'items': [tracked]})
        assert json.loads(request.content)['bundle'] == stored
        return httpx.Response(200, json={**tracked, 'unchanged': True})

    assert cli(['scenarios', 'push', str(folder), '--yes'], handler) == 0
    assert state(folder) == tracked
    assert cli(pull, export_handler(stored, 2)) == core.INPUT


def test_import_cannot_authorize_overwriting_unstored_bytes(tmp_path):
    folder = shutil.copytree(SMOKE, tmp_path / 'bundle')
    memo = folder / 'materials/attempt_1/templates/decision_memo.md'
    memo.write_text(memo.read_text() + '<!-- local note -->')
    stored = scenario_bundles.read_folder(folder)

    def handler(request):
        assert json.loads(request.content)['bundle'] == stored
        return httpx.Response(201, json={'scenario_id': SCENARIO_ID, 'version': 1,
                                         'digest': scenario_bundles.digest(stored)})

    assert cli(['scenarios', 'import', str(folder), '--slug', 'cli-smoke', '--available-to', 'all', '--yes'], handler) == 0
    assert state(folder)['local_digest'] == scenario_bundles.digest(stored)
    assert cli(['scenarios', 'pull', SCENARIO_ID, '--dir', str(folder)], export_handler(stored)) == core.INPUT
    assert memo.read_text().endswith('<!-- local note -->')


def test_curation_command_refuses_link_before_mutation(tmp_path, monkeypatch, capsys):
    from unittest.mock import Mock

    from scripts import curation_sync

    link = tmp_path / 'materials'
    link.symlink_to(SMOKE / 'materials')
    client = Mock()
    client.get.return_value = {'status': 'generated', 'flow_config': {
        'attempts': [{'key': 'attempt_1', 'source_pack_id': 'pack'}]}}
    monkeypatch.setattr(curation_sync, 'client_from_args', lambda args: client)
    monkeypatch.setattr('sys.argv', ['curate-sync', '--dir', str(link), '--family', 'family'])
    code = curation_sync.main()
    client.patch.assert_not_called()
    client.post.assert_not_called()
    assert code and 'symbolic link' in capsys.readouterr().err


def test_authored_command_refuses_link_before_mutation(tmp_path, monkeypatch, capsys):
    from scripts import import_authored_assessment

    link = tmp_path / 'manifest.yaml'
    link.symlink_to(SMOKE / 'manifest.yaml')
    requests = []

    def record(request):
        requests.append(request.method)
        return httpx.Response(201, json={'scenario_id': SCENARIO_ID})

    client = httpx.Client(base_url='http://test', transport=httpx.MockTransport(record))
    monkeypatch.setattr(httpx, 'Client', lambda **kwargs: client)
    monkeypatch.setenv('AIW_OPERATOR_TOKEN', 'test')
    monkeypatch.setattr('sys.argv', ['import', '--manifest', str(link), '--available-to', 'all'])
    code = import_authored_assessment.main()
    assert requests == []
    assert code and 'symbolic link' in capsys.readouterr().err


def test_pin_atomically_restores_read_only_binding(tmp_path, monkeypatch):
    import os

    from test_aiw_ops_scenario_pin import pin
    from test_aiw_ops_scenarios import snapshot

    folder = shutil.copytree(SMOKE, tmp_path / 'bundle')
    facts = folder / 'scoring/scenario/generator_smoke-facts-task1.json'
    facts.write_text(facts.read_text() + '\n')
    binding = folder / 'scoring/scenario/generator_smoke-binding.json'
    binding.chmod(0o444)
    before = snapshot(folder)
    replace = os.replace
    installed = []

    def fail_manifest(source, target):
        if target == folder / 'manifest.yaml':
            raise OSError(5, 'write failed')
        replace(source, target)
        installed.append(target)

    monkeypatch.setattr(os, 'replace', fail_manifest)
    assert pin(folder) == core.INPUT
    assert snapshot(folder) == before
    assert installed == [binding, binding]
    assert binding.stat().st_mode & 0o777 == 0o444


@pytest.mark.parametrize('name', ['manifest.yaml', 'publish.yaml'])
def test_pull_keeps_a_file_with_reordered_keys(ops, client, operator_headers, tmp_path, name):
    scenario_id = imported(client, operator_headers)
    folder = tmp_path / 'pulled'
    pull = ('scenarios', 'pull', scenario_id, '--dir', folder)
    assert ops(*pull)[0] == 0
    path = folder / name
    entries = re.split(r'(?m)^(?=\w)', path.read_text(encoding='utf-8'))[1:]
    reordered = ''.join(reversed(entries)).encode()
    assert reordered != path.read_bytes()
    path.write_bytes(reordered)
    code, _, error = ops(*pull)
    assert code == core.INPUT
    assert 'local changes' in error['detail']
    assert path.read_bytes() == reordered
