"""Pull and inspect historical scenario files verbatim before converting them for new revisions."""

import json
import shutil

import pytest

from html_format_helpers import API_ROOT
from scenario_bundle_fixtures import bundle_library, imported, material, revisions, smoke_bundle
from scripts.convert_materials import convert_materials_dir
from test_aiw_ops_scenarios import STATE, core, ops, state
from test_aiw_ops_script import config_dir, keychain
from test_document_retirement import DOCUMENT
from test_scenario_bundle_export import _store_revision

__all__ = ['bundle_library', 'config_dir', 'keychain', 'ops']


@pytest.mark.parametrize('kind', ['deck_html_v1', 'document_v1', 'presentation_type'])
def test_pull_retired_material_then_convert_and_review_push(ops, client, operator_headers, tmp_path, kind):
    scenario_id = imported(client, operator_headers)
    bundle = smoke_bundle()
    item = material(bundle, 'decision_memo_template')
    if kind == 'deck_html_v1':
        # A stored bundle retains the author's original quotes, even when runtime HTML was canonicalized.
        item['content'] = (API_ROOT / 'fixtures/deck_v1/sample.html').read_text().replace('data-id="s1"', "data-id='s1'")
        item['metadata']['content_mode'] = kind
    elif kind == 'document_v1':
        item['content'] = json.dumps(DOCUMENT)
        item['metadata'].update(content_mode=kind, artifact_type='document')
    else:
        item['content'] = '# Memo\n\nBefore'
        item['metadata'].pop('content_mode')
        item['metadata'].update(artifact_type='md', presentation_type='document')
    digest = _store_revision(scenario_id, 1, bundle)

    folder = tmp_path / 'history'
    pull = ('scenarios', 'pull', scenario_id, '--dir', folder)
    code, pulled, error = ops(*pull)
    assert code == 0, error
    assert pulled['status'] == 'published'
    assert state(folder)['digest'] == digest == pulled['digest']
    path = folder / 'materials/attempt_1' / item['file']
    assert path.read_text() == item['content']
    assert ops(*pull)[0] == 0
    path.write_text(item['content'] + '\n')
    code, _, error = ops(*pull)
    assert code == core.INPUT and 'local changes' in error['detail']
    assert path.read_text() == item['content'] + '\n'
    path.write_text(item['content'])

    for action in (('check', folder), ('push', folder, '--yes')):
        code, _, error = ops('scenarios', *action)
        assert code == core.INPUT and 'format_retired' in error['detail']
    untracked = tmp_path / 'import'
    shutil.copytree(folder, untracked, ignore=shutil.ignore_patterns(STATE))
    code, _, error = ops('scenarios', 'import', untracked, '--slug', 'retired-copy', '--available-to', 'all')
    assert code == core.INPUT and 'format_retired' in error['detail']
    assert [row.version for row in revisions(scenario_id)] == [1]

    converted = tmp_path / 'converted'
    convert_materials_dir(folder / 'materials', converted)
    shutil.copytree(converted, folder / 'materials', dirs_exist_ok=True)
    assert ops('scenarios', 'check', folder)[0] == 0
    code, plan, error = ops('scenarios', 'push', folder)
    assert code == core.CONFIRM, error
    assert {'section': 'materials', 'path': 'attempt_1/decision_memo_template', 'change': 'changed'} in plan['changes']['diff']
    assert [row.version for row in revisions(scenario_id)] == [1]
