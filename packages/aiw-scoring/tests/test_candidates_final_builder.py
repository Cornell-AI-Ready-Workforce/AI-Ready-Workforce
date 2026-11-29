"""The d15 block is an ordered list of rows and unique earlier written titles."""

import pytest
from candidates_final_fixture import encoded_trace

from aiw_scoring.candidates import BUILDERS
from aiw_scoring.candidates_final import render_block


def test_golden_titles_and_row_scope():
    trace = encoded_trace('M1 A1 M2 R1 M3 R2:person_edit R3 M4:person_answer R4 X1 M5 S')
    for entry in trace:
        if entry['id'] in {'R1', 'R2', 'R4'}:
            entry['title'] = 'Plan'
        elif entry['id'] == 'R3':
            entry['title'] = 'Staff note'
    assert render_block(BUILDERS['discernment_table'](trace)) == (
        b'M2: none\nM3: Plan\nR2: Plan\nM4: Plan; Staff note\nM5: Plan; Staff note')


@pytest.mark.parametrize('entries, expected', [
    ('M1 R1:person_edit', b'R1: none'), ('M1', b'none'),
    ('A1 R1 M2', b'M2: none'),
    ('M1 A1 X1 C1 F1 P1 D1 S ?:missing', b'none'),
])
def test_edges_and_untitled_revision(entries, expected):
    assert render_block(BUILDERS['discernment_table'](encoded_trace(entries))) == expected


def test_utf8_titles_and_only_ai_revisions_add_titles():
    trace = encoded_trace('R1:person_edit A1:ai_question R2 M2 R3:person_restore M3')
    for entry in trace:
        entry['title'] = 'Café' if entry['id'] == 'R2' else 'Ignored'
    assert render_block(BUILDERS['discernment_table'](trace)) == (
        'R1: none\nM2: Café\nR3: Café\nM3: Café'.encode())
