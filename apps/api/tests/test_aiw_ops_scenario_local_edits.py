"""A tracked scenario folder keeps its local bytes through pull, import and push."""
import json
import shutil

import httpx
import pytest

from aiw_ops_lib import core, scenario_bundles
from scenario_bundle_fixtures import SMOKE, bundle_library, imported, material, revisions, smoke_bundle
from test_aiw_ops_scenarios import edit_queue, export_handler, ops, state
from test_aiw_ops_script import SCENARIO_ID, cli, config_dir, keychain

__all__ = ['bundle_library', 'config_dir', 'keychain', 'ops']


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


def test_import_and_push_track_local_html_before_normalization(tmp_path):
    folder = shutil.copytree(SMOKE, tmp_path / 'bundle')
    memo = folder / 'materials/attempt_1/templates/decision_memo.md'
    stored = []

    def handler(request):
        if request.url.path.endswith('/revisions'):
            return httpx.Response(200, json={'items': stored})
        submitted = json.loads(request.content)['bundle']
        assert submitted == scenario_bundles.read_folder(folder)
        stored.append({'scenario_id': SCENARIO_ID, 'version': len(stored) + 1,
                       'digest': scenario_bundles.digest(submitted), 'unchanged': False})
        return httpx.Response(201 if len(stored) == 1 else 200, json=stored[-1])

    for action in (['import', str(folder), '--slug', 'cli-smoke', '--available-to', 'all'], ['push', str(folder)]):
        memo.write_text(memo.read_text() + '\n')
        local = scenario_bundles.digest(scenario_bundles.read_folder(folder, verbatim=True))
        assert cli(['scenarios', *action, '--yes'], handler) == 0
        assert state(folder)['local_digest'] == local != stored[-1]['digest']
        assert state(folder)['digest'] == stored[-1]['digest']
        assert scenario_bundles._local_changes(folder, state(folder)) is None
        edit_queue(folder, 'CS-12')
