"""Compiled selections reuse admission and keep full-selection scoring parity."""

import json
from dataclasses import asdict, replace
from unittest.mock import patch

import pytest
import unit_fixture
from library_fixture import acme_files, library_files, library_unit
from test_engine_packet import A1, A2, write_snapshot
from test_engine_score import COHORT, snapshot_rows
from unit_fixture import BINDING, RUBRIC, recovery_day_files

from aiw_scoring import library
from aiw_scoring.archive import packet_inputs_from_snapshot
from aiw_scoring.engine_request import build_messages, build_request
from aiw_scoring.engine_score import check_facts, facts_overlay, prepare_session
from aiw_scoring.evidence_validation import _validator
from aiw_scoring.judge_checkpoint import FOCUS, project_dimension, restore_dimension
from aiw_scoring.library_selection import base_for, library_choice, library_choice_for
from aiw_scoring.prompts import generate_prompts
from aiw_scoring.step_schema import compile_prompt
from aiw_scoring.unit import compile_unit


def unit_pair(scenario, removed=()):
    files = recovery_day_files() if scenario == "rd" else acme_files()
    rubric, binding = ((RUBRIC, BINDING) if scenario == "rd" else
                       ("scenario/acme_ferry-rubric.json", "scenario/acme_ferry-binding.json"))
    data = json.loads(files[rubric])
    data.pop("exclude_items", None)
    files[rubric] = json.dumps(data)
    legacy = compile_unit(files, rubric, binding)
    data["library"] = json.loads(library_files(removed)[RUBRIC])["library"]
    files[rubric] = json.dumps(data)
    return legacy, compile_unit(files, rubric, binding)


def packet_inputs(root):
    rows = snapshot_rows()
    for row in rows.values():
        brief = row["sessions"][0]["policy"]["cowork_brief"]
        brief["deliverables"].append(dict(brief["deliverables"][0], key="rider_notice"))
    snapshot = write_snapshot(root / "aiw-run-synthetic", rows)
    return packet_inputs_from_snapshot(snapshot, [A1, A2], COHORT)


def score_fixture(unit, inputs, sid):
    original = unit_fixture.answers
    facts = check_facts(unit.rubric, inputs[sid][0].task, unit.facts[inputs[sid][0].task],
                        facts_overlay(unit.binding))
    package = generate_prompts(unit.rubric, facts)

    def answers(_facts):
        rows = {dim: json.loads(value) for dim, value in original(facts).items()}
        rows["delegation"]["del_choices"][0]["id"] = facts["open_choices"][0]["id"]
        rows["diligence"]["dil_general_checks"][0]["basis"] = facts["sources"][0]["id"]
        rows["diligence"]["dil_unshared_removals"] = []
        return {dim: json.dumps({key: value for key, value in row.items()
                                 if key in package.schemas[dim]["properties"]})
                for dim, row in rows.items()}

    with patch.object(unit_fixture, "answers", answers):
        scored, _, _, cards = unit_fixture.score_and_write(unit, *inputs[sid])
    return scored, cards, facts


@pytest.mark.parametrize("scenario", ["rd", "acme"])
@pytest.mark.parametrize("sid", [A1, A2])
def test_every_item_library_matches_legacy(tmp_path, scenario, sid):
    legacy, selected = unit_pair(scenario)
    assert library_choice(legacy.rubric) is None
    assembled_items = library_choice_for(legacy)["items"]
    assert "del_5" in assembled_items
    assert assembled_items == library.load_snapshot()["items"]
    inputs = packet_inputs(tmp_path)
    before, before_cards, facts = score_fixture(legacy, inputs, sid)
    after, after_cards, _ = score_fixture(selected, inputs, sid)
    for dimension in before.cells:
        requests = []
        for unit in (legacy, selected):
            messages = build_messages(unit.rubric, dimension, facts, "FIXED PROBE PACKET\n")
            requests.append(json.dumps(build_request(unit.rubric, dimension, messages, facts=facts,
                                                     model="probe", nonce="probe")).encode())
        assert requests[0] == requests[1]
    assert after.levels == before.levels
    assert {dim: cell["item_statuses"] for dim, cell in after.cells.items()} == {
        dim: cell["item_statuses"] for dim, cell in before.cells.items()}
    assert asdict(after_cards) == asdict(before_cards)
    if scenario == "rd":
        assert after.cells["diligence"]["item_statuses"]["dil_5"] == "no"


def test_validator_content_selection_and_trigger_keys():
    full, cut = library_unit().rubric, library_unit({"des_3", "des_11"}).rubric
    facts: dict = dict(must_not_share=[])
    first = _validator(base_for(full), "description", facts)
    assert _validator(base_for(full), "description", facts) is first
    # Equal raw SHA and shared base isolate selection from object identity and unit SHA.
    changed = replace(cut, sha256=full.sha256, base=full.base)
    assert _validator(base_for(changed), "description", facts) is not first
    same = replace(full)
    assert _validator(base_for(same), "description", facts) is first
    plain = _validator(base_for(full), "diligence", facts)
    triggered = dict(must_not_share=[dict(id="probe")])
    assert _validator(base_for(full), "diligence", triggered) is not plain


def test_compiled_units_need_no_library_reads_or_validator_rebuild(monkeypatch):
    selected = library_unit({"des_3", "des_11"}).rubric
    legacy = compile_unit(recovery_day_files(), RUBRIC, BINDING).rubric

    def forbidden(*args, **kwargs):
        raise AssertionError("library read on scoring call")

    monkeypatch.setattr(library, "load_entries", forbidden)
    monkeypatch.setattr(library, "load_snapshot", forbidden)
    monkeypatch.setattr(library, "library_root", forbidden)
    facts: dict = dict(must_not_share=[])
    base = base_for(selected)
    assert base_for(selected) is base
    validate = _validator(base, "description", facts)
    for spec in (selected, legacy):
        generate_prompts(spec, facts)
    monkeypatch.setattr("fastjsonschema.compile", forbidden)
    for spec in (selected, legacy):
        package = generate_prompts(spec, facts)
        for schema in (*package.schemas.values(), *package.wires.values()):
            compile_prompt(schema, "")
    assert _validator(base_for(selected), "description", facts) is validate


def test_changed_schema_does_not_reuse_old_answer_choices():
    choices = ["yes", "no"]
    schema = {"type": "object", "properties": {"answer": {"enum": choices}}}
    first = compile_prompt(schema, "")["validate"]
    choices.append("cannot_assess")
    second = compile_prompt(schema, "")["validate"]
    reply = {"answer": "cannot_assess"}
    with pytest.raises(ValueError):
        first(reply)
    assert second(reply) == reply


def test_legacy_excluded_focus_keeps_main_checkpoint_keys(tmp_path):
    files = recovery_day_files()
    data = json.loads(files[RUBRIC])
    data["exclude_items"] = ["del_6"]
    files[RUBRIC] = json.dumps(data)
    unit = compile_unit(files, RUBRIC, BINDING)
    inputs = packet_inputs(tmp_path)
    scored, _, facts = score_fixture(unit, inputs, A1)
    records, task1 = inputs[A1]
    prepared = prepare_session(records, rubric=unit.rubric, effective=facts,
                               dimension_order=list(scored.cells), task1=task1)
    projection = project_dimension("delegation", scored.cells["delegation"],
                                   rubric=unit.rubric, prepared=prepared, facts=facts)
    assert set(projection["card_focus_refs"]) == {step for step in FOCUS if step.startswith("del_")}
    assert restore_dimension("delegation", projection, rubric=unit.rubric,
                             prepared=prepared, facts=facts) == projection
