"""The opt-in source email contract; legacy sources keep their authored bytes and text."""

import os
from pathlib import Path

from lxml import html
import pytest

from app.content.formats import canonical_write, format_spec
from app.content.source_html_rules import SourceHTMLValidationError
from app.core.source_html import extract_source_text, quote_verified, static_source_stamp, validate_source_html

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures/source_html_v1'
FIELDS = (('from', 'Alex &lt;alex@example.test&gt;'), ('to', 'Team'), ('cc', 'Review'), ('bcc', 'Archive'),
          ('date', 'Monday'), ('subject', 'Schedule'))
HEADER = '<header data-email>' + ''.join(f'<p data-field="{name}">{value}</p>' for name, value in FIELDS) + '</header>'
BODY = '<section data-body><p>First <strong>body</strong> paragraph.</p><p>Second paragraph.</p></section>'
EMAIL = ('<!DOCTYPE html><html lang="en" data-profile="email"><head><meta charset="utf-8">'
         '<title>Schedule</title></head><body><main>' + HEADER + BODY + '</main></body></html>')


@pytest.mark.parametrize('omitted', [(), ('date',), ('cc', 'bcc', 'date')])
def test_source_email_accepts_values_only_and_restores_labels_for_readers(omitted):
    content = EMAIL
    for name, value in FIELDS:
        if name in omitted:
            content = content.replace(f'<p data-field="{name}">{value}</p>', '')
    validate_source_html(content)
    assert static_source_stamp(content) is not None
    assert canonical_write(content, {'content_mode': 'source_html_v1'}) == (content, 'source_html_v1')
    projection = extract_source_text(content)
    assert projection == {
        'title': 'Schedule', 'data': [],
        'text': 'From: Alex <alex@example.test>\n\nTo: Team\n\n'
                + ('' if 'cc' in omitted else 'Cc: Review\n\n')
                + ('' if 'bcc' in omitted else 'Bcc: Archive\n\n')
                + ('' if 'date' in omitted else 'Date: Monday\n\n')
                + 'Subject: Schedule\n\nFirst body paragraph.\n\nSecond paragraph.',
    }
    assert quote_verified('Alex <alex@example.test>', projection)
    assert quote_verified('From: Alex <alex@example.test>', projection)
    if 'date' not in omitted:
        assert quote_verified('Monday\n\nSubject: Schedule', projection)
    assert format_spec('source_html_v1').read_text(content) == '# Schedule\n\n' + projection['text']


@pytest.mark.parametrize('name', ['from', 'to', 'subject'])
@pytest.mark.parametrize('blank', [False, True], ids=['missing', 'blank'])
def test_source_email_requires_header_values(name, blank):
    field = next(value for field_name, value in FIELDS if field_name == name)
    old = f'<p data-field="{name}">{field}</p>'
    content = EMAIL.replace(old, f'<p data-field="{name}"> \t </p>' if blank else '')
    with pytest.raises(SourceHTMLValidationError) as caught:
        validate_source_html(content)
    assert (caught.value.rule, caught.value.detail) == ('source_email_field_missing', name)


@pytest.mark.parametrize('old, new, rule', [
    ('</header>', '<p data-field="to">Other</p></header>', 'source_email_field_repeated'),
    ('</header>', '<p data-field="bcc">Hidden</p></header>', 'source_email_field_repeated'),
    ('</header>', '<p data-field="private-value">Hidden</p></header>', 'source_email_field_unknown'),
    ('<p data-field="to">Team</p>', '<p data-field="to">To: Team</p>', 'source_email_field_label'),
    ('<p data-field="from">', '<p data-field="from"><strong> FROM : </strong>', 'source_email_field_label'),
    ('<p data-field="cc">', '<p data-field="cc">Subject: ', 'source_email_field_label'),
    ('<header data-email>', '<header>', 'source_email_structure'),
    ('<section data-body>', '<section>', 'source_email_structure'),
    ('<p data-field="date">Monday</p>', '<div data-field="date">Monday</div>', 'source_email_structure'),
    ('</header>', 'Unlabelled text</header>', 'source_email_structure'),
    ('</main>', HEADER + '</main>', 'source_email_structure'),
    ('</main>', BODY + '</main>', 'source_email_structure'),
    (HEADER + BODY, BODY + HEADER, 'source_email_structure'),
    (HEADER + BODY, '<div>' + HEADER + '</div>' + BODY, 'source_email_structure'),
    ('</section>', '<p data-field="to">Other</p></section>', 'source_email_structure'),
    ('</section>', '<div data-email></div></section>', 'source_email_structure'),
    ('</section>', '<div data-body></div></section>', 'source_email_structure'),
    ('<p data-field="cc">Review</p><p data-field="bcc">Archive</p>',
     '<p data-field="bcc">Archive</p><p data-field="cc">Review</p>', 'source_email_field_order'),
], ids=['repeated', 'repeated-bcc', 'unknown', 'label', 'inline-label', 'cross-label', 'header-marker', 'body-marker',
        'field-element', 'header-text', 'two-headers', 'two-bodies', 'body-first', 'different-parents',
        'field-outside-header', 'email-marker-element', 'body-marker-element', 'field-order'])
def test_source_email_refuses_bad_headers_with_named_errors(old, new, rule):
    with pytest.raises(SourceHTMLValidationError) as caught:
        validate_source_html(EMAIL.replace(old, new))
    assert caught.value.rule == rule
    assert 'private-value' not in str(caught.value)


@pytest.mark.parametrize('character', ['\u200b', '\u200c', '\u200d', '\ufeff'])
@pytest.mark.parametrize('value, rule', [('', 'source_email_field_missing'), ('To: Team', 'source_email_field_label')])
def test_source_email_checks_required_values_after_removing_zero_width_characters(character, value, rule):
    content = EMAIL.replace('<p data-field="bcc">Archive</p>', '')
    content = content.replace('<p data-field="to">Team</p>', f'<p data-field="to">{character}{value}</p>')
    with pytest.raises(SourceHTMLValidationError) as caught:
        validate_source_html(content)
    assert (caught.value.rule, caught.value.detail) == (rule, 'to')


def test_stored_source_email_twins_have_the_same_projection_and_verified_header_quote():
    plain = (FIXTURES / 'schedule-email-plain.html').read_text(encoding='utf-8')
    templated = (FIXTURES / 'schedule-email.html').read_text(encoding='utf-8')
    validate_source_html(plain)
    validate_source_html(templated)
    projection = extract_source_text(templated)
    assert projection == extract_source_text(plain)
    assert quote_verified('Alex <alex@example.test>', projection)


def test_unprofiled_source_keeps_marker_attributes_as_ordinary_html():
    content = EMAIL.replace(' data-profile="email"', '').replace('<p data-field="to">Team</p>', '')
    validate_source_html(content)
    assert canonical_write(content, {'content_mode': 'source_html_v1'}) == (content, 'source_html_v1')
    assert extract_source_text(content)['text'] == (
        'Alex <alex@example.test>\n\nReview\n\nArchive\n\nMonday\n\nSchedule\n\nFirst body paragraph.\n\nSecond paragraph.')


@pytest.mark.parametrize('old, new, rule', [
    ('Team</p>', '<img src="https://example.test/pixel">Team</p>', 'source_external_resource'),
    ('<p data-field="to">', '<p data-field="to" onclick="draw()">', 'source_data_block_missing'),
    ('</section>', '<script>draw()</script></section>', 'source_data_block_missing'),
    ('<p data-field="to">', '<p data-field="to" style="color:red">', 'source_color_literal'),
])
def test_source_email_keeps_existing_safety_checks(old, new, rule):
    with pytest.raises(SourceHTMLValidationError) as caught:
        validate_source_html(EMAIL.replace(old, new))
    assert caught.value.rule == rule


@pytest.mark.skipif(not os.environ.get('AIW_SOURCE_EMAIL_V3_PATH'), reason='AIW_SOURCE_EMAIL_V3_PATH is absent')
def test_external_v3_email_matches_the_templated_projection():
    # This private authored file is data only; never execute or copy its body into the test suite.
    original = Path(os.environ['AIW_SOURCE_EMAIL_V3_PATH']).read_text(encoding='utf-8')
    before = extract_source_text(original)
    root = html.document_fromstring(original)
    assert root.get('data-profile') is None
    root.set('data-profile', 'email')
    main = root.find('body/main')
    header = main.find('header')
    header.set('data-email', '')
    for field in header:
        label, separator, value = field.text.partition(':')
        assert separator and label.lower() in {'from', 'to', 'cc', 'bcc', 'date', 'subject'}
        field.set('data-field', label.lower())
        field.text = value.lstrip()
    header[:] = sorted(header, key=lambda field: ('from', 'to', 'cc', 'bcc', 'date', 'subject').index(field.get('data-field')))
    section = html.Element('section', {'data-body': ''})
    section.extend(child for child in list(main) if child is not header)
    main.append(section)
    templated = '<!DOCTYPE html>\n' + html.tostring(root, encoding='unicode')
    validate_source_html(original)
    validate_source_html(templated)
    assert canonical_write(original, {'content_mode': 'source_html_v1'}) == (original, 'source_html_v1')
    assert extract_source_text(templated) == before
    assert quote_verified(header[0].text, extract_source_text(templated))
