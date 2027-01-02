"""The library accepts the fixed Discernment wire and scores only its selected items."""

from copy import deepcopy

import pytest
import test_engine_score
from candidates_final_fixture import answer, request, row, validate
from candidates_scripted import Scripted
from test_engine_packet import A1
from test_library_s3 import plain_files, selected_files
from test_packets import event, render, trace, turn_event
from test_unit_dimension_rules import only
from unit_fixture import BINDING, RUBRIC

from aiw_scoring.candidates_final import SIX_ITEMS
from aiw_scoring.cards_b_data import card_steps
from aiw_scoring.cards_b_select import pick_next_step
from aiw_scoring.engine_context import build_context
from aiw_scoring.engine_packet import Packet
from aiw_scoring.engine_score import PreparedSession, check_facts, derive_cell, facts_overlay
from aiw_scoring.evidence_markers import EvidenceMarkerError
from aiw_scoring.judge_checkpoint import project_dimension, restore_dimension
from aiw_scoring.levels import derive_level
from aiw_scoring.packets import render_packet
from aiw_scoring.rating_packet import parse_packet
from aiw_scoring.scoring import derive_score
from aiw_scoring.unit import compile_unit

world = test_engine_score.world
DIM = "discernment"


@pytest.fixture(scope="module")
def selected():
    return compile_unit(selected_files({"del_5"}), RUBRIC, BINDING)


@pytest.mark.parametrize("hidden", ["dis_8", "dis_9", "dis_10"])
def test_missing_record_keeps_only_selected_discernment_uncertainty(world, selected, hidden):
    spec = selected.rubric
    facts = check_facts(spec, 1, selected.facts[1], facts_overlay(selected.binding))
    packet = Packet(*render(trace(
        event("workspace_message_appended", 3, message_id="missing"),
        turn_event("assistant_turn_completed", 4),
    )))
    ctx = build_context(packet.text, facts, timing=True, spec=spec)
    prepared = PreparedSession(packet, parse_packet(packet.text), ctx)
    scope = dict(rubric=spec, prepared=prepared, facts=facts)
    (ref,) = ctx["missing_refs"]
    assert not ctx["missing_final_refs"] and ctx["case"] is None
    markers = [
        dict(ref=ref, reason="absent_record", item=item, note="")
        for item in [*sorted(SIX_ITEMS - {"dis_14"}), hidden]
    ]
    transport = Scripted([dict(answer(), dis_final=[], cannot_assess_items=markers)])
    score = test_engine_score.score(
        world, A1, transport, **scope,
        restored={dim: dict(level=None, lower_bound=False)
                  for dim in test_engine_score.DIMS if dim != DIM},
    )
    assert len(transport.bodies) == 1
    cell = score.cells[DIM]
    assert cell["raw_answer"]["cannot_assess_items"] == markers
    assert cell["item_statuses"] == dict.fromkeys(SIX_ITEMS, "cannot_assess")
    assert cell["cannot_assess"] == markers[:-1]
    saved = project_dimension(DIM, cell, **scope)
    assert restore_dimension(DIM, saved, **scope) == saved
    replay = derive_cell(spec, DIM, cell["raw_answer"], facts, ctx)
    assert replay == cell
    baseline = dict(cell["raw_answer"], cannot_assess_items=markers[:-1])
    assert project_dimension(DIM, derive_cell(spec, DIM, baseline, facts, ctx), **scope) == saved


@pytest.mark.parametrize("subset", [False, True], ids=["all", "discernment_only"])
def test_failed_only_session_calls_judge_and_keeps_all_six_unknown(world, selected, subset):
    dimensions = [DIM] if subset else test_engine_score.DIMS
    unit = compile_unit(only(DIM), RUBRIC, BINDING, dimensions) if subset else selected
    spec = unit.rubric
    facts = check_facts(spec, 1, unit.facts[1], facts_overlay(unit.binding))
    packet = Packet(*render_packet(
        trace(turn_event("assistant_turn_failed", 3)), "synthetic-session", 1,
        ", ".join(dim.title() for dim in dimensions), "synthetic", None,
    ))
    text = packet.text
    ctx = build_context(text, facts, timing=True, spec=spec)
    prepared = PreparedSession(packet, parse_packet(text), ctx)
    scope = dict(rubric=spec, prepared=prepared, facts=facts)
    restored = {
        dim: dict(level=None, lower_bound=False) for dim in dimensions if dim != DIM
    }
    transport = Scripted([dict(answer(), dis_final=[])])
    checkpoints = []
    score = test_engine_score.score(
        world,
        A1,
        transport,
        **scope,
        max_workers=1,
        dimensions=dimensions,
        dimension_order=dimensions,
        restored=restored,
        on_validated=lambda dim, cell: checkpoints.append(project_dimension(dim, cell, **scope)),
    )
    (body,) = transport.bodies
    assert body["reasoning_effort"] == "high"
    assert "dis_rows" in body["response_format"]["json_schema"]["schema"]["properties"]
    cell = score.cells[DIM]
    assert cell["item_statuses"] == dict.fromkeys(SIX_ITEMS, "cannot_assess")
    assert set(score.cells) == set(dimensions)
    assert pick_next_step(card_steps(cell, spec.tiers), any_time=False) is None
    assert cell["raw_answer"] == score.runs[DIM].answer
    assert {"dis_8", "dis_9", "dis_10"} <= {
        entry["item"] for entry in cell["raw_answer"]["cannot_assess_items"]
    }
    assert {entry["item"] for entry in cell["cannot_assess"]} == SIX_ITEMS - {"dis_14"}
    (saved,) = checkpoints
    assert restore_dimension(DIM, saved, **scope) == saved
    assert saved["item_statuses"] == cell["item_statuses"]


def test_protected_full_selection_preserves_passing_claim_and_checked_legacy_markers():
    unit = compile_unit(selected_files(protected=True), RUBRIC, BINDING)
    lib = unit.rubric
    base = compile_unit(plain_files(protected=True), RUBRIC, BINDING).rubric
    req = request("M1 A1 M2 X1 M5 X2 R6:person_edit S")
    wire = answer(row("M2", dis_questions_claim=True), row("M5"), row("R6", dis_hand_edit=True))
    fields, errors = validate(req, dict(wire, dis_final=[]))
    assert not errors
    facts = check_facts(lib, 1, unit.facts[1], facts_overlay(unit.binding))
    assert facts["must_not_share"]
    expected = derive_cell(base, DIM, fields, facts, req.context)
    assert expected["item_statuses"]["dis_1"] == "yes"
    assert expected["item_statuses"]["dis_14"] == "cannot_assess"
    assert set(expected["item_statuses"]) == SIX_ITEMS
    assert derive_cell(lib, DIM, fields, facts, req.context) == expected


@pytest.mark.parametrize("library", [False, True])
def test_no_ai_file_gives_no_hand_edit_tip_after_a_person_resolves_an_issue(library):
    files = selected_files() if library else plain_files()
    spec = compile_unit(files, RUBRIC, BINDING).rubric
    req = request("M1 A1 M2 X1 R3:person_edit S")
    wire = answer(row("M2", dis_content_changes=True, dis_things=["T1"]), row("R3"))
    fields, errors = validate(req, wire)
    assert not errors
    cell = derive_cell(spec, DIM, fields, req.facts, req.context)
    assert cell["item_statuses"]["dis_14"] == "cannot_assess"
    assert pick_next_step(card_steps(cell, spec.tiers), any_time=False) is None
    assert cell["level"] == 1 and cell["lower_bound"]


@pytest.mark.parametrize("library", [False, True], ids=["draft15", "library-s3"])
def test_chat_alone_leaves_the_hand_edit_unknown_and_level_two_a_lower_bound(library, selected):
    spec = selected.rubric if library else compile_unit(plain_files(), RUBRIC, BINDING).rubric
    req = request("M1 A1 M2 S")
    wire = answer(row("M2", dis_questions_claim=True))
    fields, errors = validate(req, dict(wire, dis_final=[]))
    assert not errors
    cell = derive_cell(spec, DIM, fields, req.facts, req.context)
    assert cell["item_statuses"]["dis_1"] == "yes"
    unknown = {step for step, status in cell["item_statuses"].items() if status == "cannot_assess"}
    assert unknown == {"dis_14"}
    # The unobservable hand edit can raise the level but gives no credit or tip (L774).
    assert cell["level"] == 2 and cell["lower_bound"] is True
    assert pick_next_step(card_steps(cell, spec.tiers), any_time=False) != "dis_14"

    # Exercise the level calculation at its ceiling with the same step unknown.
    items = [item if item["id"] == "dis_14" else dict(item, status="yes") for item in cell["items"]]
    ceiling = derive_level(spec, items, cell["floor"], cell["faults"], cell["leak"], dimension=DIM)
    assert ceiling["level"] == 5 and ceiling["lower_bound"] is False


@pytest.mark.parametrize("code", [None, {}, {"first_output": "M1"}, {"first_output": "missing"}])
def test_hand_edit_opportunity_needs_valid_code_evidence(selected, code):
    req = request("M1 A1 M2 X1 R3:person_edit S")
    wire = answer(row("M2", dis_content_changes=True, dis_things=["T1"]), row("R3"))
    fields, errors = validate(req, wire)
    assert not errors
    if code is not None:
        code = {k: v for k, v in req.context["code_facts"].items() if k != "first_output"} | code
    context = dict(req.context, code_facts=code)
    with pytest.raises(ValueError, match="^engine_score_validation_refused$"):
        derive_cell(selected.rubric, DIM, fields, req.facts, context)


def test_a_saved_edit_cannot_substitute_for_questioning_an_ai_claim(selected):
    req = request("M1 A1 M2 X1 R3:person_edit S")
    wire = answer(row("M2", dis_questions_claim=True), row("R3"))
    fields, errors = validate(req, dict(wire, dis_final=[]))
    assert not errors
    fields["dis_questions_claim"][0]["act"] = "R3"
    with pytest.raises(ValueError, match="^engine_score_validation_refused$"):
        derive_cell(selected.rubric, DIM, fields, req.facts, req.context)


@pytest.mark.parametrize(
    "damage",
    [
        "hidden_ref",
        "missing",
        "passing",
        "duplicate",
        "wrong_act",
        "first_message",
        "edit",
        "issue",
    ],
)
def test_inconsistent_saved_evidence_still_refuses(selected, damage):
    req = request("M1 A1 M2 X1 X2 R6:person_edit S")
    wire = answer(row("M2", dis_questions_claim=True), row("R6"))
    fields, errors = validate(req, dict(wire, dis_final=[]))
    assert not errors
    changed = deepcopy(fields)
    markers = changed["cannot_assess_items"]
    hidden = next(m for m in markers if m["item"] == "dis_8")
    if damage == "hidden_ref":
        hidden["ref"] = "X2"
    elif damage == "missing":
        markers.remove(hidden)
    elif damage == "passing":
        markers.append(dict(hidden, item="dis_1"))
    elif damage == "duplicate":
        markers.append(hidden)
    elif damage == "first_message":
        changed["dis_questions_claim"][0]["act"] = "M1"
    elif damage == "edit":
        changed["dis_hand_edits"] = [dict(act="R6")]
    elif damage == "issue":
        changed["dis_issues"] = [
            dict(raised_by="M1", closed_by="open", failed_turn=None, item="T1")
        ]
        markers.remove(hidden)
    else:
        changed["dis_hand_edits"] = [dict(act="M2")]
    with pytest.raises(ValueError, match="^engine_score_validation_refused$"):
        derive_cell(selected.rubric, DIM, changed, req.facts, req.context)


def test_partial_ai_output_preserves_issue_provenance(selected):
    req = request("M1 A1 R3 M2 X1 S")
    wire = answer(row("M2", dis_judges_part=True, dis_things=["T1"]), state="wrong")
    fields, errors = validate(req, wire)
    assert not errors and req.context["case"] == 2
    cell = derive_cell(selected.rubric, DIM, fields, req.facts, req.context)
    assert cell["item_statuses"]["dis_2"] == "yes"
    assert cell["joined_answer"]["dis_issues"] == [
        dict(raised_by="M2", closed_by="unknown", failed_turn="X1", item="T1")
    ]
    assert cell["cannot_assess"] == cell["marker_adjustments"] == []


@pytest.mark.parametrize("damage", ["duplicate", "passing", "unknown_ref", "reason", "active"])
def test_partial_missing_issue_requires_valid_raw_markers(selected, damage):
    req = request("M1 A1 R3 M2 X1 S")
    ref = "MISSING: message missing body"
    req.context["missing_refs"] = [ref]
    marker = dict(item="dis_9", reason="absent_record", ref=ref, note="")
    wire = answer(row("M2", dis_judges_part=True, dis_things=["T1"]), state="wrong")
    fields, errors = validate(req, dict(wire, cannot_assess_items=[marker]))
    assert not errors
    spec = selected.rubric
    cell = derive_cell(spec, DIM, fields, req.facts, req.context)
    baseline = dict(fields, cannot_assess_items=[])
    assert cell == dict(derive_cell(spec, DIM, baseline, req.facts, req.context), raw_answer=fields)
    assert cell["item_statuses"]["dis_2"] == "yes"
    assert cell["joined_answer"]["dis_issues"][0]["closed_by"] == "unknown"

    changes = {
        "duplicate": [marker, marker],
        "passing": [dict(marker, item="dis_8")],
        "unknown_ref": [dict(marker, ref="MISSING: unknown")],
        "reason": [dict(marker, reason="ai_turn_failed", ref="X1")],
        "active": [marker, dict(marker, item="dis_2")],
    }
    damaged = dict(fields, cannot_assess_items=changes[damage])
    with pytest.raises(ValueError, match="^engine_score_validation_refused$"):
        derive_cell(spec, DIM, damaged, req.facts, req.context)
    with pytest.raises(EvidenceMarkerError):
        derive_score(spec, DIM, damaged, req.facts, req.context)
