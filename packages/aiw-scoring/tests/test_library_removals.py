"""Representative s1 removals leave the request, score and cards when deselected."""

import pytest
from test_engine_packet import A1, A2
from test_library_runtime import packet_inputs, score_fixture, unit_pair

from aiw_scoring.library_selection import GATE_PARENTS
from aiw_scoring.prompts import generate_prompts


@pytest.fixture(scope="module")
def inputs(tmp_path_factory):
    return packet_inputs(tmp_path_factory.mktemp("removals"))


@pytest.mark.parametrize("item,scenario,sid", [
    # Cover ordinary, shared-source, graded, overlay, derived and protected removals.
    ("des_2", "rd", A1),
    ("des_20", "rd", A1),
    ("del_5", "rd", A1),
    ("del_6", "rd", A1),
    ("dis_9", "rd", A1),
    ("dis_13", "rd", A1),
    ("dil_1", "rd", A1),
    ("dil_4", "rd", A1),
    ("dil_6", "rd", A1),
    ("dil_8", "rd", A1),
    ("dis_8", "acme", A2),
    ("dil_4", "acme", A2),
    ("dil_4", "acme", A1),
])
def test_each_removable_item_leaves_request_and_score(inputs, item, scenario, sid):
    removed = {item} | {gate for gate, parent in GATE_PARENTS.items() if parent == item}
    _, unit = unit_pair(scenario, removed)
    scored, cards, facts = score_fixture(unit, inputs, sid)
    schema = generate_prompts(unit.rubric, facts).schemas
    for dimension in schema:
        markers = schema[dimension]["properties"]["cannot_assess_items"]
        enum = markers["items"]["properties"]["item"]["enum"]
        assert not removed & set(enum)
        assert not removed & scored.cells[dimension]["item_statuses"].keys()
        assert not removed & {line.step_id for line in cards.cards[dimension].did_well}
        nxt = cards.cards[dimension].next_step
        assert nxt is None or nxt.step_id not in removed
    statuses = {key for cell in scored.cells.values() for key in cell["item_statuses"]
                if key in unit.rubric.tiers}
    expected = (29 if scenario == "rd" else 30) - int(item != "dil_4" or scenario != "rd")
    assert len(statuses) == expected
