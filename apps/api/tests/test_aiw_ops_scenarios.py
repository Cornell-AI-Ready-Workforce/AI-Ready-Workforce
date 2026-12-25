import json
import shutil
import stat
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath

import httpx
import pytest
import yaml

from scripts import aiw_ops
from aiw_ops_lib import core, scenario_bundles
from scenario_bundle_fixtures import SMOKE, bundle_library, imported, material, revisions, smoke_bundle
from test_aiw_ops_script import SCENARIO_ID, app_factory, catalog, cli, config_dir, keychain

__all__ = ['bundle_library', 'config_dir', 'keychain']

BASE = scenario_bundles.BASE
STATE = scenario_bundles.STATE
LOCAL = 'http://127.0.0.1:8881'


@pytest.fixture
def ops(client, operator_headers, bundle_library, capsys):
    """Run the CLI against the real API app with the operator's token."""
    token = operator_headers['Authorization'].removeprefix('Bearer ')
    core.save_token('local', LOCAL, 'operator@cornell.edu', {
        'access_token': token, 'expires_at': (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()})

    def run(*argv):
        code = aiw_ops.main(['--env', 'local', '--format', 'json', *map(str, argv)], client_factory=app_factory(client))
        out, err = capsys.readouterr()
        return code, json.loads(out) if out.strip() else None, json.loads(err.splitlines()[-1]) if err.strip() else None
    return run


def state(folder) -> dict:
    return json.loads((folder / STATE).read_text())


def edit_queue(folder, text):
    queue = folder / 'materials/attempt_1/inputs/queue.csv'
    queue.write_text(queue.read_text().replace('CS-10', text))


def export_handler(bundle, version=1):
    body = {'scenario_id': SCENARIO_ID, 'version': version, 'digest': scenario_bundles.digest(bundle),
            'actor_subject': 'operator@cornell.edu', 'created_at': '2026-11-03T00:00:00Z',
            'reverted_from_version': None, 'bundle': bundle}

    def handler(request):
        if request.url.path == f'{BASE}/{SCENARIO_ID}/bundle':
            return httpx.Response(200, json=body)
        return catalog(request)
    return handler


def snapshot(folder) -> dict:
    return {path: path.read_bytes() for path in folder.rglob('*') if path.is_file()}


@pytest.mark.parametrize('published', [True, False], ids=['published', 'draft'])
def test_pull_then_push_of_the_unchanged_folder_writes_no_revision(ops, client, operator_headers, tmp_path, published):
    scenario_id = imported(client, operator_headers, smoke_bundle(published=published))
    folder = tmp_path / 'pulled'

    code, pulled, _ = ops('scenarios', 'pull', scenario_id, '--dir', folder)
    assert code == 0, pulled
    assert state(folder) == {'scenario_id': scenario_id, 'version': 1, 'digest': pulled['digest'], 'origin': LOCAL}
    assert (folder / 'publish.yaml').exists() == published
    assert scenario_bundles.read_folder(folder) == smoke_bundle(published=published)
    for path in [folder, *folder.rglob('*')]:
        assert stat.S_IMODE(path.stat().st_mode) == (0o700 if path.is_dir() else 0o600), path
    pulled_state = (folder / STATE).read_text()

    for confirm in ([], ['--yes']):
        code, result, _ = ops('scenarios', 'push', folder, *confirm)
        assert (code, result['unchanged'], result['version']) == (0, True, 1), result
    assert [row.version for row in revisions(scenario_id)] == [1]
    assert (folder / STATE).read_text() == pulled_state


def test_finder_files_do_not_break_pull_push_or_a_re_pull(ops, client, operator_headers, tmp_path):
    scenario_id = imported(client, operator_headers)
    fresh = tmp_path / 'fresh'
    fresh.mkdir()
    (fresh / '.DS_Store').write_bytes(b'finder')
    assert ops('scenarios', 'pull', scenario_id, '--dir', fresh)[0] == 0
    for where in ('', 'materials', 'materials/attempt_1', 'materials/attempt_1/inputs'):
        (fresh / where / '.DS_Store').write_bytes(b'finder')

    for confirm in ([], ['--yes']):
        code, result, _ = ops('scenarios', 'push', fresh, *confirm)
        assert (code, result['unchanged'], result['version']) == (0, True, 1), result
    code, pulled, _ = ops('scenarios', 'pull', scenario_id, '--dir', fresh)
    assert (code, pulled['version']) == (0, 1), pulled
    assert scenario_bundles.read_folder(fresh) == smoke_bundle()
    assert [row.version for row in revisions(scenario_id)] == [1]


def test_import_plans_then_imports_the_pack_folder_and_replays_by_key(ops, tmp_path):
    folder = tmp_path / 'pack'
    shutil.copytree(SMOKE, folder)
    argv = ('scenarios', 'import', folder, '--slug', 'cli-smoke', '--available-to', 'all')

    code, envelope, _ = ops(*argv)
    assert code == core.CONFIRM
    plan = envelope['changes']
    assert (plan['slug'], plan['availability'], plan['status'], plan['materials'], plan['replays']) == (
        'cli-smoke', 'all', 'published', {'attempt_1': 7}, None)
    assert not (folder / STATE).exists()

    code, result, _ = ops(*argv, '--yes')
    assert (code, result['version'], result['replayed']) == (0, 1, False), result
    assert result['digest'] == plan['digest'] == scenario_bundles.digest(scenario_bundles.read_folder(folder))
    assert state(folder) == {'scenario_id': result['scenario_id'], 'version': 1, 'digest': plan['digest'], 'origin': LOCAL}

    (folder / STATE).unlink()
    code, envelope, _ = ops(*argv)
    assert (code, envelope['changes']['replays']) == (core.CONFIRM, result['scenario_id'])
    code, replay, _ = ops(*argv, '--yes')
    assert (code, replay['scenario_id'], replay['replayed']) == (0, result['scenario_id'], True)
    assert [row.version for row in revisions(result['scenario_id'])] == [1]


def test_import_retries_send_the_same_idempotency_key(tmp_path, capsys):
    folder = tmp_path / 'pack'
    shutil.copytree(SMOKE, folder)
    sent, planned, statuses = [], [], iter([503, 201])
    result = {'scenario_id': SCENARIO_ID, 'slug': 'cli-smoke', 'status': 'published', 'version': 1, 'digest': 'd' * 64}

    def handler(request):
        if request.url.path == f'{BASE}/import':
            dry_run = json.loads(request.content)['dry_run']
            (planned if dry_run else sent).append(request.headers['Idempotency-Key'])
            if dry_run:
                return httpx.Response(200, json={**result, 'scenario_id': None, 'dry_run': True})
            return httpx.Response(next(statuses), json={**result, 'dry_run': False})
        return catalog(request)

    def plan(slug, root=folder):
        assert cli(['scenarios', 'import', str(root), '--slug', slug, '--available-to', 'all'], handler) == core.CONFIRM
        key = json.loads(capsys.readouterr().out)['changes']['idempotency_key']
        assert planned[-1] == key
        return key

    key = plan('cli-smoke')
    assert plan('cli-other') != key
    edited = tmp_path / 'edited'
    shutil.copytree(SMOKE, edited)
    edit_queue(edited, 'CS-12')
    assert plan('cli-smoke', edited) != key
    argv = ['scenarios', 'import', str(folder), '--slug', 'cli-smoke', '--available-to', 'all', '--yes']
    assert cli(argv, handler) == core.GENERAL
    assert not (folder / STATE).exists()
    assert cli(argv, handler) == 0
    assert sent == [key, key]
    assert state(folder)['scenario_id'] == SCENARIO_ID


def test_push_prints_the_plan_then_applies_with_yes(ops, client, operator_headers, tmp_path):
    scenario_id = imported(client, operator_headers)
    folder = tmp_path / 'pulled'
    assert ops('scenarios', 'pull', scenario_id, '--dir', folder)[0] == 0
    edit_queue(folder, 'CS-12')
    pulled_state = (folder / STATE).read_text()

    code, envelope, _ = ops('scenarios', 'push', folder)
    assert code == core.CONFIRM
    plan = envelope['changes']
    assert (plan['operation'], plan['from_version'], plan['version']) == ('push-scenario-bundle', 1, 2)
    assert plan['diff'] == [{'section': 'materials', 'path': 'attempt_1/escalation_queue', 'change': 'changed'}]
    assert 'CS-12' not in json.dumps(envelope)
    assert envelope['confirm_command'].endswith(f'scenarios push {folder} --yes')
    assert (folder / STATE).read_text() == pulled_state
    assert [row.version for row in revisions(scenario_id)] == [1]

    outside = tmp_path / 'outside.txt'
    outside.write_text('keep')
    (folder / f'{STATE}.tmp').symlink_to(outside)
    code, applied, _ = ops('scenarios', 'push', folder, '--yes')
    assert (code, applied['applied'], applied['version']) == (0, True, 2), applied
    assert outside.read_text() == 'keep' and not (folder / STATE).is_symlink()
    assert stat.S_IMODE((folder / STATE).stat().st_mode) == 0o600
    assert state(folder)['version'] == 2
    assert state(folder)['digest'] == applied['digest'] == scenario_bundles.digest(scenario_bundles.read_folder(folder))
    code, rows, _ = ops('scenarios', 'revisions', scenario_id)
    assert [(row['version'], row['digest'], row['reverted_from']) for row in rows][1] == (2, applied['digest'][:12], None)


def test_push_shows_the_server_refusal_of_a_colliding_path(ops, client, operator_headers, tmp_path, monkeypatch):
    scenario_id = imported(client, operator_headers)
    folder = tmp_path / 'pulled'
    assert ops('scenarios', 'pull', scenario_id, '--dir', folder)[0] == 0
    pulled_state = (folder / STATE).read_text()
    read, twins = scenario_bundles.read_folder, []

    def case_sensitive_disk(root):
        # A Linux disk can hold two names that differ only in case; a macOS disk cannot.
        bundle = read(root)
        items = bundle['materials']['attempt_1']
        memo = PurePosixPath(items[-2]['file'])
        twins.append({**items[-2], 'id': 'twin', 'file': str(memo.with_name(memo.name.upper()))})
        items.insert(-2, twins[0])
        return bundle
    monkeypatch.setattr(scenario_bundles, 'read_folder', case_sensitive_disk)

    code, result, error = ops('scenarios', 'push', folder)
    assert code == core.INPUT, result
    assert (error['status'], error['error_code']) == (422, 'bundle_invalid')
    assert f"collides with {twins[0]['file']}" in error['detail']
    assert max(twins[0]['content'].splitlines(), key=len) not in json.dumps(error)
    assert (folder / STATE).read_text() == pulled_state
    assert [row.version for row in revisions(scenario_id)] == [1]


def test_a_stale_folder_is_refused_with_a_pull_again_step(ops, client, operator_headers, tmp_path):
    scenario_id = imported(client, operator_headers)
    first, second = tmp_path / 'first', tmp_path / 'second'
    for folder in (first, second):
        assert ops('scenarios', 'pull', scenario_id, '--dir', folder)[0] == 0
    edit_queue(first, 'CS-12')
    assert ops('scenarios', 'push', first, '--yes')[0] == 0
    edit_queue(second, 'CS-13')
    second_state = (second / STATE).read_text()

    code, result, error = ops('scenarios', 'push', second, '--yes')
    assert code == core.GENERAL, result
    assert (error['status'], error['error_code']) == (409, 'stale_version')
    assert f'scenarios pull {scenario_id} --dir NEW_DIR' in error.get('remediation', '')
    assert (second / STATE).read_text() == second_state
    assert [row.version for row in revisions(scenario_id)] == [1, 2]


def test_push_refuses_a_folder_from_another_origin(tmp_path, monkeypatch, capsys):
    folder = tmp_path / 'pack'
    shutil.copytree(SMOKE, folder)
    (folder / STATE).write_text(json.dumps({'scenario_id': SCENARIO_ID, 'version': 1, 'digest': 'd' * 64, 'origin': LOCAL}))
    monkeypatch.setenv('AIW_OPS_BASE_URL', 'https://staging.example')
    seen = []

    def handler(request):
        return httpx.Response(200, json={'scenario_id': SCENARIO_ID, 'unchanged': True, 'version': 1})

    assert cli(['scenarios', 'push', str(folder), '--yes'], handler, seen) == core.INPUT
    assert f'belongs to {LOCAL}, not to https://staging.example' in json.loads(capsys.readouterr().err)['detail']
    assert seen == []


@pytest.mark.parametrize('setup', ['untracked_file', 'link', 'extra_file', 'local_edit', 'other_scenario'])
def test_pull_refuses_a_folder_it_would_overwrite(tmp_path, capsys, setup):
    folder = tmp_path / 'pulled'
    handler = export_handler(smoke_bundle())
    if setup == 'untracked_file':
        folder.mkdir()
        (folder / 'notes.md').write_text('mine')
    elif setup == 'link':
        (tmp_path / 'real').mkdir()
        folder.symlink_to(tmp_path / 'real')
    else:
        assert cli(['scenarios', 'pull', SCENARIO_ID, '--dir', str(folder)], handler) == 0
        if setup == 'extra_file':
            (folder / 'notes.md').write_text('mine')
        elif setup == 'local_edit':
            edit_queue(folder, 'CS-12')
        else:
            (folder / STATE).write_text(json.dumps({**state(folder), 'scenario_id': '22222222-2222-2222-2222-222222222222'}))
    before, seen = snapshot(folder), []

    assert cli(['scenarios', 'pull', SCENARIO_ID, '--dir', str(folder)], handler, seen) == core.INPUT
    assert 'into a new' in json.loads(capsys.readouterr().err)['remediation']
    assert not any(request.url.path.endswith('/bundle') for request in seen)
    assert snapshot(folder) == before
    assert folder.is_symlink() == (setup == 'link')


@pytest.mark.parametrize('change,code,detail', [
    ('reorder', core.GENERAL, 'differs in materials/attempt_1'),
    ('escape', core.INPUT, "file '../../../../escape.md' is not a safe relative path"),
])
def test_pull_writes_nothing_when_the_folder_cannot_hold_the_bundle(tmp_path, capsys, change, code, detail):
    bundle = smoke_bundle()
    items = bundle['materials']['attempt_1']
    if change == 'reorder':
        items.reverse()
    else:
        # From materials/attempt_1 in the staging folder, this path reaches tmp_path.
        items[0]['file'] = '../../../../escape.md'
    parent = tmp_path / 'scenarios'

    assert cli(['scenarios', 'pull', SCENARIO_ID, '--dir', str(parent / 'pulled')], export_handler(bundle)) == code
    error = capsys.readouterr().err
    assert detail in error and 'CS-10' not in error
    assert list(parent.iterdir()) == []
    assert not list(tmp_path.rglob('escape.md'))


def test_pull_places_a_material_at_its_file_and_keeps_its_title(tmp_path):
    bundle = smoke_bundle()
    queue = bundle['materials']['attempt_1'][0]
    queue['title'] = queue['metadata']['path'] = "Dana's escalation queue"
    folder = tmp_path / 'pulled'

    assert cli(['scenarios', 'pull', SCENARIO_ID, '--dir', str(folder)], export_handler(bundle)) == 0
    placed = folder / 'materials/attempt_1' / queue['file']
    assert placed.read_text() == queue['content']
    assert yaml.safe_load(placed.with_name(placed.name + '.metadata.yaml').read_text())['path'] == "Dana's escalation queue"
    assert not list(folder.rglob("Dana's*"))
    assert scenario_bundles.read_folder(folder) == bundle


def test_revert_plans_then_applies_and_an_unedited_folder_pulls_again(ops, client, operator_headers, tmp_path):
    scenario_id = imported(client, operator_headers)
    folder = tmp_path / 'pulled'
    assert ops('scenarios', 'pull', scenario_id, '--dir', folder)[0] == 0
    edit_queue(folder, 'CS-12')
    assert ops('scenarios', 'push', folder, '--yes')[0] == 0

    code, envelope, _ = ops('scenarios', 'revert', scenario_id, 1)
    assert code == core.CONFIRM
    plan = envelope['changes']
    assert (plan['operation'], plan['slug'], plan['reverted_from'], plan['from_version'], plan['version']) == (
        'revert-scenario-bundle', 'bundle-smoke', 1, 2, 3)
    assert plan['diff'] == [{'section': 'materials', 'path': 'attempt_1/escalation_queue', 'change': 'changed'}]
    assert [row.version for row in revisions(scenario_id)] == [1, 2]

    code, result, _ = ops('scenarios', 'revert', scenario_id, 1, '--yes')
    assert (code, result['version']) == (0, 3), result
    assert f'scenarios pull {scenario_id} --dir DIR' in result['next']
    code, rows, _ = ops('scenarios', 'revisions', scenario_id)
    assert [(row['version'], row['reverted_from']) for row in rows] == [(1, None), (2, None), (3, 1)]

    code, pulled, _ = ops('scenarios', 'pull', scenario_id, '--dir', folder)
    assert (code, pulled['version'], state(folder)['version']) == (0, 3, 3)
    assert scenario_bundles.read_folder(folder) == smoke_bundle()


@pytest.mark.parametrize('argv,path', [
    (['scenarios'], '/v1/operator/scenarios'),
    (['scenarios', '--org', 'acme'], '/v1/operator/organizations/org_1/scenario-options'),
], ids=['library', 'org'])
def test_scenarios_without_an_action_still_lists_scenarios(argv, path):
    seen = []

    def handler(request):
        return catalog(request) or httpx.Response(200, json={'items': []})

    assert cli(argv, handler, seen) == 0
    assert [(request.method, request.url.path) for request in seen][-1] == ('GET', path)


def test_pull_after_push_compares_the_authored_html(ops, client, operator_headers, tmp_path):
    scenario_id = imported(client, operator_headers)
    folder = tmp_path / 'pulled'
    pull = ('scenarios', 'pull', scenario_id, '--dir', folder)
    assert ops(*pull)[0] == 0
    memo = folder / 'materials/attempt_1/templates/decision_memo.md'
    memo.write_text(memo.read_text() + '\n')
    edit_queue(folder, 'CS-12')

    code, pushed, error = ops('scenarios', 'push', folder, '--yes')
    assert code == 0, error
    assert pushed['version'] == 2
    code, pulled, error = ops(*pull)
    assert code == 0, error
    assert pulled['digest'] == pushed['digest']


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
