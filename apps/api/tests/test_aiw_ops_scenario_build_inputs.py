"""Content, edit and publication boundaries for offline scenario builds."""

import json
import shutil

import pytest
import yaml

from test_aiw_ops_scenario_build import BINDING, MAIL, SHEET, TABLE, TASK, build, edit, snapshot, source
from aiw_ops_lib import core, scenario_build, scenario_bundles, scenario_edits
from app.core.source_html import static_source_stamp
from scripts import aiw_ops

__all__ = ['source']
NULL = object()  # metadata() writes this as a null value; None removes the key.


def metadata(root, name, **changes):
    path = root / (name + '.metadata.yaml')
    values = yaml.safe_load(path.read_text())
    for key, value in changes.items():
        if value is None:
            values.pop(key, None)
        else:
            values[key] = None if value is NULL else value
    path.write_text(yaml.safe_dump(values))


def pull(root, folder):
    bundle = scenario_bundles.read_folder(root)
    scenario_bundles._write(folder, {'bundle': bundle, 'digest': scenario_bundles.digest(bundle),
                                    'scenario_id': '11111111-1111-1111-1111-111111111111', 'version': 1}, 'local')
    return folder


@pytest.mark.parametrize(('name', 'content', 'changes'), [
    (SHEET, '## Sheet: A\nZ\nA\tB\n1\t2\t3\n', {'artifact_type': 'xlsx'}),
    (SHEET, '## Sheet: A\nA\tB\n1\t2\n\n## Sheet: B\nC\tD\n3\t4\n', {'artifact_type': 'xlsx'}),
    (TABLE, '# A\n\nText.\n', {'artifact_type': 'md', 'content_mode': 'full', 'source_checked_sha256': None}),
    (TABLE, '# A\n\nText.\n', {'artifact_type': 'md', 'content_mode': 'summary', 'source_checked_sha256': None}),
    (TABLE, '# A\n\nText.\n', {'artifact_type': 'md', 'content_mode': 'full', 'source_checked_sha256': None,
                                'presentation_type': NULL}),
], ids=['one_sheet', 'two_sheets', 'full', 'summary', 'null_presentation'])
def test_a_clean_pull_keeps_plain_content_as_authored(source, tmp_path, capsys, name, content, changes):
    initial = tmp_path / 'initial'
    build(source, initial, capsys)
    metadata(initial, name, **changes)
    (initial / name).write_text(content)
    pulled = pull(initial, tmp_path / 'pulled')
    out = tmp_path / 'out'
    report = build(pulled, out, capsys)
    assert report['changed'] == []
    assert snapshot(out) == snapshot(pulled)
    kept = {(w['rule'], w['path']) for w in report['warnings'] if w['rule'].startswith('unconverted_')}
    assert kept == {('unconverted_markdown' if name == TABLE else 'unconverted_sheet', name)}


def test_a_pull_keeps_an_old_stamp_until_the_body_changes(source, tmp_path, capsys):
    initial = tmp_path / 'initial'
    build(source, initial, capsys)
    metadata(initial, TABLE, source_checked_sha256='0' * 64)
    pulled = pull(initial, tmp_path / 'pulled')
    out = tmp_path / 'out'
    assert build(pulled, out, capsys)['changed'] == []
    assert snapshot(pulled) == snapshot(out)
    (pulled / 'edits.json').write_text(json.dumps([edit([TABLE], '<td>1', '<td>3')]))
    edited = tmp_path / 'edited'
    build(pulled, edited, capsys)
    info = yaml.safe_load((edited / (TABLE + '.metadata.yaml')).read_text())
    assert info['source_checked_sha256'] == static_source_stamp((edited / TABLE).read_text())


def test_a_copy_failure_names_the_unreadable_source_file(source, tmp_path, capsys, monkeypatch):
    def unreadable(src, dst, **kwargs):
        raise shutil.Error([(str(src / TABLE), str(dst / TABLE), 'Permission denied')])

    monkeypatch.setattr(shutil, 'copytree', unreadable)
    message = build(source, tmp_path / 'out', capsys, error='Permission denied')
    assert str(source / TABLE) in message


@pytest.mark.parametrize('name', ['manifest.yaml', TABLE + '.metadata.yaml', 'look.yaml'])
def test_errors_show_the_source_path(source, tmp_path, capsys, name):
    (source / name).write_text('unknown: true' if name == 'look.yaml' else '[')
    detail = build(source, tmp_path / 'out', capsys, error=str(source))
    assert '.aiw-build-' not in detail


def test_a_metadata_file_that_is_not_utf8_names_itself(source, tmp_path, capsys):
    path = source / (TABLE + '.metadata.yaml')
    path.write_bytes(path.read_bytes() + b'note: \xff\n')
    assert str(path) in build(source, tmp_path / 'out', capsys, error='UTF-8')


def test_an_empty_binding_names_its_file(source, tmp_path, capsys):
    (source / BINDING).write_text('{}')
    build(source, tmp_path / 'out', capsys, error=f'binding_schema_invalid: {BINDING}')


def test_a_catalog_quote_with_no_match_names_the_metadata_file(source, tmp_path, capsys):
    source_id = yaml.safe_load((source / (TABLE + '.metadata.yaml')).read_text())['id']
    metadata(source, SHEET, price_catalog={'services': {'lunch': {'source_id': source_id, 'source_quote': 'Z'}}})
    assert SHEET + '.metadata.yaml' in build(source, tmp_path / 'out', capsys, error='catalog_quote:lunch')


def test_a_file_that_becomes_a_link_before_the_copy_cannot_direct_an_edit_outside(source, tmp_path, capsys, monkeypatch):
    outside = tmp_path / 'outside'
    outside.write_text('| A |')
    (source / 'edits.json').write_text(json.dumps([edit([TABLE], 'A', 'Z')]))
    copytree = shutil.copytree

    def swap(src, dst, **kwargs):
        monkeypatch.setattr(shutil, 'copytree', copytree)
        (src / TABLE).unlink()
        (src / TABLE).symlink_to(outside)
        return copytree(src, dst, **kwargs)

    monkeypatch.setattr(shutil, 'copytree', swap)
    assert str(source / TABLE) in build(source, tmp_path / 'out', capsys, error='symbolic link')
    assert outside.read_text() == '| A |'


def test_output_cannot_be_inside_the_source(source, tmp_path, capsys):
    before = snapshot(source)
    build(source, source / 'materials/out', capsys, error='build_output_inside_source')
    alias = tmp_path / 'SOURCE'
    if alias.exists():
        build(source, alias / 'out', capsys, error='build_output_inside_source')
    assert snapshot(source) == before


@pytest.mark.parametrize('kind', ['bundle', 'empty', 'link'])
def test_a_second_build_finishing_first_keeps_its_output(source, tmp_path, monkeypatch, capsys, kind):
    out = tmp_path / 'winner'
    check = scenario_build._require_new
    calls = 0
    winner = {}

    def race(path):
        nonlocal calls
        check(path)
        calls += 1
        if calls == 2:
            if kind == 'bundle':
                scenario_build.build(source, path)
                winner.update(snapshot(path))
            elif kind == 'empty':
                path.mkdir()
            else:
                path.symlink_to(tmp_path / 'missing')

    monkeypatch.setattr(scenario_build, '_require_new', race)
    assert aiw_ops.main(['scenarios', 'build', str(source), str(out)]) == core.INPUT
    assert 'build_output_exists' in capsys.readouterr().err
    assert out.is_symlink() if kind == 'link' else snapshot(out) == winner


@pytest.mark.parametrize(('line', 'warn'), [
    ('<html><body><table><tr><td>Rate</td><td>10</td></tr></table></body></html>', True),
    ('1. Rate: 10', True), ('30-day limit: 10', True), ('Rate (in %): 10', True),
    ('Rate, max.: 10', True), ('| Rate | 10 |', True), ('| Rate: | 10 |', True),
    ('Rate:\n\n10', True), ('Rate:\n\n- 10', True),
    ('We meet at 10:30 in room A', False), ('See https://a.example/10', False),
])
def test_only_labelled_values_warn(tmp_path, line, warn):
    warnings = change_one_line(tmp_path, line, '10', '11')
    assert bool(warnings) == warn


def change_one_line(root, line, old, new):
    (root / 'manifest.yaml').write_text('materials_dir: materials\npublish_template: publish.yaml\n')
    for name in (TABLE, TABLE.replace('attempt_1', 'attempt_2')):
        path = root / name
        path.parent.mkdir(parents=True)
        path.write_text(line)
    (root / 'edits.json').write_text(json.dumps([edit([TABLE], old, new)]))
    return scenario_edits.apply(root)[1]


def test_a_new_label_in_only_one_task_warns(tmp_path):
    warnings = change_one_line(tmp_path, 'Item: A', 'Item: A', 'Item: A\n\nRate: 10')
    assert len(warnings) == 1 and 'rate' in warnings[0]['detail']


@pytest.mark.parametrize(('prefix', 'kind'), [('> ', 'md'), ('> > ', 'md'), ('', 'MD')])
def test_nested_and_uppercase_markdown_cannot_lose_cells(source, tmp_path, capsys, prefix, kind):
    metadata(source, TABLE, artifact_type=kind)
    (source / TABLE).write_text('\n'.join(prefix + row for row in ('| A | B |', '| - | - |', '| 1 | 2 | 3 |')))
    assert TABLE in build(source, tmp_path / 'out', capsys, error='line 3')


def test_a_fenced_table_is_literal_text(source, tmp_path, capsys):
    (source / TABLE).write_text('```\n| A | B |\n| - | - |\n| 1 | 2 | 3 |\n```')
    out = tmp_path / 'out'
    build(source, out, capsys)
    assert '| 1 | 2 | 3 |' in (out / TABLE).read_text()


def test_a_nested_table_with_escaped_pipes_keeps_both_cells(source, tmp_path, capsys):
    (source / TABLE).write_text('> - | A | B |\n>   | - | - |\n>   | 1 \\| 2 | 3 |')
    out = tmp_path / 'out'
    build(source, out, capsys)
    assert '<td>1 | 2</td><td>3</td>' in (out / TABLE).read_text()


@pytest.mark.parametrize('content', [
    '| A | B |\n| 1 | 2 |', 'A | B\n1 | 2', 'Choose red | blue\nor green | grey',
    'if a || b\nor c || d', 'Run `a | b`\nthen `c | d`',
])
def test_a_missing_table_separator_names_the_file_and_line(source, tmp_path, capsys, content):
    (source / TABLE).write_text(content)
    warnings = build(source, tmp_path / 'out', capsys)['warnings']
    assert any(w['rule'] == 'missing_table_separator' and w['path'] == TABLE and 'line 2' in w['detail']
               for w in warnings)


def write_mail(source, **fields):
    path = source / MAIL
    path.write_text(json.dumps({**json.loads(path.read_bytes()), **fields}))


def test_bars_in_mail_headers_do_not_trigger_table_warnings(source, tmp_path, capsys):
    write_mail(source, to='A | B <b@example.org>', subject='Q1 | Q2')
    metadata(source, TABLE, presentation_type='email')
    (source / TABLE).write_text('From: A | B\nTo: C | D\nSubject: E | F\n\nX')
    out = tmp_path / 'out'
    warnings = build(source, out, capsys)['warnings']
    assert not any(w['rule'] == 'missing_table_separator' for w in warnings)
    assert 'Q1 | Q2' in (out / MAIL).read_text()


def test_a_possible_table_in_mail_warns_on_the_body_line(source, tmp_path, capsys):
    write_mail(source, body='A\n\nJane Doe | Ops lead\n555-0100 | jane@example.org')
    warnings = build(source, tmp_path / 'out', capsys)['warnings']
    assert any(w['rule'] == 'missing_table_separator' and w['path'] == MAIL and 'body line 4' in w['detail']
               for w in warnings)


@pytest.mark.parametrize('name', [MAIL, TABLE])
def test_a_real_table_with_extra_cells_fails_on_the_mail_body_line(source, tmp_path, capsys, name):
    body = '| A | B |\n| - | - |\n| 1 | 2 | 3 |'
    if name == MAIL:
        write_mail(source, body=body, cc='B')
    else:
        metadata(source, TABLE, presentation_type='email')
        (source / TABLE).write_text('From: A\n\nTo: B\nSubject: C\n\n' + body)
    assert name in build(source, tmp_path / 'out', capsys, error='body line 3')


@pytest.mark.parametrize(('body', 'warn'), [
    ('~~~\nX', True), ('```', True), ('````\nX\n```', True),
    ('~~~\nX\n~~~~', False), ('```text\nX\n```\n', False),
])
def test_mail_warns_only_when_the_code_fence_is_open(source, tmp_path, capsys, body, warn):
    write_mail(source, body=body)
    before = (source / MAIL).read_bytes()
    warnings = build(source, tmp_path / 'out', capsys)['warnings']
    assert any(w['rule'] == 'unclosed_mail_fence' and w['path'] == MAIL for w in warnings) == warn
    assert (source / MAIL).read_bytes() == before


@pytest.mark.parametrize(('data', 'rule'), [(b'\xef\xbb\xbf# A', 'markdown_bom'), (b'', 'empty_markdown')])
@pytest.mark.parametrize('pulled', [False, True])
def test_markdown_warnings_leave_the_input_alone(source, tmp_path, capsys, data, rule, pulled):
    (source / TABLE).write_bytes(data)
    if pulled:
        (source / '.aiw-scenario.json').write_text('{}')
    out = tmp_path / 'out'
    warnings = build(source, out, capsys)['warnings']
    assert any(w['rule'] == rule and w['path'] == TABLE for w in warnings)
    assert (source / TABLE).read_bytes() == data
    if pulled:
        assert (out / TABLE).read_bytes() == data


@pytest.mark.parametrize('fmt', ['json', 'table'])
def test_build_keeps_csv_bytes_and_summarizes_uneven_rows_once(source, tmp_path, capsys, fmt):
    data = b'A,B\r\n"1\r\n2",3\r\n4,5,6\r\n' + b'7\r\n' * 2999
    (source / SHEET).write_bytes(data)
    out = tmp_path / 'out'
    report = build(source, out, capsys, fmt=fmt)
    assert (out / SHEET).read_bytes() == data
    detail = '3000 uneven CSV rows. The header has 2 cells. Line 4 has 3. Line 5 has 1. Line 6 has 1.'
    if fmt == 'json':
        assert [w for w in report['warnings'] if w['rule'] == 'csv_row_width'] == [
            {'rule': 'csv_row_width', 'path': SHEET, 'detail': detail}
        ]
    else:
        assert report.count('csv_row_width') == 1
        assert f'Warning  csv_row_width  {SHEET}  {detail}' in report


def test_conversion_cannot_make_a_ragged_csv(source, tmp_path, capsys):
    metadata(source, SHEET, artifact_type='xlsx')
    (source / SHEET).write_text('## Sheet: A\nZ\nA\tB\n1\t2\t3\n')
    assert SHEET in build(source, tmp_path / 'out', capsys, error='line 4')


@pytest.mark.parametrize(('rows', 'error'), [
    ('A\tB\n\t\t\n1\t2\n', 'line 3'), ('A\tB\n \n1\t2\n', 'line 3'), ('\t\nA\tB\n1\t2\n', 'line 2'),
])
def test_conversion_cannot_skip_a_row_of_empty_cells(source, tmp_path, capsys, rows, error):
    metadata(source, SHEET, artifact_type='xlsx')
    (source / SHEET).write_text('## Sheet: A\n' + rows)
    assert SHEET in build(source, tmp_path / 'out', capsys, error=error)


def test_conversion_keeps_an_empty_row_and_skips_an_empty_line(source, tmp_path, capsys):
    metadata(source, SHEET, artifact_type='xlsx')
    (source / SHEET).write_text('## Sheet: A\n\n  \nA\tB\n\t\n\n1\t2\n')
    out = tmp_path / 'out'
    build(source, out, capsys)
    assert (out / SHEET).read_text() == 'A,B\n,\n1,2\n'


def markdown_draft(source, content):
    name = f'{TASK}/templates/decision_memo.md'
    metadata(source, name, artifact_type='md', content_mode=None, presentation_type='email')
    (source / name).write_text(content)
    return name


@pytest.mark.parametrize('line', ['Date: 5 May is the deadline', '    date: 5 May is the deadline'])
def test_a_mail_draft_keeps_a_date_line_that_starts_the_body(source, tmp_path, capsys, line):
    name = markdown_draft(source, f'To: B\n\nSubject: C\n\n{line}\n\nX')
    out = tmp_path / 'out'
    build(source, out, capsys)
    assert f'>{line.strip()}</p>' in (out / name).read_text()


def test_a_mail_source_keeps_its_date(source, tmp_path, capsys):
    metadata(source, TABLE, presentation_type='email')
    (source / TABLE).write_text('From: A\nTo: B\nSubject: C\nDate: 5 May\n\nX')
    out = tmp_path / 'out'
    build(source, out, capsys)
    assert '5 May' in (out / TABLE).read_text()


@pytest.mark.parametrize('content', [
    'To: B\n\nDate: 5 May\nSubject: C\n\nX', 'To: B\n\nDate: 5 May\n\nSubject: C\n\nX',
    'To: B\nSubject: C\nDate: 5 May\n\nX', 'Date: 5 May\n\nX\n',
])
def test_a_mail_draft_date_in_the_mail_fields_names_its_line(source, tmp_path, capsys, content):
    name = markdown_draft(source, content)
    number = content.split('\n').index('Date: 5 May') + 1
    assert name in build(source, tmp_path / 'out', capsys, error=f'on line {number}')


def test_a_visible_email_needs_its_presentation_type(source, tmp_path, capsys):
    metadata(source, MAIL, presentation_type=None)
    assert MAIL in build(source, tmp_path / 'out', capsys, error='presentation_type')


def test_pull_reports_markdown_and_unknown_entries_without_removing_them(source, tmp_path, capsys):
    (source / '.aiw-scenario.json').write_text('{}')
    (source / 'edit.json').write_text('[]')
    (source / '.git').mkdir()
    (source / '.git/info').write_text('1')
    consent = f'{TASK}/policy/consent.md'
    (source / consent).write_text('X')
    (source / (consent + '.metadata.yaml')).write_text(
        'id: consent\npath: policy/consent.md\nartifact_type: md\ncandidate_visible: true\ndeliverable: null\n'
    )
    out = tmp_path / 'out'
    warnings = build(source, out, capsys)['warnings']
    assert {TABLE, 'edit.json', '.git'} <= {w['path'] for w in warnings}
    assert {w['path'] for w in warnings if w['rule'] == 'unconverted_markdown'} == {TABLE}
    for name in (TABLE, 'edit.json', '.git/info', consent, f'{TASK}/policy/ai_use_policy.md'):
        assert (source / name).read_bytes() == (out / name).read_bytes()


def test_padding_the_policy_id_cannot_allow_an_edit(source, tmp_path, capsys):
    policy = f'{TASK}/policy/ai_use_policy.md'
    metadata(source, policy, id='ai_use_policy ')
    (source / 'edits.json').write_text(json.dumps([edit([policy], 'AI', 'X')]))
    build(source, tmp_path / 'out', capsys, error='immutable')


def workbook_source(source, name):
    sidecar = source / (name + '.metadata.yaml')
    sidecar.write_text('id: sheet\ncandidate_visible: true\ndeliverable: null\n')
    metadata(source, name, artifact_type='xlsx', path='inputs/a.xlsx')


@pytest.mark.parametrize('data', [b'X\tY\n1\t2\n', b'', b'X,Y\n1,2\n'])
def test_a_workbook_without_a_sheet_heading_warns_and_keeps_its_bytes(source, tmp_path, capsys, data):
    name = f'{TASK}/inputs/a.xlsx'
    workbook_source(source, name)
    (source / name).write_bytes(data)
    out = tmp_path / 'out'
    warnings = build(source, out, capsys)['warnings']
    assert any(w['rule'] == 'missing_sheet_heading' and w['path'] == name for w in warnings)
    assert (out / name).read_bytes() == data


@pytest.mark.parametrize('draft', [False, True])
def test_two_sheet_workbooks_keep_every_byte_and_pass_check(source, tmp_path, capsys, draft):
    relative = 'templates/a.xlsx' if draft else 'inputs/a.xlsx'
    name = f'{TASK}/{relative}'
    sidecar = source / (name + '.metadata.yaml')
    if draft:
        template = source / TASK / 'templates/decision_memo.md'
        template.rename(source / name)
        template.with_suffix('.md.metadata.yaml').rename(sidecar)
        manifest = source / 'manifest.yaml'
        manifest.write_text(manifest.read_text().replace('decision_memo.md', 'a.xlsx'))
        metadata(source, name, artifact_type='xlsx', path=relative, content_mode=None)
    else:
        workbook_source(source, name)
    data = b'## Sheet: A\r\nX\tY\r\n1\t2\r\n\r\n## Sheet: B\r\nZ\tW\r\n3\t4\r\n'
    (source / name).write_bytes(data)
    out = tmp_path / 'out'
    result = build(source, out, capsys)
    assert not any(w['rule'] == 'missing_sheet_heading' for w in result['warnings'])
    assert (out / name).read_bytes() == data
    assert (out / (name + '.metadata.yaml')).read_bytes() == sidecar.read_bytes()
    if draft:
        assert yaml.safe_load(sidecar.read_bytes())['ai_draft'] is True
    assert aiw_ops.main(['--format', 'json', 'scenarios', 'check', str(out)]) == 0
    assert json.loads(capsys.readouterr().out)['digest'] == result['digest']
