"""House rules warn locally and never change the import decision."""

import json
import shutil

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
    return {'file': 'message.html', 'title': metadata.get('path', 'Message'), 'metadata': metadata, 'content': (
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
    assert not findings(bundle(labels=labels))
    assert findings(bundle(prompt='Role\n\nEmail\n\nExtra\n\n15 minutes'))[0]['rule'] == 'P14'
    assert findings(bundle(prompt='Role\n\nEmail\n\n15 minutes. Use the templates.'))[0]['rule'] == 'P14'


@pytest.mark.parametrize('body', ['', '<p></p>'])
def test_document_draft_needs_a_body_block_even_when_blank(body):
    draft = {'file': 'note.html', 'title': 'draft/Note',
             'metadata': {'content_mode': 'output_html_v1', 'deliverable': 'draft',
                          'path': 'draft/Note', 'deliverable_label': 'Note'},
             'content': f'<html data-profile="document"><body><main><h1>A</h1>{body}</main></body></html>'}
    assert [row['rule'] for row in findings(bundle(draft))] == ([] if body else ['body'])


def two_tasks(notes):
    data = bundle()
    data['scoring'] = {'binding': 'binding.json', 'files': {
        'binding.json': json.dumps({'facts': [{'task': i, 'approved': {'file': str(i)}} for i in (1, 2)]}),
        '1': json.dumps({'notes': notes}),
        '2': json.dumps({'notes': 'Bob Park, KL-14 and Kim West-Smith'}),
    }}
    data['materials']['attempt_2'] = []
    return data


def test_only_task_one_names_and_identifiers_in_task_two_raise_a_warning():
    data = two_tasks('Ada Lane, AB-129, KL-14 and Kim West-Smith')
    data['materials']['attempt_2'] = [
        {'file': name, 'title': name, 'content': text, 'metadata': {}} for name, text in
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
    draft = {'file': 'draft.json', 'title': 'draft/Note',
             'metadata': {'content_mode': 'document_v1', 'deliverable': 'draft',
                          'path': 'draft/Note', 'deliverable_label': 'Note'},
             'content': json.dumps({'presentation_type': 'document', 'blocks': [{'block_type': 'heading'}]})}
    assert [row['rule'] for row in findings(bundle(draft))] == ['body']


def test_numeric_draft_path_does_not_stop_check(tmp_path, capsys):
    folder = shutil.copytree(SMOKE, tmp_path / 'bundle')
    path = folder / 'materials/attempt_1/templates/decision_memo.md.metadata.yaml'
    path.write_text(path.read_text().replace('path: templates/decision_memo.md', 'path: 2026'))
    assert aiw_ops.main(['--format', 'json', 'scenarios', 'check', str(folder)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['ok']
    assert any(w['path'] == str(path.relative_to(folder)) and w['rule'] == 'P13' for w in result['warnings'])


def test_numeric_task_two_path_uses_the_validated_title():
    data = two_tasks('AB-129')
    data['materials']['attempt_2'] = [{'file': 'f', 'title': '2026', 'metadata': {'path': 2026}, 'content': 'AB-129'}]
    assert [w['rule'] for w in findings(data)] == ['leftovers']


def draft(key):
    return {'file': key, 'title': key, 'metadata': {'deliverable': key, 'deliverable_label': key}}


@pytest.mark.parametrize(('name', 'label', 'rules'), [
    ('Agenda.csv', 'Agenda', []), ('Agenda.xlsx', 'Agenda', []),
    ('Agenda.csv', 'Agenda.csv', []), ('Agenda.xlsx', 'Agenda.xlsx', []),
    ('Agenda.csv', 'Budget', ['P13']), ('Agenda.xlsx', 'Budget', ['P13']),
    ('Agenda.md', 'Agenda', ['P13']), ('Agenda.csv.csv', 'Agenda.csv', ['P13']),
])
def test_draft_labels_can_omit_only_the_table_extension(name, label, rules):
    item = draft('agenda')
    item['title'] = f'outputs/{name}'
    item['metadata']['deliverable_label'] = label
    assert [w['rule'] for w in findings(bundle(item))] == rules


def test_list_advice_counts_drafts_per_task():
    data = bundle(draft('a'), labels=('a', 'b', 'c'))
    attempts = data['manifest']['authored_content']['attempts']
    attempts['attempt_2'] = attempts['attempt_1']
    data['materials']['attempt_2'] = [draft('b'), draft('c')]
    assert findings(data) == [{
        'rule': 'P14', 'path': 'manifest.yaml#authored_content.attempts.attempt_2.variants[0].prompt',
        'detail': 'This task has 2 deliverables. Use a numbered list if they are separate asks.',
    }]


@pytest.mark.parametrize('keys', [('a',), ('a', 'b', 'c')])
def test_two_asks_can_use_one_or_three_drafts(keys):
    data = bundle(*(draft(key) for key in keys), prompt='Role\n1. A\n2. B\n\nEmail\n\n15 minutes', labels=keys)
    assert not findings(data)


def test_numbered_list_must_end_the_first_paragraph():
    data = bundle(draft('a'), draft('b'), labels=('a', 'b'),
                  prompt='Role\n1. A\n2. B\nExtra\n\nEmail\n\n15 minutes')
    assert [w['detail'] for w in findings(data)] == ['The numbered list must end the first paragraph.']


def test_last_numbered_item_can_continue_on_indented_lines():
    data = bundle(draft('a'), draft('b'), prompt='Role\n1. A\n2. B\n   C\n\tD\n\nEmail\n\n15 minutes')
    assert not findings(data)


@pytest.mark.parametrize('first', ['Hi, A.', 'Hi,\u00a0<br>A.'])
def test_greeting_can_share_the_first_line(first):
    assert not findings(bundle(email('A', YOU, first)))


@pytest.mark.parametrize('first', ['Hi, [You]', 'Hi, [Your name]'])
def test_placeholder_in_greeting_is_flagged(first):
    assert [w['rule'] for w in findings(bundle(email('A', YOU, first)))] == ['P11']


def test_you_must_start_the_address():
    address = 'Vendor &lt;thankyou@vendor.example&gt;'
    assert not findings(bundle(email('A', address, 'B,'), email(YOU, address, '', draft=True)))


@pytest.mark.parametrize('separator', [', ', '; ', '<br>'])
def test_group_email_is_exempt_from_recipient_and_greeting_rules(separator):
    message = email('A', 'you@example.org' + separator + 'b@example.org', 'B,', primary=True)
    assert not findings(bundle(message))


@pytest.mark.parametrize('separator', [' and ', '<br>'])
def test_group_email_with_display_names_is_exempt(separator):
    message = email('A', YOU + separator + 'B &lt;b@x&gt;', 'Hi [You],')
    assert not findings(bundle(message))


def test_comma_in_display_name_is_one_recipient():
    message = email('A', '[You], Analyst &lt;you@example.org&gt;', 'Hi [You],')
    assert [w['rule'] for w in findings(bundle(message))] == ['P10', 'P11']


def test_task_two_brief_is_checked_for_leftovers():
    data = two_tasks('AB-129')
    data['manifest']['authored_content']['attempts']['attempt_2'] = {
        'variants': [{'prompt': 'Role AB-129\n\nEmail\n\n15 minutes'}]}
    assert [(row['rule'], row['path']) for row in findings(data)] == [
        ('leftovers', 'manifest.yaml#authored_content.attempts.attempt_2.variants[0].prompt')]


@pytest.mark.parametrize('name', ["Ada O'Neil", 'Ada McDonald', 'Ada de Souza', 'Élodie Noël', 'Ada O’Neil'])
def test_task_one_name_variants(name):
    data = two_tasks(name)
    data['materials']['attempt_2'] = [{'title': 'File', 'file': 'f', 'content': name, 'metadata': {}}]
    assert [w['rule'] for w in findings(data)] == ['leftovers']


@pytest.mark.parametrize(('notes', 'text'), [('Ada Lane', "Ada Lane's note"), ('Ada Lane’s note', 'Ada Lane')])
def test_task_one_name_matches_across_possessive_forms(notes, text):
    data = two_tasks(notes)
    data['materials']['attempt_2'] = [{'title': 'File', 'file': 'f', 'content': text, 'metadata': {}}]
    assert [w['rule'] for w in findings(data)] == ['leftovers']


def test_possessive_name_in_task_two_facts_is_shared():
    data = two_tasks("Ada O'Neil")
    data['scoring']['files']['2'] = json.dumps({'notes': "Ada O'Neil’s note"})
    data['materials']['attempt_2'] = [{'title': "Ada O'Neil", 'file': 'f', 'content': '', 'metadata': {}}]
    assert not findings(data)


def test_blank_source_table_is_not_an_empty_paragraph():
    item = {'file': 'source.html', 'metadata': {'content_mode': 'source_html_v1'},
            'content': '<html data-profile="document"><body><main>'
                       '<table><tr><td></td></tr></table></main></body></html>'}
    assert not findings(bundle(item))


def test_empty_source_paragraph_in_a_table_cell_is_allowed():
    item = {'file': 'source.html', 'metadata': {'content_mode': 'source_html_v1'},
            'content': '<html data-profile="document"><body><main>'
                       '<table><tr><td>A</td><td><p></p></td></tr></table></main></body></html>'}
    assert not findings(bundle(item))


def test_draft_with_nested_paragraph_has_editable_body():
    item = draft('a')
    item['metadata']['content_mode'] = 'output_html_v1'
    item['metadata']['path'] = 'a'
    item['content'] = '<html data-profile="document"><body><main><section><p></p></section></main></body></html>'
    assert not findings(bundle(item))


@pytest.mark.parametrize('recipient', ['You', '[Your name] &lt;name@x.example&gt;', 'person@example.org'])
def test_primary_source_checks_recipient_and_greeting_without_participant_marker(recipient):
    message = email('A', recipient, 'Hi [You],', primary=True)
    assert [w['rule'] for w in findings(bundle(message))] == ['P10', 'P11']


@pytest.mark.parametrize('field', ['cc', 'bcc'])
def test_participant_email_with_a_copy_still_checks_the_greeting(field):
    message = email('A', YOU, 'Hi [You],')
    message['content'] = message['content'].replace('</header>', f'<p data-field="{field}">b@example.org</p></header>')
    assert [w['rule'] for w in findings(bundle(message))] == ['P11']


def test_list_numbering_must_start_at_one_and_have_no_gaps():
    data = bundle(draft('a'), draft('b'), prompt='Role\n1. A\n3. B\n\nEmail\n\n15 minutes')
    assert [w['rule'] for w in findings(data)] == ['P14']


def test_shared_hyphenated_title_is_not_a_task_one_name():
    data = two_tasks('Post-Order Review')
    data['scoring']['files']['2'] = json.dumps({'notes': 'Post-Order Review'})
    data['materials']['attempt_2'] = [{'title': 'Post-Order Review', 'file': 'f', 'content': '', 'metadata': {}}]
    assert not findings(data)


@pytest.mark.parametrize(('notes', 'markup'), [('Ada Lane', 'Ada <strong>Lane</strong>'),
                                              ('AB-129', 'AB-<em>129</em>')])
def test_task_one_leftovers_across_inline_tags(notes, markup):
    data = two_tasks(notes)
    data['materials']['attempt_2'] = [{'title': 'File', 'file': 'f', 'metadata': {'content_mode': 'source_html_v1'},
                                       'content': f'<html><body><main><p>{markup}</p></main></body></html>'}]
    assert [w['rule'] for w in findings(data)] == ['leftovers']
