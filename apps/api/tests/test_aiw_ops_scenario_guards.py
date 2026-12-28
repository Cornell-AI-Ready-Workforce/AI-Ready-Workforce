import errno
import json
import os
import shutil
import stat

import httpx
import pytest

from scripts import aiw_ops  # noqa: F401  (puts the CLI modules on sys.path)
from aiw_ops_lib import core
from scenario_bundle_fixtures import SMOKE, bundle_library, imported, revisions, smoke_bundle
from test_aiw_ops_scenarios import LOCAL, STATE, edit_queue, export_handler, ops, snapshot, state
from test_aiw_ops_script import SCENARIO_ID, cli, config_dir, keychain

__all__ = ['bundle_library', 'config_dir', 'keychain', 'ops']


def pull_argv(folder):
    return ['scenarios', 'pull', SCENARIO_ID, '--dir', str(folder)]


def edited_bundle():
    bundle = smoke_bundle()
    queue = bundle['materials']['attempt_1'][0]
    queue['content'] = queue['content'].replace('CS-10', 'CS-99')
    return bundle


def test_push_refuses_a_state_id_that_is_not_a_uuid(tmp_path, capsys):
    folder = tmp_path / 'pack'
    shutil.copytree(SMOKE, folder)
    crafted = f'../task-families/{SCENARIO_ID}/retire?x='
    (folder / STATE).write_text(json.dumps(
        {'scenario_id': crafted, 'version': 1, 'digest': 'd' * 64, 'local_digest': 'd' * 64, 'origin': LOCAL}))
    seen = []

    def handler(request):
        return httpx.Response(200, json={'items': [{'version': 1, 'digest': 'd' * 64}], 'scenario_id': SCENARIO_ID,
                                         'unchanged': True, 'version': 1})

    assert cli(['scenarios', 'push', str(folder)], handler, seen) == core.INPUT
    assert 'is not a pull state' in json.loads(capsys.readouterr().err)['detail']
    assert seen == []


def test_push_refuses_a_state_that_names_another_scenario(ops, client, operator_headers, tmp_path):
    first = imported(client, operator_headers)
    other = imported(client, operator_headers, edited_bundle(), slug='bundle-other', key='import-2')
    folder = tmp_path / 'pulled'
    assert ops('scenarios', 'pull', first, '--dir', folder)[0] == 0
    (folder / STATE).write_text(json.dumps({**state(folder), 'scenario_id': other}))

    code, result, error = ops('scenarios', 'push', folder, '--yes')
    assert code == core.INPUT, result
    assert f'does not match version 1 of scenario {other}' in error['detail']
    assert [row.version for row in revisions(other)] == [1]


def test_the_push_plan_names_the_scenario_that_the_state_id_names(ops, client, operator_headers, tmp_path):
    first = imported(client, operator_headers)
    other = imported(client, operator_headers, slug='bundle-other', key='import-2')
    folder = tmp_path / 'pulled'
    assert ops('scenarios', 'pull', first, '--dir', folder)[0] == 0
    edit_queue(folder, 'CS-12')
    # Identical baselines pass the digest check; the plan shows the owner which scenario changes.
    (folder / STATE).write_text(json.dumps({**state(folder), 'scenario_id': other}))

    code, envelope, _ = ops('scenarios', 'push', folder)
    assert code == core.CONFIRM
    plan = envelope['changes']
    assert (plan['scenario_id'], plan['slug']) == (other, 'bundle-other') and plan['name']


def test_pull_refuses_when_the_folder_changes_during_the_download(tmp_path, capsys):
    parent = tmp_path / 'scenarios'
    folder = parent / 'pulled'
    assert cli(pull_argv(folder), export_handler(smoke_bundle())) == 0
    serve = export_handler(edited_bundle(), version=2)

    def edit_during_download(request):
        if request.url.path.endswith('/bundle'):
            edit_queue(folder, 'CS-12')
        return serve(request)

    capsys.readouterr()
    assert cli(pull_argv(folder), edit_during_download) == core.INPUT
    assert 'has local changes' in json.loads(capsys.readouterr().err)['detail']
    assert 'CS-12' in (folder / 'materials/attempt_1/inputs/queue.csv').read_text()
    assert state(folder)['version'] == 1
    assert list(parent.iterdir()) == [folder]


@pytest.mark.parametrize('failing', [{1}, {2}, {2, 3}], ids=['move_aside', 'install', 'install_and_restore'])
def test_a_failed_swap_keeps_the_original_folder(tmp_path, capsys, monkeypatch, failing):
    parent = tmp_path / 'scenarios'
    folder = parent / 'pulled'
    assert cli(pull_argv(folder), export_handler(smoke_bundle())) == 0
    before = {path.relative_to(folder): data for path, data in snapshot(folder).items()}
    rename, targets = os.rename, []

    def failing_rename(source, target):
        targets.append(target)
        # Call 1 moves the original aside, call 2 installs the new folder, call 3 puts the original back.
        if len(targets) in failing:
            raise OSError(errno.EACCES, 'Permission denied')
        rename(source, target)

    monkeypatch.setattr(os, 'rename', failing_rename)
    capsys.readouterr()
    assert cli(pull_argv(folder), export_handler(edited_bundle(), version=2)) == core.GENERAL
    error = json.loads(capsys.readouterr().err)
    kept = targets[0] if failing == {2, 3} else folder
    assert {path.relative_to(kept): data for path, data in snapshot(kept).items()} == before
    if failing != {2, 3}:
        assert 'the folder is unchanged' in error['detail']
        assert list(parent.iterdir()) == [folder]
    else:
        assert str(kept) in error['detail'] and str(kept) in error['remediation']
        assert not folder.exists()


@pytest.mark.parametrize('name', ['manifest.yaml', 'materials/attempt_1/inputs/queue.csv.metadata.yaml'])
def test_a_yaml_error_names_the_place_but_not_the_text(tmp_path, capsys, name):
    folder = tmp_path / 'pack'
    shutil.copytree(SMOKE, folder)
    with (folder / name).open('a') as handle:
        handle.write('reviewer_notes: *PRIVATE_REVIEWER_ANSWER\n')
    seen = []

    assert cli(['scenarios', 'import', str(folder), '--slug', 'cli-smoke', '--available-to', 'all'],
               lambda request: httpx.Response(500), seen) == core.INPUT
    error = json.loads(capsys.readouterr().err)
    assert f'{folder / name}' in error['detail'] and ' at line ' in error['detail']
    assert 'PRIVATE_REVIEWER_ANSWER' not in json.dumps(error)
    assert seen == []


@pytest.mark.parametrize('name,key', [('manifest.yaml', 'name'), ('publish.yaml', 'approver_note'),
                                      ('materials/attempt_1/inputs/queue.csv.metadata.yaml', 'path')])
@pytest.mark.parametrize('action', ['check', 'import'])
def test_a_repeated_yaml_key_names_the_file_and_the_key(tmp_path, capsys, name, key, action):
    folder = tmp_path / 'pack'
    shutil.copytree(SMOKE, folder)
    with (folder / name).open('a') as handle:
        handle.write(f'{key}: PRIVATE_SECOND_VALUE\n')
    seen = []

    argv = ['scenarios', action, str(folder)] + (['--slug', 'cli-smoke', '--available-to', 'all'] if action == 'import' else [])
    assert cli(argv, lambda request: httpx.Response(500), seen) == core.INPUT
    error = json.loads(capsys.readouterr().err)
    assert all(part in error['detail'] for part in (str(folder / name), 'is not valid YAML', ' at line '))
    assert error['detail'].endswith(f": duplicate key '{key}'.")
    assert 'PRIVATE_SECOND_VALUE' not in json.dumps(error)
    assert seen == []


def test_pull_creates_missing_parent_folders_as_private(tmp_path):
    tmp_path.chmod(0o755)
    folder = tmp_path / 'new' / 'deeper' / 'pulled'
    umask = os.umask(0o022)
    try:
        assert cli(pull_argv(folder), export_handler(smoke_bundle())) == 0
    finally:
        os.umask(umask)
    modes = [stat.S_IMODE(path.stat().st_mode) for path in (tmp_path, folder.parent.parent, folder.parent, folder)]
    assert modes == [0o755, 0o700, 0o700, 0o700]
