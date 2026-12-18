"""Judge repairs must be possible with the exact items offered by a scoring unit."""

import pytest
import test_engine_score
from candidates_scripted import Scripted
from draft7_fixture import empty
from library_fixture import library_unit
from test_engine_packet import A1
from test_library_s3 import selected_files
from test_packets import render, trace, turn_event
from unit_fixture import BINDING, RUBRIC

from aiw_scoring.engine_context import build_context
from aiw_scoring.engine_packet import Packet
from aiw_scoring.engine_score import PreparedSession, check_facts, derive_cell, facts_overlay
from aiw_scoring.judge_checkpoint import project_dimension, restore_dimension
from aiw_scoring.prompts import generate_prompts
from aiw_scoring.rating_packet import parse_packet
from aiw_scoring.unit import compile_unit

world = test_engine_score.world


def failed(unit):
    spec = unit.rubric
    facts = check_facts(spec, 1, unit.facts[1], facts_overlay(unit.binding))
    packet = Packet(*render(trace(turn_event("assistant_turn_failed", 3))))
    context = build_context(packet.text, facts, timing=True, spec=spec)
    prepared = PreparedSession(packet, parse_packet(packet.text), context)
    return dict(rubric=spec, facts=facts, prepared=prepared)


def reply(scope, dim, items):
    schema = generate_prompts(scope["rubric"], scope["facts"]).schemas[dim]
    data = {key: value for key, value in empty(dim).items() if key in schema["properties"]}
    data["cannot_assess_items"] = [
        dict(item=item, ref="X1", reason="ai_turn_failed", note="") for item in items
    ]
    return data


@pytest.mark.parametrize("library,dim,removed", [
    ("s1", "delegation", "del_10"),
    ("s3", "delegation", "del_11"),
    ("s3", "diligence", "dil_2"),
    ("s1", "discernment", "dis_9"),
])
def test_failed_turn_repairs_only_visible_steps(world, library, dim, removed):
    unit = (library_unit({removed}) if library == "s1"
            else compile_unit(selected_files({removed}), RUBRIC, BINDING))
    scope = failed(unit)
    required = {
        "delegation": ("del_10", "del_11"),
        "diligence": ("dil_1", "dil_2"),
        "discernment": ("dis_1", "dis_2", "dis_3", "dis_4", "dis_8", "dis_9", "dis_10", "dis_12"),
    }[dim]
    visible = [step for step in required if step != removed]
    good = reply(scope, dim, visible)
    expected = derive_cell(unit.rubric, dim, good, scope["facts"], scope["prepared"].context)
    transport = Scripted([reply(scope, dim, []), good, good])
    score = test_engine_score.score(
        world, A1, transport, **scope,
        restored={d: dict(level=None, lower_bound=False)
                  for d in test_engine_score.DIMS if d != dim},
    )
    assert len(transport.bodies) == 2
    assert score.cells[dim] == expected
    assert score.cells[dim]["raw_answer"] == good
    assert removed not in expected["item_statuses"]
    assert all(expected["item_statuses"][k] == "cannot_assess" for k in visible)
    saved = project_dimension(dim, expected, **scope)
    assert restore_dimension(dim, saved, **scope) == saved
