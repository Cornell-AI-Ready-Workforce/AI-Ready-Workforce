"""New bundle check/push rules do not change stored HTML validation."""

from pathlib import Path

import pytest
import yaml

from app.core.source_html import validate_source_html, static_source_stamp
from app.content.candidate_workspace_identity import workspace_content_hash
from scenario_bundle_fixtures import bundle_library, family_row, imported, revisions
from scenario_bundle_fixtures import BUNDLES, smoke_bundle, material, push
from test_scenario_bundle_export import _store_revision
from test_aiw_ops_scenarios import ops
from test_aiw_ops_script import config_dir, keychain
from test_source_document_profile import DOCUMENT
from aiw_ops_lib import core

__all__ = ['bundle_library', 'ops', 'config_dir', 'keychain']


def _replace_source(folder: Path, content: str):
    path = folder / 'materials/attempt_1/inputs/refund_policy.md'
    path.write_text(content)
    sidecar = path.with_name(path.name + '.metadata.yaml')
    metadata = yaml.safe_load(sidecar.read_text())
    metadata.update(artifact_type='html', content_mode='source_html_v1')
    metadata['source_checked_sha256'] = static_source_stamp(content) or workspace_content_hash(content)
    sidecar.write_text(yaml.safe_dump(metadata, sort_keys=False))


@pytest.mark.parametrize(('content', 'rule'), [
    (DOCUMENT.replace(' data-profile="document"', ''), 'source_profile_required'),
    (DOCUMENT, None),
    (DOCUMENT.replace(' data-profile="document"', '').replace('</head>',
        '<script type="application/json" data-source-data="rows">[]</script><script>void 0</script></head>'), None),
])
def test_cli_check_and_push_apply_profile_rules(ops, client, operator_headers, tmp_path, content, rule):
    scenario_id = imported(client, operator_headers)
    folder = tmp_path / 'pulled'
    assert ops('scenarios', 'pull', scenario_id, '--dir', folder)[0] == 0
    _replace_source(folder, content)
    # Stored-format validation remains independent of the new authoring requirement.
    validate_source_html(content)
    for argv in [('check', folder), ('push', folder, '--yes')]:
        code, result, error = ops('scenarios', *argv)
        if rule:
            assert code == core.INPUT, (result, error)
            assert error['error_code'] == 'bundle_invalid'
            assert rule in error['detail']
        else:
            assert code == 0, (result, error)
    assert family_row(scenario_id).version == (1 if rule else 2)
    assert len(revisions(scenario_id)) == (1 if rule else 2)


@pytest.mark.parametrize('mode', ['output_html_v1', 'source_html_v1'])
@pytest.mark.parametrize('css', ['<style>p{font-size:14px}</style>', 'style="font-size:14px"', 'class="custom"'])
def test_new_profiled_author_css_is_refused_by_check_and_push(ops, client, operator_headers, tmp_path, css, mode):
    scenario_id = imported(client, operator_headers)
    folder = tmp_path / 'pulled'
    assert ops('scenarios', 'pull', scenario_id, '--dir', folder)[0] == 0
    path = folder / 'materials/attempt_1/templates/decision_memo.md'
    body = ('<!DOCTYPE html><html lang="en" data-doc-version="1" data-profile="document">'
            '<head><meta charset="utf-8"><title>Memo</title></head><body><main data-doc>'
            '<p data-id="p1">Memo</p></main></body></html>')
    body = body.replace('</head>', css + '</head>') if css.startswith('<') else body.replace('data-id="p1"', f'data-id="p1" {css}')
    if mode == 'source_html_v1':
        body = body.replace('data-profile="document"', 'data-profile="email"').replace('<p data-id="p1"',
            '<header data-email><p data-field="from">Sam</p><p data-field="to">Dana</p>'
            '<p data-field="subject">Memo</p></header><section data-body><p data-id="p1"').replace('</main>', '</section></main>')
    path.write_text(body)
    sidecar = path.with_name(path.name + '.metadata.yaml')
    metadata = yaml.safe_load(sidecar.read_text())
    metadata.update(artifact_type='html', content_mode=mode)
    sidecar.write_text(yaml.safe_dump(metadata, sort_keys=False))
    for argv in [('check', folder), ('push', folder, '--yes')]:
        code, result, error = ops('scenarios', *argv)
        assert code == core.INPUT, (result, error)
        assert 'profile_author_css' in error['detail']
    assert family_row(scenario_id).version == 1


def test_reverting_stored_unprofiled_source_and_styled_output_keeps_their_contract(client, operator_headers, bundle_library):
    scenario_id = imported(client, operator_headers)
    changed = smoke_bundle()
    material(changed, 'escalation_queue')['content'] += '\n'
    assert push(client, operator_headers, scenario_id, changed).status_code == 200
    stored = smoke_bundle()
    source = material(stored, 'refund_policy')
    source['content'] = DOCUMENT.replace(' data-profile="document"', '')
    source['metadata'].update(artifact_type='html', content_mode='source_html_v1')
    output = material(stored, 'decision_memo_template')
    output['content'] = ('<!DOCTYPE html><html lang="en" data-doc-version="1" data-profile="document">'
        '<head><meta charset="utf-8"><title>Memo</title><style>p{font-size:14px}</style></head>'
        '<body><main data-doc><p data-id="p1" style="font-size:18px">Memo</p></main></body></html>')
    output['metadata'].update(artifact_type='html', content_mode='output_html_v1')
    _store_revision(scenario_id, 1, stored)
    for dry in (True, False):
        response = client.post(f'{BUNDLES}/{scenario_id}/revert', headers=operator_headers,
            json={'version': 1, 'expected_version': 2, 'dry_run': dry})
        assert response.status_code == 200, response.text
    assert family_row(scenario_id).version == 3
