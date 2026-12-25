"""House rules warn locally and never change the import decision."""

import json

import pytest

from scripts import aiw_ops
from aiw_ops_lib.house_rules import findings
from scenario_bundle_fixtures import SMOKE


def bundle(*items, prompt='Role\n\nEmail\n\n15 minutes', labels=('draft',)):
    return {
        'manifest': {
            'materials_dir': 'materials',
            'flow_config': {'look': {'accent': 'blue'}, 'deliverable_labels': dict.fromkeys(labels, 'label')},
            'authored_content': {'attempts': {'attempt_1': {'variants': [{'prompt': prompt}]}}},
        },
        'materials': {'attempt_1': list(items)},
    }


def email(sender, recipient, first, *, draft=False, primary=False):
    metadata = {'content_mode': 'source_html_v1', 'primary_source': primary}
    if draft:
        metadata.update(content_mode='output_html_v1', deliverable='draft',
                        deliverable_label='Note', path='outputs/Note')
    return {'file': 'message.html', 'metadata': metadata, 'content': (
        '<html data-profile="email"><body><main><header data-email>'
        f'<p data-field="from">{sender}</p><p data-field="to">{recipient}</p></header>'
        f'<section data-body><p>{first}</p></section></main></body></html>')}


YOU = '[You] &lt;you@example.org&gt;'


def test_email_direction_and_greeting():
    assert not findings(bundle(email('A', 'B', 'B,'), email('B', YOU, 'Hi,'),
                               email(YOU, 'A', '', draft=True)))
    bad = bundle(email('A', 'you@example.org', 'Hi [You],', primary=True),
                 email('A', YOU, '', draft=True))
    assert {item['rule'] for item in findings(bad)} == {'P10', 'P11', 'P12'}


def test_brief_counts_list_items_in_the_first_paragraph():
    labels = ('first', 'second')
    assert not findings(bundle(prompt='Role\n\n1. A\n\n2. B\n\nEmail\n\n15 minutes', labels=labels))
    assert [row['rule'] for row in findings(bundle(labels=labels))] == ['P14']
    assert findings(bundle(prompt='Role\n\nEmail\n\nExtra\n\n15 minutes'))[0]['rule'] == 'P14'
    assert findings(bundle(prompt='Role\n\nEmail\n\n15 minutes. Use the templates.'))[0]['rule'] == 'P14'


@pytest.mark.parametrize('body', ['', '<p></p>'])
def test_document_draft_needs_a_body_block_even_when_blank(body):
    draft = {'file': 'note.html', 'metadata': {'content_mode': 'output_html_v1', 'deliverable': 'draft',
             'path': 'draft/Note', 'deliverable_label': 'Note'},
             'content': f'<html data-profile="document"><body><main><h1>A</h1>{body}</main></body></html>'}
    assert [row['rule'] for row in findings(bundle(draft))] == ([] if body else ['body'])


def test_only_task_one_names_and_identifiers_in_task_two_raise_a_warning():
    data = bundle()
    data['scoring'] = {'binding': 'binding.json', 'files': {
        'binding.json': json.dumps({'facts': [{'task': i, 'approved': {'file': str(i)}} for i in (1, 2)]}),
        '1': json.dumps({'notes': 'Ada Lane, AB-129, KL-14 and Kim West-Smith'}),
        '2': json.dumps({'notes': 'Bob Park, KL-14 and Kim West-Smith'}),
    }}
    data['materials']['attempt_2'] = [
        {'file': name, 'content': text, 'metadata': {}} for name, text in
        [('a', 'Ada Lane'), ('b', 'AB-129'), ('c', 'Kim West-Smith KL-14 AB-1290')]]
    rows = findings(data)
    assert [row['path'] for row in rows] == ['materials/attempt_2/a', 'materials/attempt_2/b']
    assert all(row['rule'] == 'leftovers' and row['detail'] for row in rows)
    assert 'Ada Lane' not in json.dumps(rows)


def test_cli_warnings_include_paths_without_blocking_the_import_check(capsys):
    assert aiw_ops.main(['--format', 'json', 'scenarios', 'check', str(SMOKE)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['ok']
    assert {row['rule'] for row in result['warnings']} >= {'P13', 'look'}
    assert all(set(row) == {'rule', 'path', 'detail'} for row in result['warnings'])


def test_empty_source_paragraph_and_explicit_line_break_are_distinct():
    item = {'file': 'source.html', 'metadata': {'content_mode': 'source_html_v1'},
            'content': '<html data-profile="document"><body><main><p><br></p></main></body></html>'}
    assert findings(bundle(item)) == []
    item['content'] = item['content'].replace('<br>', '')
    assert [row['rule'] for row in findings(bundle(item))] == ['body']


def test_stored_draft_with_only_headers_has_no_editable_body():
    draft = {'file': 'draft.json', 'metadata': {'content_mode': 'document_v1', 'deliverable': 'draft',
             'path': 'draft/Note', 'deliverable_label': 'Note'},
             'content': json.dumps({'presentation_type': 'document', 'blocks': [{'block_type': 'heading'}]})}
    assert [row['rule'] for row in findings(bundle(draft))] == ['body']
