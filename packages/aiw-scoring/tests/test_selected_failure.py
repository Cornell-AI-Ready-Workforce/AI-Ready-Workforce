"""Judge repairs must be possible with the exact items offered by a scoring unit."""

from copy import deepcopy

import pytest
import test_engine_score
from candidates_final_fixture import request
from candidates_scripted import Scripted
from draft7_fixture import empty, named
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


@pytest.mark.parametrize("library", ["s1", "s3"])
@pytest.mark.parametrize(
    "events", ["M1 A1 R3 M2 X1 S", "M1 X1 M2 A1 R3 S"], ids=["file-before", "file-after"],
)
def test_failed_turn_does_not_hide_an_assessable_source_check(library, events):
    unit = (library_unit({"dil_1"}) if library == "s1"
            else compile_unit(selected_files({"dil_1"}), RUBRIC, BINDING))
    req = request(events)
    assert req.context["case"] == 2
    data = reply(dict(rubric=unit.rubric, facts=req.facts), "diligence", [])
    original = deepcopy(data)
    cell = derive_cell(unit.rubric, "diligence", data, req.facts, req.context)
    assert "dil_1" not in cell["item_statuses"]
    assert cell["item_statuses"]["dil_9"] == "no"
    assert cell["level"] == 1 and cell["lower_bound"] is False
    assert data == cell["raw_answer"] == original
    assert cell["joined_answer"]["cannot_assess_items"] == []
    assert cell["record"]["marker_adjustments"] == []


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


@pytest.mark.parametrize("library", ["s1", "s3"])
@pytest.mark.parametrize("omit_general", [False, True])
@pytest.mark.parametrize("check,expected", [
    ("absent", "cannot_assess"), ("unsourced", "no"), ("sourced", "yes"),
])
def test_verification_keeps_the_source_step_when_its_parent_is_hidden(
    library, omit_general, check, expected,
):
    removed = {"dil_1", "dil_2"} if omit_general else {"dil_1"}
    unit = (library_unit(removed) if library == "s1"
            else compile_unit(selected_files(removed), RUBRIC, BINDING))
    scope = failed(unit)
    spec, facts, context = unit.rubric, scope["facts"], scope["prepared"].context
    dim = "diligence"
    data = reply(scope, dim, [] if omit_general else ["dil_2"])
    if check != "absent":
        basis = facts["sources"][1]["id"] if check == "sourced" else "none"
        item = facts["things_that_matter"][0]["items"][0]["id"]
        data["dil_named_checks"] = [
            dict(named("M1", reported=None, closed="open", item=item), basis=basis)
        ]
    source = deepcopy(data)
    cell = derive_cell(spec, dim, data, facts, context)
    assert cell["item_statuses"]["dil_9"] == expected
    assert not removed.intersection(cell["item_statuses"])
    assert data == cell["raw_answer"] == source
    assert cell["joined_answer"]["cannot_assess_items"] == source["cannot_assess_items"]
    assert cell["record"]["marker_adjustments"] == []
    saved = project_dimension(dim, cell, **scope)
    assert restore_dimension(dim, saved, **scope) == saved
    if not omit_general:
        assert cell["item_statuses"]["dil_2"] == "cannot_assess"
        data["cannot_assess_items"] = []
        with pytest.raises(ValueError, match="engine_score_validation_refused"):
            derive_cell(spec, dim, data, facts, context)
