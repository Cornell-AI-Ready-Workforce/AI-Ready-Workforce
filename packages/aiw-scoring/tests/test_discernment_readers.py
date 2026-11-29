"""A scored six-item cell reaches card requests, checked cards and the saved session record."""

import json
from dataclasses import asdict

import pytest
import unit_fixture
from cards_b_fixture import evidence_block
from test_engine_packet import A1
from test_library_runtime import packet_inputs, score_fixture
from test_library_s3 import selected_files
from unit_fixture import BINDING, RUBRIC

from aiw_scoring.candidate_table import ITEM_LISTS
from aiw_scoring.candidates_final import SIX_ITEMS, build_table
from aiw_scoring.rating_packet import parse_packet
from aiw_scoring.unit import compile_unit


@pytest.mark.parametrize('selected', [False, True])
def test_six_items_reach_real_card_writer_and_record(tmp_path, monkeypatch, selected):
    from test_draft15_contract import unit_files

    unit = compile_unit(selected_files() if selected else unit_files(), RUBRIC, BINDING)
    original = unit_fixture.Stub
    captured = []
    write = unit_fixture.score_and_write

    def capture(*args, **kwargs):
        value = write(*args, **kwargs)
        captured.append(value)
        return value

    class Rows(original):
        def send(self, body):
            request = json.loads(body)
            if request['response_format']['json_schema']['name'] == 'discernment_steps':
                text = request['messages'][0]['content']
                packet = text.split('<packet>\n', 1)[1].split('\n</packet>', 1)[0]
                table = build_table(parse_packet(packet)['trace'])
                rows = [dict(act=act, **dict.fromkeys(ITEM_LISTS, False), dis_things=[],
                             dis_hand_edit=table.kinds[act] == 'person_edit',
                             dis_unreasoned_edits=[]) for act, _ in table.rows]
                self.contents['discernment'] = json.dumps(dict(
                    dis_rows=rows, dis_final=[], cannot_assess_items=[], certainty=1,
                    flag=dict(acts=[], reason='', direction=None, raised=False)))
            return super().send(body)

    monkeypatch.setattr(unit_fixture, 'Stub', Rows)
    monkeypatch.setattr(unit_fixture, 'score_and_write', capture)
    scored, cards, _ = score_fixture(unit, packet_inputs(tmp_path), A1)
    assert scored.cells['discernment']['item_statuses']['dis_14'] == 'yes'
    _, entry, bodies, _ = captured[0]
    assert set(entry['dimensions']['discernment']['item_statuses']) == SIX_ITEMS
    data = next(value for value in (evidence_block(json.dumps(body).encode()) for body in bodies)
                if value['dimension'] == 'discernment')
    assert {row['step_id'] for row in data['steps']} == SIX_ITEMS
    card = asdict(cards)['cards']['discernment']
    ids = {row['step_id'] for row in card['did_well']}
    if card['next_step'] is not None:
        ids.add(card['next_step']['step_id'])
    assert ids <= SIX_ITEMS and 'dis_14' in ids
