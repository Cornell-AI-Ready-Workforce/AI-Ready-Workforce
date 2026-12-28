"""Build synthetic scenarios through the offline operator command."""

import json
import shutil
import socket

import pytest
import yaml
from sqlalchemy.engine import Engine

from scripts import aiw_ops
from aiw_ops_lib import core, scenario_bundles
from app.core.source_html import extract_source_text, static_source_stamp
from scenario_bundle_fixtures import SMOKE

TASK = 'materials/attempt_1'
TABLE = f'{TASK}/inputs/refund_policy.md'
MAIL = f'{TASK}/inputs/note.email.json'
SHEET = f'{TASK}/inputs/queue.csv'
BINDING = 'scoring/scenario/generator_smoke-binding.json'


def snapshot(folder):
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob('*') if p.is_file()}


@pytest.fixture
def source(tmp_path):
    root = shutil.copytree(SMOKE, tmp_path / 'source')
    path = root / 'manifest.yaml'
    manifest = yaml.safe_load(path.read_text())
    del manifest['authored_content']['rubric']
    del manifest['flow_config']['scoring_binding']
    del manifest['flow_config']['material_formats']
    path.write_text(yaml.safe_dump(manifest))
    (root / 'publish.yaml').unlink()
    binding = json.loads((root / BINDING).read_text())
    del binding['overlay']['sha256']
    del binding['facts'][0]['effective_sha256']
    del binding['facts'][0]['approved']['sha256']
    (root / BINDING).write_text(json.dumps(binding))
    (root / TABLE).write_text('# A\n\n| A | B |\n| --- | --- |\n| 1 | 2 |\n')
    (root / MAIL).write_text(json.dumps({
        'from': 'A <a@example.org>', 'to': '[You] <you@example.org>', 'subject': 'A & B',
        'body': 'X', 'signature': ['A', 'B', '', 'C'], 'attachments': ['a&b.csv', 'c.md'],
    }))
    (root / (MAIL + '.metadata.yaml')).write_text(yaml.safe_dump({
        'id': 'note', 'artifact_type': 'json', 'presentation_type': 'email',
        'path': 'inputs/note', 'candidate_visible': True, 'deliverable': None,
    }))
    return root


def build(source, out, capsys, *, error=None, fmt='json'):
    def no_client(**kwargs):
        pytest.fail('build opened an API client')

    code = aiw_ops.main(['--format', fmt, 'scenarios', 'build', str(source), str(out)], client_factory=no_client)
    stdout, stderr = capsys.readouterr()
    if error:
        assert code == core.INPUT, stdout + stderr
        detail = json.loads(stderr)['detail']
        assert error in detail, detail
        assert not out.exists()
        return detail
    assert code == 0, stderr
    return json.loads(stdout) if fmt == 'json' else stdout


def test_build_checks_plain_materials_without_credentials_or_connections(source, tmp_path, monkeypatch, capsys):
    for key in ('AIW_OPS_PROD_URL', 'AIW_OPS_BASE_URL', 'AIW_DATABASE_URL'):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('AIW_OPS_CONFIG_DIR', str(tmp_path / 'empty'))

    def deny(*args, **kwargs):
        pytest.fail('build attempted a connection')

    monkeypatch.setattr(socket.socket, 'connect', deny)
    monkeypatch.setattr(Engine, 'connect', deny)
    look = {'light': {'doc-accent': '#003366', 'doc-accent-fill': '#003366', 'doc-on-accent': '#ffffff'},
            'dark': {'doc-accent': '#ffffff', 'doc-accent-fill': '#003366', 'doc-on-accent': '#ffffff'}}
    (source / 'look.yaml').write_text(yaml.safe_dump(look))
    before = snapshot(source)
    out = tmp_path / 'checked'
    report = build(source, out, capsys)
    assert report['ok'] and report['digest'] == scenario_bundles.digest(scenario_bundles.read_folder(out))
    assert 'P11' in {finding['rule'] for finding in report['warnings']}
    assert snapshot(source) == before
    assert '<td>2</td>' in (out / TABLE).read_text()
    mail = (out / MAIL).read_text()
    assert '<p>A<br>B</p>' in mail and '<li>a&amp;b.csv</li>' in mail
    assert 'A <a@example.org>' in extract_source_text(mail)['text']
    assert yaml.safe_load((out / (MAIL + '.metadata.yaml')).read_text())['source_checked_sha256'] == static_source_stamp(mail)
    assert (out / SHEET).read_bytes() == before[SHEET]
    html = f'{TASK}/templates/decision_memo.md'
    assert (out / html).read_bytes() == before[html]
    manifest = yaml.safe_load((out / 'manifest.yaml').read_text())
    assert manifest['flow_config']['look'] == look and not (out / 'look.yaml').exists()
    assert len(manifest['authored_content']['rubric']['dimensions']) == 5
    assert yaml.safe_load((out / 'publish.yaml').read_text())['governance_policy']['duration_minutes'] == 30
    assert json.loads((out / BINDING).read_text()) == json.loads((SMOKE / BINDING).read_text())


@pytest.mark.parametrize('draft', [False, True])
def test_a_current_pull_keeps_every_byte(tmp_path, capsys, draft):
    bundle = scenario_bundles.read_folder(SMOKE)
    if draft:
        bundle['publish'] = None
    source = tmp_path / 'pulled'
    scenario_bundles._write(source, {'bundle': bundle, 'digest': scenario_bundles.digest(bundle),
                                    'scenario_id': '11111111-1111-1111-1111-111111111111', 'version': 1}, 'local')
    out = tmp_path / 'built'
    build(source, out, capsys)
    assert snapshot(out) == snapshot(source)


def test_an_existing_directory_is_never_replaced(source, tmp_path, capsys):
    out = tmp_path / 'existing'
    out.mkdir()
    (out / 'keep').write_bytes(b'1')
    before = snapshot(out)
    assert aiw_ops.main(['scenarios', 'build', str(source), str(out)]) == core.INPUT
    assert 'output_exists' in capsys.readouterr().err
    assert snapshot(out) == before


@pytest.mark.parametrize(('name', 'content', 'error'), [
    ('scoring/scenario/generator_smoke-facts-task1.json', '{', 'facts_json_invalid'),
    ('look.yaml', 'unknown: true', 'look'),
    (MAIL, '{"from": "A", "to": "B"}', 'subject'),
    (SHEET, '"broken', 'CSV'),
])
def test_a_failed_build_leaves_no_output(source, tmp_path, capsys, name, content, error):
    (source / name).write_text(content)
    build(source, tmp_path / 'out', capsys, error=error)
    assert list(tmp_path.iterdir()) == [source]


def test_a_link_cannot_direct_a_write_outside_the_build(source, tmp_path, capsys):
    outside = tmp_path / 'outside'
    (source / TABLE).rename(outside)
    (source / TABLE).symlink_to(outside)
    original = outside.read_bytes()
    build(source, tmp_path / 'out', capsys, error='symbolic link')
    assert outside.read_bytes() == original


def test_a_saved_sheet_and_a_draft_convert_without_losing_cells_or_text(source, tmp_path, capsys):
    (source / SHEET).write_text('## Sheet: A\nZ\nA\tB\n1\t2,3\n')
    sheet = source / (SHEET + '.metadata.yaml')
    sheet.write_text(sheet.read_text().replace('artifact_type: csv', 'artifact_type: xlsx'))
    draft = f'{TASK}/templates/decision_memo.md'
    (source / draft).write_text('# A\n')
    path = source / (draft + '.metadata.yaml')
    data = yaml.safe_load(path.read_text())
    del data['content_mode']
    path.write_text(yaml.safe_dump({**data, 'artifact_type': 'md', 'meta': 'X & Y'}))
    out = tmp_path / 'out'
    build(source, out, capsys)
    assert (out / SHEET).read_text() == 'A,B\n1,"2,3"\nZ,\n'
    assert build(out, tmp_path / 'rebuilt', capsys)['changed'] == []
    assert 'X &amp; Y' in (out / draft).read_text()


def test_a_table_cannot_silently_drop_a_cell(source, tmp_path, capsys):
    (source / TABLE).write_text('A | B\n---|---\n1 | 2 | 3\n')
    build(source, tmp_path / 'out', capsys, error='line 3')


def edit(files, old, new, cause='decision'):
    return {'files': files, 'old': old, 'new': new, 'reason': 'Test', 'cause': cause, 'decided_by': 'owner'}


def test_edits_apply_in_order_and_both_reports_list_all_files(source, tmp_path, capsys):
    facts = 'scoring/scenario/generator_smoke-facts-task1.json'
    files = [TABLE, MAIL]
    edits = [edit(files, 'A', 'Z'), edit([TABLE], 'Z', 'Q', 'tool'), edit([facts], '{', '{ ')]
    (source / 'edits.json').write_text(json.dumps(edits))
    out = tmp_path / 'out'
    result = build(source, out, capsys)
    assert result['edits_by_cause'] == {'decision': 2, 'tool': 1}
    assert result['edits that are not decisions'] == 1
    assert result['edits'][0]['files'] == files
    assert {TABLE, MAIL, facts, BINDING, 'manifest.yaml'} <= set(result['changed'])
    assert '<th>Q</th>' in (out / TABLE).read_text() and '<h1>Q</h1>' in (out / TABLE).read_text()
    assert 'Z &amp; B' in (out / MAIL).read_text()
    assert not (out / 'edits.json').exists() and (source / 'edits.json').is_file()
    printed = build(source, tmp_path / 'second', capsys, fmt='table')
    for value in [result['digest'], 'edits that are not decisions', *result['changed']]:
        assert value in printed
    for finding in result['warnings']:
        assert finding['path'] in printed and finding['detail'] in printed


@pytest.mark.parametrize(('entry', 'error'), [
    (edit([TABLE, MAIL], '| A |', '| C |'), MAIL),
    (edit(['../outside'], '1', '2'), '../outside'),
    (edit([TABLE], '1', '2', 'other'), 'cause'),
    (edit([TABLE], '', '2'), 'old'),
    (edit([TABLE], '1', '1'), 'new'),
    (edit([f'{TASK}/policy/ai_use_policy.md'], 'a', 'b'), 'ai_use_policy'),
])
def test_an_invalid_edit_names_its_cause_and_preserves_the_source(source, tmp_path, capsys, entry, error):
    (source / 'edits.json').write_text(json.dumps([entry]))
    before = snapshot(source)
    message = build(source, tmp_path / 'out', capsys, error=error)
    assert 'edit 1' in message and snapshot(source) == before


@pytest.mark.parametrize('both', [True, False])
def test_only_an_unchanged_label_in_the_other_task_warns(tmp_path, capsys, both):
    from scenario_bundle_fixtures import two_attempt_bundle

    source = tmp_path / 'source'
    for name, content in scenario_bundles._render(two_attempt_bundle()).items():
        target = source / name
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_text(content)
    other = TABLE.replace('attempt_1', 'attempt_2')
    (source / TABLE).write_text('**Rate:** 10\n\n**Item:** A')
    (source / other).write_text('**Rate:** 20\n\n**Item:** B')
    changes = [edit([other], '20', '30'), edit([TABLE], 'Item:** A', 'Item:** X')]
    if both:
        changes.append(edit([TABLE], '10', '15'))
    (source / 'edits.json').write_text(json.dumps(changes))
    report = build(source, tmp_path / 'out', capsys)
    paths = [row['path'] for row in report['warnings'] if row['rule'] == 'one_task']
    assert paths == ([other] if both else [TABLE, other])


def test_duplicate_fields_cannot_replace_a_mail_subject_or_an_edit_cause(source, tmp_path, capsys):
    mail = source / MAIL
    original = mail.read_text()
    mail.write_text('{"subject":"X",' + original[1:])
    build(source, tmp_path / 'mail', capsys, error='duplicate')
    mail.write_text(original)
    entry = json.dumps(edit([TABLE], '1', '2'))
    (source / 'edits.json').write_text('[{"cause":"tool",' + entry[1:] + ']')
    build(source, tmp_path / 'edits', capsys, error='duplicate')


def test_a_label_can_have_different_filenames_in_the_two_tasks(tmp_path):
    from aiw_ops_lib.scenario_edits import apply

    (tmp_path / 'manifest.yaml').write_text('materials_dir: materials\npublish_template: publish.yaml\n')
    other = 'materials/attempt_2/inputs/other.md'
    for name in (TABLE, other):
        path = tmp_path / name
        path.parent.mkdir(parents=True)
        path.write_text('Rate: 1')
        path.with_name(path.name + '.metadata.yaml').write_text('id: item')
    (tmp_path / 'edits.json').write_text(json.dumps([edit([TABLE], '1', '2')]))
    _, warnings = apply(tmp_path)
    assert [item['path'] for item in warnings] == [other]
