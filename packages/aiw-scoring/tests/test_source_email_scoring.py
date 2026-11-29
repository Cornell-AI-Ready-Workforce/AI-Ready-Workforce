"""Source email scoring text stays equal to the original labelled HTML."""

import os
from pathlib import Path

import pytest
from lxml import html

from aiw_scoring.html_text import source_text

FIXTURES = Path(__file__).resolve().parents[3] / 'apps/api/fixtures/source_html_v1'
PLAIN = (FIXTURES / 'schedule-email-plain.html').read_text(encoding='utf-8')


def _templated(plain):
    root = html.document_fromstring(plain)
    assert root.get('data-profile') is None
    root.set('data-profile', 'email')
    main = root.find('body/main')
    header = main.find('header')
    header.set('data-email', '')
    for field in header:
        name, separator, value = field.text.partition(':')
        assert separator and name.lower() in ('from', 'to', 'cc', 'bcc', 'date', 'subject')
        field.set('data-field', name.lower())
        field.text = value.lstrip()
    header[:] = sorted(
        header,
        key=lambda field: ('from', 'to', 'cc', 'bcc', 'date', 'subject').index(
            field.get('data-field')),
    )
    section = html.Element('section', {'data-body': ''})
    section.extend(child for child in list(main) if child is not header)
    main.append(section)
    return '<!DOCTYPE html>\n' + html.tostring(root, encoding='unicode')


@pytest.mark.parametrize('cc', [True, False])
@pytest.mark.parametrize('date', [True, False])
def test_source_email_scoring_text_equals_the_plain_form(cc, date):
    plain = PLAIN if cc else PLAIN.replace('<p>Cc: Review</p>', '')
    if not date:
        plain = plain.replace('<p>Date: Monday</p>', '')
    expected = (
        '# Schedule\n\nFrom: Alex <alex@example.test>\n\nTo: Team\n\n'
        + ('Cc: Review\n\n' if cc else '')
        + 'Bcc: Archive\n\n' + ('Date: Monday\n\n' if date else '')
        + 'Subject: Date: moved\n\nFirst body paragraph.\n\nSecond paragraph.'
    )
    assert source_text(plain) == expected
    assert source_text(_templated(plain)) == expected


def test_source_email_stored_twins_have_identical_scoring_text():
    templated = (FIXTURES / 'schedule-email.html').read_text(encoding='utf-8')
    assert source_text(templated) == source_text(PLAIN)


def test_source_email_markers_without_a_profile_keep_the_original_text():
    content = _templated(PLAIN).replace(' data-profile="email"', '')
    assert source_text(content) == (
        '# Schedule\n\nAlex <alex@example.test>\n\nTeam\n\nReview\n\nArchive'
        '\n\nMonday\n\nDate: moved'
        '\n\nFirst body paragraph.\n\nSecond paragraph.'
    )


@pytest.mark.skipif(
    not os.environ.get('AIW_SOURCE_EMAIL_V3_PATH'), reason='AIW_SOURCE_EMAIL_V3_PATH is absent',
)
def test_source_email_external_v3_scoring_text_equals_the_plain_form():
    # The private file supplies comparison data only; its body never enters the fixtures.
    plain = Path(os.environ['AIW_SOURCE_EMAIL_V3_PATH']).read_text(encoding='utf-8')
    assert source_text(_templated(plain)) == source_text(plain)
