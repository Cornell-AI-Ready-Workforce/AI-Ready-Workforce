"""Each new engine step reaches AF and chat with unchanged legacy wording."""

import pytest
from aiw_scoring.engine_api import compile_unit, step_questions
from aiw_scoring.library import load_entries, load_snapshot

from app.services.steps_af_phrases import AF_PHRASES
from app.services.steps_chat import _card_moves
from app.services.steps_feedback import af_steps, af_steps_line
from app.services.steps_wording import steps_wording
from scripts.build_recovery_day_unit import recovery_day_unit
from test_steps_wording import records

SIX = ('dis_1', 'dis_2', 'dis_3', 'dis_4', 'dis_12', 'dis_14')


def rubric():
    unit = recovery_day_unit('recovery_day_v3')
    return compile_unit(unit['files'], unit['rubric'], unit['binding']).rubric


@pytest.mark.parametrize('item', SIX)
def test_new_engine_af_and_chat_each_name_only_the_scored_step(item):
    spec = rubric()
    assert set(spec.inventory()['scored']['discernment']) == set(SIX)
    wording = steps_wording(None, library_questions={})
    changed = af_steps(*records(spec, [item]), spec, wording)
    assert [row['step_id'] for row in changed] == [item]
    assert AF_PHRASES[item] in af_steps_line(changed, wording)
    cards = dict(discernment=dict(did_well=[], improve=[dict(line_id=item, quote=None)]))
    moves = _card_moves(cards, wording.questions)
    assert [row['move_id'] for row in moves] == [item]
    assert moves[0]['rule'] == step_questions()[item]


def test_new_hand_edit_wording_is_byte_equal_in_all_three_copies():
    entry = load_entries(snapshot=load_snapshot('s3'))['dis_14']
    assert entry['question'].encode() == step_questions()['dis_14'].encode() == (
        b"Changes the content of the AI's output by hand")
    assert entry['phrase'].encode() == AF_PHRASES['dis_14'].encode() == (
        b"changed the content of the AI's work by hand")
    assert entry['name'] == entry['question']
    assert entry['nested_in'] is None and entry['chain'] is None and entry['focus'] is False
    assert entry['opportunity_need'].encode() == (
        b"An AI-written deliverable that the person can edit and save, so that the person can add, "
        b"change or remove content by hand.")
